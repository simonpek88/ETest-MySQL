"""知识库问答留痕：记录提问、检索串、依据与弃答情况。

只服务自由问答链路；练习解析缺口的登记仍走 knowledge_gaps。
"""
import json
import re

from app.db import session
from commFunc import execute_sql, execute_sql_and_commit


def _norm_question(question):
    s = str(question or "").strip().lower()
    s = re.sub(r"\s+", "", s)
    return re.sub(r"[，。！？、；：,.!?;:（）()\[\]【】\"'“”‘’]", "", s)[:200]


def ensure_qa_log_table():
    conn, cur = session()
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
               user_name VARCHAR(50) NOT NULL DEFAULT '',
               created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
               KEY idx_qa_norm_station (normalized_question, station),
               KEY idx_qa_created (created_at)
             ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    )


def log_qa(question, answer, queries=None, references=None, station="", user="", abandoned=False):
    """记录一次问答；同一问题再次出现时累计追问次数。"""
    ensure_qa_log_table()
    conn, cur = session()
    normalized = _norm_question(question)
    if not normalized:
        return 0
    previous = execute_sql(
        cur,
        "SELECT ID, followup_count FROM qa_log "
        "WHERE normalized_question=%s AND station=%s ORDER BY ID DESC LIMIT 1",
        (normalized, station or ""),
    )
    followup = 0
    if previous:
        followup = int(previous[0][1] or 0) + 1
        execute_sql_and_commit(
            conn, cur, "UPDATE qa_log SET followup_count=%s WHERE ID=%s",
            (followup, previous[0][0]),
        )
    refs = references or []
    evidence_ids = [str(r.get("evidence_id", "")) for r in refs[:8] if r.get("evidence_id")]
    scores = [str(r.get("score", "")) for r in refs[:8]]
    execute_sql_and_commit(
        conn, cur,
        """INSERT INTO qa_log
           (question, normalized_question, station, search_queries,
            top_evidence_ids, top_scores, answer, abandoned, followup_count, user_name)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
        (
            str(question or "")[:2000],
            normalized,
            station or "",
            json.dumps(queries or [], ensure_ascii=False)[:2000],
            ",".join(evidence_ids)[:1000],
            ",".join(scores)[:1000],
            str(answer or "")[:8000],
            1 if abandoned else 0,
            followup,
            str(user or "")[:50],
        ),
    )
    new_id = execute_sql(cur, "SELECT LAST_INSERT_ID()", ())
    return int(new_id[0][0]) if new_id else 0


def list_qa_gap_candidates(min_count=2, limit=20):
    """列出重复提问或弃答的问题簇，供管理员决定是否补资料。"""
    ensure_qa_log_table()
    conn, cur = session()
    return execute_sql(
        cur,
        """SELECT normalized_question,
                  SUBSTRING_INDEX(GROUP_CONCAT(question ORDER BY ID DESC SEPARATOR '\\n'), '\\n', 1) AS question,
                  station,
                  COUNT(*) AS asked_count,
                  MAX(followup_count) AS followup_count,
                  MAX(abandoned) AS abandoned,
                  MAX(created_at) AS last_asked
           FROM qa_log
           WHERE created_at >= DATE_SUB(NOW(), INTERVAL 30 DAY)
           GROUP BY normalized_question, station
           HAVING COUNT(*) >= %s OR MAX(abandoned)=1
           ORDER BY asked_count DESC, last_asked DESC
           LIMIT %s""",
        (int(min_count), int(limit)),
    )
