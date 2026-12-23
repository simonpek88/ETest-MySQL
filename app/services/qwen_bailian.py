# -*- coding: utf-8 -*-
"""阿里云百炼知识问答（Qwen RAG）调用封装。

用途：人工审核页与知识点补充页的「Qwen 加强解析」按钮，把「章节 + 题干」
送去百炼知识问答服务，拿回带引用的结论段，供人工确认后写入人工解析。

依赖：
- 百炼 API Key：aikeys 表 `tyqw`（DashScope 密钥，Fernet 加密）
- 问答服务 agent_id：aikeys 表 `qwen_rag_aid`
"""
import json
import re

import httpx

from commFunc import getEncryptKeys

QWEN_RAG_URL = (
    "https://llm-j5ntsvg8tdk5x7r0.cn-beijing.maas.aliyuncs.com"
    "/api/v2/apps/knowledge/chat"
)
QWEN_RAG_KEY_NAME = "tyqw"
QWEN_RAG_TIMEOUT = 180.0

# 站室 -> aikeys 表里存该站百炼问答服务 agent_id 的 keyname。
# 只有配置了对应 key 的站室才显示「Qwen 加强解析」按钮；以后接入新站室只加一行映射 + 一条 aikeys。
_STATION_AID_KEYNAME = {
    "北京站": "qwen_rag_aid_bj",
}


def station_aid_keyname(station):
    """返回站室对应的 aid keyname；未配置的站室返回空串。"""
    return _STATION_AID_KEYNAME.get(str(station or "").strip(), "")


def station_has_qwen_rag(station):
    """该站室是否已配置百炼问答服务（决定按钮是否显示）。"""
    keyname = station_aid_keyname(station)
    if not keyname:
        return False
    try:
        return bool(str(getEncryptKeys(keyname) or "").strip())
    except Exception:
        return False

# 百炼返回里混有「知识库检索结果」（<id_N> 切片原文），最终回答在其后
_RETRIEVAL_HEAD_RE = re.compile(r"知识库检索结果")
# 引用角标：<ref>[3]</ref> / 不完整 <ref>[3] / 多个 <ref>[3][4]</ref>
_REF_RE = re.compile(r"<ref>\s*(?:\[\d+\])+\s*(?:</ref>)?", re.IGNORECASE)
# 流式截断残留：裸的 </ref> 或 </id_N>
_STRAY_RE = re.compile(r"(?:</ref>|</id_\d+>|<ref>\s*(?:\[\d+\])*)", re.IGNORECASE)


def _extract_final_answer(raw_text):
    """从百炼整段输出中取出最终回答：最后一个检索切片 </id_N> 之后的正文。

    输出形如「知识库检索结果 + <id_1>…</id_1>…<id_N>…</id_N> + 最终回答」，
    最终回答紧跟最后一个 </id_N>。
    """
    text = str(raw_text or "").strip()
    if not text:
        return ""
    end_tags = list(re.finditer(r"</id_\d+>", text))
    if end_tags:
        final = text[end_tags[-1].end():].strip()
    else:
        matches = list(_RETRIEVAL_HEAD_RE.finditer(text))
        final = text[matches[-1].end():].strip() if matches else text
    # 去掉模型偶发的「知识库检索结果，」开头残留
    final = re.sub(r"^知识库检索结果\s*[，,：:]\s*", "", final)
    final = _REF_RE.sub("", final)
    final = _STRAY_RE.sub("", final)
    # 去掉引用角标留下的悬空标点
    final = re.sub(r"[（(]\s*[）)]", "", final)
    return final.strip()


def ask_qwen_rag(question, station):
    """调用百炼知识问答，返回 (清洗后的结论文本, 错误信息)。

    station 决定使用哪个百炼问答服务（aikeys 的 qwen_rag_aid_<站>）。
    错误信息为空表示成功；失败时文本为空、错误信息为可展示的原因。
    """
    q = str(question or "").strip()
    if not q:
        return "", "提问内容为空"
    try:
        api_key = getEncryptKeys(QWEN_RAG_KEY_NAME)
    except Exception:
        return "", "未配置百炼 API Key（aikeys.tyqw）"
    aid_keyname = station_aid_keyname(station)
    if not aid_keyname:
        return "", f"当前站室（{station or '未知'}）未配置百炼问答服务"
    try:
        agent_id = str(getEncryptKeys(aid_keyname) or "").strip()
    except Exception:
        return "", f"未配置该站室的百炼问答服务（aikeys.{aid_keyname}）"
    if not agent_id:
        return "", f"未配置该站室的百炼问答服务（aikeys.{aid_keyname}）"

    body = {
        "input": {"messages": [{"role": "user", "content": q}]},
        "parameters": {"agent_options": {"agent_id": agent_id}},
        "stream": True,
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
    }
    parts = []
    try:
        with httpx.Client(trust_env=False, timeout=QWEN_RAG_TIMEOUT) as client:
            with client.stream("POST", QWEN_RAG_URL, headers=headers, json=body) as resp:
                if resp.status_code != 200:
                    return "", f"百炼接口返回 HTTP {resp.status_code}"
                for line in resp.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if not payload or payload == "[DONE]":
                        continue
                    try:
                        data = json.loads(payload)
                    except Exception:
                        continue
                    out = data.get("output") or {}
                    for choice in out.get("choices") or []:
                        msg = choice.get("message") or {}
                        content = msg.get("content")
                        if content:
                            parts.append(content)
    except Exception as exc:
        return "", f"调用百炼失败：{type(exc).__name__}: {str(exc)[:120]}"

    final = _extract_final_answer("".join(parts))
    if not final:
        return "", "百炼未返回有效内容"
    return final, ""


def build_prompt(chapter, question, q_type=""):
    """审核页提问格式：章节 + 题干（不带选项、不带标准答案）。

    输出约束：不要「结论/知识点要点/依据」这类标题词，不要 Markdown 格式，
    纯文本直接写知识点。
    """
    chapter = str(chapter or "").strip()
    question = str(question or "").strip()
    head = f"{chapter}，{question}" if (chapter and question) else (question or chapter)
    q_type = str(q_type or "").strip()
    if not head:
        return ""
    if q_type == "判断题":
        return (
            f"{head}\n请判断该说法是否正确并说明理由；用纯文本直接作答，"
            "不要写「结论」「依据」这类标题，不要使用 Markdown 格式（如 #、**、-、编号列表）。"
        )
    if q_type in ("单选题", "多选题", "填空题"):
        return (
            f"{head}\n请用纯文本直接写出知识点，不要写「结论」「知识点要点」「依据」这类标题，"
            "不要使用 Markdown 格式（如 #、**、-、编号列表），不要复述题干；控制在 100-300 字。"
        )
    return head
