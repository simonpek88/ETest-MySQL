# coding utf-8
"""规章学习模块后端函数：Word解析/切片、知识点提炼、题目解析、数据存取。
与现有题库(questions/commquestions)完全隔离，仅使用 reg_* 表。
"""
import logging
import re
import time

from app.services.ai_http import make_openai_client
from commFunc import (
    deepseek_AI_GenerQues,
    execute_sql,
    execute_sql_and_commit,
    getEncryptKeys,
    tongyi_AI_GenerQues,
)

# cSpell:ignoreRegExp /[^\s]{16,}/

CHUNK_SIZE = 6000            # 每片约6000字，控制LLM上下文
OVERLAP = 200                # 相邻切片重叠字数，避免断点丢知识点
GENERATORS = {
    "DeepSeek": (deepseek_AI_GenerQues, "DeepSeek"),
    "通义千问": (tongyi_AI_GenerQues, "通义千问"),
}

AUDIT_PENDING = "未审核"
AUDIT_REVIEWED = "已审核"


# ---------------- Word 解析与切片（纯函数，可独立测试） ----------------

def extract_docx_text(docx_file):
    """解析Word：段落 + 表格转文本，跳过图片。按文档顺序输出。"""
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    doc = Document(docx_file)
    lines = []

    for block in doc.iter_inner_content():
        if isinstance(block, Paragraph):
            text = block.text.strip()
            if text:
                lines.append(text)
        elif isinstance(block, Table):
            for row in block.rows:
                cells = [cell.text.replace("\n", " ").strip() for cell in row.cells]
                if any(cells):
                    lines.append(" | ".join(cells))

    return "\n".join(lines)


def split_text(text, chunk_size=CHUNK_SIZE, overlap=OVERLAP):
    """按字数切片，优先在段落/换行边界断开，相邻片保留少量重叠。"""
    text = text.strip()
    if not text:
        return []
    if len(text) <= chunk_size:
        return [text]

    chunks, start = [], 0
    n = len(text)
    while start < n:
        end = min(start + chunk_size, n)
        if end < n:
            # 在窗口后1/3~窗口末端之间找最后一个换行，尽量按段落切
            boundary = text.rfind("\n", start + chunk_size // 3, end)
            if boundary > start:
                end = boundary + 1
        chunk = text[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= n:
            break
        start = max(start + 1, end - overlap)
    return chunks


def normalize_text(s):
    """归一化文本用于去重：去空白、统一标点、转小写。"""
    if not s:
        return ""
    s = str(s)
    # 去除所有空白（空格/换行/制表等）
    s = re.sub(r"\s+", "", s)
    # 统一全角标点为半角，便于比对
    trans = str.maketrans(
        "，。！？；：、（）【】“”‘’—…",
        ",.!?;:,()[]\"\"''-."
    )
    s = s.translate(trans)
    return s.lower()


# ---------------- 精简题目解析（纯函数，可独立测试） ----------------

def parse_generated_questions(raw):
    """把 *_AI_GenerQues 返回的文本解析为题目列表。
    只保留单选题/多选题/判断题，舍弃填空等无关格式。
    返回: [{'qType','question','qOption','qAnswer','qAnalysis'}, ...]
    """
    result = []
    if not raw:
        return result

    for seg in raw.split("题型"):
        if not seg.strip():
            continue
        head = seg[:12]
        qtype = next((t for t in ("单选题", "多选题", "判断题") if t in head), "")
        if not qtype:
            continue

        pos_q = seg.find("试题")
        if pos_q == -1:
            continue
        body = seg[pos_q + 2:]
        pos_a = body.find("标准答案")
        pos_an = body.find("试题解析")
        pos_o = body.find("选项")
        if pos_a == -1 or pos_an == -1:
            continue

        question = body[:pos_o if pos_o != -1 else pos_a].strip(" :：\n*")
        qOption, qAnswer, qAnalysis = "", "", ""

        if qtype in ("单选题", "多选题"):
            if pos_o == -1 or pos_o > pos_a:
                continue
            option_block = body[pos_o + 2:pos_a].strip()
            opts = []
            for ln in option_block.splitlines():
                ln = ln.strip().lstrip("：: ").strip()
                if not ln:
                    continue
                # 行内含多个字母标记时按标记拆分（兼容一行多选项格式）
                marks = list(re.finditer(r"(?<![A-Za-z0-9])([A-Ha-h])[.、．]\s*", ln))
                if len(marks) >= 2:
                    # 第一个标记之前若有内容，说明首个选项丢失了前缀，一并保留
                    leading = ln[:marks[0].start()].strip()
                    if leading:
                        opts.append(leading)
                    for i, m in enumerate(marks):
                        end = marks[i + 1].start() if i + 1 < len(marks) else len(ln)
                        text = ln[m.end():end].strip()
                        if text:
                            opts.append(text)
                else:
                    m = re.match(r"^([A-Ha-h])[.、．]\s*(.*)$", ln)
                    if m and m.group(2).strip():
                        opts.append(m.group(2).strip())
            qOption = ";".join(opts)
            ans_raw = body[pos_a + 4:pos_an].strip()
            # 只取字母，兼容 "答案: A"、"标准答案：AB"、"答案为(B)" 等
            letters = re.findall(r"[A-Ha-h]", ans_raw)
            if not letters:
                continue
            qAnswer = ";".join(str(ord(c.upper()) - 65) for c in (letters if qtype == "多选题" else letters[:1]))
        else:  # 判断题
            ans_raw = body[pos_a + 4:pos_an]
            qAnswer = "1" if ("正确" in ans_raw or re.search(r"(^|[^A-H])A([^A-H]|$)", ans_raw)) else "0"
            qOption = "正确;错误"

        # 标签固定为 4 字「试题解析」；只剥其后紧跟的冒号/空白，
        # 不动正文内部标点（如「第三条规定：」「资料7.7.6规定：」）。
        qAnalysis = re.sub(r"^[\s:：]+", "", body[pos_an + 4:])
        question = question.replace("\n", "").replace("**", "").strip()
        qAnalysis = qAnalysis.replace("**", "").strip()

        if question and qAnswer and len(question) < 500 and len(qAnalysis) < 2000:
            result.append({
                "qType": qtype,
                "question": question,
                "qOption": qOption,
                "qAnswer": qAnswer,
                "qAnalysis": qAnalysis,
            })
    return result


# ---------------- 知识点提炼（AI 调用） ----------------

POINT_PROMPT = (
    "你是规章学习助手。请从下面的规章片段中提炼知识点，用于员工学习。要求：\n"
    "1. 提炼3-8条最重要的知识点，每条是一个可独立理解的要点\n"
    "2. 严格只依据原文，不要引入外部知识或自行推断\n"
    "3. 每条按如下格式输出，条目之间用分割线隔开：\n"
    "标题: 简短的知识点标题(不超过30字)\n"
    "内容: 该知识点的具体内容说明(Markdown格式，可分条，100-300字)\n"
    "---\n"
)


def ai_extract_points(reference, ai_model="DeepSeek"):
    """调用LLM提炼知识点，返回 [{'pointTitle','pointContent'}, ...]"""
    try:
        if ai_model == "DeepSeek":
            aikey = getEncryptKeys("deepseek")
            client = make_openai_client(api_key=aikey, base_url="https://api.deepseek.com")
            model = "deepseek-flash"
            extra = {"thinking": {"type": "disabled"}, "reasoning_effort": "none"}
        elif ai_model == "通义千问":
            aikey = getEncryptKeys("tyqw")
            client = make_openai_client(api_key=aikey, base_url="https://dashscope.aliyuncs.com/compatible-mode/v1")
            model = "qwen3.8-flash"
            extra = {"enable_thinking": False}
        else:  # 未知模型回退到 DeepSeek
            aikey = getEncryptKeys("deepseek")
            client = make_openai_client(api_key=aikey, base_url="https://api.deepseek.com")
            model = "deepseek-flash"
            extra = {"thinking": {"type": "disabled"}, "reasoning_effort": "none"}

        kwargs = dict(model=model, messages=[
            {"role": "system", "content": POINT_PROMPT},
            {"role": "user", "content": reference},
        ], stream=False)
        if extra:
            kwargs["extra_body"] = extra
        response = client.chat.completions.create(**kwargs)
        return parse_points(response.choices[0].message.content)
    except Exception as e:
        logging.exception("规章知识点提炼失败: %s", e)
        return []


def parse_points(raw):
    """解析知识点文本：标题:/内容:/--- 分隔。"""
    points = []
    if not raw:
        return points
    for seg in raw.split("---"):
        pos_t = seg.find("标题")
        pos_c = seg.find("内容")
        if pos_t == -1 or pos_c == -1:
            continue
        title = seg[pos_t + 2:pos_c].strip(" :：\n*")
        content = seg[pos_c + 2:].strip(" :：\n*")
        title, content = title.replace("\n", "").replace("**", ""), content.replace("**", "")
        if title and content:
            points.append({"pointTitle": title[:300], "pointContent": content})
    return points


# ---------------- AI 出题（复用现有生成函数） ----------------

MAX_PER_CALL = 8  # 单次调用最多生成题数，避免输出过长导致格式错乱


def generate_reg_questions(reference, qtype, count, ai_model="DeepSeek"):
    """调用现有 GenerQues 函数，返回解析后的题目列表。
    count 超过单次上限时自动分批调用并合并去重。"""
    gen_func, _ = GENERATORS.get(ai_model, GENERATORS["DeepSeek"])
    result, seen, remaining = [], set(), int(count)
    while remaining > 0:
        batch = min(remaining, MAX_PER_CALL)
        raw = gen_func(reference, qtype, batch)
        for q in parse_generated_questions(raw):
            key = (q["question"], q["qType"])
            if key not in seen:
                seen.add(key)
                result.append(q)
        remaining -= batch
    return result


# ---------------- 数据库存取 ----------------

def _ensure_audit_column(conn, cur, table):
    """旧库幂等升级：补齐 auditStatus 列及索引，存量值由默认值设为未审核。"""
    col = execute_sql(cur,
        "SELECT COUNT(*) FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s AND COLUMN_NAME='auditStatus'",
        (table,))
    if not col or not col[0][0]:
        execute_sql_and_commit(conn, cur,
            f"ALTER TABLE {table} ADD COLUMN auditStatus VARCHAR(10) NOT NULL "
            f"DEFAULT '{AUDIT_PENDING}' COMMENT '审核状态'")
    idx = execute_sql(cur,
        "SELECT COUNT(*) FROM information_schema.STATISTICS "
        "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s AND INDEX_NAME='idx_auditStatus'",
        (table,))
    if not idx or not idx[0][0]:
        execute_sql_and_commit(conn, cur,
            f"ALTER TABLE {table} ADD KEY idx_auditStatus (auditStatus)")


def _ensure_column(conn, cur, table, column, definition):
    """旧库幂等升级：缺少某列时补上。"""
    row = execute_sql(cur,
        "SELECT COUNT(*) FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s AND COLUMN_NAME=%s",
        (table, column))
    if not row or not row[0][0]:
        execute_sql_and_commit(conn, cur,
            f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def ensure_reg_tables(conn, cur):
    """确保表存在，并兼容旧库补齐审核状态列。"""
    ddl = [
        """CREATE TABLE IF NOT EXISTS reg_category (
            ID INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
            categoryName VARCHAR(100) NOT NULL COMMENT '分类名称',
            sortOrder INT DEFAULT 0, createTime INT,
            UNIQUE KEY uk_categoryName (categoryName)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
        """CREATE TABLE IF NOT EXISTS regulations (
            ID INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
            regName VARCHAR(200) NOT NULL COMMENT '规章名称',
            categoryID INT NOT NULL,
            content LONGTEXT COMMENT '规章正文', createTime INT,
            UNIQUE KEY uk_regName (regName), KEY idx_categoryID (categoryID)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
        """CREATE TABLE IF NOT EXISTS reg_points (
            ID INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
            regID INT NOT NULL, pointTitle VARCHAR(300) NOT NULL,
            pointContent LONGTEXT, chunkNo INT DEFAULT 0,
            sourceModel VARCHAR(50), createTime INT,
            auditStatus VARCHAR(10) NOT NULL DEFAULT '未审核' COMMENT '审核状态',
            KEY idx_regID (regID), KEY idx_auditStatus (auditStatus)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
        """CREATE TABLE IF NOT EXISTS reg_questions (
            ID INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
            regID INT NOT NULL, pointID INT DEFAULT 0,
            question TEXT NOT NULL, qOption TEXT, qAnswer VARCHAR(50),
            qType VARCHAR(20), qAnalysis TEXT, sourceModel VARCHAR(50),
            createTime INT,
            auditStatus VARCHAR(10) NOT NULL DEFAULT '未审核' COMMENT '审核状态',
            qContext TEXT COMMENT '本题生成时的切片原文',
            chunkNo INT DEFAULT 0 COMMENT '切片序号',
            KEY idx_regID (regID), KEY idx_pointID (pointID),
            KEY idx_qType (qType), KEY idx_auditStatus (auditStatus)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    ]
    for sql in ddl:
        execute_sql_and_commit(conn, cur, sql)
    for table in ("reg_points", "reg_questions"):
        _ensure_audit_column(conn, cur, table)
    _ensure_column(conn, cur, "reg_questions", "qContext", "TEXT COMMENT '本题生成时的切片原文'")
    _ensure_column(conn, cur, "reg_questions", "chunkNo", "INT DEFAULT 0 COMMENT '切片序号'")
    _ensure_column(conn, cur, "reg_questions", "manualVerified",
                   "TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否人工审核: 0=自动审核放行, 1=人工审核确认'")
    _ensure_column(conn, cur, "reg_points", "manualVerified",
                   "TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否人工审核: 0=自动审核放行, 1=人工审核确认'")
    return True


def get_categories(conn, cur):
    return execute_sql(cur, "SELECT ID, categoryName, sortOrder FROM reg_category ORDER BY sortOrder, ID")


def add_category(conn, cur, name, sort_order=0):
    if execute_sql(cur, "SELECT ID FROM reg_category WHERE categoryName = %s", (name,)):
        return False
    execute_sql_and_commit(conn, cur,
        "INSERT INTO reg_category(categoryName, sortOrder, createTime) VALUES(%s, %s, %s)",
        (name, sort_order, int(time.time())))
    return True


def delete_category(conn, cur, cid):
    if execute_sql(cur, "SELECT ID FROM regulations WHERE categoryID = %s", (cid,)):
        return False
    execute_sql_and_commit(conn, cur, "DELETE FROM reg_category WHERE ID = %s", (cid,))
    return True


def get_regulations(conn, cur, category_id=None, keyword=None):
    sql = ("SELECT r.ID, r.regName, r.categoryID, c.categoryName, "
           "r.createTime, (SELECT COUNT(*) FROM reg_questions q WHERE q.regID=r.ID) AS qCount, "
           "(SELECT COUNT(*) FROM reg_points p WHERE p.regID=r.ID) AS pCount, "
           f"(SELECT COUNT(*) FROM reg_questions q WHERE q.regID=r.ID AND q.auditStatus='{AUDIT_REVIEWED}') AS qReviewed, "
           f"(SELECT COUNT(*) FROM reg_questions q WHERE q.regID=r.ID AND q.auditStatus='{AUDIT_PENDING}') AS qPending, "
           f"(SELECT COUNT(*) FROM reg_points p WHERE p.regID=r.ID AND p.auditStatus='{AUDIT_REVIEWED}') AS pReviewed, "
           f"(SELECT COUNT(*) FROM reg_points p WHERE p.regID=r.ID AND p.auditStatus='{AUDIT_PENDING}') AS pPending "
           "FROM regulations r LEFT JOIN reg_category c ON r.categoryID=c.ID WHERE 1=1")
    params = []
    if category_id:
        sql += " AND r.categoryID = %s"
        params.append(category_id)
    if keyword:
        sql += " AND r.regName LIKE %s"
        params.append(f"%{keyword}%")
    sql += " ORDER BY c.sortOrder, c.ID, r.regName"
    return execute_sql(cur, sql, tuple(params))


def get_regulation(conn, cur, reg_id):
    rows = execute_sql(cur,
        "SELECT ID, regName, categoryID, content, createTime FROM regulations WHERE ID = %s",
        (reg_id,))
    return rows[0] if rows else None


def add_regulation(conn, cur, reg_name, category_id, content):
    if execute_sql(cur, "SELECT ID FROM regulations WHERE regName = %s", (reg_name,)):
        return None
    execute_sql_and_commit(conn, cur,
        "INSERT INTO regulations(regName, categoryID, content, createTime) VALUES(%s,%s,%s,%s)",
        (reg_name, category_id, content, int(time.time())))
    return execute_sql(cur, "SELECT ID FROM regulations WHERE regName = %s", (reg_name,))[0][0]


def append_regulation_content(conn, cur, reg_id, extra_text):
    row = get_regulation(conn, cur, reg_id)
    if not row:
        return False
    content = (row[3] or "") + "\n" + extra_text
    execute_sql_and_commit(conn, cur,
        "UPDATE regulations SET content = %s WHERE ID = %s",
        (content, reg_id))
    return True


def delete_regulation(conn, cur, reg_id):
    for table in ("reg_questions", "reg_points"):
        execute_sql_and_commit(conn, cur, f"DELETE FROM {table} WHERE regID = %s", (reg_id,))
    execute_sql_and_commit(conn, cur, "DELETE FROM regulations WHERE ID = %s", (reg_id,))


def insert_points(conn, cur, reg_id, points, chunk_no, model):
    """插入知识点，按 标题(归一化) 去重。返回新增的ID列表。"""
    existing = {normalize_text(r[0]) for r in execute_sql(
        cur, "SELECT pointTitle FROM reg_points WHERE regID = %s", (reg_id,))}
    ids = []
    for p in points:
        key = normalize_text(p["pointTitle"])
        if not key or key in existing:
            continue
        execute_sql_and_commit(conn, cur,
            "INSERT INTO reg_points(regID, pointTitle, pointContent, chunkNo, sourceModel, createTime) VALUES(%s,%s,%s,%s,%s,%s)",
            (reg_id, p["pointTitle"], p["pointContent"], chunk_no, model, int(time.time())))
        ids.append(cur.lastrowid)
        existing.add(key)
    return ids


def get_points(conn, cur, reg_id, keyword=None):
    sql = (f"SELECT ID, pointTitle, pointContent, chunkNo FROM reg_points "
           f"WHERE regID = %s AND auditStatus='{AUDIT_REVIEWED}'")
    params = [reg_id]
    if keyword:
        sql += " AND (pointTitle LIKE %s OR pointContent LIKE %s)"
        params += [f"%{keyword}%", f"%{keyword}%"]
    sql += " ORDER BY ID"
    return execute_sql(cur, sql, tuple(params))


def get_point(conn, cur, point_id):
    rows = execute_sql(cur,
        "SELECT ID, regID, pointTitle, pointContent, auditStatus FROM reg_points WHERE ID = %s", (point_id,))
    return rows[0] if rows else None


def update_point(conn, cur, point_id, title, content):
    execute_sql_and_commit(conn, cur,
        f"UPDATE reg_points SET pointTitle=%s, pointContent=%s, auditStatus='{AUDIT_REVIEWED}', manualVerified=1 WHERE ID=%s",
        (title, content, point_id))


def review_point(conn, cur, point_id):
    """仅更新知识点审核状态，不改内容。"""
    execute_sql_and_commit(conn, cur,
        f"UPDATE reg_points SET auditStatus='{AUDIT_REVIEWED}', manualVerified=1 WHERE ID=%s", (point_id,))


def get_review_points(conn, cur, reg_id=None):
    """审核列表：只返回未审核知识点。"""
    sql = (f"SELECT ID, regID, pointTitle, pointContent, chunkNo, sourceModel, createTime "
           f"FROM reg_points WHERE auditStatus='{AUDIT_PENDING}'")
    params = []
    if reg_id:
        sql += " AND regID = %s"
        params.append(reg_id)
    sql += " ORDER BY ID"
    return execute_sql(cur, sql, tuple(params))


def delete_point(conn, cur, point_id):
    execute_sql_and_commit(conn, cur, "DELETE FROM reg_points WHERE ID = %s", (point_id,))
    execute_sql_and_commit(conn, cur, "UPDATE reg_questions SET pointID=0 WHERE pointID = %s", (point_id,))


def insert_questions(conn, cur, reg_id, questions, point_id, model, context="", chunk_no=0):
    """插入题目，按 题干(归一化)+题型 去重。写入切片背景和序号，返回新增数量。"""
    existing = set()
    for r in execute_sql(cur, "SELECT question, qType FROM reg_questions WHERE regID = %s", (reg_id,)):
        key = normalize_text(r[0])
        if key:
            existing.add((key, r[1]))
    n = 0
    for q in questions:
        key = normalize_text(q["question"])
        if not key or (key, q["qType"]) in existing:
            continue
        execute_sql_and_commit(conn, cur,
            "INSERT INTO reg_questions(regID, pointID, question, qOption, qAnswer, qType, qAnalysis, "
            "sourceModel, createTime, qContext, chunkNo) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (reg_id, point_id, q["question"], q["qOption"], q["qAnswer"],
             q["qType"], q["qAnalysis"], model, int(time.time()), context or "", chunk_no))
        existing.add((key, q["qType"]))
        n += 1
    return n


def get_questions(conn, cur, reg_id, qtype=None, keyword=None):
    sql = ("SELECT ID, pointID, question, qOption, qAnswer, qType, qAnalysis, auditStatus "
           "FROM reg_questions WHERE regID = %s")
    params = [reg_id]
    if qtype:
        sql += " AND qType = %s"
        params.append(qtype)
    if keyword:
        sql += " AND (question LIKE %s OR qOption LIKE %s)"
        params += [f"%{keyword}%", f"%{keyword}%"]
    sql += " ORDER BY ID"
    return execute_sql(cur, sql, tuple(params))


def get_question(conn, cur, qid):
    rows = execute_sql(cur,
        "SELECT ID, regID, pointID, question, qOption, qAnswer, qType, qAnalysis, auditStatus "
        "FROM reg_questions WHERE ID = %s",
        (qid,))
    return rows[0] if rows else None


def update_question(conn, cur, qid, question, qOption, qAnswer, qType, qAnalysis):
    execute_sql_and_commit(conn, cur,
        f"UPDATE reg_questions SET question=%s, qOption=%s, qAnswer=%s, qType=%s, qAnalysis=%s, "
        f"auditStatus='{AUDIT_REVIEWED}', manualVerified=1 WHERE ID=%s",
        (question, qOption, qAnswer, qType, qAnalysis, qid))


def review_question(conn, cur, qid):
    """仅更新题目审核状态，不改内容。"""
    execute_sql_and_commit(conn, cur,
        f"UPDATE reg_questions SET auditStatus='{AUDIT_REVIEWED}', manualVerified=1 WHERE ID=%s", (qid,))


def review_question_auto(conn, cur, qid):
    """自动审核：改审核状态并清空 A.I. 解析。"""
    execute_sql_and_commit(conn, cur,
        f"UPDATE reg_questions SET auditStatus='{AUDIT_REVIEWED}', qAnalysis='' WHERE ID=%s", (qid,))


def get_review_questions(conn, cur, reg_id=None):
    """审核列表：只返回未审核题目。"""
    sql = ("SELECT ID, regID, pointID, question, qOption, qAnswer, qType, qAnalysis, sourceModel, createTime, "
           f"qContext, chunkNo FROM reg_questions WHERE auditStatus='{AUDIT_PENDING}'")
    params = []
    if reg_id:
        sql += " AND regID = %s"
        params.append(reg_id)
    sql += " ORDER BY ID"
    return execute_sql(cur, sql, tuple(params))


def delete_question(conn, cur, qid):
    execute_sql_and_commit(conn, cur, "DELETE FROM reg_questions WHERE ID = %s", (qid,))


def draw_practice_questions(conn, cur, reg_id, n_single=10, n_multi=5, n_judge=5):
    """按题型从已审核题目中随机抽题，返回题目列表。不写任何记录。"""
    rows = []
    for qtype, count in (("单选题", n_single), ("多选题", n_multi), ("判断题", n_judge)):
        if count <= 0:
            continue
        got = execute_sql(cur,
            "SELECT ID, question, qOption, qAnswer, qType, qAnalysis FROM reg_questions "
            f"WHERE regID=%s AND qType=%s AND auditStatus='{AUDIT_REVIEWED}' ORDER BY RAND() LIMIT %s",
            (reg_id, qtype, count))
        rows.extend(got)
    return rows


def count_reviewed_questions(conn, cur, reg_id):
    """按题型统计已审核题数，用于练习不足提示。"""
    rows = execute_sql(cur,
        f"SELECT qType, COUNT(*) FROM reg_questions "
        f"WHERE regID=%s AND auditStatus='{AUDIT_REVIEWED}' GROUP BY qType", (reg_id,))
    return {r[0]: r[1] for r in rows}


def get_audit_stats(conn, cur):
    """全局审核进度统计。"""
    q_rows = execute_sql(cur, "SELECT auditStatus, COUNT(*) FROM reg_questions GROUP BY auditStatus")
    p_rows = execute_sql(cur, "SELECT auditStatus, COUNT(*) FROM reg_points GROUP BY auditStatus")
    q = {r[0]: r[1] for r in q_rows}
    p = {r[0]: r[1] for r in p_rows}
    return {
        "qPending": q.get(AUDIT_PENDING, 0),
        "qReviewed": q.get(AUDIT_REVIEWED, 0),
        "pPending": p.get(AUDIT_PENDING, 0),
        "pReviewed": p.get(AUDIT_REVIEWED, 0),
    }


ANALYSIS_MODELS = {
    "DeepSeek": {"key": "deepseek", "base_url": "https://api.deepseek.com", "model": "deepseek-flash"},
    "通义千问": {"key": "tyqw", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen3.8-flash"},
}


def _extract_reg_context(cur, reg_id, question, limit=6000):
    """兜底：从规章正文中按题干抽取相关段落（qContext 为空时使用）。"""
    rows = execute_sql(cur, "SELECT content FROM regulations WHERE ID=%s", (reg_id,))
    content = rows[0][0] if rows and rows[0][0] else ""
    if not content:
        return ""
    key = re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]", "", question or "")[:24]
    if len(key) < 2:
        return content[:limit]
    scored = []
    for para in content.splitlines():
        para = para.strip()
        if not para:
            continue
        score = sum(1 for i in range(0, len(key) - 1, 2) if key[i:i + 2] in para)
        if score:
            scored.append((score, para))
    scored.sort(key=lambda x: x[0], reverse=True)
    pieces, total = [], 0
    for _, para in scored:
        if total + len(para) > limit:
            break
        pieces.append(para)
        total += len(para)
        if total >= limit // 2:
            break
    return "\n".join(pieces) if pieces else content[:limit]


def generate_reg_analysis(cur, qid, question, q_option, q_answer, q_type, q_context, ai_model="DeepSeek"):
    """依据当前题干/选项/答案和背景材料，用 AI 重新生成解析。返回 dict。"""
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
        rows = execute_sql(cur, "SELECT regID FROM reg_questions WHERE ID=%s", (qid,))
        reg_id = rows[0][0] if rows else 0
        context = _extract_reg_context(cur, reg_id, question)

    system_prompt = (
        "你是规章考试题解析专家。请依据给定的【背景材料】和题目信息，围绕【标准答案】生成解析。"
        "标准答案以题库中保存的答案为准，未审核题目仍需人工确认，不要擅自修改答案。"
        "如果你依据背景材料认为标准答案有误，不要修改答案，只在解析开头单独输出一行：【答案存疑】并简述原因。"
        "不要输出原题。解析应清晰、简明，尽量引用背景材料中的具体条款或表述。"
        "每个判断都要能在背景材料中找到具体依据；背景材料不足时明确说明不确定之处，不要推断。"
        "禁止使用“完全”“无任何”“严格遵循”“确保”等绝对化或评价性词语。"
        "只输出解析正文，不要输出任何额外说明或来源标记。"
    )
    option_text = q_option or ("正确;错误" if q_type == "判断题" else "")
    user_content = (
        f"【题型】{q_type}\n"
        f"【题目】{question}\n"
        f"【选项】{option_text}\n"
        f"【标准答案】{q_answer}\n"
        f"【背景材料】\n{context or '（无可用背景材料，请谨慎解析并说明不确定之处）'}"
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
        logging.exception("生成规章题目解析失败")
        return {"analysis": "", "doubt_text": "", "error": f"AI解析失败: {e}"}
