# coding utf-8
import logging
import os
import random
import re
import time
import unicodedata
from pathlib import Path

from app.db import session
from app.paths import ROOT, SALT_FILE
from app.services.ai_http import make_openai_client
from app.services.crypto import decrypt_config

# cSpell:ignoreRegExp /[^\s]{16,}/
# cSpell:ignoreRegExp /\b[A-Z]{3,15}\b/g
# cSpell:ignoreRegExp /\b[A-Z]\b/g


def _read_master_key():
    # 从项目根目录的 .key.salt 读取主密钥（仅去掉行尾换行）
    if not SALT_FILE.exists():
        raise RuntimeError(f"未找到主密钥文件：{SALT_FILE}")
    key = SALT_FILE.read_text(encoding="utf-8").rstrip("\r\n")
    if not key:
        raise RuntimeError(f"主密钥文件为空：{SALT_FILE}")
    return key


def normalize_identifier_part(value):
    text = re.sub(r"[^0-9A-Za-z_\u4e00-\u9fff]", "_", str(value).strip())
    return text or "unnamed"


def quote_identifier(identifier):
    return "`" + str(identifier).replace("`", "``") + "`"


def getEncryptKeys(keyname):
    """从 aikeys 读取配置并用 Fernet 解密。"""
    _, cur2 = session()
    sql = "SELECT aikey FROM aikeys WHERE keyname = %s"
    encrypt_data = execute_sql(cur2, sql, (keyname,))[0][0]
    return decrypt_config(encrypt_data)


def build_gener_prompt(quesType, quesCount):
    """统一 AI 出题 prompt；输出格式保持兼容现有解析器。"""
    if quesType == "填空题":
        option_block = "选项: 无\n"
    elif quesType == "判断题":
        option_block = "选项:\nA. 正确\nB. 错误\n"
    else:
        option_block = "选项:\nA. ...\nB. ...\nC. ...\nD. ...\n"
    extra = {
        "单选题": "单选题输出 4 个选项。",
        "多选题": "多选题输出 4~6 个选项。",
        "判断题": "判断题选项固定为 A. 正确 / B. 错误。",
        "填空题": "填空题不要输出选项；题干中的空位必须用半角空括号 () 表示（不要全角（），也不要 ( 带空格 )，每个空一个 ()）。",
    }.get(quesType, "")
    return (
        f"你是依据给定参考资料命题的老师。请严格按照以下要求出 {quesCount} 道 {quesType} 题：\n"
        "1. 只能使用参考资料中的信息，不得引入外部知识，不得自行编造条文、数字或条款号；资料不足时宁可少出，不要编造。\n"
        "2. 题目必须有唯一正确答案；干扰项必须明显不符合参考资料，禁止模棱两可。\n"
        "3. 题干不得暗示答案，也不得在题干中写出选项内容。\n"
        "4. 输出格式严格如下，每题之间用一行 --- 分隔，同一题内不要出现 ---：\n"
        f"题型: {quesType}\n"
        "试题: ...\n"
        f"{option_block}"
        "标准答案: ...\n"
        "试题解析: ...\n"
        "5. 答案格式：单选题只输出一个字母，如 A；多选题只输出连续字母，如 AB，不要输出分号或逗号；判断题只输出 A 或 B（A=正确，B=错误）；填空题只输出答案内容，多个空用分号分隔。\n"
        f"6. {extra}\n"
        "7. 解析必须与标准答案一致，先给结论，再逐项说明，尽量引用参考资料中的关键词或条款；简明扼要。\n"
        "8. 同一批题目中不要出现题干相同或考点高度重复的题。\n"
        "9. 不要输出额外说明、编号或 Markdown 代码块。\n\n"
        "参考资料:\n"
    )


def deepseek_AI_GenerQues(reference, quesType, quesCount, useModel='deepseek-flash', thinking=False):
    # 可选模型: deepseek-flash(V4.1 Flash, 默认)、deepseek-v4-pro; thinking=True 启用思考模式(原 R1)
    try:
        aikey = getEncryptKeys("deepseek")
        prompt = build_gener_prompt(quesType, quesCount)
        client = make_openai_client(api_key=aikey, base_url="https://api.deepseek.com")
        response = client.chat.completions.create(
            model=useModel,
            messages=[
                {
                    "role": "system",
                    "content": prompt
                },
                {
                    "role": "user",
                    "content": reference
                },
            ],
            stream=False,
            extra_body={
                "thinking": {"type": "enabled" if thinking else "disabled"},
                "reasoning_effort": "high" if thinking else "none"
            }
        )

        return response.choices[0].message.content
    except Exception as e:
        logging.error(f"An error occurred while generating questions with Deepseek AI: {e}")
        return ""


def tongyi_AI_GenerQues(reference, quesType, quesCount, useModel='qwen3.8-flash', thinking=False):
    # 通义千问 AI 出题模块
    # 可选模型: qwen3.8-flash(默认)、qwen3.8-max、qwen-max 等；thinking=True 启用思考模式
    # qwen3.8-flash 是混合思考模型，官方默认开启思考，需显式传 enable_thinking
    try:
        aikey = getEncryptKeys("tyqw")
        prompt = build_gener_prompt(quesType, quesCount)
        client = make_openai_client(api_key=aikey, base_url="https://dashscope.aliyuncs.com/compatible-mode/v1")
        response = client.chat.completions.create(
            model=useModel,
            messages=[
                {
                    "role": "system",
                    "content": prompt
                },
                {
                    "role": "user",
                    "content": reference
                },
            ],
            stream=False,
            extra_body={"enable_thinking": thinking}
        )

        return response.choices[0].message.content
    except Exception as e:
        logging.error(f"An error occurred while generating questions with Tongyi Qianwen AI: {e}")
        return ""


def hy4_AI_GenerQues(reference, quesType, quesCount, useModel='hy4-flash', thinking=False):
    # 腾讯混元 Hy4-Flash 出题模块（TokenHub OpenAI 兼容接口）
    # 出题默认关闭思考(no-thinking): 批量生成时延迟与 token 消耗可控
    try:
        aikey = getEncryptKeys("tencent_tokenhub")
        prompt = build_gener_prompt(quesType, quesCount)
        client = make_openai_client(api_key=aikey, base_url="https://tokenhub.tencentmaas.com/v1")
        response = client.chat.completions.create(
            model=useModel,
            messages=[
                {
                    "role": "system",
                    "content": prompt
                },
                {
                    "role": "user",
                    "content": reference
                },
            ],
            stream=False,
            extra_body={"thinking": {"type": "enabled" if thinking else "disabled"}}
        )
        return response.choices[0].message.content
    except Exception as e:
        logging.error(f"An error occurred while generating questions with Hy4-Flash AI: {e}")
        return ""


def _toText(value, default=""):
    if value is None:
        return default
    text = str(value).strip()
    return text if text else default


def _normalizeEnum(value, allowed, default, label="枚举"):
    text = _toText(value)
    if text in allowed:
        return text
    if text:
        logging.warning("A.I. 返回非法%s值: %s", label, text)
    return default


def _toNumber(value, default=0):
    try:
        if value is None or str(value).strip() == "":
            return float(default)
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _clamp(value, minValue, maxValue):
    return min(max(value, minValue), maxValue)


def answers_equal(qAnswer, userAnswer, qType=""):
    """统一规范化后比较题库答案与用户答案；填空题按空逐个比对。"""
    qText = "" if qAnswer is None else str(qAnswer)
    uText = "" if userAnswer is None else str(userAnswer)
    if qType != "填空题":
        return qText.replace(" ", "").lower() == uText.replace(" ", "").lower()

    def normalize(value):
        text = unicodedata.normalize("NFKC", str(value or ""))
        text = re.sub(r"\s+", "", text)
        return text.strip("。．，,；;、:：!！?？").lower()

    qParts = [normalize(x) for x in re.split(r"[;；]", qText)]
    uParts = [normalize(x) for x in re.split(r"[;；]", uText)]
    return qParts == uParts


def CreateExamTable(tablename, examRandom):
    conn2, cur2 = session()
    quotedTable = quote_identifier(tablename)
    # 查询数据库中是否存在该表（MySQL）
    sql = "SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s"
    cur2.execute(sql, (tablename,))
    tempTable = cur2.fetchone()

    flagTableExist = bool(tempTable)

    if flagTableExist:
        if tablename.find("exam_final_") != -1 or examRandom:
            # 如果表存在且需要重建，则删除旧表
            execute_sql_and_commit(conn2, cur2, f"DROP TABLE IF EXISTS {quotedTable}")
            flagTableExist = False
        else:
            cur2.execute(f"SHOW COLUMNS FROM {quotedTable}")
            existingColumns = {row[0] for row in cur2.fetchall()}
            if "SourceTable" not in existingColumns:
                execute_sql_and_commit(conn2, cur2, f"ALTER TABLE {quotedTable} ADD COLUMN SourceTable TINYTEXT")
            if "SourceID" not in existingColumns:
                execute_sql_and_commit(conn2, cur2, f"ALTER TABLE {quotedTable} ADD COLUMN SourceID INT")
    else:
        flagTableExist = False

    if not flagTableExist:
        if tablename.find("exam_final_") != -1:
            # 创建 exam_final_xxx 表结构
            sql = f"""CREATE TABLE {quotedTable} (
                        ID INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
                        Question TEXT NOT NULL,
                        qOption TEXT,
                        qAnswer TEXT NOT NULL,
                        qType TINYTEXT NOT NULL,
                        qAnalysis TEXT,
                        userAnswer TINYTEXT,
                        userName INT DEFAULT 0,
                        SourceType TINYTEXT,
                        SourceTable TINYTEXT,
                        SourceID INT
                    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;"""

        elif tablename.find("exam_") != -1:
            # 创建 exam_xxx 表结构
            sql = f"""CREATE TABLE {quotedTable} (
                        ID INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
                        Question TEXT NOT NULL,
                        qOption TEXT,
                        qAnswer TEXT NOT NULL,
                        qType TINYTEXT NOT NULL,
                        qAnalysis TEXT,
                        randomID INT NOT NULL,
                        SourceType TINYTEXT,
                        SourceTable TINYTEXT,
                        SourceID INT
                    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;"""

        # 执行建表语句
        cur2.execute(sql)
        conn2.commit()
        return False  # 表被新创建了
    else:
        return True   # 表已存在


# noinspection PyBroadException
def execute_sql(cur, sql, params=None):
    try:
        # 参数化查询以预防SQL注入
        if params:
            cur.execute(sql, params)
        else:
            # 如果sql是外部输入的，请确保它是安全的，或者使用其他方法来避免SQL注入
            cur.execute(sql)
        return cur.fetchall()
    except Exception as e:
        logging.exception("An error occurred while executing SQL: %s", sql)
        raise RuntimeError(f"SQL执行失败: {e}") from e


# noinspection PyBroadException
def execute_sql_and_commit(conn, cur, sql, params=None):
    try:
        # 参数化查询以预防SQL注入
        if params:
            cur.execute(sql, params)
        else:
            # 如果sql是外部输入的，请确保它是安全的，或者使用其他方法来避免SQL注入
            cur.execute(sql)
        try:
            conn.commit()
        except Exception as commitErr:
            # 连接池连接可能在 execute 后被回收/关闭，commit 读已关闭的 socket 报
            # "read of closed file"。连接池已开 autocommit，SQL 已自动提交；
            # 丢弃失效连接让下一轮重建，不再把已成功写入误报为失败。
            autocommit = True
            try:
                autocommit = bool(conn.dbapi_connection.get_autocommit())
            except Exception:
                pass
            if not autocommit or "closed" not in str(commitErr).lower():
                raise
            logging.warning("连接已关闭但 SQL 已自动提交，重建连接: %s", commitErr)
            try:
                from app.db import invalidate_session
                invalidate_session()
            except Exception:
                pass
        return True
    except Exception as e:
        logging.exception("An error occurred while executing SQL: %s", sql)
        raise RuntimeError(f"SQL执行失败: {e}") from e


def getParam(paramName, StationCN):
    # 构造SQL查询语句
    _, cur2 = session()
    sql = f"SELECT param from setup_{StationCN} where paramName = %s"
    # 执行SQL查询语句
    cur2.execute(sql, (paramName,))
    # 获取查询结果
    table = cur2.fetchone()
    # 判断查询结果是否为空
    if table:
        # 如果不为空，则取查询结果的第一个值作为参数
        param = table[0]
    else:
        # 如果为空，则参数值为0
        param = 0

    # 返回参数值
    return param


def getChapterRatio(StationCN, qAff, examType):
    # 判断考试类型
    _, cur2 = session()
    if examType == "training":
        # 如果是练习类型，则选择chapterRatio字段
        sql = "SELECT chapterRatio from questionAff where StationCN = %s and chapterName = %s"
    else:
        # 如果是其他类型，则选择examChapterRatio字段
        sql = "SELECT examChapterRatio from questionAff where StationCN = %s and chapterName = %s"
    # 执行SQL查询
    quesCRTable = execute_sql(cur2, sql, (StationCN, qAff))
    # 判断查询结果是否为空
    if quesCRTable:
        # 如果不为空，获取第一个结果的第一列值
        cr = quesCRTable[0][0]
    else:
        # 如果为空，则默认比率为5
        cr = 5

    # 返回比率值
    return cr


def getEffectiveChapterRatio(StationCN, qAff, examType, ratioPack=None):
    # 画像练习可以临时覆盖章节权重, 该参数只允许在 training 模式生效
    if examType == "training" and isinstance(ratioPack, dict) and qAff in ratioPack:
        return ratioPack[qAff]
    return getChapterRatio(StationCN, qAff, examType)


def _safeChapterRatio(value, default=5):
    # 章节权重归一: 非法值回退默认, 负数按 0 处理
    try:
        ratio = float(value)
    except (TypeError, ValueError):
        return float(default)
    if ratio != ratio:  # NaN
        return float(default)
    return ratio if ratio > 0 else 0.0


def allocateChapterQuota(total, availPack, weightPack):
    """按章节权重把题量分摊到各章节, 返回 {章节: 题量}, 合计不超过 total 且不超过各章可用题量。

    规则:
    - 权重视为倍率: 每轮份额 = 权重 * 该章剩余可抽题量, 因此"权重全相同"时退化为按题量比例随机
    - 某个章节题量不够时, 溢出份额自动流入其他章节(注水法), 不会浪费名额
    - 权重为 0 的章节只在其他章节都抽满时兜底(与旧的 randomID 末档语义一致)
    """
    total = max(int(total or 0), 0)
    avail = {}
    for name, count in (availPack or {}).items():
        if not name:
            continue
        count = int(count or 0)
        if count > 0:
            avail[name] = count
    result = {name: 0 for name in avail}
    if total <= 0 or not avail:
        return result

    weight = {name: _safeChapterRatio((weightPack or {}).get(name), 5) for name in avail}
    positive = [weight[n] for n in avail if weight[n] > 0]
    minWeight = min(positive) if positive else 0.0
    left = total
    guard = total + len(avail) + 8

    # 阶段一: 只有"权重高于最低档"的章节才享受抽满保护
    # 目的: 重要但题量少的章节(如某预案只有 2 题)不被 w*avail 稀释;
    #       权重全相同时不触发, 退化为纯按题量比例
    while left > 0 and guard > 0:
        guard -= 1
        pool = [n for n in avail if weight[n] > minWeight + 1e-9 and avail[n] > result[n]]
        if not pool:
            break
        wsum = sum(weight[n] if weight[n] > 0 else 1.0 for n in pool)
        if wsum <= 0:
            break
        capped = False
        for name in sorted(pool, key=lambda x: (-weight[x], x)):
            single = weight[name] if weight[name] > 0 else 1.0
            if avail[name] - result[name] <= left * single / wsum:
                take = avail[name] - result[name]
                result[name] += take
                left -= take
                capped = True
                break
        if not capped:
            break

    # 阶段二: 剩余名额按 权重*剩余题量 分配, 权重全相同时等价于按题量比例随机
    while left > 0 and guard > 0:
        guard -= 1
        normal = [n for n in avail if weight[n] > 0 and avail[n] > result[n]]
        pool = normal or [n for n in avail if avail[n] > result[n]]
        if not pool:
            break
        shares = {n: (weight[n] if weight[n] > 0 else 1.0) * (avail[n] - result[n]) for n in pool}
        base = sum(shares.values())
        if base <= 0:
            break
        taken = 0
        remainders = {}
        for name in pool:
            raw = left * shares[name] / base
            take = min(int(raw), avail[name] - result[name])
            remainders[name] = raw - int(raw)
            result[name] += take
            taken += take
        left -= taken
        if left > 0:
            # 最大余数法补齐, 保证不因取整丢名额
            for name in sorted(pool, key=lambda n: (-remainders.get(n, 0), n)):
                if left <= 0:
                    break
                if avail[name] - result[name] > 0:
                    result[name] += 1
                    left -= 1
        if taken == 0 and left > 0:
            # 兜底: 本轮未能分出任何名额, 直接给第一个还有余量的章节
            for name in pool:
                if avail[name] - result[name] > 0:
                    result[name] += 1
                    left -= 1
                    break
    return result


# noinspection DuplicatedCode
def _populateExamCandidatePool(conn2, cur2, quotedExamTable, qAffPack, StationCN, userName, examType, quesType, flagNewOnly, ratioPack=None):
    """把已审核候选题按题型装入候选池表，并写入带章节权重倾向的 randomID。"""
    normalChapters = [each for each in qAffPack if each not in ("错题集", "公共题库")]
    for k in quesType:
        if flagNewOnly and examType == "training":
            sql = ("SELECT Question, qOption, qAnswer, qType, qAnalysis, chapterName, SourceType, ID from questions "
                   "where (ID not in (SELECT cid from studyinfo where questable = 'questions' and userName = %s) "
                   "and StationCN = %s and qType = %s and auditStatus = '已审核') and ")
            params = [userName, StationCN, k[0]]
        else:
            sql = ("SELECT Question, qOption, qAnswer, qType, qAnalysis, chapterName, SourceType, ID from questions "
                   "where (StationCN = %s and qType = %s and auditStatus = '已审核') and ")
            params = [StationCN, k[0]]
        if normalChapters:
            sql += "(" + " or ".join(["chapterName = %s"] * len(normalChapters)) + ")"
            params.extend(normalChapters)
        else:
            sql += "1 = 0"
        rows = execute_sql(cur2, sql, tuple(params))
        for row in rows:
            chapterRatio = getEffectiveChapterRatio(StationCN, row[5], examType, ratioPack)
            randomID = random.randint(int(1000 - 100 * chapterRatio), int(1100 - 100 * chapterRatio))
            sql = f"INSERT INTO {quotedExamTable}(Question, qOption, qAnswer, qType, qAnalysis, randomID, SourceType, SourceTable, SourceID) VALUES(%s, %s, %s, %s, %s, %s, %s, %s, %s)"
            execute_sql_and_commit(conn2, cur2, sql, (row[0], row[1], row[2], row[3], row[4], randomID, row[6], "questions", row[7]))
    if "错题集" in qAffPack and examType == "training":
        chapterRatio = getEffectiveChapterRatio(StationCN, "错题集", examType, ratioPack)
        for k in quesType:
            sql = "SELECT Question, qOption, qAnswer, qType, qAnalysis, SourceType, ID from morepractise where qType = %s and userName = %s order by WrongTime DESC"
            rows = execute_sql(cur2, sql, (k[0], userName))
            for row in rows:
                sql = f"SELECT ID from {quotedExamTable} where Question = %s"
                if not execute_sql(cur2, sql, (row[0],)):
                    randomID = random.randint(int(1000 - 100 * chapterRatio), int(1100 - 100 * chapterRatio))
                    sql = f"INSERT INTO {quotedExamTable}(Question, qOption, qAnswer, qType, qAnalysis, randomID, SourceType, SourceTable, SourceID) VALUES(%s, %s, %s, %s, %s, %s, %s, %s, %s)"
                    execute_sql_and_commit(conn2, cur2, sql, (row[0], row[1], row[2], row[3], row[4], randomID, row[5], "morepractise", row[6]))
    if "关注题集" in qAffPack and examType == "training":
        chapterRatio = getEffectiveChapterRatio(StationCN, "关注题集", examType, ratioPack)
        for k in quesType:
            sql = "SELECT Question, qOption, qAnswer, qType, qAnalysis, SourceType, ID from favques where qType = %s and userName = %s order by ID"
            rows = execute_sql(cur2, sql, (k[0], userName))
            for row in rows:
                sql = f"SELECT ID from {quotedExamTable} where Question = %s"
                if not execute_sql(cur2, sql, (row[0],)):
                    randomID = random.randint(int(1000 - 100 * chapterRatio), int(1100 - 100 * chapterRatio))
                    sql = f"INSERT INTO {quotedExamTable}(Question, qOption, qAnswer, qType, qAnalysis, randomID, SourceType, SourceTable, SourceID) VALUES(%s, %s, %s, %s, %s, %s, %s, %s, %s)"
                    execute_sql_and_commit(conn2, cur2, sql, (row[0], row[1], row[2], row[3], row[4], randomID, row[5], "favques", row[6]))
    if '公共题库' in qAffPack:
        chapterRatio = getEffectiveChapterRatio(StationCN, "公共题库", examType, ratioPack)
        for k in quesType:
            if flagNewOnly and examType == "training":
                sql = ("SELECT Question, qOption, qAnswer, qType, qAnalysis, SourceType, ID from commquestions "
                       "where ID not in (SELECT cid from studyinfo where questable = 'commquestions' and userName = %s) "
                       "and qType = %s and auditStatus = '已审核' order by ID")
                params = (userName, k[0])
            else:
                sql = ("SELECT Question, qOption, qAnswer, qType, qAnalysis, SourceType, ID from commquestions "
                       "where qType = %s and auditStatus = '已审核' order by ID")
                params = (k[0],)
            rows = execute_sql(cur2, sql, params)
            for row in rows:
                sql = f"SELECT ID from {quotedExamTable} where Question = %s"
                if not execute_sql(cur2, sql, (row[0],)):
                    randomID = random.randint(int(1000 - 100 * chapterRatio), int(1100 - 100 * chapterRatio))
                    sql = f"INSERT INTO {quotedExamTable}(Question, qOption, qAnswer, qType, qAnalysis, randomID, SourceType, SourceTable, SourceID) VALUES(%s, %s, %s, %s, %s, %s, %s, %s, %s)"
                    execute_sql_and_commit(conn2, cur2, sql, (row[0], row[1], row[2], row[3], row[4], randomID, row[5], "commquestions", row[6]))


def _selectExamFinalRows(conn2, cur2, quotedExamTable, quotedExamFinalTable, StationCN, examType, quesType, ratioPack=None):
    """按题型题量与章节权重从候选池抽取最终卷题目。"""
    # 章节名 -> 题源表(非 questions 来源按虚拟章节处理)
    sourceChapter = {"公共题库": "commquestions", "错题集": "morepractise", "关注题集": "favques"}
    chapterExpr = ("CASE e.SourceTable "
                   "WHEN 'commquestions' THEN '公共题库' "
                   "WHEN 'morepractise' THEN '错题集' "
                   "WHEN 'favques' THEN '关注题集' "
                   "ELSE COALESCE(NULLIF(q.chapterName, ''), '未分类') END")
    weightCache = {}
    for k in quesType:
        qTypeName = k[0]
        quota = int(k[1] or 0)
        if quota <= 0:
            continue
        # 先统计该题型各章节的可抽题量, 再按权重分摊名额
        availSql = (f"SELECT {chapterExpr} AS chapterName, COUNT(*) "
                    f"FROM {quotedExamTable} e "
                    "LEFT JOIN questions q ON q.ID = e.SourceID AND e.SourceTable = 'questions' "
                    f"WHERE e.qType = %s GROUP BY {chapterExpr}")
        availRows = execute_sql(cur2, availSql, (qTypeName,))
        availPack = {row[0]: int(row[1] or 0) for row in availRows if row[0]}
        if not availPack:
            continue
        weightPack = {}
        for chapterName in availPack:
            if chapterName not in weightCache:
                weightCache[chapterName] = getEffectiveChapterRatio(StationCN, chapterName, examType, ratioPack)
            weightPack[chapterName] = weightCache[chapterName]
        allocPack = allocateChapterQuota(quota, availPack, weightPack)
        for chapterName, chapterQuota in allocPack.items():
            if chapterQuota <= 0:
                continue
            if chapterName in sourceChapter:
                condSql, condParams = "e.SourceTable = %s", [sourceChapter[chapterName]]
            elif chapterName == "未分类":
                condSql = "(e.SourceTable = 'questions' AND (q.chapterName IS NULL OR q.chapterName = ''))"
                condParams = []
            else:
                condSql, condParams = "q.chapterName = %s", [chapterName]
            sql = (f"INSERT INTO {quotedExamFinalTable}(Question, qOption, qAnswer, qType, qAnalysis, SourceType, SourceTable, SourceID) "
                   f"SELECT e.Question, e.qOption, e.qAnswer, e.qType, e.qAnalysis, e.SourceType, e.SourceTable, e.SourceID "
                   f"FROM {quotedExamTable} e "
                   "LEFT JOIN questions q ON q.ID = e.SourceID AND e.SourceTable = 'questions' "
                   f"WHERE e.qType = %s AND {condSql} ORDER BY e.randomID LIMIT %s")
            execute_sql_and_commit(conn2, cur2, sql, tuple([qTypeName] + condParams + [chapterQuota]))
        sql = f"SELECT MAX(id) from {quotedExamFinalTable}"
        auto_id = execute_sql(cur2, sql)[0][0] or 0
        execute_sql_and_commit(conn2, cur2, f"ALTER TABLE {quotedExamFinalTable} AUTO_INCREMENT = {auto_id + 1}")


def GenerExam(qAffPack, StationCN, userName, examName, examType, quesType, examRandom, flagNewOnly, ratioPack=None, examID=None):
    conn2, cur2 = session()
    stationPart = normalize_identifier_part(StationCN)
    userNamePart = normalize_identifier_part(userName)
    examNamePart = normalize_identifier_part(examName)
    if examType == "exam" and examID is not None:
        examTable = f"exam_{stationPart}_{userNamePart}_{int(examID)}"
        examFinalTable = f"exam_final_{stationPart}_{userNamePart}_{int(examID)}"
    elif examRandom:
        examTable = f"exam_{stationPart}_{userNamePart}_{examNamePart}"
        examFinalTable = f"exam_final_{stationPart}_{userNamePart}_{examNamePart}"
    else:
        examTable = f"exam_{stationPart}_{examNamePart}"
        examFinalTable = f"exam_final_{stationPart}_{examNamePart}"
    quotedExamTable = quote_identifier(examTable)
    quotedExamFinalTable = quote_identifier(examFinalTable)
    flagTableExist = CreateExamTable(examTable, examRandom)
    if not flagTableExist:
        _populateExamCandidatePool(conn2, cur2, quotedExamTable, qAffPack, StationCN, userName, examType, quesType, flagNewOnly, ratioPack)
    CreateExamTable(examFinalTable, examRandom)
    _selectExamFinalRows(conn2, cur2, quotedExamTable, quotedExamFinalTable, StationCN, examType, quesType, ratioPack)
    execute_sql_and_commit(conn2, cur2, f"UPDATE {quotedExamFinalTable} SET userAnswer = ''")
    quesCS = getParam("考题总数", StationCN)
    sql = f"SELECT Count(ID) from {quotedExamFinalTable}"
    quesCount = execute_sql(cur2, sql)[0][0]
    if quesCount == quesCS or (examType == 'training' and quesCount > 0):
        return True, quesCount, examTable, examFinalTable
    else:
        return False, quesCount, examTable, examFinalTable


def normalizeSourceRatios(sources):
    # 统一错题/未学习/普通题库比例, 只用于练习组卷
    raw = sources if isinstance(sources, dict) else {}
    ratios = {}
    for key in ("wrong", "unlearned", "normal"):
        ratios[key] = round(_clamp(_toNumber(raw.get(key), 0), 0, 1), 2)
    total = sum(ratios.values())
    if total <= 0:
        return {"wrong": 0.4, "unlearned": 0.2, "normal": 0.4}
    ratios = {key: round(value / total, 2) for key, value in ratios.items()}
    ratios["normal"] = round(ratios["normal"] + round(1 - sum(ratios.values()), 2), 2)
    return ratios


def distributeSourceCounts(total, sources):
    # 按题源比例分配题量, 使用最大余数法保证合计等于 total
    ratios = normalizeSourceRatios(sources)
    if total <= 0:
        return {"wrong": 0, "unlearned": 0, "normal": 0}
    counts, remainders = {}, []
    for key in ("wrong", "unlearned", "normal"):
        rawValue = total * ratios[key]
        counts[key] = int(rawValue)
        remainders.append((rawValue - counts[key], key))
    left = total - sum(counts.values())
    remainders.sort(key=lambda item: (-item[0], item[1]))
    for _, key in remainders[:left]:
        counts[key] += 1
    return counts


def _rankAdaptiveRows(rows, ratioPack):
    # 根据画像中的章节权重进行排序, 同权重内随机
    pack = ratioPack if isinstance(ratioPack, dict) else {}
    ranked = []
    for row in rows:
        chapterName = _toText(row[5] if len(row) > 5 else "", "未分类")
        weight = _toNumber(pack.get(chapterName), 5)
        ranked.append((weight * random.random(), row))
    ranked.sort(key=lambda item: item[0], reverse=True)
    return [row for _, row in ranked]


def GenerAdaptiveExam(qAffPack, StationCN, userName, examName, quesType, sources, ratioPack=None):
    # 卷前自适应组卷: 按错题/未学习/普通题库比例生成练习卷, 不改动答题与判分流程
    conn2, cur2 = session()
    stationPart = normalize_identifier_part(StationCN)
    userNamePart = normalize_identifier_part(userName)
    examNamePart = normalize_identifier_part(examName)
    examTable = f"exam_{stationPart}_{userNamePart}_{examNamePart}"
    examFinalTable = f"exam_final_{stationPart}_{userNamePart}_{examNamePart}"
    quotedExamTable = quote_identifier(examTable)
    quotedExamFinalTable = quote_identifier(examFinalTable)
    CreateExamTable(examTable, True)
    CreateExamTable(examFinalTable, True)

    sourceRatios = normalizeSourceRatios(sources)
    normalChapters = [each for each in qAffPack if each not in ("错题集", "公共题库", "关注题集")]
    includePublic = "公共题库" in qAffPack
    includeWrong = "错题集" in qAffPack
    includeFav = "关注题集" in qAffPack
    selectedKeys = set()

    def tag_rows(rows, sourceTable):
        return [tuple(row) + (sourceTable,) for row in rows]

    def questionKey(row):
        return (_toText(row[0]), _toText(row[3]))

    def insertRow(row, randomID):
        key = questionKey(row)
        if key in selectedKeys:
            return False
        selectedKeys.add(key)
        sourceTable = _toText(row[8]) if len(row) > 8 else ""
        sourceID = row[7] if len(row) > 7 else 0
        sql = f"INSERT INTO {quotedExamTable}(Question, qOption, qAnswer, qType, qAnalysis, randomID, SourceType, SourceTable, SourceID) VALUES(%s, %s, %s, %s, %s, %s, %s, %s, %s)"
        execute_sql_and_commit(conn2, cur2, sql, (row[0], row[1], row[2], row[3], row[4], randomID, row[6], sourceTable, sourceID))
        sql = f"INSERT INTO {quotedExamFinalTable}(Question, qOption, qAnswer, qType, qAnalysis, SourceType, SourceTable, SourceID) VALUES(%s, %s, %s, %s, %s, %s, %s, %s)"
        execute_sql_and_commit(conn2, cur2, sql, (row[0], row[1], row[2], row[3], row[4], row[6], sourceTable, sourceID))
        return True

    insertIndex = 0
    for item in quesType:
        qType = item[0]
        total = int(item[1])
        if total <= 0:
            continue
        quota = distributeSourceCounts(total, sourceRatios)
        pools = {"wrong": [], "unlearned": [], "normal": []}

        if includeWrong:
            sql = ("SELECT Question, qOption, qAnswer, qType, qAnalysis, %s, SourceType, ID "
                   "from morepractise where qType = %s and userName = %s order by WrongTime DESC")
            rows = execute_sql(cur2, sql, ("错题集", qType, userName))
            pools["wrong"].extend(tag_rows(_rankAdaptiveRows(rows, ratioPack), "morepractise"))

        sql = ("SELECT Question, qOption, qAnswer, qType, qAnalysis, chapterName, SourceType, ID from questions "
               "where (ID not in (SELECT cid from studyinfo where questable = 'questions' and userName = %s) "
               "and StationCN = %s and qType = %s and auditStatus = '已审核') and ")
        params = [userName, StationCN, qType]
        if normalChapters:
            sql += "(" + " or ".join(["chapterName = %s"] * len(normalChapters)) + ")"
            params.extend(normalChapters)
        else:
            sql += "1 = 0"
        rows = execute_sql(cur2, sql, tuple(params))
        pools["unlearned"].extend(tag_rows(_rankAdaptiveRows(rows, ratioPack), "questions"))

        sql = ("SELECT Question, qOption, qAnswer, qType, qAnalysis, chapterName, SourceType, ID from questions "
               "where (StationCN = %s and qType = %s and auditStatus = '已审核') and ")
        params = [StationCN, qType]
        if normalChapters:
            sql += "(" + " or ".join(["chapterName = %s"] * len(normalChapters)) + ")"
            params.extend(normalChapters)
        else:
            sql += "1 = 0"
        rows = execute_sql(cur2, sql, tuple(params))
        pools["normal"].extend(tag_rows(_rankAdaptiveRows(rows, ratioPack), "questions"))

        if includePublic:
            sql = ("SELECT Question, qOption, qAnswer, qType, qAnalysis, %s, SourceType, ID from commquestions "
                   "where ID not in (SELECT cid from studyinfo where questable = 'commquestions' and userName = %s) "
                   "and qType = %s and auditStatus = '已审核' order by ID")
            rows = execute_sql(cur2, sql, ("公共题库", userName, qType))
            pools["unlearned"].extend(tag_rows(_rankAdaptiveRows(rows, ratioPack), "commquestions"))
            sql = ("SELECT Question, qOption, qAnswer, qType, qAnalysis, %s, SourceType, ID from commquestions "
                   "where qType = %s and auditStatus = '已审核' order by ID")
            rows = execute_sql(cur2, sql, ("公共题库", qType))
            pools["normal"].extend(tag_rows(_rankAdaptiveRows(rows, ratioPack), "commquestions"))

        if includeFav:
            sql = ("SELECT Question, qOption, qAnswer, qType, qAnalysis, %s, SourceType, ID "
                   "from favques where qType = %s and userName = %s order by ID")
            rows = execute_sql(cur2, sql, ("关注题集", qType, userName))
            pools["normal"].extend(tag_rows(_rankAdaptiveRows(rows, ratioPack), "favques"))

        chosen = []
        for sourceName in ("wrong", "unlearned", "normal"):
            for row in pools[sourceName][:quota[sourceName]]:
                if questionKey(row) not in {(questionKey(item)) for item in chosen}:
                    chosen.append(row)
        selectedCount = len(chosen)
        if selectedCount < total:
            for sourceName in ("normal", "unlearned", "wrong"):
                for row in pools[sourceName]:
                    if len(chosen) >= total:
                        break
                    if questionKey(row) not in {(questionKey(item)) for item in chosen}:
                        chosen.append(row)

        for row in chosen:
            insertIndex += 1
            insertRow(row, insertIndex)

    execute_sql_and_commit(conn2, cur2, f"UPDATE {quotedExamFinalTable} SET userAnswer = ''")
    sql = f"SELECT Count(ID) from {quotedExamFinalTable}"
    quesCount = execute_sql(cur2, sql)[0][0]
    if quesCount > 0:
        return True, quesCount, examTable, examFinalTable
    return False, quesCount, examTable, examFinalTable


def updateActionUser(activeUser, actionUser, loginTime):
    conn2, cur2 = session()
    sql = "UPDATE users SET actionUser = %s, activeTime_session = %s where userName = %s"
    params = (actionUser, int(time.time()) - loginTime, activeUser)
    execute_sql_and_commit(conn2, cur2, sql, params)


def updatePyFileinfo():
    conn2, cur2 = session()
    for root, _dirs, files in os.walk(ROOT):
        # 当遍历到根目录时
        if Path(root) == ROOT:
            for file in files:
                # 判断文件后缀是否为.py且文件名不以"test-"开头
                if os.path.splitext(file)[1].lower() == '.py' and not os.path.splitext(file)[0].lower().startswith("test-"):
                    # 获取文件的完整路径
                    pathIn = os.path.join(root, file)
                    # 获取文件名（不含后缀）
                    pyFile = os.path.splitext(file)[0]
                    # 获取文件的最后修改时间（时间戳）
                    file_mtime = int(os.path.getmtime(pathIn))
                    # 构造SQL查询语句，从verinfo表中查询当前文件的信息
                    sql = "SELECT ID, pyLM from verinfo where pyFile = %s"
                    # 执行SQL查询语句
                    rows = execute_sql(cur2, sql, (pyFile,))
                    # 如果查询结果为空，表示该文件在verinfo表中没有记录
                    if not rows:
                        # 构造SQL插入语句，将文件信息插入到verinfo表中
                        sql = "INSERT INTO verinfo(pyFile, pyLM, pyMC) VALUES(%s, %s, 1)"
                        # 执行SQL插入语句并提交事务
                        execute_sql_and_commit(conn2, cur2, sql, (pyFile, int(time.time())))
                    # 如果查询结果不为空，但文件的最后修改时间与verinfo表中记录的时间不一致
                    elif rows[0][1] != file_mtime:
                        # 构造SQL更新语句，更新verinfo表中该文件的信息
                        sql = "UPDATE verinfo SET pyLM = %s, pyMC = pyMC + 1 where pyFile = %s"
                        # 执行SQL更新语句并提交事务
                        execute_sql_and_commit(conn2, cur2, sql, (file_mtime, pyFile))


logging.basicConfig(level=logging.ERROR, format='%(asctime)s - %(levelname)s - %(message)s')
