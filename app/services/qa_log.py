"""知识库问答留痕：记录提问、检索串、依据与弃答情况。

只服务自由问答链路；练习解析缺口的登记仍走 knowledge_gaps。
"""
import hashlib
import json
import re
from functools import cache
from typing import NamedTuple

from app.db import session
from app.services.qa_evidence import (
    SHARED_SCOPE,
    answer_scope,
    cited_references,
    evidence_signature,
    normalize_qa_question,
    question_scope,
)
from commFunc import execute_sql, execute_sql_and_commit

_QA_ANSWER_COLUMNS = {
    "gap_id": "INT NOT NULL DEFAULT 0",
    "candidate_reason": "VARCHAR(40) NOT NULL DEFAULT ''",
    "resolved": "TINYINT NOT NULL DEFAULT 0",
    "reuse_key": "CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NULL",
    "answer_scope": "VARCHAR(100) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL DEFAULT ''",
    "references_json": "JSON NULL",
    "index_id": "VARCHAR(64) NOT NULL DEFAULT ''",
    "answered_at": "DATETIME NULL",
    "last_asked_at": "DATETIME NULL",
    "last_attempt_abandoned": "TINYINT NULL",
    "last_provider": "VARCHAR(24) NOT NULL DEFAULT ''",
    "last_result_status": "VARCHAR(32) NOT NULL DEFAULT ''",
    "last_reuse_status": "VARCHAR(32) NOT NULL DEFAULT ''",
    "last_duration_ms": "INT UNSIGNED NULL",
}
_NORMALIZED_QUESTION_SQL = (
    "REGEXP_REPLACE(REGEXP_REPLACE(REGEXP_REPLACE(TRIM(question),'[[:space:]]+',' '),"
    "'^请问[，,：: ]*',''), '[？?。！! ]+$','')"
)
_QUESTION_KEY_SQL = f"COALESCE(reuse_key, SHA2({_NORMALIZED_QUESTION_SQL},256))"
_PARAMETER_QUESTION_ENDINGS = ("是多少", "为多少", "有多少", "多少")
_PARAMETER_NAME_ENDING = re.compile(
    r"(?:流量|流速|压力|压差|温度|液位|功率|处理能力|通过能力|容量|容积|"
    r"浓度|电压|电流|数量|周期|时长|距离|长度|宽度|高度|厚度|直径|限值|上限|下限|阈值)$"
)


def _norm_question(question):
    s = str(question or "").strip().lower()
    s = re.sub(r"\s+", "", s)
    return re.sub(r"[，。！？、；：,.!?;:（）()\[\]【】\"'“”‘’]", "", s)[:200]


@cache
def ensure_qa_log_table():
    conn, cur = session()
    lock_name = execute_sql(cur, "SELECT CONCAT(DATABASE(),':qa_log_schema')")[0][0]
    if not execute_sql(cur, "SELECT GET_LOCK(%s, 5)", (lock_name,))[0][0]:
        raise RuntimeError("知识库问答表正在迁移")
    try:
        _ensure_qa_log_schema(conn, cur)
    finally:
        execute_sql(cur, "SELECT RELEASE_LOCK(%s)", (lock_name,))


def _ensure_qa_log_schema(conn, cur):
    execute_sql_and_commit(
        conn, cur,
        """CREATE TABLE IF NOT EXISTS qa_log (
               ID INT AUTO_INCREMENT PRIMARY KEY,
               question TEXT NOT NULL,
               normalized_question VARCHAR(200) NOT NULL,
               station VARCHAR(50) NOT NULL DEFAULT '',
               search_queries TEXT,
               top_evidence_ids TEXT,
               top_scores TEXT,
               answer TEXT,
               abandoned TINYINT NOT NULL DEFAULT 0,
               followup_count INT NOT NULL DEFAULT 0,
               gap_id INT NOT NULL DEFAULT 0,
               candidate_reason VARCHAR(40) NOT NULL DEFAULT '',
               resolved TINYINT NOT NULL DEFAULT 0,
               user_name VARCHAR(50) NOT NULL DEFAULT '',
               created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
               KEY idx_qa_norm_station (normalized_question, station),
               KEY idx_qa_gap (gap_id),
               KEY idx_qa_created (created_at)
             ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    )
    columns = {row[0] for row in execute_sql(cur, "SHOW COLUMNS FROM qa_log")}
    indexes = {row[2] for row in execute_sql(cur, "SHOW INDEX FROM qa_log")}
    changes = [f"ADD COLUMN {name} {kind}" for name, kind in _QA_ANSWER_COLUMNS.items() if name not in columns]
    if "idx_qa_gap" not in indexes:
        changes.append("ADD INDEX idx_qa_gap (gap_id)")
    if "uq_qa_answer_scope" not in indexes:
        changes.append("ADD UNIQUE INDEX uq_qa_answer_scope (reuse_key,answer_scope)")
    if changes:
        execute_sql_and_commit(conn, cur, "ALTER TABLE qa_log " + ", ".join(changes))


QA_CANDIDATE_REASONS = ("资料确实没有", "检索未命中", "命中未用上", "多来源口径冲突")


def _reuse_key(question):
    return hashlib.sha256(normalize_qa_question(question).encode("utf-8")).hexdigest()


def _verified_cached_qa(rows, scope):
    for log_id, answer, payload, saved_scope, answered_at in rows:
        try:
            stored = json.loads(payload)
            references = stored["references"]
            previous_signature = stored["evidence_signature"]
        except (TypeError, ValueError, KeyError):
            continue
        version = evidence_signature(references, saved_scope)
        if version and version[1] == previous_signature:
            return {"id": log_id, "answer": answer, "references": references,
                    "answered_at": answered_at, "scope": saved_scope}
        if saved_scope == scope:
            return None
    return None


def _parameter_question_subject(question):
    """只去掉参数询问的句尾，保留站室、位号、数值和限定条件。"""
    text = normalize_qa_question(question)
    for ending in _PARAMETER_QUESTION_ENDINGS:
        if text.endswith(ending):
            text = text.removesuffix(ending).rstrip()
            break
    return text if _PARAMETER_NAME_ENDING.search(text) else ""


def _get_similar_qa(cur, question, scope, alternate_scope):
    subject = _parameter_question_subject(question)
    if not subject:
        return None
    keys = tuple(dict.fromkeys(
        _norm_question(prefix + subject + suffix)
        for prefix in ("", "请问")
        for suffix in ("", *_PARAMETER_QUESTION_ENDINGS)
    ))
    placeholders = ",".join(["%s"] * len(keys))
    rows = execute_sql(
        cur,
        "SELECT ID, answer, references_json, answer_scope, answered_at, question FROM qa_log "
        f"WHERE normalized_question IN ({placeholders}) AND answer_scope IN (%s,%s) "
        "AND reuse_key IS NOT NULL AND abandoned=0 AND answered_at IS NOT NULL "
        "AND references_json IS NOT NULL",
        (*keys, scope, alternate_scope),
    )
    # normalized_question 只用于索引查找，候选仍需用原文确认小数点、编号等完全一致。
    matches = [row for row in rows if _parameter_question_subject(row[5]) == subject]
    preferred = [row for row in matches if row[3] == scope] or matches
    if len(preferred) != 1:
        return None
    row = preferred[0]
    cached = _verified_cached_qa([row[:5]], scope)
    if cached:
        cached["matched_question"] = row[5]
    return cached


def get_cached_qa(question, station):
    if not normalize_qa_question(question):
        return None
    ensure_qa_log_table()
    _, cur = session()
    scope, can_share = question_scope(question, station)
    alternate_scope = SHARED_SCOPE if can_share else scope
    rows = execute_sql(
        cur,
        "SELECT ID, answer, references_json, answer_scope, answered_at FROM qa_log "
        "WHERE reuse_key=%s AND answer_scope IN (%s,%s) AND abandoned=0 AND answered_at IS NOT NULL "
        "AND references_json IS NOT NULL ORDER BY answer_scope=%s DESC",
        (_reuse_key(question), scope, alternate_scope, scope),
    )
    if rows:
        return _verified_cached_qa(rows, scope)
    return _get_similar_qa(cur, question, scope, alternate_scope)


def record_qa_hit(log_id):
    conn, cur = session()
    execute_sql_and_commit(conn, cur, "UPDATE qa_log SET followup_count=followup_count+1, "
                                     "last_asked_at=NOW() WHERE ID=%s", (log_id,))


def recent_qa_questions(station, limit=6):
    """该站室可见的最近成功回答，通用答案可跨站室显示。"""
    ensure_qa_log_table()
    _, cur = session()
    rows = execute_sql(
        cur,
        f"""WITH recent AS (
               SELECT question,ID,COALESCE(answered_at,created_at) AS answer_time,
                      ROW_NUMBER() OVER (
                          PARTITION BY {_QUESTION_KEY_SQL}
                          ORDER BY COALESCE(answered_at,created_at) DESC,ID DESC
                      ) AS question_rank
               FROM qa_log
               WHERE abandoned=0 AND NULLIF(TRIM(answer),'') IS NOT NULL
                 AND NULLIF(TRIM(question),'') IS NOT NULL
                 AND (answer_scope IN (%s,%s) OR (answer_scope='' AND station=%s))
           )
           SELECT question FROM recent WHERE question_rank=1
           ORDER BY answer_time DESC,ID DESC LIMIT %s""",
        (SHARED_SCOPE, f"station:{station}", station, int(limit)),
    )
    return [row[0] for row in rows]


class QASaveResult(NamedTuple):
    log_id: int
    reuse_status: str


def _verified_qa_answer(question, station, answer, references, index_id, index_id_after,
                        abandoned, result_status):
    if result_status == "missing_citations":
        return "", None, "missing_citations"
    if abandoned or not answer.strip():
        return "", None, "answer_ineligible"
    if not index_id or index_id_after == "":
        return "", None, "index_unavailable"
    if index_id_after is not None and index_id != index_id_after:
        return "", None, "index_changed"

    cited = cited_references(answer, references)
    if not cited:
        return "", None, "missing_citations"
    scope = answer_scope(question, station, answer, cited)
    if not scope:
        return "", None, "scope_mismatch"
    version = evidence_signature(cited, scope, verify_ids=True)
    if not version:
        return "", None, "evidence_unverified"
    if index_id != version[0]:
        return "", None, "published_index_mismatch"
    payload = json.dumps({"references": cited, "evidence_signature": version[1]}, ensure_ascii=False)
    return scope, payload, "reusable"


def log_qa(question, answer, queries=None, references=None, station="", user="", abandoned=False, gapId=0,
           index_id="", provider="", result_status="", duration_ms=None, *, index_id_after=None):
    """同题同范围更新一条记录，生成失败仍保留已核对的答案。"""
    ensure_qa_log_table()
    normalized = _norm_question(question)
    if not normalized or not normalize_qa_question(question):
        return None
    reuse_key = _reuse_key(question)
    refs = references or []
    scope, can_share = question_scope(question, station)
    verified_scope, payload, reuse_status = _verified_qa_answer(
        question, station, answer, refs, index_id, index_id_after, abandoned, result_status,
    )
    scope = verified_scope or scope
    evidence_ids = [str(ref.get("id") or ref.get("evidence_id")) for ref in refs[:8]
                    if ref.get("id") or ref.get("evidence_id")]
    scores = [str(r.get("score", "")) for r in refs[:8]]
    values = (
        str(question or "")[:2000], normalized, reuse_key, scope,
        json.dumps(queries or [], ensure_ascii=False), ",".join(evidence_ids), ",".join(scores),
        answer, int(abandoned), payload, index_id if payload else "", str(user or "")[:50],
    )
    diagnostics = (provider, result_status, reuse_status, duration_ms)
    conn, cur = session()
    # 串行认领旧记录，并保护同题并发刷新时的追问次数及原有缺口关联。
    lock_name = f"qa:{reuse_key[:61]}"
    if not execute_sql(cur, "SELECT GET_LOCK(%s, 3)", (lock_name,))[0][0]:
        raise RuntimeError("知识库问答记录正在更新")
    try:
        conn.begin()
        linked = int(gapId or 0)
        linked_state = (execute_sql(cur, "SELECT status FROM knowledge_gaps WHERE ID=%s FOR SHARE", (linked,))
                        if linked else ())
        if not linked_state:
            linked = 0
        resolved = bool(linked and linked_state[0][0] in ("已补充", "重复待删"))
        existing = execute_sql(
            cur, "SELECT ID,references_json,gap_id,abandoned=0 AND NULLIF(TRIM(answer),'') IS NOT NULL, "
                 "answer_scope FROM qa_log "
                 "WHERE reuse_key=%s AND answer_scope IN (%s,%s) "
                 "ORDER BY answer_scope=%s DESC LIMIT 1 FOR UPDATE",
            (reuse_key, scope, SHARED_SCOPE if can_share and not payload else scope, scope),
        )
        if not existing:
            legacy = execute_sql(
                cur, "SELECT ID, references_json, gap_id, abandoned=0 AND NULLIF(TRIM(answer),'') IS NOT NULL, "
                     "answer_scope, question FROM qa_log WHERE reuse_key IS NULL "
                     "AND normalized_question IN (%s,%s) AND station=%s ORDER BY abandoned,ID DESC FOR UPDATE",
                (normalized, _norm_question(normalize_qa_question(question)), station),
            )
            existing = [row[:5] for row in legacy if _reuse_key(row[5]) == reuse_key]

        if existing:
            log_id, saved, old_gap, successful, saved_scope = existing[0]
            if not payload and (saved or successful):
                new_link = linked if not old_gap and saved_scope in ("", scope) else 0
                cur.execute(
                    "UPDATE qa_log SET followup_count=followup_count+1,last_asked_at=NOW(),"
                    "last_attempt_abandoned=%s,last_provider=%s,last_result_status=%s,"
                    "last_reuse_status=%s,last_duration_ms=%s,"
                    "candidate_reason=IF(%s,'知识库问答',candidate_reason),"
                    "resolved=IF(%s,%s,resolved),gap_id=IF(%s,%s,gap_id) WHERE ID=%s",
                    (int(abandoned), *diagnostics, new_link, new_link, resolved, new_link, new_link, log_id),
                )
            else:
                cur.execute(
                    """UPDATE qa_log SET question=%s,normalized_question=%s,reuse_key=%s,
                                  answer_scope=%s,search_queries=%s,top_evidence_ids=%s,top_scores=%s,
                                  answer=%s,abandoned=%s,references_json=%s,index_id=%s,user_name=%s,
                                  answered_at=IF(%s,NOW(),NULL),last_attempt_abandoned=%s,last_asked_at=NOW(),
                                  last_provider=%s,last_result_status=%s,last_reuse_status=%s,last_duration_ms=%s,
                                  resolved=IF(gap_id=0,%s,resolved),
                                  followup_count=followup_count+1,gap_id=%s,
                                  candidate_reason=IF(gap_id>0 AND candidate_reason='', '知识库问答', candidate_reason)
                                  WHERE ID=%s""",
                    (*values, bool(payload), int(abandoned), *diagnostics, resolved, old_gap or linked, log_id),
                )
            conn.commit()
            return QASaveResult(log_id, reuse_status)
        cur.execute(
            """INSERT INTO qa_log (question,normalized_question,reuse_key,answer_scope,
                          search_queries,top_evidence_ids,top_scores,answer,abandoned,references_json,index_id,
                          user_name,answered_at,last_attempt_abandoned,last_asked_at,
                          last_provider,last_result_status,last_reuse_status,last_duration_ms,
                          station,gap_id,candidate_reason,resolved)
                          VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,IF(%s,NOW(),NULL),%s,NOW(),
                                   %s,%s,%s,%s,%s,%s,%s,%s)""",
            (*values, bool(payload), int(abandoned), *diagnostics, station, linked,
             "知识库问答" if linked else "", resolved),
        )
        log_id = cur.lastrowid
        conn.commit()
        return QASaveResult(log_id, reuse_status)
    except Exception:
        conn.rollback()
        raise
    finally:
        execute_sql(cur, "SELECT RELEASE_LOCK(%s)", (lock_name,))


def list_qa_gap_candidates(min_count=2, limit=20):
    """列出重复提问或弃答的问题簇，供管理员决定是否补资料。"""
    ensure_qa_log_table()
    conn, cur = session()
    return execute_sql(
        cur,
        f"""SELECT {_QUESTION_KEY_SQL} AS question_key,
                  SUBSTRING_INDEX(GROUP_CONCAT(question ORDER BY ID DESC SEPARATOR '\\n'), '\\n', 1) AS question,
                  station,
                  GREATEST(COUNT(*),MAX(followup_count)+1) AS asked_count,
                  MAX(followup_count) AS followup_count,
                  MAX(COALESCE(last_attempt_abandoned,abandoned)) AS abandoned,
                  MAX(COALESCE(last_asked_at,created_at)) AS last_asked,
                  MAX(ID) AS last_log_id,
                  MAX(candidate_reason) AS candidate_reason
           FROM qa_log
           WHERE resolved=0 AND gap_id=0
             AND COALESCE(last_asked_at,created_at) >= DATE_SUB(NOW(), INTERVAL 30 DAY)
           GROUP BY question_key, station
           HAVING GREATEST(COUNT(*),MAX(followup_count)+1) >= %s
               OR MAX(COALESCE(last_attempt_abandoned,abandoned))=1
           ORDER BY asked_count DESC, last_asked DESC
           LIMIT %s""",
        (int(min_count), int(limit)),
    )


def mark_qa_gap(question_key, station, gap_id, reason):
    """把同一问题簇标记为已登记缺口。"""
    ensure_qa_log_table()
    conn, cur = session()
    reason = str(reason or "").strip()
    if reason not in QA_CANDIDATE_REASONS:
        reason = ""
    execute_sql_and_commit(
        conn, cur,
        "UPDATE qa_log q JOIN knowledge_gaps g ON g.ID=%s "
        "SET q.gap_id=g.ID,q.candidate_reason=%s,q.resolved=g.status IN ('已补充','重复待删') "
        f"WHERE {_QUESTION_KEY_SQL}=%s AND q.station=%s AND q.gap_id=0",
        (int(gap_id), reason, question_key, station or ""),
    )


def mark_qa_gap_resolved(gap_id):
    """缺口已补充正文后，结束对应问答候选状态。"""
    ensure_qa_log_table()
    conn, cur = session()
    execute_sql_and_commit(
        conn, cur, "UPDATE qa_log SET resolved=1 WHERE gap_id=%s", (int(gap_id),)
    )


def mark_qa_gap_unresolved(gap_id):
    """补充正文被清空后，问答候选重新进入待处理。"""
    ensure_qa_log_table()
    conn, cur = session()
    execute_sql_and_commit(
        conn, cur, "UPDATE qa_log SET resolved=0 WHERE gap_id=%s", (int(gap_id),)
    )


def get_qa_log(log_id):
    ensure_qa_log_table()
    conn, cur = session()
    rows = execute_sql(
        cur,
        "SELECT ID, question, normalized_question, station, search_queries, "
        "top_evidence_ids, answer, abandoned, gap_id, candidate_reason, resolved "
        "FROM qa_log WHERE ID=%s",
        (int(log_id),),
    )
    return rows[0] if rows else None
