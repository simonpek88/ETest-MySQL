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

import requests
from Crypto import Random
from Crypto.Cipher import AES
from openai import OpenAI

from app.db import session
from app.paths import ROOT, SALT_FILE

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


def generContent(ques, option, quesType):
    optionStr, content = "", ""
    for each in option:
        optionStr = optionStr + each + " "
    optionStr = optionStr.strip()
    if quesType == "单选题" or quesType == "多选题":
        content = f"\n下面是考试题目:\n<题目>:{ques}\n<题型>:{quesType}\n<选项>:{optionStr}"
    else:
        content = f"\n下面是考试题目:\n<题目>:{ques}\n<题型>:{quesType}"

    return content


def deepseek_AI(ques, option, quesType, useModel='deepseek-flash', thinking=False):
    # 可选模型: deepseek-flash(V4.1 Flash, 默认)、deepseek-v4-pro; thinking=True 启用思考模式(原 R1)
    try:
        aikey = getEncryptKeys("deepseek")
        contentStr = generContent(ques, option, quesType)
        if contentStr:
            client = OpenAI(api_key=aikey, base_url="https://api.deepseek.com")
            response = client.chat.completions.create(
                model=useModel,
                messages=[
                    {
                        "role": "system",
                        "content": "你是一个专家，我会给你<题目>和<题型>和<选项>，请依据你的行业知识和给定的选项，选择正确的答案，并给出解题推导过程。要求：\n1. 给出每个选项的对错, 判断题和填空题直接给出答案和解析过程\n2. 生成内容应清晰、精确、详尽并易于理解\n3. 输出如果有国家标准或行业规范需要提供来源出处, 若能检索到具体出处, 需要精确到是第几条, 并引用\n4. 不输出原题, 但要输出选项, 并给出每个选项的解析过程\n5. 解析内容每行不要超过40个字, 但是可以多行\n6. 着重显示正确的答案并给出一个详尽的小结"
                    },
                    {
                        "role": "user",
                        "content": f"{contentStr}"
                    },
                ],
                stream=False,
                extra_body={
                    "thinking": {"type": "enabled" if thinking else "disabled"},
                    "reasoning_effort": "high" if thinking else "none"
                }
            )
            return response.choices[0].message.content
        else:
            return ""
    except Exception as e:
        logging.error(f"An error occurred while calling Deepseek AI: {e}")
        return ""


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
        "填空题": "填空题不要输出选项。",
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
        client = OpenAI(api_key=aikey, base_url="https://api.deepseek.com")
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


def get_deepseek_balance():
    aikey = getEncryptKeys("deepseek")
    url = "https://api.deepseek.com/user/balance"

    payload={}
    headers = {
    'Accept': 'application/json',
    'Authorization': f'Bearer {aikey}'
    }

    response = requests.request("GET", url, headers=headers, data=payload)

    info = response.json()
    if info['is_available']:
        print("账户: 有效")
    else:
        print("账户: 无效")
    temp = info['balance_infos'][0]
    print(f"余额: {temp['total_balance']} {temp['currency']}")


def tongyi_AI(ques, option, quesType, useModel='qwen-max', thinking=False):
    # 通义千问 AI 解析模块
    # 可选模型: qwen-max(默认)、qwen-turbo 等; thinking=True 启用思考模式(如 qwen3 系列)
    try:
        aikey = getEncryptKeys("tyqw")
        contentStr = generContent(ques, option, quesType)
        if contentStr:
            client = OpenAI(api_key=aikey, base_url="https://dashscope.aliyuncs.com/compatible-mode/v1")
            response = client.chat.completions.create(
                model=useModel,
                messages=[
                    {
                        "role": "system",
                        "content": "你是一个专家，我会给你<题目>和<题型>和<选项>，请依据你的行业知识和给定的选项，选择正确的答案，并给出解题推导过程。要求：\n1. 给出每个选项的对错, 判断题和填空题直接给出答案和解析过程\n2. 生成内容应清晰、精确、详尽并易于理解\n3. 输出如果有国家标准或行业规范需要提供来源出处, 若能检索到具体出处, 需要精确到是第几条, 并引用\n4. 不输出原题, 但要输出选项, 并给出每个选项的解析过程\n5. 解析内容每行不要超过40个字, 但是可以多行\n6. 着重显示正确的答案并给出一个详尽的小结"
                    },
                    {
                        "role": "user",
                        "content": f"{contentStr}"
                    },
                ],
                stream=False,
                extra_body={"enable_thinking": thinking}
            )
            return response.choices[0].message.content
        else:
            return ""
    except Exception as e:
        logging.error(f"An error occurred while calling Tongyi Qianwen AI: {e}")
        return ""


def tongyi_AI_GenerQues(reference, quesType, quesCount, useModel='qwen-max', thinking=False):
    # 通义千问 AI 出题模块
    # 可选模型: qwen-max(默认)、qwen-turbo 等; thinking=True 启用思考模式(如 qwen3 系列)
    try:
        aikey = getEncryptKeys("tyqw")
        prompt = build_gener_prompt(quesType, quesCount)
        client = OpenAI(api_key=aikey, base_url="https://dashscope.aliyuncs.com/compatible-mode/v1")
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
        client = OpenAI(api_key=aikey, base_url="https://dashscope.aliyuncs.com/compatible-mode/v1")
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


def kimi_AI(ques, option, quesType, useModel='kimi-k3.1-pro'):
    # Kimi(月之暗面) AI 解析模块
    # 可选模型: kimi-k3.1-pro(默认)、kimi-k3 等
    try:
        aikey = getEncryptKeys("kimi")
        contentStr = generContent(ques, option, quesType)
        if contentStr:
            client = OpenAI(api_key=aikey, base_url="https://api.moonshot.cn/v1")
            response = client.chat.completions.create(
                model=useModel,
                messages=[
                    {
                        "role": "system",
                        "content": "你是一个专家，我会给你<题目>和<题型>和<选项>，请依据你的行业知识和给定的选项，选择正确的答案，并给出解题推导过程。要求：\n1. 给出每个选项的对错, 判断题和填空题直接给出答案和解析过程\n2. 生成内容应清晰、精确、详尽并易于理解\n3. 输出如果有国家标准或行业规范需要提供来源出处, 若能检索到具体出处, 需要精确到是第几条, 并引用\n4. 不输出原题, 但要输出选项, 并给出每个选项的解析过程\n5. 解析内容每行不要超过40个字, 但是可以多行\n6. 着重显示正确的答案并给出一个详尽的小结"
                    },
                    {
                        "role": "user",
                        "content": f"{contentStr}"
                    },
                ],
                stream=False
            )
            return response.choices[0].message.content
        else:
            return ""
    except Exception as e:
        logging.error(f"An error occurred while calling Kimi AI: {e}")
        return ""


def kimi_AI_GenerQues(reference, quesType, quesCount, useModel='kimi-k3.1-pro'):
    # Kimi(月之暗面) AI 出题模块
    # 可选模型: kimi-k3.1-pro(默认)、kimi-k3 等
    try:
        aikey = getEncryptKeys("kimi")
        prompt = build_gener_prompt(quesType, quesCount)
        client = OpenAI(api_key=aikey, base_url="https://api.moonshot.cn/v1")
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


def fibJudge_AI(ques, stdAnswer, userAnswer, AIModelName="通义千问"):
    # 填空题答案整体判断模块: 依据挖空题干+标准答案+用户答案, 从整句语义判断对错, 返回 Markdown 格式的判断结果与思路
    # AIModelName 可选: 通义千问(默认) / Kimi / DeepSeek
    try:
        modelConf = {
            "通义千问": {"key": "tyqw", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen-max"},
            "Kimi": {"key": "kimi", "base_url": "https://api.moonshot.cn/v1", "model": "kimi-k3.1-pro"},
            "DeepSeek": {"key": "deepseek", "base_url": "https://api.deepseek.com", "model": "deepseek-flash"},
        }
        conf = modelConf.get(AIModelName)
        if not conf:
            return ""
        aikey = getEncryptKeys(conf["key"])
        prompt = ("你是一名填空题批改专家。我会依次提供以下内容：\n"
                  "<挖空题干>: 包含一个或多个空格()的题目原文\n"
                  "<标准答案>: 每个空的正确答案，多个空用英文分号;分隔，按顺序一一对应\n"
                  "<用户答案>: 用户填写的答案，多个空用英文分号;分隔，按顺序一一对应\n\n"
                  "请按以下要求判断：\n"
                  "1. 将用户答案依次填入题干空格中，从整句语义上判断用户答案是否正确\n"
                  "2. 不要逐字比较，重点判断语义是否等价、是否准确表达了标准答案的含义(允许同义词、等价表述、单位换算等)\n"
                  "3. 输出必须使用 Markdown 格式，并包含两部分：\n"
                  "   - **判断结果**：明确给出「正确」或「错误」\n"
                  "   - **判断思路**：逐个空简要说明对错及判断依据")
        content = f"<挖空题干>:\n{ques}\n\n<标准答案>:\n{stdAnswer}\n\n<用户答案>:\n{userAnswer}"
        client = OpenAI(api_key=aikey, base_url=conf["base_url"])
        response = client.chat.completions.create(
            model=conf["model"],
            messages=[
                {"role": "system", "content": prompt},
                {"role": "user", "content": content},
            ],
            stream=False
        )
        return response.choices[0].message.content
    except Exception as e:
        logging.error(f"An error occurred while judging fill-in-the-blank with {AIModelName}: {e}")
        return f"【错误】{AIModelName} 判断失败: {e}"


def shortAnswerJudge_AI(ques, refAnswer, userAnswer, AIModelName="通义千问"):
    # 简答题答案判断模块: 依据题目+参考答案要点+用户回答, 判断是否正确及关键点覆盖情况, 返回 Markdown 格式
    # AIModelName 可选: 通义千问(默认) / Kimi / DeepSeek
    try:
        modelConf = {
            "通义千问": {"key": "tyqw", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen-max"},
            "Kimi": {"key": "kimi", "base_url": "https://api.moonshot.cn/v1", "model": "kimi-k3.1-pro"},
            "DeepSeek": {"key": "deepseek", "base_url": "https://api.deepseek.com", "model": "deepseek-flash"},
        }
        conf = modelConf.get(AIModelName)
        if not conf:
            return ""
        aikey = getEncryptKeys(conf["key"])
        prompt = ("你是一名简答题批改专家。我会依次提供以下内容：\n"
                  "<题目>: 简答题题干\n"
                  "<参考答案>: 标准答案及关键要点\n"
                  "<用户回答>: 用户的实际回答\n\n"
                  "请按以下要求评判：\n"
                  "1. 从整体语义上判断用户回答是否正确，是否准确覆盖了参考答案的关键要点\n"
                  "2. 不要逐字比较，允许等价表述、同义替换\n"
                  "3. 逐条核对关键要点，说明每条是否被覆盖\n"
                  "4. 输出必须使用 Markdown 格式，并包含：\n"
                  "   - **判断结果**：正确 / 部分正确 / 错误\n"
                  "   - **关键点覆盖情况**：逐条列出关键点及其覆盖情况(已覆盖/部分覆盖/未覆盖)\n"
                  "   - **判断过程**：简要说明整体评判理由")
        content = f"<题目>:\n{ques}\n\n<参考答案>:\n{refAnswer}\n\n<用户回答>:\n{userAnswer}"
        client = OpenAI(api_key=aikey, base_url=conf["base_url"])
        response = client.chat.completions.create(
            model=conf["model"],
            messages=[
                {"role": "system", "content": prompt},
                {"role": "user", "content": content},
            ],
            stream=False
        )
        return response.choices[0].message.content
    except Exception as e:
        logging.error(f"An error occurred while judging short answer with {AIModelName}: {e}")
        return f"【错误】{AIModelName} 判断失败: {e}"


def examEvaluate_AI(examText, AIModelName="通义千问"):
    # 考试评测模块: 接收整份考卷(含每题系统判题结果), 返回 Markdown 格式的强项/弱项/加强建议
    # AIModelName 可选: 通义千问(默认) / Kimi / DeepSeek
    try:
        modelConf = {
            "通义千问": {"key": "tyqw", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen-max"},
            "Kimi": {"key": "kimi", "base_url": "https://api.moonshot.cn/v1", "model": "kimi-k3.1-pro"},
            "DeepSeek": {"key": "deepseek", "base_url": "https://api.deepseek.com", "model": "deepseek-flash"},
        }
        conf = modelConf.get(AIModelName)
        if not conf:
            return ""
        aikey = getEncryptKeys(conf["key"])
        prompt = ("你是一名有经验的考试辅导老师。我会提供一份完整考卷：题型、题干、选项、标准答案、用户答案、系统已按 qAnswer 判定的正确性，以及已有解析。\n"
                  "说明：选择题 qAnswer/userAnswer 中的 0-3 对应选项 A-D，判断题 0 表示错误、1 表示正确；「系统判定」已经按 qAnswer 得出，请以此为准。\n\n"
                  "请写一段自然、具体、像老师当面反馈的评测，不要套模板，不要用「一、二、三」这类机械编号，也不要把每一节都堆成清单。\n"
                  "内容要求：\n"
                  "- 先用一小段说明整体情况和推断依据：答对/答错了哪些题，从这些题能看出什么\n"
                  "- 再讲强项：哪些知识点或题型掌握得不错，用具体题号或题干关键词支撑\n"
                  "- 再讲弱项：哪些知识点或题型明显薄弱，用具体错题支撑\n"
                  "- 最后给出可操作的加强建议和易错提醒，并自然收束一个总体评价\n\n"
                  "表达要求：\n"
                  "- 像给学员的评语，语气平实、有针对性，避免空泛套话和夸张措辞\n"
                  "- 每个判断都要能在给定数据里找到依据，不臆造题目中未出现的知识点\n"
                  "- 输出 Markdown，但不要用 # 或 ## 大标题；可以用加粗短语或三级标题（###）分隔小节，段落之间空行\n"
                  "- 每个小节 2-4 句，重点信息用加粗标出")
        client = OpenAI(api_key=aikey, base_url=conf["base_url"])
        response = client.chat.completions.create(
            model=conf["model"],
            messages=[
                {"role": "system", "content": prompt},
                {"role": "user", "content": examText},
            ],
            stream=False
        )
        return response.choices[0].message.content
    except Exception as e:
        logging.error(f"An error occurred while evaluating exam with {AIModelName}: {e}")
        return f"【错误】{AIModelName} 评测失败: {e}"


def wrongBookEvaluate_AI(wrongBookText, AIModelName="通义千问"):
    # 错题集分析模块: 接收当前用户的章节统计与重点错题明细, 返回 Markdown 格式的薄弱章节与复习建议
    # AIModelName 可选: 通义千问(默认) / Kimi / DeepSeek
    try:
        modelConf = {
            "通义千问": {"key": "tyqw", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen-max"},
            "Kimi": {"key": "kimi", "base_url": "https://api.moonshot.cn/v1", "model": "kimi-k3.1-pro"},
            "DeepSeek": {"key": "deepseek", "base_url": "https://api.deepseek.com", "model": "deepseek-flash"},
        }
        conf = modelConf.get(AIModelName)
        if not conf:
            return ""
        aikey = getEncryptKeys(conf["key"])
        prompt = ("你是一名有经验的培训辅导老师。我会提供某位学员的错题集汇总：章节统计（错题数、错误频次合计、平均错误频次、最高错误频次、高频错题数）和重点错题明细（章节、题型、题干、标准答案、用户答案、错误频次、已有解析）。\n"
                  "说明：错误频次是该题累计未清除的错误次数，数值越高表示越顽固；这些数据只属于当前用户，不要与其他学员比较。选择题答案中的 0-3 对应选项 A-D，判断题 0 表示错误、1 表示正确，明细里同时给出了可读形式。\n\n"
                  "请写一段自然、具体、像老师当面反馈的分析，不要套模板，不要用「一、二、三」这类机械编号，也不要把每一节都堆成清单。\n"
                  "内容要求：\n"
                  "- 先用一小段说明整体薄弱情况，并以章节统计和错误频次作为依据\n"
                  "- 再讲最需要优先处理的章节：按错误频次合计、最高错误频次和高频错题数综合判断，用具体章节和题目关键词支撑\n"
                  "- 再讲高频错题：点出错误频次最高的几道题，结合答案或解析说明可能的误区\n"
                  "- 最后给出可操作的复习顺序和练习建议，并自然收束一个总体评价\n\n"
                  "表达要求：\n"
                  "- 语气平实、有针对性，避免空泛套话和夸张措辞\n"
                  "- 每个判断都要能在给定数据里找到依据，不臆造题目中未出现的知识点\n"
                  "- 输出 Markdown，但不要用 # 或 ## 大标题；可以用加粗短语或三级标题（###）分隔小节，段落之间空行\n"
                  "- 每个小节 2-4 句，重点信息用加粗标出")
        client = OpenAI(api_key=aikey, base_url=conf["base_url"])
        response = client.chat.completions.create(
            model=conf["model"],
            messages=[
                {"role": "system", "content": prompt},
                {"role": "user", "content": wrongBookText},
            ],
            stream=False
        )
        return response.choices[0].message.content
    except Exception as e:
        logging.error(f"An error occurred while analyzing wrong book with {AIModelName}: {e}")
        return f"【错误】{AIModelName} 错题集分析失败: {e}"


ABILITY_PROFILE_SCHEMA_VERSION = "ability-profile-v1"


def ensureUserAbilityProfileTable():
    # 用户能力画像: 每个 userName 仅保留一条最新画像
    conn2, cur2 = session()
    sql = """CREATE TABLE IF NOT EXISTS user_ability_profile (
                ID INT NOT NULL AUTO_INCREMENT,
                userName INT NOT NULL,
                userCName TINYTEXT,
                StationCN TINYTEXT,
                overallLevel VARCHAR(32),
                overallScore DECIMAL(5,2),
                summary TEXT,
                analysisJson LONGTEXT,
                reportMarkdown LONGTEXT,
                updatedAt DATETIME NOT NULL,
                PRIMARY KEY (ID),
                UNIQUE KEY uk_user_ability_profile_userName (userName)
             ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"""
    execute_sql_and_commit(conn2, cur2, sql)


def extractJsonObject(text):
    content = "" if text is None else str(text).strip()
    if content.startswith("```"):
        lines = content.splitlines()
        if lines and lines[0].strip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        content = "\n".join(lines).strip()
    start = content.find("{")
    end = content.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("A.I. 返回内容中未找到 JSON 对象")
    return json.loads(content[start:end + 1])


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


def _nameInSource(name, sourceText):
    source = re.sub(r"\s+", "", str(sourceText or ""))
    if not source:
        return True
    item = re.sub(r"\s+", "", str(name or ""))
    return bool(item) and item in source


def _toNumber(value, default=0):
    try:
        if value is None or str(value).strip() == "":
            return float(default)
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _clamp(value, minValue, maxValue):
    return min(max(value, minValue), maxValue)


def _normalizeInsightItems(rawItems, withScore=False, sourceText=""):
    result = []
    if not isinstance(rawItems, list):
        return result
    for raw in rawItems:
        if not isinstance(raw, dict):
            continue
        name = _toText(raw.get("name"))
        if not name or not _nameInSource(name, sourceText):
            continue
        item = {
            "name": name,
            "evidence": _toText(raw.get("evidence")),
            "suggestion": _toText(raw.get("suggestion")),
        }
        if withScore:
            item["level"] = _normalizeEnum(
                raw.get("level"), ("薄弱", "一般", "需加强", "未评估"), "未评估", "能力等级"
            )
            item["score"] = round(_clamp(_toNumber(raw.get("score"), 0), 0, 100), 1)
        result.append(item)
    return result[:10]


def _normalizeScopeItems(rawItems, sourceText=""):
    result = []
    if not isinstance(rawItems, list):
        return result
    for raw in rawItems:
        if isinstance(raw, str):
            raw = {"name": raw}
        if not isinstance(raw, dict):
            continue
        name = _toText(raw.get("name"))
        if not name or not _nameInSource(name, sourceText):
            continue
        result.append({
            "name": name,
            "weight": int(_clamp(_toNumber(raw.get("weight"), 5), 1, 10)),
            "priority": int(_clamp(_toNumber(raw.get("priority"), 3), 1, 10)),
            "reason": _toText(raw.get("reason"), "根据错题频次和错误表现建议重点练习"),
        })
    return result[:10]


def normalizeAbilityProfile(rawProfile, userName, userCName, stationCN, sourceText=""):
    # 将 A.I. 返回的 JSON 规范化为画像表稳定结构
    raw = rawProfile if isinstance(rawProfile, dict) else {}
    trainingScope = raw.get("trainingScope") if isinstance(raw.get("trainingScope"), dict) else {}
    rawSources = trainingScope.get("sources") if isinstance(trainingScope.get("sources"), dict) else {}

    sources = {}
    for key in ("wrong", "unlearned", "normal"):
        value = _clamp(_toNumber(rawSources.get(key), 0), 0, 1)
        sources[key] = round(value, 2)
    sourceTotal = sum(sources.values())
    if sourceTotal <= 0:
        sources = {"wrong": 0.4, "unlearned": 0.2, "normal": 0.4}
    else:
        sources = {key: round(value / sourceTotal, 2) for key, value in sources.items()}
        sources["normal"] = round(sources["normal"] + round(1 - sum(sources.values()), 2), 2)

    profile = {
        "schemaVersion": ABILITY_PROFILE_SCHEMA_VERSION,
        "userName": userName,
        "userCName": _toText(userCName),
        "StationCN": _toText(stationCN),
        "modelName": _toText(raw.get("_model") or raw.get("modelName")),
        "overallLevel": _normalizeEnum(
            raw.get("overallLevel"), ("优秀", "良好", "合格", "需加强"), "未评估", "综合等级"
        ),
        "overallScore": round(_clamp(_toNumber(raw.get("overallScore"), 0), 0, 100), 1),
        "summary": _toText(raw.get("summary"), "暂无总体评价。"),
        "strengths": _normalizeInsightItems(raw.get("strengths"), sourceText=sourceText),
        "weakPoints": _normalizeInsightItems(raw.get("weakPoints"), withScore=True, sourceText=sourceText),
        "trainingScope": {
            "chapters": _normalizeScopeItems(trainingScope.get("chapters"), sourceText),
            "questionTypes": _normalizeScopeItems(trainingScope.get("questionTypes"), sourceText),
            "sources": sources,
            "suggestedCount": int(_clamp(_toNumber(trainingScope.get("suggestedCount"), 20), 1, 100)),
        },
    }

    if not profile["trainingScope"]["chapters"]:
        for weak in profile["weakPoints"]:
            name = _toText(weak.get("name"))
            if name and _nameInSource(name, sourceText):
                profile["trainingScope"]["chapters"].append({
                    "name": name,
                    "weight": 8,
                    "priority": 1,
                    "reason": "错题频次较高，建议重点巩固",
                })

    if not profile["trainingScope"]["questionTypes"]:
        fallbackTypes = []
        for line in re.findall(r"题型分布[:：]\s*([^\n]+)", sourceText):
            for token in re.split(r"[、,，;；]", line):
                name = re.sub(r"\d+\s*题\s*$", "", token.strip()).strip()
                if name and name not in fallbackTypes:
                    fallbackTypes.append(name)
        for name in fallbackTypes[:10]:
            profile["trainingScope"]["questionTypes"].append({
                "name": name,
                "weight": 6,
                "priority": 2,
                "reason": "来自错题题型分布",
            })

    profile["generatedAt"] = time.strftime("%Y-%m-%d %H:%M:%S")
    profile["reportMarkdown"] = renderAbilityProfileMarkdown(profile)
    return profile


def renderAbilityProfileMarkdown(profile):
    # 结构化画像 → Markdown 展示文本
    data = profile if isinstance(profile, dict) else {}
    trainingScope = data.get("trainingScope") if isinstance(data.get("trainingScope"), dict) else {}
    sources = trainingScope.get("sources") if isinstance(trainingScope.get("sources"), dict) else {}
    strengths = data.get("strengths") if isinstance(data.get("strengths"), list) else []
    weakPoints = data.get("weakPoints") if isinstance(data.get("weakPoints"), list) else []
    chapters = trainingScope.get("chapters") if isinstance(trainingScope.get("chapters"), list) else []
    questionTypes = trainingScope.get("questionTypes") if isinstance(trainingScope.get("questionTypes"), list) else []

    lines = [
        "### 总体评价",
        "",
        f"**能力等级**：{_toText(data.get('overallLevel'), '未评估')}",
        f"**能力得分**：{_toText(data.get('overallScore'), '0')}",
        f"**更新时间**：{_toText(data.get('generatedAt'), '未知')}",
        "",
        _toText(data.get("summary"), "暂无总体评价。"),
        "",
        "### 优势项",
        "",
    ]
    if strengths:
        for item in strengths:
            if not isinstance(item, dict):
                continue
            lines.append(f"- **{_toText(item.get('name'), '未命名')}**：{_toText(item.get('evidence'), '暂无依据')}")
            suggestion = _toText(item.get("suggestion"))
            if suggestion:
                lines.append(f"  - 建议：{suggestion}")
    else:
        lines.append("- 暂无明确优势项。")

    lines.extend(["", "### 薄弱项", ""])
    if weakPoints:
        for item in weakPoints:
            if not isinstance(item, dict):
                continue
            score = _toText(item.get("score"), "0")
            level = _toText(item.get("level"), "未评估")
            lines.append(f"- **{_toText(item.get('name'), '未命名')}**（{level}，{score}分）")
            evidence = _toText(item.get("evidence"))
            if evidence:
                lines.append(f"  - 依据：{evidence}")
            suggestion = _toText(item.get("suggestion"))
            if suggestion:
                lines.append(f"  - 建议：{suggestion}")
    else:
        lines.append("- 暂无明确薄弱项。")

    lines.extend(["", "### 建议练习范围", ""])
    lines.append(f"- **建议题量**：{_toText(trainingScope.get('suggestedCount'), '20')} 题")
    lines.append("- **重点章节**：")
    if chapters:
        for item in chapters:
            if not isinstance(item, dict):
                continue
            lines.append(
                f"  - {_toText(item.get('name'), '未命名')}：权重 {_toText(item.get('weight'), '5')}/10，"
                f"优先级 {_toText(item.get('priority'), '3')}；{_toText(item.get('reason'), '暂无说明')}"
            )
    else:
        lines.append("  - 暂无明确章节建议。")

    lines.append("- **重点题型**：")
    if questionTypes:
        for item in questionTypes:
            if not isinstance(item, dict):
                continue
            lines.append(
                f"  - {_toText(item.get('name'), '未命名')}：权重 {_toText(item.get('weight'), '5')}/10，"
                f"优先级 {_toText(item.get('priority'), '3')}；{_toText(item.get('reason'), '暂无说明')}"
            )
    else:
        lines.append("  - 暂无明确题型建议。")

    wrongRatio = _toNumber(sources.get("wrong"), 0.4)
    unlearnedRatio = _toNumber(sources.get("unlearned"), 0.2)
    normalRatio = _toNumber(sources.get("normal"), 0.4)
    lines.extend([
        "- **题源比例**："
        f"错题巩固 {wrongRatio:.0%} / 未学习题 {unlearnedRatio:.0%} / 普通题库 {normalRatio:.0%}",
        "",
        "> 结构化结果用于后续练习范围配置；当前报告按 Markdown 展示，便于直接阅读。",
    ])
    return "\n".join(lines)


def saveUserAbilityProfile(profile):
    # 覆盖式保存: 一个 userName 只保留一条最新画像
    conn2, cur2 = session()
    ensureUserAbilityProfileTable()
    data = profile if isinstance(profile, dict) else {}
    data["generatedAt"] = time.strftime("%Y-%m-%d %H:%M:%S")
    data["reportMarkdown"] = renderAbilityProfileMarkdown(data)
    analysisJson = json.dumps(data, ensure_ascii=False)
    sql = """INSERT INTO user_ability_profile
             (userName, userCName, StationCN, overallLevel, overallScore, summary, analysisJson, reportMarkdown, updatedAt)
             VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
             ON DUPLICATE KEY UPDATE
             userCName = VALUES(userCName),
             StationCN = VALUES(StationCN),
             overallLevel = VALUES(overallLevel),
             overallScore = VALUES(overallScore),
             summary = VALUES(summary),
             analysisJson = VALUES(analysisJson),
             reportMarkdown = VALUES(reportMarkdown),
             updatedAt = VALUES(updatedAt)"""
    params = (
        data.get("userName"),
        data.get("userCName"),
        data.get("StationCN"),
        data.get("overallLevel"),
        data.get("overallScore"),
        data.get("summary"),
        analysisJson,
        data.get("reportMarkdown"),
        data.get("generatedAt"),
    )
    execute_sql_and_commit(conn2, cur2, sql, params)
    return data


def getUserAbilityProfile(userName):
    _, cur2 = session()
    ensureUserAbilityProfileTable()
    sql = """SELECT userName, userCName, StationCN, overallLevel, overallScore, summary,
             analysisJson, reportMarkdown, updatedAt
             FROM user_ability_profile WHERE userName = %s LIMIT 1"""
    rows = execute_sql(cur2, sql, (userName,))
    if not rows:
        return None
    row = rows[0]
    profile = {}
    if row[6]:
        try:
            loaded = json.loads(row[6])
            if isinstance(loaded, dict):
                profile = loaded
        except (TypeError, ValueError):
            profile = {}
    profile.update({
        "userName": row[0],
        "userCName": _toText(row[1]),
        "StationCN": _toText(row[2]),
        "overallLevel": _toText(row[3]),
        "overallScore": row[4],
        "summary": _toText(row[5]),
        "reportMarkdown": _toText(row[7]) or renderAbilityProfileMarkdown(profile),
        "generatedAt": str(row[8]),
    })
    return profile


def wrongBookProfileEvaluateJson_AI(analysisText, AIModelName="通义千问"):
    # 错题集能力画像模块: 接收错题汇总文本, 返回严格 JSON 结构化画像
    # AIModelName 可选: 通义千问(默认) / Kimi / DeepSeek
    try:
        modelConf = {
            "通义千问": {"key": "tyqw", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen-max"},
            "Kimi": {"key": "kimi", "base_url": "https://api.moonshot.cn/v1", "model": "kimi-k3.1-pro"},
            "DeepSeek": {"key": "deepseek", "base_url": "https://api.deepseek.com", "model": "deepseek-flash"},
        }
        conf = modelConf.get(AIModelName)
        if not conf:
            return {"_error": f"不支持的模型: {AIModelName}"}
        prompt = (
            "你是一名有经验的培训辅导老师。我会提供某位学员的多源学习数据，可能包括：错题汇总、学习记录、个人题型设置、积分和考试辅助数据。\n"
            "请以错题和学习行为为主，考试数据仅作辅助参考；基于给定数据生成个人能力画像，用于后续设置练习范围。\n\n"
            "输出要求：\n"
            "- 只输出一个合法 JSON 对象，不要输出 Markdown，不要输出额外解释\n"
            "- 所有字符串使用中文，判断必须能在给定数据中找到依据，不臆造未出现的内容\n"
            "- 禁止使用“完全”“无任何”“严格遵循”“确保”等绝对化或评价性词语\n"
            "- overallLevel 只能是：优秀 / 良好 / 合格 / 需加强\n"
            "- overallScore 为 0-100 的数字\n"
            "- chapters 和 questionTypes 必须是对象数组，每个对象都要包含 name/weight/priority/reason，不能只输出字符串数组\n"
            "- chapters 的 name 从输入数据中出现过的章节里选择，questionTypes 的 name 从输入数据的题型分布里选择，不要创造新名称\n"
            "- weight 为 1-10 的数字，priority 为 1-10 的数字，数值越大越优先\n"
            "- sources 中 wrong/unlearned/normal 为 0-1 的小数，分别代表错题巩固、未学习题、普通题库比例\n"
            "- suggestedCount 为 1-100 的整数\n\n"
            "JSON 结构固定如下：\n"
            "{\n"
            "  \"overallLevel\": \"合格\",\n"
            "  \"overallScore\": 70,\n"
            "  \"summary\": \"总体评价\",\n"
            "  \"strengths\": [{\"name\": \"题型或章节\", \"evidence\": \"依据\", \"suggestion\": \"建议\"}],\n"
            "  \"weakPoints\": [{\"name\": \"题型或章节\", \"level\": \"薄弱\", \"score\": 50, \"evidence\": \"依据\", \"suggestion\": \"建议\"}],\n"
            "  \"trainingScope\": {\n"
            "    \"chapters\": [{\"name\": \"章节\", \"weight\": 8, \"priority\": 1, \"reason\": \"原因\"}],\n"
            "    \"questionTypes\": [{\"name\": \"题型\", \"weight\": 8, \"priority\": 1, \"reason\": \"原因\"}],\n"
            "    \"sources\": {\"wrong\": 0.4, \"unlearned\": 0.2, \"normal\": 0.4},\n"
            "    \"suggestedCount\": 20\n"
            "  }\n"
            "}"
        )
        profile = _callAIModelJson(AIModelName, prompt, analysisText, "能力画像")
        if profile.get("_error"):
            return profile
        profile["_model"] = AIModelName
        return profile
    except Exception as e:
        logging.error(f"An error occurred while generating ability profile JSON with {AIModelName}: {e}")
        return {"_error": f"【错误】{AIModelName} 能力画像生成失败: {e}"}


def _callAIModelJson(AIModelName, systemPrompt, content, errorLabel, useModel="", thinking=False):
    modelConf = {
        "通义千问": {"key": "tyqw", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen-max"},
        "Kimi": {"key": "kimi", "base_url": "https://api.moonshot.cn/v1", "model": "kimi-k3.1-pro"},
        "DeepSeek": {"key": "deepseek", "base_url": "https://api.deepseek.com", "model": "deepseek-flash"},
    }
    conf = modelConf.get(AIModelName)
    if not conf:
        return {"_error": f"不支持的模型: {AIModelName}"}

    client = None
    try:
        aikey = getEncryptKeys(conf["key"])
        client = OpenAI(api_key=aikey, base_url=conf["base_url"])
        requestArgs = {
            "model": _toText(useModel, conf["model"]),
            "messages": [
                {"role": "system", "content": systemPrompt},
                {"role": "user", "content": content},
            ],
            "temperature": 1 if AIModelName == "Kimi" else 0.1,
            "stream": False,
        }
        if AIModelName == "通义千问":
            requestArgs["response_format"] = {"type": "json_object"}
            if thinking:
                requestArgs["extra_body"] = {"enable_thinking": True}
        if AIModelName == "DeepSeek":
            requestArgs["extra_body"] = {
                "thinking": {"type": "enabled" if thinking else "disabled"},
                "reasoning_effort": "high" if thinking else "none",
            }

        lastError = None
        for attempt in range(2):
            try:
                response = client.chat.completions.create(**requestArgs)
                data = extractJsonObject(response.choices[0].message.content)
                if not isinstance(data, dict):
                    raise ValueError("A.I. 返回的 JSON 顶层不是对象")
                data["_model"] = AIModelName
                return data
            except Exception as e:
                lastError = e
                logging.warning("第 %d 次生成 %s JSON 失败: %s", attempt + 1, errorLabel, e)
                if attempt == 0:
                    time.sleep(0.5)
        raise lastError
    except Exception as e:
        logging.error(f"An error occurred while generating {errorLabel} JSON with {AIModelName}: {e}")
        return {"_error": f"【错误】{AIModelName} {errorLabel}生成失败: {e}"}
    finally:
        if client is not None:
            try:
                client.close()
            except Exception:
                pass


AI_ANALYSIS_PROMPT = (
    "你是考试题库解析助手。题库标准答案是唯一权威答案，你的任务是把标准答案讲清楚，而不是重新判题。\n"
    "题干、题型、选项和标准答案本身就是解析依据；即使没有额外背景材料，也必须基于这些信息写出实质性解析。\n"
    "判断题：标准答案为“正确”时，说明题干表述被题库认定为正确，并提炼该表述的核心要求；标准答案为“错误”时，说明题干表述与题库认定不符之处。\n"
    "选择题：说明正确选项对应题干中的哪类要求，可简要说明其他选项为什么不符合。\n"
    "填空题：说明答案对应题干中的哪个空或关键要求。\n"
    "禁止把缺少外部背景材料作为质疑理由；禁止输出“资料未提供明确依据”“无法确定”“无法判断”“没有依据”。\n"
    "禁止输出【答案存疑】，除非题干中存在与标准答案直接字面矛盾的信息。\n"
    "解析至少包含一句实质性说明，不要只复述“以题库标准答案为准”。\n"
    "尽量使用客观表述，避免使用“完全”“无任何”“严格遵循”“确保”等绝对化或评价性词语。\n"
    "只输出一个合法 JSON 对象，不要输出 Markdown 代码块或额外解释。\n"
    "JSON 结构固定如下：\n"
    "{\n"
    "  \"answerCheck\": \"一致\",\n"
    "  \"conclusionAnswer\": \"标准答案对应的答案\",\n"
    "  \"analysisMarkdown\": \"解析正文\",\n"
    "  \"hasEvidence\": true\n"
    "}\n"
    "answerCheck 只能是：一致 / 不一致 / 存疑；conclusionAnswer 只用于核对标准答案；hasEvidence 表示是否基于题干、选项和标准答案完成了实质解释。"
)

QUESTION_SOURCE_TABLES = ("questions", "commquestions", "morepractise", "favques")
AI_ANALYSIS_FORBIDDEN_WORDS = ("完全", "无任何", "严格遵循", "确保")


def _normalize_answer_value(value):
    text = _toText(value).upper()
    text = text.replace("；", ";").replace("，", ",").replace("、", ",")
    text = re.sub(r"\s+", "", text)
    return text.strip("。.;,，")


def _answer_parts(value):
    text = _normalize_answer_value(value)
    return sorted([part for part in re.split(r"[;,]", text) if part])


def _extract_option_letters(value):
    text = _normalize_answer_value(value)
    return sorted(set(re.findall(r"(?<![A-Z])[A-H](?![A-Z])", text)))


def _normalize_judgment(value):
    text = _toText(value)
    if "不正确" in text or "错误" in text or "错" in text or _normalize_answer_value(text) in ("B", "F", "FALSE", "0"):
        return "错误"
    if "正确" in text or "对" in text or _normalize_answer_value(text) in ("A", "T", "TRUE", "1"):
        return "正确"
    return ""


def is_answer_consistent(conclusionAnswer, standardAnswer, qType):
    conclusion = _toText(conclusionAnswer)
    standard = _toText(standardAnswer)
    qType = _toText(qType)
    if not conclusion or not standard:
        return False

    if "判断" in qType:
        left = _normalize_judgment(conclusion)
        right = _normalize_judgment(standard)
        return bool(left) and left == right

    if "多选" in qType or "单选" in qType or "选择" in qType:
        left = _extract_option_letters(conclusion)
        right = _extract_option_letters(standard)
        if left and right:
            return left == right
        return _answer_parts(conclusion) == _answer_parts(standard)

    if "填空" in qType:
        return _normalize_answer_value(conclusion) == _normalize_answer_value(standard)

    return False


def contains_forbidden_ai_words(text):
    content = _toText(text)
    return any(word in content for word in AI_ANALYSIS_FORBIDDEN_WORDS)


def build_ai_analysis_content(question, options, qType, standardAnswer, qid="", chapter="", existingAnalysis="", context=""):
    lines = [
        f"【题号】{_toText(qid, '未知')}",
        f"【题型】{_toText(qType, '未知')}",
        f"【章节】{_toText(chapter, '未提供')}",
        f"【题目】{_toText(question)}",
        f"【选项】{_toText(options, '无')}",
        f"【题库标准答案】{_toText(standardAnswer, '未提供')}",
        f"【已有解析】{_toText(existingAnalysis, '无')}",
        f"【背景材料或题库依据】{_toText(context, '未提供')}",
    ]
    return "\n".join(lines)


def aiAnalysisJson_AI(question, options, qType, standardAnswer, qid="", chapter="", existingAnalysis="",
                      context="", AIModelName="通义千问", useModel="", thinking=False):
    content = build_ai_analysis_content(
        question, options, qType, standardAnswer, qid, chapter, existingAnalysis, context
    )
    raw = _callAIModelJson(
        AIModelName,
        AI_ANALYSIS_PROMPT,
        content,
        "答案解析",
        useModel=useModel or None,
        thinking=thinking,
    )
    if raw.get("_error"):
        return raw

    return {
        "answerCheck": _normalizeEnum(
            raw.get("answerCheck"), ("一致", "不一致", "存疑"), "存疑", "答案一致性"
        ),
        "conclusionAnswer": _toText(raw.get("conclusionAnswer")),
        "analysisMarkdown": _toText(raw.get("analysisMarkdown")),
        "hasEvidence": bool(raw.get("hasEvidence", False)),
        "_model": _toText(raw.get("_model"), AIModelName),
    }


def normalize_question_source_table(sourceTable):
    source = _toText(sourceTable)
    return source if source in QUESTION_SOURCE_TABLES else ""


def get_question_analysis(sourceTable, sourceID):
    _, cur2 = session()
    source = normalize_question_source_table(sourceTable)
    if not source or not sourceID:
        return ""
    sql = f"SELECT qAnalysis FROM {source} WHERE ID = %s"
    rows = execute_sql(cur2, sql, (sourceID,))
    return _toText(rows[0][0]) if rows else ""


def save_question_analysis(sourceTable, sourceID, analysisText, modelName=""):
    conn2, cur2 = session()
    source = normalize_question_source_table(sourceTable)
    if not source or not sourceID:
        return False
    if "【人工解析】" in get_question_analysis(source, sourceID):
        return False
    marker = f"【AI解析｜{_toText(modelName, 'AI')}｜{time.strftime('%Y-%m-%d %H:%M')}】"
    content = marker + "\n" + _toText(analysisText)
    sql = f"UPDATE {source} SET qAnalysis = %s WHERE ID = %s"
    return execute_sql_and_commit(conn2, cur2, sql, (content, sourceID))


def delete_question_analysis(sourceTable, sourceID):
    conn2, cur2 = session()
    source = normalize_question_source_table(sourceTable)
    if not source or not sourceID:
        return False
    sql = f"UPDATE {source} SET qAnalysis = '' WHERE ID = %s"
    return execute_sql_and_commit(conn2, cur2, sql, (sourceID,))


def renderFibJudgeMarkdown(data):
    result = data if isinstance(data, dict) else {}
    details = result.get("details") if isinstance(result.get("details"), list) else []
    lines = [
        "### 判断结果",
        "",
        f"**判断结果**：{_toText(result.get('result'), '未判断')}",
        "",
        _toText(result.get("summary"), "暂无判断说明。"),
        "",
        "### 逐空判断",
        "",
    ]
    if details:
        for index, item in enumerate(details, 1):
            if not isinstance(item, dict):
                continue
            lines.append(
                f"- **第 {_toText(item.get('blank'), _toText(item.get('index'), index))} 空**："
                f"{_toText(item.get('result'), '未判断')}"
            )
            standardAnswer = _toText(item.get("standardAnswer") or item.get("standard_answer"))
            userAnswer = _toText(item.get("userAnswer") or item.get("user_answer"))
            reason = _toText(item.get("reason"))
            if standardAnswer:
                lines.append(f"  - 标准答案：{standardAnswer}")
            if userAnswer:
                lines.append(f"  - 用户答案：{userAnswer}")
            if reason:
                lines.append(f"  - 判断依据：{reason}")
    else:
        lines.append("- A.I. 未返回逐空判断明细。")

    suggestion = _toText(result.get("suggestion"))
    if suggestion:
        lines.extend(["", "### 改进建议", "", suggestion])
    return "\n".join(lines)


def fibJudgeJson_AI(ques, stdAnswer, userAnswer, AIModelName="通义千问"):
    # 填空题 JSON 判断: 返回结构化结果, 再由 renderFibJudgeMarkdown 渲染展示
    prompt = (
        "你是一名填空题批改专家。我会依次提供：<挖空题干>、<标准答案>、<用户答案>。\n"
        "请从整句语义判断是否等价，允许同义词、等价表述和单位换算，不要逐字比较。\n"
        "每个判断都要引用题干、标准答案或用户答案中的具体内容作为锚点；资料不足时明确说明，不要推断。\n"
        "禁止使用“完全”“无任何”“严格遵循”“确保”等绝对化或评价性词语。\n"
        "只输出一个合法 JSON 对象，不要输出 Markdown，不要输出额外解释。\n"
        "JSON 结构固定如下：\n"
        "{\n"
        "  \"result\": \"正确\",\n"
        "  \"summary\": \"整体判断说明\",\n"
        "  \"details\": [\n"
        "    {\"blank\": 1, \"standardAnswer\": \"标准答案\", \"userAnswer\": \"用户答案\", \"result\": \"正确\", \"reason\": \"判断依据\"}\n"
        "  ],\n"
        "  \"suggestion\": \"改进建议\"\n"
        "}\n"
        "result 只能是：正确 / 错误；details 必须逐个空给出。"
    )
    content = f"<挖空题干>:\n{ques}\n\n<标准答案>:\n{stdAnswer}\n\n<用户答案>:\n{userAnswer}"
    raw = _callAIModelJson(AIModelName, prompt, content, "填空题判断")
    if raw.get("_error"):
        return raw
    result = {
        "schemaVersion": "fib-judge-v1",
        "result": _normalizeEnum(raw.get("result"), ("正确", "错误"), "未判断", "填空判断结果"),
        "summary": _toText(raw.get("summary"), "暂无判断说明。"),
        "details": [],
        "suggestion": _toText(raw.get("suggestion")),
        "modelName": _toText(raw.get("_model")),
    }
    details = raw.get("details") if isinstance(raw.get("details"), list) else []
    for item in details:
        if not isinstance(item, dict):
            continue
        result["details"].append({
            "blank": _toText(item.get("blank") or item.get("index"), len(result["details"]) + 1),
            "standardAnswer": _toText(item.get("standardAnswer") or item.get("standard_answer")),
            "userAnswer": _toText(item.get("userAnswer") or item.get("user_answer")),
            "result": _normalizeEnum(item.get("result"), ("正确", "错误"), "未判断", "填空逐空结果"),
            "reason": _toText(item.get("reason")),
        })
    result["reportMarkdown"] = renderFibJudgeMarkdown(result)
    return result


def renderShortAnswerJudgeMarkdown(data):
    result = data if isinstance(data, dict) else {}
    keyPoints = result.get("keyPoints") if isinstance(result.get("keyPoints"), list) else []
    lines = [
        "### 判断结果",
        "",
        f"**判断结果**：{_toText(result.get('result'), '未判断')}",
        "",
        _toText(result.get("summary"), "暂无判断说明。"),
        "",
        "### 关键点覆盖情况",
        "",
    ]
    if keyPoints:
        for item in keyPoints:
            if not isinstance(item, dict):
                continue
            lines.append(
                f"- **{_toText(item.get('point') or item.get('name'), '关键点')}**："
                f"{_toText(item.get('coverage') or item.get('result'), '未判断')}"
            )
            reason = _toText(item.get("reason"))
            if reason:
                lines.append(f"  - 依据：{reason}")
    else:
        lines.append("- A.I. 未返回关键点覆盖明细。")

    process = _toText(result.get("process"))
    if process:
        lines.extend(["", "### 判断过程", "", process])
    suggestion = _toText(result.get("suggestion"))
    if suggestion:
        lines.extend(["", "### 改进建议", "", suggestion])
    return "\n".join(lines)


def shortAnswerJudgeJson_AI(ques, refAnswer, userAnswer, AIModelName="通义千问"):
    # 简答题 JSON 判断: 返回结构化关键点覆盖情况, 再由 renderShortAnswerJudgeMarkdown 渲染展示
    prompt = (
        "你是一名简答题批改专家。我会依次提供：<题目>、<参考答案>、<用户回答>。\n"
        "请从整体语义判断，允许等价表述和同义替换，逐条核对参考答案中的关键要点。\n"
        "每个覆盖判断都要引用题干、参考答案或用户回答中的具体内容作为锚点；资料不足时明确说明，不要推断。\n"
        "禁止使用“完全”“无任何”“严格遵循”“确保”等绝对化或评价性词语。\n"
        "只输出一个合法 JSON 对象，不要输出 Markdown，不要输出额外解释。\n"
        "JSON 结构固定如下：\n"
        "{\n"
        "  \"result\": \"部分正确\",\n"
        "  \"summary\": \"整体判断说明\",\n"
        "  \"keyPoints\": [\n"
        "    {\"point\": \"关键要点\", \"coverage\": \"已覆盖\", \"reason\": \"覆盖情况说明\"}\n"
        "  ],\n"
        "  \"process\": \"整体判断过程\",\n"
        "  \"suggestion\": \"改进建议\"\n"
        "}\n"
        "result 只能是：正确 / 部分正确 / 错误；coverage 只能是：已覆盖 / 部分覆盖 / 未覆盖。"
    )
    content = f"<题目>:\n{ques}\n\n<参考答案>:\n{refAnswer}\n\n<用户回答>:\n{userAnswer}"
    raw = _callAIModelJson(AIModelName, prompt, content, "简答题判断")
    if raw.get("_error"):
        return raw
    result = {
        "schemaVersion": "short-answer-judge-v1",
        "result": _normalizeEnum(
            raw.get("result"), ("正确", "部分正确", "错误"), "未判断", "简答判断结果"
        ),
        "summary": _toText(raw.get("summary"), "暂无判断说明。"),
        "keyPoints": [],
        "process": _toText(raw.get("process")),
        "suggestion": _toText(raw.get("suggestion")),
        "modelName": _toText(raw.get("_model")),
    }
    keyPoints = raw.get("keyPoints") if isinstance(raw.get("keyPoints"), list) else []
    for item in keyPoints:
        if not isinstance(item, dict):
            continue
        result["keyPoints"].append({
            "point": _toText(item.get("point") or item.get("name"), "关键点"),
            "coverage": _normalizeEnum(
                item.get("coverage") or item.get("result"),
                ("已覆盖", "部分覆盖", "未覆盖"),
                "未判断",
                "关键点覆盖情况",
            ),
            "reason": _toText(item.get("reason")),
        })
    result["reportMarkdown"] = renderShortAnswerJudgeMarkdown(result)
    return result


def renderExamEvaluateMarkdown(data):
    result = data if isinstance(data, dict) else {}
    strengths = result.get("strengths") if isinstance(result.get("strengths"), list) else []
    weakPoints = result.get("weakPoints") if isinstance(result.get("weakPoints"), list) else []
    advices = result.get("advices") if isinstance(result.get("advices"), list) else []
    lines = [
        "### 总体评价",
        "",
        f"**综合等级**：{_toText(result.get('overallLevel'), '未评估')}",
        f"**综合得分**：{_toText(result.get('overallScore'), '0')}",
        "",
        _toText(result.get("summary"), "暂无总体评价。"),
        "",
        "### 强项",
        "",
    ]
    if strengths:
        for item in strengths:
            if not isinstance(item, dict):
                continue
            lines.append(f"- **{_toText(item.get('name'), '未命名')}**：{_toText(item.get('evidence'), '暂无依据')}")
            suggestion = _toText(item.get("suggestion"))
            if suggestion:
                lines.append(f"  - 建议：{suggestion}")
    else:
        lines.append("- 暂无明确强项。")

    lines.extend(["", "### 弱项", ""])
    if weakPoints:
        for item in weakPoints:
            if not isinstance(item, dict):
                continue
            score = _toText(item.get("score"), "0")
            level = _toText(item.get("level"), "未评估")
            lines.append(f"- **{_toText(item.get('name'), '未命名')}**（{level}，{score}分）")
            evidence = _toText(item.get("evidence"))
            if evidence:
                lines.append(f"  - 依据：{evidence}")
            suggestion = _toText(item.get("suggestion"))
            if suggestion:
                lines.append(f"  - 建议：{suggestion}")
    else:
        lines.append("- 暂无明确弱项。")

    lines.extend(["", "### 加强建议", ""])
    if advices:
        for item in advices:
            if not isinstance(item, dict):
                continue
            lines.append(f"- **{_toText(item.get('name'), '建议')}**：{_toText(item.get('detail'), '暂无说明')}")
    else:
        lines.append("- 暂无明确加强建议。")
    return "\n".join(lines)


def examEvaluateJson_AI(examText, AIModelName="通义千问"):
    # 练习评测 JSON 模块: 返回结构化强项/弱项/建议, 再由 renderExamEvaluateMarkdown 渲染展示
    prompt = (
        "你是一名有经验的培训辅导老师。我会提供一份完整练习卷：题型、题干、选项、标准答案、用户答案、系统判定结果和已有解析。\n"
        "系统判定已经按 qAnswer 得出，请以此为准；每个判断都要能在给定数据里找到依据，不臆造题目中未出现的知识点。\n"
        "每个强项、弱项和建议都要引用具体题号或题干关键词作为锚点；资料不足时明确说明，不要推断。\n"
        "禁止使用“完全”“无任何”“严格遵循”“确保”等绝对化或评价性词语。\n"
        "只输出一个合法 JSON 对象，不要输出 Markdown，不要输出额外解释。\n"
        "JSON 结构固定如下：\n"
        "{\n"
        "  \"overallLevel\": \"合格\",\n"
        "  \"overallScore\": 70,\n"
        "  \"summary\": \"总体评价\",\n"
        "  \"strengths\": [{\"name\": \"题型或知识点\", \"evidence\": \"依据\", \"suggestion\": \"建议\"}],\n"
        "  \"weakPoints\": [{\"name\": \"题型或知识点\", \"level\": \"薄弱\", \"score\": 50, \"evidence\": \"依据\", \"suggestion\": \"建议\"}],\n"
        "  \"advices\": [{\"name\": \"建议主题\", \"detail\": \"具体建议\"}]\n"
        "}\n"
        "overallLevel 只能是：优秀 / 良好 / 合格 / 需加强；overallScore 为 0-100 的数字。"
    )
    raw = _callAIModelJson(AIModelName, prompt, examText, "练习评测")
    if raw.get("_error"):
        return raw
    result = {
        "schemaVersion": "exam-evaluate-v1",
        "overallLevel": _normalizeEnum(
            raw.get("overallLevel"), ("优秀", "良好", "合格", "需加强"), "未评估", "练习综合等级"
        ),
        "overallScore": round(_clamp(_toNumber(raw.get("overallScore"), 0), 0, 100), 1),
        "summary": _toText(raw.get("summary"), "暂无总体评价。"),
        "strengths": _normalizeInsightItems(raw.get("strengths")),
        "weakPoints": _normalizeInsightItems(raw.get("weakPoints"), withScore=True),
        "advices": [],
        "modelName": _toText(raw.get("_model")),
    }
    advices = raw.get("advices") if isinstance(raw.get("advices"), list) else []
    for item in advices:
        if not isinstance(item, dict):
            continue
        result["advices"].append({
            "name": _toText(item.get("name"), "建议"),
            "detail": _toText(item.get("detail") or item.get("suggestion")),
        })
    result["reportMarkdown"] = renderExamEvaluateMarkdown(result)
    return result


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
    sql = f"SELECT param from setup_{StationCN} where paramName = '{paramName}'"
    # 执行SQL查询语句
    cur2.execute(sql)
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
        sql = "SELECT chapterRatio from questionAff where StationCN = '" + StationCN + "' and chapterName = '" + qAff + "'"
    else:
        # 如果是其他类型，则选择examChapterRatio字段
        sql = "SELECT examChapterRatio from questionAff where StationCN = '" + StationCN + "' and chapterName = '" + qAff + "'"
    # 执行SQL查询
    quesCRTable = execute_sql(cur2, sql)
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
                    sql = f"SELECT ID, pyLM from verinfo where pyFile = '{pyFile}'"
                    # 执行SQL查询语句
                    rows = execute_sql(cur2, sql)
                    # 如果查询结果为空，表示该文件在verinfo表中没有记录
                    if not rows:
                        # 构造SQL插入语句，将文件信息插入到verinfo表中
                        sql = f"INSERT INTO verinfo(pyFile, pyLM, pyMC) VALUES('{pyFile}', {int(time.time())}, 1)"
                        # 执行SQL插入语句并提交事务
                        execute_sql_and_commit(conn2, cur2, sql)
                    # 如果查询结果不为空，但文件的最后修改时间与verinfo表中记录的时间不一致
                    elif rows[0][1] != file_mtime:
                        # 构造SQL更新语句，更新verinfo表中该文件的信息
                        sql = f"UPDATE verinfo SET pyLM = {file_mtime}, pyMC = pyMC + 1 where pyFile = '{pyFile}'"
                        # 执行SQL更新语句并提交事务
                        execute_sql_and_commit(conn2, cur2, sql)


logging.basicConfig(level=logging.ERROR, format='%(asctime)s - %(levelname)s - %(message)s')

if __name__ == "__main__":
    get_deepseek_balance()
