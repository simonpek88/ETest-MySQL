# coding utf-8
"""职鉴学习模块后端函数：工种/职级字典、文件导入、审核与题目存取。
与题库和规章学习表隔离，仅使用 prof_* 表。
"""
import logging
import re
import time

import profCategory as pc
from app.services.ai_http import make_openai_client
from commFunc import execute_sql, execute_sql_and_commit, getEncryptKeys

AUDIT_PENDING = "未审核"
AUDIT_REVIEWED = "已审核"
PRE_NONE = "未预审"
PRE_PASS = "建议通过"
PRE_DOUBT = "存疑"
MASTERY_LEVELS = ("掌握", "熟悉", "了解")
Q_TYPES = ("单选题", "多选题", "判断题")

# (工种名称, 工种代码)：代码对应国家职业标准航空油料员(6-30-03-03)下的工种方向
# A 飞机加油 / B 储运 / C 特种设备修理 / D 化验 / E 计量统计 / F 电气仪表
TRADES = (
    ("飞机加油", "A"),
    ("储运", "B"),
    ("特种设备修理", "C"),
    ("化验", "D"),
    ("计量统计", "E"),
    ("电气仪表", "F"),
)
# (页面显示名称, 国家职业资格等级编码)
# 5=初级工, 4=中级工, 3=高级工, 2=技师, 1=高级技师
LEVELS = (
    ("初级", 5),
    ("中级", 4),
    ("高级", 3),
    ("技师", 2),
    ("高级技师", 1),
)

ANALYSIS_MODELS = {
    "DeepSeek": {"key": "deepseek", "base_url": "https://api.deepseek.com", "model": "deepseek-flash"},
    "通义千问": {"key": "tyqw", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen3.8-flash"},
}


def _normalize(text):
    return re.sub(r"\s+", "", str(text or "")).strip()


def _ensure_column(conn, cur, table, column, definition):
    row = execute_sql(
        cur,
        "SELECT COUNT(*) FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s AND COLUMN_NAME=%s",
        (table, column),
    )
    if not row or not row[0][0]:
        execute_sql_and_commit(conn, cur, f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


_PROF_INIT_DONE = False


def ensure_prof_tables(conn, cur):
    """确保职鉴学习表存在，兼容旧库补列，并初始化固定字典。

    进程内只跑一次完整初始化（DDL + 几十条字典 DML + commit），避免 Streamlit
    每次 rerun 都对跨会话复用的连接重复写入，引发 Commands out of sync /
    read of closed file。表被外部清空时，轻量检查会判定未就绪并重新初始化。
    """
    global _PROF_INIT_DONE
    if _PROF_INIT_DONE:
        try:
            row = execute_sql(cur, "SELECT COUNT(*) FROM prof_trade")
            if row and row[0][0]:
                return True
        except Exception:
            pass  # 表不在了 → 走完整初始化
    ddl = [
        """CREATE TABLE IF NOT EXISTS prof_trade (
            ID INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
            tradeName VARCHAR(50) NOT NULL COMMENT '工种名称',
            tradeCode VARCHAR(10) DEFAULT '' COMMENT '工种英文缩写',
            sortOrder INT DEFAULT 0,
            createTime INT,
            UNIQUE KEY uk_prof_trade_name (tradeName),
            UNIQUE KEY uk_prof_trade_code (tradeCode)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
        """CREATE TABLE IF NOT EXISTS prof_level (
            ID INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
            levelName VARCHAR(50) NOT NULL COMMENT '职级名称',
            levelCode INT NOT NULL DEFAULT 0 COMMENT '国家职业资格等级: 5=初级工,4=中级工,3=高级工,2=技师,1=高级技师',
            sortOrder INT DEFAULT 0,
            createTime INT,
            UNIQUE KEY uk_prof_level_name (levelName),
            KEY idx_prof_level_code (levelCode)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
        """CREATE TABLE IF NOT EXISTS prof_point (
            ID INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
            tradeID INT NOT NULL,
            levelID INT NOT NULL,
            moduleName VARCHAR(100) DEFAULT '' COMMENT '模块',
            categoryName VARCHAR(50) DEFAULT '' COMMENT '大类',
            categoryMapped TINYINT(1) NOT NULL DEFAULT 0 COMMENT '大类是否成功映射: 0=兜底,1=已映射',
            pointTitle VARCHAR(300) NOT NULL,
            pointContent LONGTEXT,
            masteryLevel VARCHAR(20) DEFAULT '' COMMENT '掌握要求: 掌握/熟悉/了解',
            chunkNo INT DEFAULT 0,
            sourceType VARCHAR(30) DEFAULT '',
            sourceModel VARCHAR(50) DEFAULT '',
            auditStatus VARCHAR(10) NOT NULL DEFAULT '未审核',
            manualVerified TINYINT(1) NOT NULL DEFAULT 0,
            preReviewResult VARCHAR(20) NOT NULL DEFAULT '未预审',
            preReviewNote TEXT,
            preReviewTime INT,
            reviewNote TEXT,
            createTime INT,
            KEY idx_prof_point_scope (tradeID, levelID),
            KEY idx_prof_point_audit (auditStatus),
            KEY idx_prof_point_module (moduleName)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
        """CREATE TABLE IF NOT EXISTS prof_question (
            ID INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
            tradeID INT NOT NULL,
            levelID INT NOT NULL,
            pointID INT DEFAULT 0,
            moduleName VARCHAR(100) DEFAULT '' COMMENT '模块',
            categoryName VARCHAR(50) DEFAULT '' COMMENT '大类',
            categoryMapped TINYINT(1) NOT NULL DEFAULT 0 COMMENT '大类是否成功映射: 0=兜底,1=已映射',
            question TEXT NOT NULL,
            qOption TEXT,
            qAnswer VARCHAR(50),
            qType VARCHAR(20),
            qAnalysis TEXT,
            sourceType VARCHAR(30) DEFAULT '',
            sourceModel VARCHAR(50) DEFAULT '',
            sourceRef TEXT COMMENT '依据',
            qContext TEXT COMMENT '预审证据材料',
            chunkNo INT DEFAULT 0,
            auditStatus VARCHAR(10) NOT NULL DEFAULT '未审核',
            manualVerified TINYINT(1) NOT NULL DEFAULT 0,
            preReviewResult VARCHAR(20) NOT NULL DEFAULT '未预审',
            preReviewNote TEXT,
            preReviewTime INT,
            reviewNote TEXT,
            createTime INT,
            KEY idx_prof_question_scope (tradeID, levelID),
            KEY idx_prof_question_point (pointID),
            KEY idx_prof_question_type (qType),
            KEY idx_prof_question_audit (auditStatus),
            KEY idx_prof_question_module (moduleName)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
        """CREATE TABLE IF NOT EXISTS prof_import_log (
            ID INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
            fileName VARCHAR(300) DEFAULT '',
            tradeName VARCHAR(50) DEFAULT '',
            sheetName VARCHAR(100) DEFAULT '',
            contentType VARCHAR(20) DEFAULT '',
            levelCode INT DEFAULT 0,
            totalRows INT DEFAULT 0,
            addedRows INT DEFAULT 0,
            skippedRows INT DEFAULT 0,
            errorRows INT DEFAULT 0,
            operator VARCHAR(100) DEFAULT '',
            createTime INT,
            KEY idx_prof_import_time (createTime)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
        """CREATE TABLE IF NOT EXISTS prof_category_map (
            ID INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
            moduleName VARCHAR(100) NOT NULL COMMENT '模块名',
            categoryName VARCHAR(50) NOT NULL COMMENT '大类',
            createTime INT,
            UNIQUE KEY uk_prof_category_module (moduleName)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    ]
    for sql in ddl:
        execute_sql_and_commit(conn, cur, sql)

    extra_columns = [
        ("prof_trade", "tradeCode", "VARCHAR(10) DEFAULT '' COMMENT '工种英文缩写'"),
        ("prof_level", "levelCode", "INT NOT NULL DEFAULT 0 COMMENT '国家职业资格等级编码'"),
        ("prof_point", "moduleName", "VARCHAR(100) DEFAULT '' COMMENT '模块'"),
        ("prof_point", "categoryName", "VARCHAR(50) DEFAULT '' COMMENT '大类'"),
        ("prof_point", "categoryMapped", "TINYINT(1) NOT NULL DEFAULT 0 COMMENT '大类是否成功映射'"),
        ("prof_point", "masteryLevel", "VARCHAR(20) DEFAULT '' COMMENT '掌握要求'"),
        ("prof_point", "preReviewResult", "VARCHAR(20) NOT NULL DEFAULT '未预审'"),
        ("prof_point", "preReviewNote", "TEXT"),
        ("prof_point", "preReviewTime", "INT"),
        ("prof_point", "reviewNote", "TEXT"),
        ("prof_question", "moduleName", "VARCHAR(100) DEFAULT '' COMMENT '模块'"),
        ("prof_question", "categoryName", "VARCHAR(50) DEFAULT '' COMMENT '大类'"),
        ("prof_question", "categoryMapped", "TINYINT(1) NOT NULL DEFAULT 0 COMMENT '大类是否成功映射'"),
        ("prof_question", "sourceRef", "TEXT COMMENT '依据'"),
        ("prof_question", "preReviewResult", "VARCHAR(20) NOT NULL DEFAULT '未预审'"),
        ("prof_question", "preReviewNote", "TEXT"),
        ("prof_question", "preReviewTime", "INT"),
        ("prof_question", "reviewNote", "TEXT"),
    ]
    for table, column, definition in extra_columns:
        _ensure_column(conn, cur, table, column, definition)

    for old_name, new_name in (
        ("加油", "飞机加油"),
        ("特种设备", "特种设备修理"),
        ("统计", "计量统计"),
    ):
        execute_sql_and_commit(
            conn, cur,
            "UPDATE IGNORE prof_trade SET tradeName=%s WHERE tradeName=%s",
            (new_name, old_name),
        )
        execute_sql_and_commit(conn, cur, "DELETE FROM prof_trade WHERE tradeName=%s", (old_name,))

    now = int(time.time())
    for sort_order, (name, code) in enumerate(TRADES, start=1):
        execute_sql_and_commit(
            conn, cur,
            "INSERT IGNORE INTO prof_trade(tradeName, tradeCode, sortOrder, createTime) VALUES(%s,%s,%s,%s)",
            (name, code, sort_order, now),
        )
        execute_sql_and_commit(
            conn, cur,
            "UPDATE prof_trade SET tradeCode=%s, sortOrder=%s WHERE tradeName=%s",
            (code, sort_order, name),
        )
    for sort_order, (name, level_code) in enumerate(LEVELS, start=1):
        execute_sql_and_commit(
            conn, cur,
            "INSERT IGNORE INTO prof_level(levelName, levelCode, sortOrder, createTime) VALUES(%s,%s,%s,%s)",
            (name, level_code, sort_order, now),
        )
        execute_sql_and_commit(
            conn, cur,
            "UPDATE prof_level SET levelCode=%s, sortOrder=%s WHERE levelName=%s",
            (level_code, sort_order, name),
        )
    backfill_prof_categories(conn, cur)
    _PROF_INIT_DONE = True
    return True


# ---------------- 大类映射 ----------------

def get_category_overrides(conn, cur):
    rows = execute_sql(
        cur,
        "SELECT moduleName, categoryName FROM prof_category_map",
    )
    return {r[0]: r[1] for r in rows}


def get_category_map(conn, cur):
    return execute_sql(
        cur,
        "SELECT moduleName, categoryName FROM prof_category_map ORDER BY moduleName",
    )


def get_modules(conn, cur):
    rows = execute_sql(
        cur,
        "SELECT DISTINCT moduleName FROM prof_point WHERE moduleName<>'' "
        "UNION SELECT DISTINCT moduleName FROM prof_question WHERE moduleName<>'' "
        "ORDER BY moduleName",
    )
    return [r[0] for r in rows]


def set_category_override(conn, cur, module_name, category_name):
    if category_name not in pc.CATEGORIES:
        return False
    execute_sql_and_commit(
        conn, cur,
        "INSERT INTO prof_category_map(moduleName, categoryName, createTime) VALUES(%s,%s,%s) "
        "ON DUPLICATE KEY UPDATE categoryName=VALUES(categoryName)",
        (module_name, category_name, int(time.time())),
    )
    for table in ("prof_point", "prof_question"):
        execute_sql_and_commit(
            conn, cur,
            f"UPDATE {table} SET categoryName=%s, categoryMapped=1 WHERE moduleName=%s",
            (category_name, module_name),
        )
    return True


def backfill_prof_categories(conn, cur):
    overrides = get_category_overrides(conn, cur)
    for module_name in get_modules(conn, cur):
        category, mapped = pc.map_module(module_name, overrides)
        if mapped:
            execute_sql_and_commit(
                conn, cur,
                "INSERT IGNORE INTO prof_category_map(moduleName, categoryName, createTime) VALUES(%s,%s,%s)",
                (module_name, category, int(time.time())),
            )
        mapped_flag = 1 if mapped else 0
        for table in ("prof_point", "prof_question"):
            execute_sql_and_commit(
                conn, cur,
                f"UPDATE {table} SET categoryName=%s, categoryMapped=%s "
                f"WHERE moduleName=%s AND (categoryName IS NULL OR categoryName='' OR categoryMapped=0)",
                (category, mapped_flag, module_name),
            )


# ---------------- 字典与学习查询 ----------------

def get_trades(conn, cur):
    return execute_sql(
        cur,
        "SELECT ID, tradeName, tradeCode, sortOrder FROM prof_trade ORDER BY sortOrder, ID",
    )


def get_levels(conn, cur):
    return execute_sql(
        cur,
        "SELECT ID, levelName, levelCode, sortOrder FROM prof_level ORDER BY sortOrder, ID",
    )


def get_points(conn, cur, trade_id, level_id, keyword=None, category=None):
    sql = (
        f"SELECT ID, pointTitle, pointContent, chunkNo FROM prof_point "
        f"WHERE tradeID=%s AND levelID=%s AND auditStatus='{AUDIT_REVIEWED}'"
    )
    params = [trade_id, level_id]
    if category and category != pc.ALL_CATEGORIES:
        sql += " AND categoryName=%s"
        params.append(category)
    if keyword:
        sql += " AND (pointTitle LIKE %s OR pointContent LIKE %s)"
        params += [f"%{keyword}%", f"%{keyword}%"]
    sql += " ORDER BY ID"
    return execute_sql(cur, sql, tuple(params))


def get_questions(conn, cur, trade_id, level_id, qtype=None, keyword=None):
    sql = (
        "SELECT ID, pointID, question, qOption, qAnswer, qType, qAnalysis, auditStatus "
        "FROM prof_question WHERE tradeID=%s AND levelID=%s"
    )
    params = [trade_id, level_id]
    if qtype:
        sql += " AND qType = %s"
        params.append(qtype)
    if keyword:
        sql += " AND (question LIKE %s OR qOption LIKE %s)"
        params += [f"%{keyword}%", f"%{keyword}%"]
    sql += " ORDER BY ID"
    return execute_sql(cur, sql, tuple(params))


def draw_practice_questions(conn, cur, trade_id, level_id, n_single=10, n_multi=5, n_judge=5, category=None):
    """按题型从已审核题目中随机抽题，不写任何记录。"""
    rows = []
    category_sql = ""
    category_params = []
    if category and category != pc.ALL_CATEGORIES:
        category_sql = " AND categoryName=%s"
        category_params = [category]
    for qtype, count in (("单选题", n_single), ("多选题", n_multi), ("判断题", n_judge)):
        if count <= 0:
            continue
        got = execute_sql(
            cur,
            "SELECT ID, question, qOption, qAnswer, qType, qAnalysis FROM prof_question "
            f"WHERE tradeID=%s AND levelID=%s AND qType=%s AND auditStatus='{AUDIT_REVIEWED}'"
            f"{category_sql} ORDER BY RAND() LIMIT %s",
            (trade_id, level_id, qtype, *category_params, count),
        )
        rows.extend(got)
    return rows


def count_reviewed_questions(conn, cur, trade_id, level_id, category=None):
    """按题型统计已审核题数，用于练习不足提示。"""
    params = [trade_id, level_id]
    category_sql = ""
    if category and category != pc.ALL_CATEGORIES:
        category_sql = " AND categoryName=%s"
        params.append(category)
    rows = execute_sql(
        cur,
        f"SELECT qType, COUNT(*) FROM prof_question "
        f"WHERE tradeID=%s AND levelID=%s AND auditStatus='{AUDIT_REVIEWED}'{category_sql} GROUP BY qType",
        tuple(params),
    )
    return {r[0]: r[1] for r in rows}


# ---------------- 文件导入 ----------------

def insert_imported_points(conn, cur, rows, trade_id, level_id, source_name):
    """导入知识点，按 工种+职级+标题 去重。返回 (新增, 跳过)。"""
    now = int(time.time())
    overrides = get_category_overrides(conn, cur)
    existing = {
        _normalize(r[0]) for r in execute_sql(
            cur,
            "SELECT pointTitle FROM prof_point WHERE tradeID=%s AND levelID=%s",
            (trade_id, level_id),
        )
    }
    added = skipped = 0
    for row in rows:
        title = str(row.get("pointTitle") or "").strip()
        key = _normalize(title)
        if not key or key in existing:
            skipped += 1
            continue
        module = row.get("moduleName", "")
        category, mapped = pc.map_module(module, overrides)
        execute_sql_and_commit(
            conn, cur,
            "INSERT INTO prof_point(tradeID, levelID, moduleName, categoryName, categoryMapped, "
            "pointTitle, pointContent, masteryLevel, sourceType, sourceModel, auditStatus, preReviewResult, createTime) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (trade_id, level_id, module, category, 1 if mapped else 0, title,
             row.get("pointContent", ""), row.get("masteryLevel", ""),
             "file_import", source_name, AUDIT_PENDING, PRE_NONE, now),
        )
        existing.add(key)
        added += 1
    return added, skipped


def insert_imported_questions(conn, cur, rows, trade_id, level_id, source_name):
    """导入题目，按 工种+职级+题干+题型 去重。返回 (新增, 跳过)。"""
    now = int(time.time())
    overrides = get_category_overrides(conn, cur)
    existing = {
        (_normalize(r[0]), r[1]) for r in execute_sql(
            cur,
            "SELECT question, qType FROM prof_question WHERE tradeID=%s AND levelID=%s",
            (trade_id, level_id),
        )
    }
    added = skipped = 0
    for row in rows:
        question = str(row.get("question") or "").strip()
        qtype = str(row.get("qType") or "").strip()
        key = (_normalize(question), qtype)
        if not question or not qtype or key in existing:
            skipped += 1
            continue
        analysis = str(row.get("qAnalysis") or "").strip()
        source_ref = str(row.get("sourceRef") or "").strip()
        module = row.get("moduleName", "")
        category, mapped = pc.map_module(module, overrides)
        execute_sql_and_commit(
            conn, cur,
            "INSERT INTO prof_question(tradeID, levelID, moduleName, categoryName, categoryMapped, "
            "question, qOption, qAnswer, qType, qAnalysis, sourceType, sourceModel, sourceRef, "
            "qContext, auditStatus, preReviewResult, createTime) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (trade_id, level_id, module, category, 1 if mapped else 0, question,
             row.get("qOption", ""), row.get("qAnswer", ""), qtype, analysis,
             "file_import", source_name, source_ref, row.get("qContext") or analysis,
             AUDIT_PENDING, PRE_NONE, now),
        )
        existing.add(key)
        added += 1
    return added, skipped


def log_import(conn, cur, file_name, trade_name, sheet_name, content_type, level_code,
               total, added, skipped, errors, operator):
    execute_sql_and_commit(
        conn, cur,
        "INSERT INTO prof_import_log(fileName, tradeName, sheetName, contentType, levelCode, "
        "totalRows, addedRows, skippedRows, errorRows, operator, createTime) "
        "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (file_name, trade_name, sheet_name, content_type, level_code,
         total, added, skipped, errors, operator, int(time.time())),
    )


def get_import_logs(conn, cur, limit=50):
    return execute_sql(
        cur,
        "SELECT fileName, tradeName, sheetName, contentType, levelCode, totalRows, addedRows, "
        "skippedRows, errorRows, operator, createTime FROM prof_import_log ORDER BY ID DESC LIMIT %s",
        (limit,),
    )


# ---------------- 预审候选与结论 ----------------

def get_pre_review_questions(conn, cur, trade_id=None, level_id=None):
    sql = (
        "SELECT ID, question, qOption, qAnswer, qType, qAnalysis, sourceRef, qContext "
        "FROM prof_question WHERE auditStatus=%s"
    )
    params = [AUDIT_PENDING]
    if trade_id:
        sql += " AND tradeID=%s"
        params.append(trade_id)
    if level_id:
        sql += " AND levelID=%s"
        params.append(level_id)
    sql += " ORDER BY ID"
    return execute_sql(cur, sql, tuple(params))


def get_pre_review_points(conn, cur, trade_id=None, level_id=None):
    sql = (
        "SELECT ID, pointTitle, pointContent, masteryLevel FROM prof_point "
        "WHERE auditStatus=%s"
    )
    params = [AUDIT_PENDING]
    if trade_id:
        sql += " AND tradeID=%s"
        params.append(trade_id)
    if level_id:
        sql += " AND levelID=%s"
        params.append(level_id)
    sql += " ORDER BY ID"
    return execute_sql(cur, sql, tuple(params))


def set_question_pre_review(conn, cur, qid, result, note):
    execute_sql_and_commit(
        conn, cur,
        "UPDATE prof_question SET preReviewResult=%s, preReviewNote=%s, preReviewTime=%s WHERE ID=%s",
        (result, note, int(time.time()), qid),
    )


def set_point_pre_review(conn, cur, pid, result, note):
    execute_sql_and_commit(
        conn, cur,
        "UPDATE prof_point SET preReviewResult=%s, preReviewNote=%s, preReviewTime=%s WHERE ID=%s",
        (result, note, int(time.time()), pid),
    )


# ---------------- 人工审核 ----------------

def get_review_questions(conn, cur, trade_id=None, level_id=None, module=None, pre_result=None, category=None):
    sql = (
        "SELECT ID, tradeID, levelID, moduleName, question, qOption, qAnswer, qType, qAnalysis, "
        "sourceRef, qContext, preReviewResult, preReviewNote, manualVerified "
        "FROM prof_question WHERE auditStatus=%s"
    )
    params = [AUDIT_PENDING]
    if trade_id:
        sql += " AND tradeID=%s"
        params.append(trade_id)
    if level_id:
        sql += " AND levelID=%s"
        params.append(level_id)
    if category and category != pc.ALL_CATEGORIES:
        sql += " AND categoryName=%s"
        params.append(category)
    if module and module != "全部模块":
        sql += " AND moduleName=%s"
        params.append(module)
    if pre_result and pre_result != "全部结论":
        sql += " AND preReviewResult=%s"
        params.append(pre_result)
    sql += " ORDER BY ID"
    return execute_sql(cur, sql, tuple(params))


def get_review_points(conn, cur, trade_id=None, level_id=None, module=None, pre_result=None, category=None):
    sql = (
        "SELECT ID, tradeID, levelID, moduleName, pointTitle, pointContent, masteryLevel, "
        "preReviewResult, preReviewNote, manualVerified FROM prof_point WHERE auditStatus=%s"
    )
    params = [AUDIT_PENDING]
    if trade_id:
        sql += " AND tradeID=%s"
        params.append(trade_id)
    if level_id:
        sql += " AND levelID=%s"
        params.append(level_id)
    if category and category != pc.ALL_CATEGORIES:
        sql += " AND categoryName=%s"
        params.append(category)
    if module and module != "全部模块":
        sql += " AND moduleName=%s"
        params.append(module)
    if pre_result and pre_result != "全部结论":
        sql += " AND preReviewResult=%s"
        params.append(pre_result)
    sql += " ORDER BY ID"
    return execute_sql(cur, sql, tuple(params))


def approve_question(conn, cur, qid, note=""):
    execute_sql_and_commit(
        conn, cur,
        "UPDATE prof_question SET auditStatus=%s, manualVerified=1, reviewNote=%s WHERE ID=%s",
        (AUDIT_REVIEWED, note or "", qid),
    )


def save_question_review(conn, cur, qid, question, q_option, q_answer, q_type, q_analysis, note=""):
    execute_sql_and_commit(
        conn, cur,
        "UPDATE prof_question SET question=%s, qOption=%s, qAnswer=%s, qType=%s, qAnalysis=%s, "
        "auditStatus=%s, manualVerified=1, reviewNote=%s WHERE ID=%s",
        (question, q_option, q_answer, q_type, q_analysis, AUDIT_REVIEWED, note or "", qid),
    )


def doubt_question(conn, cur, qid, note):
    execute_sql_and_commit(
        conn, cur,
        "UPDATE prof_question SET preReviewResult=%s, preReviewNote=%s, preReviewTime=%s, reviewNote=%s WHERE ID=%s",
        (PRE_DOUBT, note or "", int(time.time()), note or "", qid),
    )


def delete_question(conn, cur, qid):
    execute_sql_and_commit(conn, cur, "DELETE FROM prof_question WHERE ID=%s", (qid,))


def approve_point(conn, cur, pid, note=""):
    execute_sql_and_commit(
        conn, cur,
        "UPDATE prof_point SET auditStatus=%s, manualVerified=1, reviewNote=%s WHERE ID=%s",
        (AUDIT_REVIEWED, note or "", pid),
    )


def save_point_review(conn, cur, pid, title, content, mastery, note=""):
    execute_sql_and_commit(
        conn, cur,
        "UPDATE prof_point SET pointTitle=%s, pointContent=%s, masteryLevel=%s, "
        "auditStatus=%s, manualVerified=1, reviewNote=%s WHERE ID=%s",
        (title, content, mastery, AUDIT_REVIEWED, note or "", pid),
    )


def doubt_point(conn, cur, pid, note):
    execute_sql_and_commit(
        conn, cur,
        "UPDATE prof_point SET preReviewResult=%s, preReviewNote=%s, preReviewTime=%s, reviewNote=%s WHERE ID=%s",
        (PRE_DOUBT, note or "", int(time.time()), note or "", pid),
    )


def delete_point(conn, cur, pid):
    execute_sql_and_commit(conn, cur, "DELETE FROM prof_point WHERE ID=%s", (pid,))


def get_prof_stats(conn, cur):
    return execute_sql(
        cur,
        "SELECT t.tradeName, l.levelName, l.levelCode, "
        "COUNT(DISTINCT CASE WHEN q.auditStatus='已审核' THEN q.ID END) AS qReviewed, "
        "COUNT(DISTINCT CASE WHEN q.auditStatus='未审核' THEN q.ID END) AS qPending, "
        "COUNT(DISTINCT CASE WHEN q.preReviewResult='存疑' AND q.auditStatus='未审核' THEN q.ID END) AS qDoubt, "
        "COUNT(DISTINCT CASE WHEN p.auditStatus='已审核' THEN p.ID END) AS pReviewed, "
        "COUNT(DISTINCT CASE WHEN p.auditStatus='未审核' THEN p.ID END) AS pPending "
        "FROM prof_trade t CROSS JOIN prof_level l "
        "LEFT JOIN prof_question q ON q.tradeID=t.ID AND q.levelID=l.ID "
        "LEFT JOIN prof_point p ON p.tradeID=t.ID AND p.levelID=l.ID "
        "GROUP BY t.ID, l.ID ORDER BY t.sortOrder, l.sortOrder",
    )


# ---------------- AI 重新解析 ----------------

def generate_prof_analysis(cur, qid, question, q_option, q_answer, q_type, q_context, ai_model="DeepSeek"):
    """依据题目和依据材料重新生成解析。返回 dict。"""
    try:
        from app.services.ai_mode import is_local_mode
        if is_local_mode():
            return {"analysis": "", "doubt_text": "",
                    "error": "当前为本地模式，审核时的 A.I. 解析已停用。请切换回在线模式后再使用。"}
    except ImportError:
        pass
    conf = ANALYSIS_MODELS.get(ai_model)
    if not conf:
        return {"analysis": "", "doubt_text": "", "error": f"不支持的模型: {ai_model}"}
    context = (q_context or "").strip()
    if not context:
        return {"analysis": "", "doubt_text": "", "error": "无可用依据材料，无法重新解析"}

    system_prompt = (
        "你是职业鉴定考试题解析专家。请依据给定的【依据材料】和题目信息，围绕【标准答案】生成解析。"
        "标准答案以题库中保存的答案为准，未审核题目仍需人工确认，不要擅自修改答案。"
        "如果你依据材料认为标准答案有误，不要修改答案，只在解析开头单独输出一行：【答案存疑】并简述原因。"
        "不要输出原题。解析应清晰、简明，尽量引用材料中的具体表述。"
        "每个判断都要能在材料中找到依据；材料不足时明确说明不确定之处，不要推断。"
        "只输出解析正文，不要输出任何额外说明或来源标记。"
    )
    option_text = q_option or ("正确;错误" if q_type == "判断题" else "")
    user_content = (
        f"【题型】{q_type}\n"
        f"【题目】{question}\n"
        f"【选项】{option_text}\n"
        f"【标准答案】{q_answer}\n"
        f"【依据材料】\n{context}"
    )
    try:
        aikey = getEncryptKeys(conf["key"])
        client = make_openai_client(api_key=aikey, base_url=conf["base_url"])
        requestArgs = {
            "model": conf["model"],
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            "stream": False,
        }
        if conf.get("key") == "tyqw":
            # qwen3.8-flash 是混合思考模型，默认开启思考；解析类调用显式关思考
            requestArgs["extra_body"] = {"enable_thinking": False}
        response = client.chat.completions.create(**requestArgs)
        analysis = (response.choices[0].message.content or "").strip()
        if not analysis:
            return {"analysis": "", "doubt_text": "", "error": "AI未返回解析内容"}
        doubt_text = next((line.strip() for line in analysis.splitlines()
                           if line.strip().startswith("【答案存疑】")), "")
        return {"analysis": analysis, "doubt_text": doubt_text, "error": ""}
    except Exception as e:
        logging.exception("生成职鉴题目解析失败")
        return {"analysis": "", "doubt_text": "", "error": f"AI解析失败: {e}"}
