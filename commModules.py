# coding utf-8
import re

from app.db import session
from commFunc import execute_sql, execute_sql_and_commit


def validate_edited_question(question, q_option, q_answer, q_type):
    """人工审核保存前的题干/答案一致性把关。返回 (ok, 错误提示)。

    重点防止审核人改动填空题挖空部位后，() 数量与答案数量不匹配——
    练习侧按 count("()") 生成输入框、按答案数判分，不一致会直接报错。
    """
    q = (question or "").strip()
    ans = str(q_answer if q_answer is not None else "").strip()
    if not q:
        return False, "题干不能为空"
    if q_type == "填空题":
        # 入库把关：全角括号与带空格括号一律拦截，必须是半角 ()
        if "（" in q or "）" in q or re.search(r"\(\s+\)", q):
            return False, "题干含全角（）或带空格的括号，请统一为半角 ()"
        n_blanks = fib_blank_count(q)
        parts = [p.strip() for p in ans.replace("；", ";").split(";")]
        if n_blanks == 0:
            return False, "填空题题干必须有半角空括号 () 标出挖空位置"
        if n_blanks != len(parts):
            return False, f"题干有 {n_blanks} 个空()，但答案填了 {len(parts)} 个，数量必须一致"
        if any(p == "" for p in parts):
            return False, "填空答案不能留空"
        return True, ""
    if q_type in ("单选题", "多选题", "判断题"):
        if not ans:
            return False, "答案不能为空"
        if q_type == "判断题":
            return (True, "") if ans in ("0", "1") else (False, "判断题答案只能是 0 或 1")
        choices = [o for o in (q_option or "").split(";") if o.strip()]
        if len(choices) < 2:
            return False, "选择题至少需要 2 个选项"
        indices = [int(p) for p in ans.split(";") if p.isdigit()]
        if not indices or any(i < 0 or i >= len(choices) for i in indices):
            return False, "答案下标超出选项范围"
        return True, ""
    return True, ""


def normalize_q_option(option_texts):
    """把已按选项边界拆好的选项文本统一为分号分隔的 qOption。

    选项文本内部的分号/全角分号替换为中文逗号、换行压成空格，避免与选项分隔符冲突；
    空选项丢弃。调用方须先按行或输入框确定选项边界，不能对成品 qOption 直接调用。
    """
    cleaned = []
    for item in option_texts or []:
        text = str(item or "").replace("\r", " ").replace("\n", " ").strip()
        text = text.replace(";", "，").replace("；", "，").strip()
        if text:
            cleaned.append(text)
    return ";".join(cleaned)


def normalize_fib_question(text):
    """填空题题干括号归一化：全角（）及带空格的 ( ) → 半角 ()。

    与 commModules.reviseQues / 练习侧 count("()") 口径一致：
    练习做题与判分只认半角空括号，审核保存前先归一化，避免埋雷。
    """
    s = text or ""
    s = s.replace("（", "(").replace("）", ")")
    for padded in ("(  )", "(   )", "(    )", "(     )"):
        s = s.replace(padded, "()")
    for i in range(1, 6):
        s = s.replace("( " + " " * i + ")", "()")
    s = s.replace("( )", "()")
    return s


def fib_blank_count(question):
    """题干里半角空括号 () 的个数（填空题空数）。"""
    return normalize_fib_question(question).count("()")


def answer_to_letters(q_answer, q_type, option_count):
    """库存储值 → 界面选择值。

    单选/多选：'0;2' → ['A', 'C']（option_count 决定字母范围）
    判断题：'1'/'0' → '正确'/'错误'；填空题：'a;b' → ['a','b']
    """
    ans = str(q_answer if q_answer is not None else "").strip()
    if q_type == "判断题":
        return "正确" if ans == "1" else ("错误" if ans == "0" else None)
    if q_type in ("单选题", "多选题"):
        parts = [p.strip() for p in ans.split(";") if p.strip() != ""]
        letters = []
        for p in parts:
            if p.isdigit():
                i = int(p)
                if 0 <= i < option_count:
                    letters.append(chr(65 + i))
        if q_type == "单选题":
            return letters[0] if letters else None
        return letters
    return [p.strip() for p in ans.replace("；", ";").split(";") if p.strip() != ""]


def letters_to_answer(selected, q_type):
    """界面选择值 → 库存储值。selected 为字母或字母列表/填空文本列表。"""
    if q_type == "判断题":
        return "1" if selected == "正确" else ("0" if selected == "错误" else "")
    if q_type in ("单选题", "多选题"):
        items = selected if isinstance(selected, (list, tuple)) else ([selected] if selected else [])
        return ";".join(str(ord(c) - 65) for c in items if isinstance(c, str) and "A" <= c <= "Z")
    items = selected if isinstance(selected, (list, tuple)) else [selected]
    return ";".join(str(x).strip() for x in items if str(x).strip() != "")


def format_choice_preview(q_option, q_answer, q_type):
    """只读预览：把选项/答案格式化为带字母的可读文本，不参与入库。"""
    opt = (q_option or "").strip()
    ans = str(q_answer if q_answer is not None else "").strip()
    if q_type == "判断题":
        label = "正确" if ans == "1" else ("错误" if ans == "0" else ans)
        return f"答案：{label}"
    if q_type in ("单选题", "多选题"):
        choices = [o.strip() for o in opt.split(";") if o.strip()]
        letters = [f"{chr(65 + i)}. {c}" for i, c in enumerate(choices)]
        parts = [p.strip() for p in ans.split(";") if p.strip() != ""]
        answer_letters = "".join(chr(65 + int(p)) for p in parts if p.isdigit() and int(p) < len(choices)) or ans
        head = "　".join(letters) if letters else "（无选项文本）"
        return f"{head} ｜ 答案：{answer_letters}"
    return f"答案：{ans}"


def getVerInfo():
    """
    获取版本信息统计和点赞相关的计算结果。

    参数:
        无

    返回值:
        tuple: 包含三个元素的元组:
            - verinfo (int): pyMC字段的总和。
            - verLM (int): pyLM字段的最大值。
            - likeCM (float): 计算后的平均评分，保留一位小数。
    """
    _, cur3 = session()
    try:
        # 查询pyMC字段总和
        sql = "SELECT SUM(pyMC) FROM verinfo"
        result = execute_sql(cur3, sql)
        verinfo = result[0][0] if result else 0

        # 查询pyLM字段最大值
        sql = "SELECT MAX(pyLM) FROM verinfo"
        result = execute_sql(cur3, sql)
        verLM = result[0][0] if result else 0

        # 查询特定文件记录的pyLM * pyMC总和以及pyMC总和
        sql = "SELECT SUM(pyLM * pyMC), SUM(pyMC) FROM verinfo WHERE pyFile = %s"
        tmpTable = execute_sql(cur3, sql, ('thumbs-up-stars',))

        # 防止除零错误，计算likeCM
        if tmpTable and tmpTable[0][1] != 0:
            likeCM = round(tmpTable[0][0] / tmpTable[0][1], 1)
        else:
            likeCM = 0

        return verinfo, verLM, likeCM
    except Exception as e:
        print(f"Database error: {str(e)}")

        return 0, 0, 0


def ClearTables():
    conn3, cur3 = session()
    try:
        # 删除 questions 表中的重复记录
        sql_delete_questions = """
            DELETE q1
            FROM questions q1
            JOIN questions q2
            ON q1.Question = q2.Question
            AND q1.qType = q2.qType
            AND q1.StationCN = q2.StationCN
            AND q1.chapterName = q2.chapterName
            WHERE q1.id > q2.id;
        """
        cur3.execute(sql_delete_questions)

        # 删除 commquestions 表中的重复记录
        sql_delete_commquestions = """
            DELETE c1
            FROM commquestions c1
            JOIN commquestions c2
            ON c1.Question = c2.Question AND c1.qType = c2.qType
            WHERE c1.id > c2.id;
        """
        cur3.execute(sql_delete_commquestions)

        # 删除 morepractise 表中的重复记录
        sql_delete_morepractise = """
            DELETE m1
            FROM morepractise m1
            JOIN morepractise m2
            ON m1.Question = m2.Question AND m1.qType = m2.qType AND m1.userName = m2.userName
            WHERE m1.id > m2.id;
        """
        cur3.execute(sql_delete_morepractise)

        # 删除 questionaff 表中的重复记录
        sql_delete_questionaff = """
            DELETE a1
            FROM questionaff a1
            JOIN questionaff a2
            ON a1.chapterName = a2.chapterName AND a1.StationCN = a2.StationCN
            WHERE a1.id > a2.id;
        """
        cur3.execute(sql_delete_questionaff)

        # 更新 users 表中的用户中文名，去除空格
        sql_update_users = """
            UPDATE users
            SET userCName = REPLACE(userCName, ' ', '')
            WHERE userCName LIKE '% %';
        """
        cur3.execute(sql_update_users)

        # 去除问题字段中的换行符 - questions
        sql_update_questions = """
            UPDATE questions
            SET Question = REPLACE(Question, '\n', '')
            WHERE Question LIKE '%\n%';
        """
        cur3.execute(sql_update_questions)

        # 去除问题字段中的换行符 - commquestions
        sql_update_commquestions = """
            UPDATE commquestions
            SET Question = REPLACE(Question, '\n', '')
            WHERE Question LIKE '%\n%';
        """
        cur3.execute(sql_update_commquestions)

        # 去除问题字段中的换行符 - morepractise
        sql_update_morepractise = """
            UPDATE morepractise
            SET Question = REPLACE(Question, '\n', '')
            WHERE Question LIKE '%\n%';
        """
        cur3.execute(sql_update_morepractise)

        # 提交事务
        conn3.commit()

    except Exception:
        conn3.rollback()


def clearModifyQues(quesID, tablename, mRow):
    conn3, cur3 = session()
    delTablePack = ["morepractise", "favques"]
    question, qOption, qAnswer, qType = mRow[:4]

    # 使用参数化查询防止SQL注入
    delete_sql_template = "DELETE FROM {table} WHERE Question = %s AND qOption = %s AND qAnswer = %s AND qType = %s"

    try:
        for each in delTablePack:
            # 确保表名安全，避免SQL注入
            if each not in ["morepractise", "favques"]:
                raise ValueError("Invalid table name: {}".format(each))
            sql = delete_sql_template.format(table=each)
            execute_sql_and_commit(conn3, cur3, sql, (question, qOption, qAnswer, qType))

        # 删除studyinfo表中的记录
        studyinfo_sql = "DELETE FROM studyinfo WHERE cid = %s AND quesTable = %s"
        execute_sql_and_commit(conn3, cur3, studyinfo_sql, (quesID, tablename))

    except Exception as e:
        # 记录异常日志
        print(f"Error occurred during database operation: {e}")
        # 根据实际情况选择是否抛出异常或回滚事务


def reviseQues():
    """填空题题干括号归一化：全角（）与带空格括号 → 半角 ()。

    统一覆盖 questions / commquestions / reg_questions，空格范围 1~6，
    与 normalize_fib_question 口径一致；练习/判分只认半角 ()。
    """
    conn3, cur3 = session()
    for table_name in ("questions", "commquestions", "reg_questions"):
        col = "question" if table_name == "reg_questions" else "Question"
        for full, half in (("（", "("), ("）", ")")):
            sql = (f"UPDATE {table_name} SET {col}=REPLACE({col}, %s, %s) "
                   f"WHERE qType='填空题' AND LOCATE(_utf8mb4%s, {col})>0")
            execute_sql_and_commit(conn3, cur3, sql, (full, half, full))
        for n in range(1, 7):
            padded = "( " + " " * (n - 1) + ")"
            sql = (f"UPDATE {table_name} SET {col}=REPLACE({col}, %s, '()') "
                   f"WHERE qType='填空题' AND LOCATE(%s, {col})>0")
            execute_sql_and_commit(conn3, cur3, sql, (padded, padded))


def getStationCNALL(flagALL=False):
    """
    获取站点中文名称列表

    参数:
        flagALL (bool): 是否包含'全站'选项, 默认不包含

    返回:
        list: 包含所有站点中文名称的列表
    """
    _, cur3 = session()
    StationCNamePack = []
    if flagALL:
        # 如果flagALL为True，添加'全站'到列表中
        StationCNamePack.append("全站")
    sql = "SELECT Station from stations order by ID"
    rows = execute_sql(cur3, sql)
    for row in rows:
        # 将查询结果中的站点名称添加到列表中
        StationCNamePack.append(row[0])

    return StationCNamePack


def get_update_content(file_path):
    """
    从指定文件中读取更新类型和更新内容信息。

    参数:
    file_path (str): 需要读取的文件的完整路径

    返回:
    tuple: 包含两个字符串元素的元组 (update_type, update_content)
           update_type: 更新类型描述
           update_content: 具体的更新内容
    """
    update_type, update_content = '', ''
    with open(file_path, 'r', encoding='utf-8') as file:
        lines = file.readlines()
    file.close()
    flag_proc = False
    # 读取文件前30行，查找版本更新信息
    for line in lines[:30]:
        if line.startswith("### 版本"):
            flag_proc = True
        if flag_proc:
            # 提取更新类型
            if line.startswith("- "):
                update_type = line[2:-1]
            # 提取具体更新内容
            elif line.startswith("  - "):
                update_content = line[4:]
                break

    return update_type, update_content



