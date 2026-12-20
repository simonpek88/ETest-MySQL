# -*- coding: utf-8 -*-
"""知识缺口登记与补充：与题库解析解耦，避免改解析污染知识库。

missing_basis=true 时登记缺口（题干作为 point，只内部展示），
管理员在独立页填 content，build_index --docs 导出已补充记录到独立 md 文件。
"""
import re

from app.db import session
from commFunc import execute_sql, execute_sql_and_commit

_POINT_PREFIX_LEN = 30


def _norm_point(question):
    """题干规范化：去空白、统一标点，取前 N 字作为去重键。"""
    s = str(question or "").strip()
    s = re.sub(r"\s+", "", s)
    trans = {
        "；": ";", "：": ":", "，": ",", "、": ",", "（": "(", "）": ")",
        "【": "[", "】": "]", "“": "\"", "”": "\"", "‘": "'", "’": "'",
        "％": "%", "．": ".", "。": ".", "？": "?", "！": "!",
    }
    s = "".join(trans.get(ch, ch) for ch in s)
    return s[:_POINT_PREFIX_LEN]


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


def _merge_qid(conn, cur, row, qid):
    """把新题 ID 追加到已有缺口记录的 source_qids，返回该记录 ID。"""
    qids = [x.strip() for x in str(row[2] or "").split(",") if x.strip()]
    if str(qid) not in qids:
        qids.append(str(qid))
    execute_sql_and_commit(
        conn, cur,
        "UPDATE knowledge_gaps SET source_qids=%s WHERE ID=%s",
        (",".join(qids)[:512], row[0]),
    )
    return int(row[0])


def upsert_gap(station, chapter, question, qid, source="practice_ai"):
    """登记知识缺口。先精确匹配（题干前30字），再按 bigram 相似度合并。

    相似命中时把 qid 追加到已有条目的 source_qids，不新建——
    避免补充材料已进索引、AI 仍判 missing_basis 造成的重复缺口。
    返回 gap_id。
    """
    ensure_knowledge_gaps_table()
    conn, cur = session()
    point_key = _norm_point(question)
    if not point_key:
        return 0
    rows = execute_sql(
        cur,
        "SELECT ID, point, source_qids FROM knowledge_gaps "
        "WHERE station=%s AND chapter=%s AND source=%s",
        (station or "", chapter or "", source),
    )
    # 1. 精确匹配（兼容旧行为）
    for row in rows:
        if _norm_point(row[1]) == point_key:
            return _merge_qid(conn, cur, row, qid)
    # 2. 相似合并：同站室/章节/来源下，题干 bigram 相似度 >= 阈值则并入
    for row in rows:
        if _point_similarity(question, row[1]) >= _SIM_THRESHOLD:
            return _merge_qid(conn, cur, row, qid)
    # 3. 无相似条目，新建
    execute_sql_and_commit(
        conn, cur,
        "INSERT INTO knowledge_gaps (station, source, chapter, point, status, source_qids) "
        "VALUES (%s, %s, %s, %s, '待补充', %s)",
        (station or "", source, chapter or "", str(question or "").strip(), str(qid)),
    )
    new_id = execute_sql(cur, "SELECT LAST_INSERT_ID()", ())
    return int(new_id[0][0]) if new_id else 0


def add_manual_gap(station, chapter, point, content=""):
    """手工添加知识缺口（知识库问答找不到时由管理员添加）。

    按 (manual, station, chapter, point前30字) 去重；命中则更新 content，不新建。
    """
    ensure_knowledge_gaps_table()
    conn, cur = session()
    point = str(point or "").strip()
    if not point:
        return 0
    key = _norm_point(point)
    rows = execute_sql(
        cur,
        "SELECT ID, point FROM knowledge_gaps WHERE station=%s AND chapter=%s AND source='manual'",
        (station or "", chapter or ""),
    )
    for row in rows:
        if _norm_point(row[1]) == key:
            if content:
                execute_sql_and_commit(
                    conn, cur,
                    "UPDATE knowledge_gaps SET content=%s, status='已补充' WHERE ID=%s",
                    (str(content).strip(), row[0]),
                )
            return int(row[0])
    execute_sql_and_commit(
        conn, cur,
        "INSERT INTO knowledge_gaps (station, source, chapter, point, content, status, source_qids) "
        "VALUES (%s, 'manual', %s, %s, %s, %s, '')",
        (station or "", chapter or "", point, str(content or "").strip(),
         "已补充" if content else "待补充"),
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


def set_gap_status(gap_id, status):
    conn, cur = session()
    execute_sql_and_commit(
        conn, cur,
        "UPDATE knowledge_gaps SET status=%s WHERE ID=%s",
        (status, gap_id),
    )


def export_gaps_by_station(station):
    """取某站室已补充的知识点，按章节分组，供 build_index --docs 导出。"""
    ensure_knowledge_gaps_table()
    conn, cur = session()
    return execute_sql(
        cur,
        "SELECT chapter, point, content FROM knowledge_gaps "
        "WHERE station=%s AND status='已补充' AND content IS NOT NULL AND content<>'' "
        "ORDER BY chapter, ID",
        (station,),
    )
