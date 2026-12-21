# -*- coding: utf-8 -*-
"""知识缺口登记与补充：与题库解析解耦，避免改解析污染知识库。

缺口来源包括练习解析、知识库问答和管理员手工添加（题干/问题只内部展示），
管理员在独立页填 content，build_index --docs 导出已补充记录到独立 md 文件。
"""
import hashlib
import json
import re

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
        cur, "SELECT ID, source_qids FROM knowledge_gaps WHERE source_qids<>''"
    ):
        for qid in str(row[1] or "").split(","):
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
    execute_sql_and_commit(
        conn, cur,
        "INSERT IGNORE INTO gap_questions(gap_id, qid) VALUES(%s, %s)",
        (gap_id, qid),
    )
    qidRows = execute_sql(
        cur, "SELECT qid FROM gap_questions WHERE gap_id=%s ORDER BY qid", (gap_id,)
    )
    display = ",".join(str(item[0]) for item in qidRows)
    execute_sql_and_commit(
        conn, cur, "UPDATE knowledge_gaps SET source_qids=%s WHERE ID=%s",
        (display[:512], gap_id),
    )
    return gap_id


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
    for row in rows:
        if str(row[2] or "") == point_hash or _norm_point(row[1]) == _norm_point(point):
            if content:
                execute_sql_and_commit(
                    conn, cur,
                    "UPDATE knowledge_gaps SET content=%s, status='已补充' WHERE ID=%s",
                    (str(content).strip(), row[0]),
                )
            return int(row[0])
    execute_sql_and_commit(
        conn, cur,
        "INSERT INTO knowledge_gaps (station, source, chapter, point, point_hash, clause, content, status, source_qids) "
        "VALUES (%s, 'manual', %s, %s, %s, %s, %s, %s, '')",
        (station or "", chapter or "", point, point_hash, str(clause or "").strip(),
         str(content or "").strip(), "已补充" if content else "待补充"),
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


def save_gap_content(gap_id, content):
    """保存管理员填写的知识点正文；content 非空时自动置为已补充。"""
    conn, cur = session()
    content = str(content or "").strip()
    status = "已补充" if content else "待补充"
    execute_sql_and_commit(
        conn, cur,
        "UPDATE knowledge_gaps SET content=%s, status=%s WHERE ID=%s",
        (content, status, gap_id),
    )
    from app.services.qa_log import mark_qa_gap_resolved, mark_qa_gap_unresolved
    if status == "已补充":
        mark_qa_gap_resolved(gap_id)
    else:
        mark_qa_gap_unresolved(gap_id)


def set_gap_status(gap_id, status):
    conn, cur = session()
    execute_sql_and_commit(
        conn, cur,
        "UPDATE knowledge_gaps SET status=%s WHERE ID=%s",
        (status, gap_id),
    )


MIN_EXPORT_CONTENT_LEN = 20


def export_gaps_by_station(station):
    """取某站室已补充的知识点，按章节分组，供 build_index --docs 导出。"""
    ensure_knowledge_gaps_table()
    conn, cur = session()
    return execute_sql(
        cur,
        "SELECT chapter, point, content, clause FROM knowledge_gaps "
        "WHERE station=%s AND status='已补充' AND content IS NOT NULL "
        "AND chapter<>'' AND CHAR_LENGTH(TRIM(content))>=%s "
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
        meta_path = data_path("index_meta")
        if not meta_path.exists():
            return None
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        snapshot = meta.get("gap_snapshot")
        return snapshot if isinstance(snapshot, dict) else None
    except Exception:
        return None
