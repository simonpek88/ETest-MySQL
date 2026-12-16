# coding utf-8
import base64
import hmac
import json
import logging
import os
import random
import re
import time
from hashlib import md5, sha256
from pathlib import Path

from Crypto import Random
from Crypto.Cipher import AES

from app.db import session
from app.paths import ROOT, SALT_FILE
from app.services.ai_http import make_openai_client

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


def pad(data):
    # 计算需要填充的字节数
    length = 16 - (len(data) % 16)

    # 将数据编码为utf-8格式
    # 并将填充字符（长度为length）重复length次后编码为utf-8格式
    # 最后将编码后的数据和填充数据拼接返回
    return data.encode(encoding="utf-8") + (chr(length) * length).encode(encoding="utf-8")


def unpad(data):
    # 判断data的最后一个元素是否为整数
    # 如果是整数，则直接作为填充长度
    # 如果不是整数，则通过ord函数获取其ASCII码值作为填充长度
    return data[:-(data[-1] if type(data[-1]) == int else ord(data[-1]))]


def bytes_to_key(data, salt, output=48):
    # 将输入数据编码为utf-8格式
    data = data.encode(encoding="utf-8")
    # 断言盐的长度为8
    assert len(salt) == 8, len(salt)
    # 将盐附加到数据后面
    data += salt
    # 使用MD5算法对数据进行哈希处理，并获取哈希值的二进制表示
    key = md5(data).digest()
    final_key = key
    # 当生成的密钥长度小于指定输出长度时，继续生成密钥
    while len(final_key) < output:
        # 使用MD5算法对密钥和数据再次进行哈希处理，并获取哈希值的二进制表示
        key = md5(key + data).digest()
        # 将新生成的密钥附加到最终密钥后面
        final_key += key

    # 返回指定长度的最终密钥
    return final_key[:output]


def encrypt(message, passphrase):
    # 生成一个随机的8个字节的盐
    salt = Random.new().read(8)

    # 使用bytes_to_key函数生成密钥和IV
    key_iv = bytes_to_key(passphrase, salt, 32 + 16)

    # 分离密钥和IV
    key = key_iv[:32]
    iv = key_iv[32:]

    # 创建一个AES对象，使用CBC模式
    aes = AES.new(key, AES.MODE_CBC, iv)

    # 对消息进行加密，并在加密前添加"Salted__"前缀和盐
    # 加密后，使用base64编码返回结果
    return base64.b64encode(b"Salted__" + salt + aes.encrypt(pad(message)))


def decrypt(encrypted, passphrase):
    # 对加密数据进行base64解码
    encrypted = base64.b64decode(encrypted)

    # 判断加密数据前8个字节是否为"Salted__"
    assert encrypted[0:8] == b"Salted__"

    # 提取盐值，盐值位于"Salted__"之后，长度为8个字节
    salt = encrypted[8:16]

    # 使用bytes_to_key函数生成密钥和IV
    key_iv = bytes_to_key(passphrase, salt, 32 + 16)

    # 分离密钥和IV
    key = key_iv[:32]
    iv = key_iv[32:]

    # 创建一个AES对象，使用CBC模式
    aes = AES.new(key, AES.MODE_CBC, iv)

    # 对加密数据进行解密，并去除前16个字节（包括"Salted__"和盐值）
    # 然后对解密后的数据进行去填充处理
    return unpad(aes.decrypt(encrypted[16:]))


def getEncryptKeys(keyname):
    # 从本地 .key.salt 读取主密钥
    _, cur2 = session()
    key = _read_master_key()

    # 构建SQL查询语句，用于查询指定键名的加密数据
    sql = "SELECT aikey FROM aikeys WHERE keyname = %s"
    # 执行SQL查询并获取结果中的第一个值作为加密数据
    encrypt_data = execute_sql(cur2, sql, (keyname,))[0][0]

    # 使用密钥对加密数据进行解密
    #encrypt_data = encrypt(data, key).decode("utf-8")
    decrypt_data = decrypt(encrypt_data, key).decode("utf-8")

    # 返回解密后的数据
    return decrypt_data


# noinspection GrazieInspection
def getUserEDKeys(userStr, edType):
    # 初始化加密后的字符串为空
    strED = ""
    # 从本地 .key.salt 读取主密钥
    key = _read_master_key()
    # 判断加密类型是否为"enc"（加密）
    if edType == "enc":
        # 对用户输入字符串进行加密，并将加密后的字符串解码为UTF-8格式
        strED = encrypt(userStr, key).decode("utf-8")
    # 判断加密类型是否为"dec"（解密）
    elif edType == "dec":
        # 对用户输入字符串进行解密，并将解密后的字符串解码为UTF-8格式
        strED = decrypt(userStr, key).decode("utf-8")

    # 返回加密或解密后的字符串
    return strED


def gen_jwt():
    # 和风天气(QWeather) JWT 鉴权: 以 hf_jwt_id 作为 sub, 使用 hf_jwt_key 进行 HS256 签名
    jwt_id = getEncryptKeys("hf_jwt_id")
    jwt_key = getEncryptKeys("hf_jwt_key")
    now = int(time.time())
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {"sub": jwt_id, "iat": now, "exp": now + 1800}

    def b64url(data):
        return base64.urlsafe_b64encode(data).rstrip(b"=")

    signing_input = (
        b64url(json.dumps(header, separators=(",", ":"), sort_keys=True).encode("utf-8"))
        + b"."
        + b64url(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    )
    signature = hmac.new(jwt_key.encode("utf-8"), signing_input, sha256).digest()
    return (signing_input + b"." + b64url(signature)).decode("utf-8")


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


def tongyi_AI_GenerQues(reference, quesType, quesCount, useModel='qwen-max', thinking=False):
    # 通义千问 AI 出题模块
    # 可选模型: qwen-max(默认)、qwen-turbo 等; thinking=True 启用思考模式(如 qwen3 系列)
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


def tongyi_AI_fib(ques, ques2, useModel='qwen-max'):
    # 通义千问 填空题答案评判模块
    try:
        aikey = getEncryptKeys("tyqw")
        prompt = "我给你一行话，请根据我给你的参考资料判断提供的答案替换参考资料中括号内的内容后是否正确，不做推导过程，只输出正确还是错误，格式如下:<参考资料>:\n\n<答案>:\n\n"
        client = make_openai_client(api_key=aikey, base_url="https://dashscope.aliyuncs.com/compatible-mode/v1")
        completion = client.chat.completions.create(
            model=useModel,
            messages=[
                {
                    "role": "user",
                    "content": f"{prompt}\n<参考资料>:\n\n{ques2}\n\n<答案>:\n\n{ques}"
                }
            ]
        )
        return completion.choices[0].message.content
    except Exception as e:
        logging.error(f"An error occurred while judging fill-in-the-blank with Tongyi Qianwen AI: {e}")
        return ""


def kimi_AI_GenerQues(reference, quesType, quesCount, useModel='kimi-k3.1-pro'):
    # Kimi(月之暗面) AI 出题模块
    # 可选模型: kimi-k3.1-pro(默认)、kimi-k3 等
    try:
        aikey = getEncryptKeys("kimi")
        prompt = build_gener_prompt(quesType, quesCount)
        client = make_openai_client(api_key=aikey, base_url="https://api.moonshot.cn/v1")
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
            stream=False
        )

        return response.choices[0].message.content
    except Exception as e:
        logging.error(f"An error occurred while generating questions with Kimi AI: {e}")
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
        conn.commit()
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
def GenerExam(qAffPack, StationCN, userName, examName, examType, quesType, examRandom, flagNewOnly, ratioPack=None):
    conn2, cur2 = session()
    stationPart = normalize_identifier_part(StationCN)
    userNamePart = normalize_identifier_part(userName)
    examNamePart = normalize_identifier_part(examName)
    if examRandom:
        examTable = f"exam_{stationPart}_{userNamePart}_{examNamePart}"
        examFinalTable = f"exam_final_{stationPart}_{userNamePart}_{examNamePart}"
    else:
        examTable = f"exam_{stationPart}_{examNamePart}"
        examFinalTable = f"exam_final_{stationPart}_{examNamePart}"
    quotedExamTable = quote_identifier(examTable)
    quotedExamFinalTable = quote_identifier(examFinalTable)
    flagTableExist = CreateExamTable(examTable, examRandom)
    if not flagTableExist:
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
    CreateExamTable(examFinalTable, examRandom)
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
    for root, dirs, files in os.walk(ROOT):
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
