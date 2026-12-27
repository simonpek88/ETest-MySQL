# -*- coding: utf-8 -*-
"""知识缺口登记与补充：与题库解析解耦，避免改解析污染知识库。

缺口来源包括练习解析、知识库问答和管理员手工添加（题干/问题只内部展示），
管理员在独立页填 content，build_index --docs 导出已补充记录到独立 md 文件。
"""
import hashlib
import json
import re
from functools import lru_cache

from app.db import session
from commFunc import execute_sql, execute_sql_and_commit


def _norm_point(question):
    """题干规范化：去空白、统一标点，全文参与去重，不再截断。"""
    s = str(question or "").strip()
    s = re.sub(r"\s+", "", s)
    trans = {
        "；": ";", "：": ":", "，": ",", "、": ",", "（": "(", "）": ")",
        "【": "[", "】": "]", "“": "\"", "”": "\"", "‘": "'", "’": "'",
        "％": "%", "．": ".", "。": ".", "？": "?", "！": "!",
    }
    return "".join(trans.get(ch, ch) for ch in s)


def _point_hash(question):
    return hashlib.sha256(_norm_point(question).encode("utf-8")).hexdigest()


_SIM_THRESHOLD = 0.6


def _bigrams(s):
    norm = _norm_point(s)
    return {norm[i:i + 2] for i in range(len(norm) - 1)}


def _point_similarity(a, b):
    """题干 bigram Jaccard 相似度，用于判断是否合并到已有条目。"""
    ba, bb = _bigrams(a), _bigrams(b)
    if not ba or not bb:
        return 0.0
    return len(ba & bb) / len(ba | bb)


def ensure_knowledge_gaps_table():
    conn, cur = session()
    sql = """CREATE TABLE IF NOT EXISTS knowledge_gaps (
                ID INT NOT NULL AUTO_INCREMENT,
                station VARCHAR(32) NOT NULL DEFAULT '',
                source VARCHAR(16) NOT NULL DEFAULT 'practice_ai',
                chapter VARCHAR(128) NOT NULL DEFAULT '',
                point TEXT NOT NULL,
                content TEXT,
                status VARCHAR(16) NOT NULL DEFAULT '待补充',
                source_qids VARCHAR(512) NOT NULL DEFAULT '',
                created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                PRIMARY KEY (ID),
                UNIQUE KEY uk_source_station_chapter_point (source, station, chapter, point(191)),
                KEY idx_status (status)
             ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"""
    execute_sql_and_commit(conn, cur, sql)
    # 幂等升级：老库可能没有 source 列 / 旧唯一键
    cols = execute_sql(
        cur,
        "SELECT COUNT(*) FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='knowledge_gaps' AND COLUMN_NAME='source'",
        (),
    )
    if not cols or not cols[0][0]:
        execute_sql_and_commit(
            conn, cur,
            "ALTER TABLE knowledge_gaps ADD COLUMN source VARCHAR(16) NOT NULL "
            "DEFAULT 'practice_ai' COMMENT '缺口来源' AFTER station",
        )
    keys = execute_sql(
        cur,
        "SELECT COUNT(*) FROM information_schema.STATISTICS "
        "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='knowledge_gaps' "
        "AND INDEX_NAME='uk_source_station_chapter_point'",
        (),
    )
    if not keys or not keys[0][0]:
        try:
            execute_sql_and_commit(
                conn, cur,
                "ALTER TABLE knowledge_gaps DROP INDEX uk_station_chapter_point, "
                "ADD UNIQUE KEY uk_source_station_chapter_point (source, station, chapter, point(191))",
            )
        except Exception:
            execute_sql_and_commit(
                conn, cur,
                "ALTER TABLE knowledge_gaps ADD UNIQUE KEY uk_source_station_chapter_point "
                "(source, station, chapter, point(191))",
            )
    # 全文哈希列：取代旧版“题干前30字”去重键
    cols = execute_sql(
        cur,
        "SELECT COUNT(*) FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='knowledge_gaps' AND COLUMN_NAME='point_hash'",
        (),
    )
    if not cols or not cols[0][0]:
        execute_sql_and_commit(
            conn, cur,
            "ALTER TABLE knowledge_gaps ADD COLUMN point_hash CHAR(64) NOT NULL DEFAULT '' "
            "COMMENT '题干全文哈希' AFTER point",
        )
    keys = execute_sql(
        cur,
        "SELECT COUNT(*) FROM information_schema.STATISTICS "
        "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='knowledge_gaps' "
        "AND INDEX_NAME='idx_kg_point_hash'",
        (),
    )
    if not keys or not keys[0][0]:
        execute_sql_and_commit(
            conn, cur,
            "CREATE INDEX idx_kg_point_hash ON knowledge_gaps(point_hash)",
        )
    execute_sql_and_commit(
        conn, cur,
        """CREATE TABLE IF NOT EXISTS gap_questions (
               gap_id INT NOT NULL,
               qid VARCHAR(64) NOT NULL,
               PRIMARY KEY (gap_id, qid),
               KEY idx_gap_qid (qid)
             ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    )
    # 旧记录补齐关联表：source_qids 只作为显示字段，关联表才是完整数据来源
    for row in execute_sql(
        cur, "SELECT g.ID,g.source_qids FROM knowledge_gaps g WHERE g.source_qids<>'' "
             "AND NOT EXISTS (SELECT 1 FROM gap_questions q WHERE q.gap_id=g.ID)"
    ):
        preview = str(row[1] or "")
        legacy_qids = preview.split(",")
        if len(preview) == 512:
            legacy_qids.pop()  # 旧显示字段可能在最后一个 ID 中间被截断。
        for qid in legacy_qids:
            qid = qid.strip()
            if qid:
                execute_sql_and_commit(
                    conn, cur,
                    "INSERT IGNORE INTO gap_questions(gap_id, qid) VALUES(%s, %s)",
                    (row[0], qid),
                )
    for row in execute_sql(cur, "SELECT ID, point FROM knowledge_gaps WHERE point_hash=''"):
        execute_sql_and_commit(
            conn, cur, "UPDATE knowledge_gaps SET point_hash=%s WHERE ID=%s",
            (_point_hash(row[1]), row[0]),
        )
    # 补充知识点的条款锚点：导出标题用，避免只有"知识点N"
    cols = execute_sql(
        cur,
        "SELECT COUNT(*) FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='knowledge_gaps' AND COLUMN_NAME='clause'",
        (),
    )
    if not cols or not cols[0][0]:
        execute_sql_and_commit(
            conn, cur,
            "ALTER TABLE knowledge_gaps ADD COLUMN clause VARCHAR(100) NOT NULL DEFAULT '' "
            "COMMENT '补充知识点关联条款号' AFTER point_hash",
        )


def _merge_qid(conn, cur, row, qid):
    """把新题 ID 写入关联表（完整保存），并同步显示字段。"""
    gap_id = int(row[0])
    qid = str(qid)
    conn.begin()
    try:
        cur.execute("SELECT ID FROM knowledge_gaps WHERE ID=%s FOR UPDATE", (gap_id,))
        if not cur.fetchone():
            conn.rollback()
            return 0
        cur.execute("INSERT IGNORE INTO gap_questions(gap_id,qid) VALUES(%s,%s)", (gap_id, qid))
        cur.execute("SELECT qid FROM gap_questions WHERE gap_id=%s ORDER BY qid", (gap_id,))
        display = ""
        for item in cur.fetchall():
            part = ("," if display else "") + item[0]
            if len(display) + len(part) > 512:
                break
            display += part
        cur.execute("UPDATE knowledge_gaps SET source_qids=%s WHERE ID=%s", (display, gap_id))
        conn.commit()
        return gap_id
    except Exception:
        conn.rollback()
        raise


def upsert_gap(station, chapter, question, qid, source="practice_ai", clause=""):
    """登记知识缺口。先按全文哈希精确匹配，再按全文 bigram 相似度合并。

    相似命中时把 qid 写入关联表，不新建——
    避免补充材料已进索引、AI 仍判 missing_basis 造成的重复缺口。
    返回 gap_id。
    """
    ensure_knowledge_gaps_table()
    conn, cur = session()
    point_key = _norm_point(question)
    if not point_key:
        return 0
    point_hash = _point_hash(question)
    rows = execute_sql(
        cur,
        "SELECT ID, point, source_qids, point_hash FROM knowledge_gaps "
        "WHERE station=%s AND chapter=%s AND source=%s",
        (station or "", chapter or "", source),
    )
    # 1. 精确匹配：全文哈希优先，兼容旧行再比全文规范化
    for row in rows:
        if (str(row[3] or "") == point_hash) or (_norm_point(row[1]) == point_key):
            return _merge_qid(conn, cur, row, qid)
    # 2. 相似合并：同站室/章节/来源下，题干全文 bigram 相似度 >= 阈值则并入
    for row in rows:
        if _point_similarity(question, row[1]) >= _SIM_THRESHOLD:
            return _merge_qid(conn, cur, row, qid)
    # 3. 无相似条目，新建
    execute_sql_and_commit(
        conn, cur,
        "INSERT INTO knowledge_gaps (station, source, chapter, point, point_hash, clause, status, source_qids) "
        "VALUES (%s, %s, %s, %s, %s, %s, '待补充', %s)",
        (station or "", source, chapter or "", str(question or "").strip(), point_hash,
         str(clause or "").strip(), str(qid)),
    )
    new_id = execute_sql(cur, "SELECT LAST_INSERT_ID()", ())
    gap_id = int(new_id[0][0]) if new_id else 0
    if gap_id:
        _merge_qid(conn, cur, (gap_id, "", ""), qid)
    return gap_id


def find_similar_gaps(station, chapter, point, limit=3):
    """跨来源查找相似缺口，仅用于页面提示，不自动合并。"""
    ensure_knowledge_gaps_table()
    conn, cur = session()
    rows = execute_sql(
        cur,
        "SELECT ID, source, point FROM knowledge_gaps WHERE station=%s AND chapter=%s",
        (station or "", chapter or ""),
    )
    result = []
    for row in rows:
        if _point_similarity(point, row[2]) >= _SIM_THRESHOLD:
            result.append({"id": int(row[0]), "source": row[1], "point": row[2]})
            if len(result) >= limit:
                break
    return result


def add_manual_gap(station, chapter, point, content="", clause=""):
    """手工添加知识缺口（知识库问答找不到时由管理员添加）。

    按全文哈希去重；命中则更新 content，不新建。跨来源相似项由页面提示。
    """
    ensure_knowledge_gaps_table()
    conn, cur = session()
    point = str(point or "").strip()
    if not point:
        return 0
    point_hash = _point_hash(point)
    rows = execute_sql(
        cur,
        "SELECT ID, point, point_hash FROM knowledge_gaps WHERE station=%s AND chapter=%s AND source='manual'",
        (station or "", chapter or ""),
    )
    newStatus = "已补充" if content else "待补充"
    for row in rows:
        if str(row[2] or "") == point_hash or _norm_point(row[1]) == _norm_point(point):
            if content:
                execute_sql_and_commit(
                    conn, cur,
                    "UPDATE knowledge_gaps SET content=%s, status=%s WHERE ID=%s",
                    (str(content).strip(), newStatus, row[0]),
                )
            return int(row[0])
    execute_sql_and_commit(
        conn, cur,
        "INSERT INTO knowledge_gaps (station, source, chapter, point, point_hash, clause, content, status, source_qids) "
        "VALUES (%s, 'manual', %s, %s, %s, %s, %s, %s, '')",
        (station or "", chapter or "", point, point_hash, str(clause or "").strip(),
         str(content or "").strip(), newStatus),
    )
    new_id = execute_sql(cur, "SELECT LAST_INSERT_ID()", ())
    return int(new_id[0][0]) if new_id else 0


def list_gaps(station=None, status=None):
    """列出知识缺口，支持站室/状态筛选。按 station, chapter, ID 排序。"""
    ensure_knowledge_gaps_table()
    conn, cur = session()
    sql = "SELECT ID, station, source, chapter, point, content, status, source_qids, created_at, updated_at FROM knowledge_gaps WHERE 1=1"
    params = []
    if station:
        sql += " AND station=%s"
        params.append(station)
    if status:
        sql += " AND status=%s"
        params.append(status)
    sql += " ORDER BY station, chapter, ID"
    return execute_sql(cur, sql, tuple(params))


def get_gap(gap_id):
    conn, cur = session()
    rows = execute_sql(
        cur,
        "SELECT ID, station, source, chapter, point, content, status, source_qids FROM knowledge_gaps WHERE ID=%s",
        (gap_id,),
    )
    return rows[0] if rows else None


_DUP_CHECK_PROMPT = (
    "你是知识库去重审核员。判断【待补知识点】是否已被【现有条款】完整覆盖。\n"
    "完整覆盖指：现有条款已包含待补知识点的全部关键结论、数值、操作步骤或条件，"
    "不需要额外补充即可回答该问题。\n"
    "仅有相关对象或同类参数但不含所问具体结论/数值，不算覆盖。\n"
    "只输出一个字：是 或 否。不要解释。"
)


@lru_cache(maxsize=4)
def _cachedTyqwKey():
    """查重专用：缓存通义千问密钥解密结果，避免每次保存都查库解密。"""
    from commFunc import getEncryptKeys
    return getEncryptKeys("tyqw")


def checkGapDuplicate(station, point, content):
    """判断待补知识点是否已被本站知识库条款完整覆盖。

    返回 (是否重复, 原因)。检索/模型异常时返回 (False, 原因)，不阻断保存。
    """
    try:
        from app.services.ai_http import make_cached_openai_client
        from app.services.rag_client import retrieve_context

        # 查重只比对本站条款，不读用户权重配置（也避免在命令行环境触发界面缓存组件）
        stationCodes = {
            "北京站": "BJ", "天津站": "TJ", "武清站": "WQ",
            "总控室": "ZKS", "调控中心": "DKZX",
        }
        code = stationCodes.get(str(station or "").strip(), "")
        if not code:
            return False, "站室未匹配到知识库来源"
        _context, refs = retrieve_context(str(point or ""), top_k=5, weights={code: 1.0})
        evidence = [r for r in refs if str(r.get("layer", "")) == "evidence"][:3]
        if not evidence:
            return False, "无现成条款可比对"

        clauses = "\n\n".join(
            f"[{i}] 条款{r.get('clause', '')}：{r.get('text', '')[:600]}"
            for i, r in enumerate(evidence, 1)
        )
        userText = (
            f"【待补知识点】\n问题：{str(point or '')[:300]}\n"
            f"补充内容：{str(content or '')[:2000]}\n\n"
            f"【现有条款】\n{clauses}"
        )
        client = make_cached_openai_client(
            api_key=_cachedTyqwKey(),
            base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        )
        resp = client.chat.completions.create(
            model="qwen-plus",
            messages=[
                {"role": "system", "content": _DUP_CHECK_PROMPT},
                {"role": "user", "content": userText},
            ],
            temperature=0.0, max_tokens=8, stream=False,
        )
        answer = str(resp.choices[0].message.content or "").strip()
        return ("是" in answer[:4]), (answer[:20] or "空回答")
    except Exception as exc:
        return False, f"查重未执行：{type(exc).__name__}"


def save_gap_content(gap_id, content, autoCheck=False):
    """保存管理员填写的知识点正文；content 非空时自动置为已补充。

    autoCheck=True 时先查重，已被现有条款覆盖则标为「重复待删」，不进导出。
    返回 (状态, 查重说明)。
    """
    from app.services.qa_log import ensure_qa_log_table

    ensure_qa_log_table()
    conn, cur = session()
    content = str(content or "").strip()
    status = "已补充" if content else "待补充"
    note = ""
    if content and autoCheck:
        rows = execute_sql(
            cur, "SELECT station, point FROM knowledge_gaps WHERE ID=%s", (gap_id,)
        )
        if rows:
            duplicated, reason = checkGapDuplicate(rows[0][0], rows[0][1], content)
            if duplicated:
                status = "重复待删"
                note = f"自动查重判定已被现有条款覆盖（{reason}），已标记重复待删，不会进入知识库"
    execute_sql_and_commit(
        conn, cur,
        "UPDATE knowledge_gaps g LEFT JOIN qa_log q ON q.gap_id=g.ID "
        "SET g.content=%s,g.status=%s,q.resolved=%s WHERE g.ID=%s",
        (content, status, int(status in ("已补充", "重复待删")), gap_id),
    )
    return status, note


def set_gap_status(gap_id, status):
    from app.services.qa_log import ensure_qa_log_table

    ensure_qa_log_table()
    conn, cur = session()
    execute_sql_and_commit(
        conn, cur,
        "UPDATE knowledge_gaps g LEFT JOIN qa_log q ON q.gap_id=g.ID "
        "SET g.status=%s,q.resolved=%s WHERE g.ID=%s",
        (status, int(status in ("已补充", "重复待删")), gap_id),
    )


def delete_gap(gap_id):
    """删除误登记/重复的知识缺口，清理关联表与问答日志的失效引用。"""
    from app.services.qa_log import ensure_qa_log_table

    ensure_qa_log_table()
    conn, cur = session()
    gap_id = int(gap_id or 0)
    if gap_id <= 0:
        return
    conn.begin()
    try:
        cur.execute("SELECT ID FROM knowledge_gaps WHERE ID=%s FOR UPDATE", (gap_id,))
        cur.fetchall()
        cur.execute("DELETE FROM gap_questions WHERE gap_id=%s", (gap_id,))
        cur.execute("UPDATE qa_log SET gap_id=0,resolved=0,candidate_reason='' WHERE gap_id=%s", (gap_id,))
        cur.execute("DELETE FROM knowledge_gaps WHERE ID=%s", (gap_id,))
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def save_gap_chapter(gap_id, chapter):
    """审核人为问答发现的缺口补填章节；章节为空的内容不会导出到知识库。

    返回 (成功, 提示)：目标章节下已有同站同来源同问题时拒绝，避免撞唯一键。
    """
    conn, cur = session()
    chapter = str(chapter or "").strip()
    rows = execute_sql(
        cur,
        "SELECT station, source, point FROM knowledge_gaps WHERE ID=%s",
        (gap_id,),
    )
    if not rows:
        return False, "缺口不存在"
    station, source, point = rows[0]
    dup = execute_sql(
        cur,
        "SELECT ID FROM knowledge_gaps WHERE station=%s AND source=%s AND chapter=%s "
        "AND point=%s AND ID<>%s LIMIT 1",
        (station, source, chapter, point, gap_id),
    )
    if dup:
        return False, f"目标章节下已有相同问题（ID={dup[0][0]}），请合并处理"
    execute_sql_and_commit(
        conn, cur,
        "UPDATE knowledge_gaps SET chapter=%s WHERE ID=%s",
        (chapter, gap_id),
    )
    return True, ""


MIN_EXPORT_CONTENT_LEN = 20


def export_gaps_by_station(station):
    """取某站室已补充的知识点，按章节分组，供页面入库快照使用。"""
    rows = export_gaps_with_id(station)
    return [(r[1], r[2], r[3], r[4]) for r in rows]


def export_gaps_with_id(station):
    """导出用：带 ID，供 --docs 查重后回写状态。"""
    ensure_knowledge_gaps_table()
    conn, cur = session()
    return execute_sql(
        cur,
        "SELECT ID, chapter, point, content, clause FROM knowledge_gaps "
        "WHERE station=%s AND status='已补充' AND content IS NOT NULL "
        "AND CHAR_LENGTH(TRIM(content))>=%s "
        "ORDER BY (chapter='' OR chapter IS NULL), chapter, ID",
        (station, MIN_EXPORT_CONTENT_LEN),
    )


def gap_snapshot(rows):
    """按导出内容生成快照，用于判断已补充记录是否已入库。"""
    digest = hashlib.sha256()
    for row in rows:
        digest.update("\x1f".join(str(value or "") for value in row).encode("utf-8"))
        digest.update(b"\x1e")
    return {"count": len(rows), "sha256": digest.hexdigest()}


def get_gap_index_snapshot():
    """读取索引元数据里记录的知识缺口快照；未建立索引时返回 None。"""
    try:
        from local_rag.app.config import data_path
        meta_path = data_path("index_meta", published=True)
        if not meta_path.exists():
            return None
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        snapshot = meta.get("gap_snapshot")
        return snapshot if isinstance(snapshot, dict) else None
    except Exception:
        return None
