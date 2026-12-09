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

import requests
from Crypto import Random
from Crypto.Cipher import AES
from openai import OpenAI

from mysql_pool import get_connection

# cSpell:ignoreRegExp /[^\s]{16,}/
# cSpell:ignoreRegExp /\b[A-Z]{3,15}\b/g
# cSpell:ignoreRegExp /\b[A-Z]\b/g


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
    # 从数据库中查询键名为'key_text'的加密密钥
    sql = "SELECT aikey from aikeys where keyname = 'key_text'"
    # 执行SQL查询并获取结果中的第一个值作为密钥
    key = execute_sql(cur2, sql)[0][0]

    # 构建SQL查询语句，用于查询指定键名的加密数据
    sql = f"SELECT aikey from aikeys where keyname = '{keyname}'"
    # 执行SQL查询并获取结果中的第一个值作为加密数据
    encrypt_data = execute_sql(cur2, sql)[0][0]

    # 使用密钥对加密数据进行解密
    #encrypt_data = encrypt(data, key).decode("utf-8")
    decrypt_data = decrypt(encrypt_data, key).decode("utf-8")

    # 返回解密后的数据
    return decrypt_data


# noinspection GrazieInspection
def getUserEDKeys(userStr, edType):
    # 初始化加密后的字符串为空
    strED = ""
    # 构建SQL查询语句，从数据库中获取密钥
    sql = "SELECT aikey from aikeys where keyname = 'key_text'"
    # 执行SQL查询语句，获取密钥
    key = execute_sql(cur2, sql)[0][0]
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


def deepseek_AI_GenerQues(reference, quesType, quesCount, useModel='deepseek-flash', thinking=False):
    # 可选模型: deepseek-flash(V4.1 Flash, 默认)、deepseek-v4-pro; thinking=True 启用思考模式(原 R1)
    try:
        aikey = getEncryptKeys("deepseek")
        prompt = f"您是一名专业老师，需要出{quesCount}道{quesType}类型的试题，请按照以下要求进行：\n1. 依据参考资料给出的内容出题\n2. 基于生成的试题和标准答案逐步推导，输出相应的试题解答，尽可能简明扼要\n3. 填空题没有选项\n4. 判断题选项为A. 正确和B. 错误\n5. 结尾有分割线，同一道题内没有分割线\n6. 单选题和多选题标准答案只含选项，不含内容\n7. 必须是{quesType}题型\n8. 题干中不显示选项"
        prompt = prompt + "\n请按照以下格式出题\n题型: \n试题: \n选项: \n标准答案: \n试题解析: \n\n按以下内容出题\n参考资料:\n"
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


def tongyi_AI(ques, option, quesType, useModel='qwen-plus', thinking=False):
    # 通义千问 AI 解析模块
    # 可选模型: qwen-plus(默认)、qwen-max、qwen-turbo 等; thinking=True 启用思考模式(如 qwen3 系列)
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


def tongyi_AI_GenerQues(reference, quesType, quesCount, useModel='qwen-plus', thinking=False):
    # 通义千问 AI 出题模块
    # 可选模型: qwen-plus(默认)、qwen-max、qwen-turbo 等; thinking=True 启用思考模式(如 qwen3 系列)
    try:
        aikey = getEncryptKeys("tyqw")
        prompt = f"您是一名专业老师，需要出{quesCount}道{quesType}类型的试题，请按照以下要求进行：\n1. 依据参考资料给出的内容出题\n2. 基于生成的试题和标准答案逐步推导，输出相应的试题解答，尽可能简明扼要\n3. 填空题没有选项\n4. 判断题选项为A. 正确和B. 错误\n5. 结尾有分割线，同一道题内没有分割线\n6. 单选题和多选题标准答案只含选项，不含内容\n7. 必须是{quesType}题型\n8. 题干中不显示选项"
        prompt = prompt + "\n请按照以下格式出题\n题型: \n试题: \n选项: \n标准答案: \n试题解析: \n\n按以下内容出题\n参考资料:\n"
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


def tongyi_AI_fib(ques, ques2, useModel='qwen-plus'):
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
        prompt = f"您是一名专业老师，需要出{quesCount}道{quesType}类型的试题，请按照以下要求进行：\n1. 依据参考资料给出的内容出题\n2. 基于生成的试题和标准答案逐步推导，输出相应的试题解答，尽可能简明扼要\n3. 填空题没有选项\n4. 判断题选项为A. 正确和B. 错误\n5. 结尾有分割线，同一道题内没有分割线\n6. 单选题和多选题标准答案只含选项，不含内容\n7. 必须是{quesType}题型\n8. 题干中不显示选项"
        prompt = prompt + "\n请按照以下格式出题\n题型: \n试题: \n选项: \n标准答案: \n试题解析: \n\n按以下内容出题\n参考资料:\n"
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
            "通义千问": {"key": "tyqw", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen-plus"},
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
            "通义千问": {"key": "tyqw", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen-plus"},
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
            "通义千问": {"key": "tyqw", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen-plus"},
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
            "通义千问": {"key": "tyqw", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen-plus"},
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


def CreateExamTable(tablename, examRandom):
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
                        SourceType TINYTEXT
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
                        SourceType TINYTEXT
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


# noinspection DuplicatedCode
def GenerExam(qAffPack, StationCN, userName, examName, examType, quesType, examRandom, flagNewOnly):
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
                sql = ("SELECT Question, qOption, qAnswer, qType, qAnalysis, chapterName, SourceType from questions "
                       "where (ID not in (SELECT cid from studyinfo where questable = 'questions' and userName = %s) "
                       "and StationCN = %s and qType = %s) and ")
                params = [userName, StationCN, k[0]]
            else:
                sql = ("SELECT Question, qOption, qAnswer, qType, qAnalysis, chapterName, SourceType from questions "
                       "where (StationCN = %s and qType = %s) and ")
                params = [StationCN, k[0]]
            if normalChapters:
                sql += "(" + " or ".join(["chapterName = %s"] * len(normalChapters)) + ")"
                params.extend(normalChapters)
            else:
                sql += "1 = 0"
            rows = execute_sql(cur2, sql, tuple(params))
            for row in rows:
                chapterRatio = getChapterRatio(StationCN, row[5], examType)
                randomID = random.randint(int(1000 - 100 * chapterRatio), int(1100 - 100 * chapterRatio))
                sql = f"INSERT INTO {quotedExamTable}(Question, qOption, qAnswer, qType, qAnalysis, randomID, SourceType) VALUES(%s, %s, %s, %s, %s, %s, %s)"
                execute_sql_and_commit(conn2, cur2, sql, (row[0], row[1], row[2], row[3], row[4], randomID, row[6]))
        if "错题集" in qAffPack and examType == "training":
            chapterRatio = getChapterRatio(StationCN, "错题集", examType)
            for k in quesType:
                sql = "SELECT Question, qOption, qAnswer, qType, qAnalysis, SourceType from morepractise where qType = %s and userName = %s order by WrongTime DESC"
                rows = execute_sql(cur2, sql, (k[0], userName))
                for row in rows:
                    sql = f"SELECT ID from {quotedExamTable} where Question = %s"
                    if not execute_sql(cur2, sql, (row[0],)):
                        randomID = random.randint(int(1000 - 100 * chapterRatio), int(1100 - 100 * chapterRatio))
                        sql = f"INSERT INTO {quotedExamTable}(Question, qOption, qAnswer, qType, qAnalysis, randomID, SourceType) VALUES(%s, %s, %s, %s, %s, %s, %s)"
                        execute_sql_and_commit(conn2, cur2, sql, (row[0], row[1], row[2], row[3], row[4], randomID, row[5]))
        if "关注题集" in qAffPack and examType == "training":
            chapterRatio = getChapterRatio(StationCN, "关注题集", examType)
            for k in quesType:
                sql = "SELECT Question, qOption, qAnswer, qType, qAnalysis, SourceType from favques where qType = %s and userName = %s order by ID"
                rows = execute_sql(cur2, sql, (k[0], userName))
                for row in rows:
                    sql = f"SELECT ID from {quotedExamTable} where Question = %s"
                    if not execute_sql(cur2, sql, (row[0],)):
                        randomID = random.randint(int(1000 - 100 * chapterRatio), int(1100 - 100 * chapterRatio))
                        sql = f"INSERT INTO {quotedExamTable}(Question, qOption, qAnswer, qType, qAnalysis, randomID, SourceType) VALUES(%s, %s, %s, %s, %s, %s, %s)"
                        execute_sql_and_commit(conn2, cur2, sql, (row[0], row[1], row[2], row[3], row[4], randomID, row[5]))
        if '公共题库' in qAffPack:
            chapterRatio = getChapterRatio(StationCN, "公共题库", examType)
            for k in quesType:
                if flagNewOnly and examType == "training":
                    sql = ("SELECT Question, qOption, qAnswer, qType, qAnalysis, SourceType from commquestions "
                           "where ID not in (SELECT cid from studyinfo where questable = 'commquestions' and userName = %s) "
                           "and qType = %s order by ID")
                    params = (userName, k[0])
                else:
                    sql = "SELECT Question, qOption, qAnswer, qType, qAnalysis, SourceType from commquestions where qType = %s order by ID"
                    params = (k[0],)
                rows = execute_sql(cur2, sql, params)
                for row in rows:
                    sql = f"SELECT ID from {quotedExamTable} where Question = %s"
                    if not execute_sql(cur2, sql, (row[0],)):
                        randomID = random.randint(int(1000 - 100 * chapterRatio), int(1100 - 100 * chapterRatio))
                        sql = f"INSERT INTO {quotedExamTable}(Question, qOption, qAnswer, qType, qAnalysis, randomID, SourceType) VALUES(%s, %s, %s, %s, %s, %s, %s)"
                        execute_sql_and_commit(conn2, cur2, sql, (row[0], row[1], row[2], row[3], row[4], randomID, row[5]))
    CreateExamTable(examFinalTable, examRandom)
    for k in quesType:
        sql = (f"INSERT INTO {quotedExamFinalTable}(Question, qOption, qAnswer, qType, qAnalysis, SourceType) "
               f"SELECT Question, qOption, qAnswer, qType, qAnalysis, SourceType from {quotedExamTable} "
               "where qType = %s order by randomID limit 0, %s")
        execute_sql_and_commit(conn2, cur2, sql, (k[0], k[1]))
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


def updateActionUser(activeUser, actionUser, loginTime):
    sql = "UPDATE users SET actionUser = %s, activeTime_session = %s where userName = %s"
    params = (actionUser, int(time.time()) - loginTime, activeUser)
    execute_sql_and_commit(conn2, cur2, sql, params)


def updatePyFileinfo():
    for root, dirs, files in os.walk("./"):
        # 当遍历到根目录时
        if root == "./":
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


conn2 = get_connection()
cur2 = conn2.cursor()
logging.basicConfig(level=logging.ERROR, format='%(asctime)s - %(levelname)s - %(message)s')

if __name__ == "__main__":
    get_deepseek_balance()
