# -*- coding: utf-8 -*-
"""演示页面与知识库问答（Demo 菜单）。

包含：AI 判题演示、知识库 Q&A（含 RAG）。
"""
import json
import os
import re

import streamlit as st
import streamlit_antd_components as sac
from streamlit_extras.metric_cards import style_metric_cards

import project_rag
from app.services.ai_judge import fibJudgeJson_AI, shortAnswerJudgeJson_AI
from app.services.ai_mode import is_local_mode
from app.state import K


def demo1():
    st.subheader(":orange[A.I. 填空题答案判断]", divider="rainbow")
    st.caption("整体语义判断, 而非逐字比较。A.I. 返回结构化 JSON, 页面以 Markdown 展示 (Demo)")
    AIModelName = st.radio("选择判断模型", ("通义千问", "DeepSeek"), horizontal=False, key="demo1_model")
    text1 = st.text_area("挖空题干(空格用 () 表示)", value="发送清管器时，手动开启电动阀()，开度在10%左右，向发球筒内充油。当发球筒内充满油以后，打开发球筒上端()进行放气，注意控制开度，使其缓慢充油。开启电动阀3209、3211，关闭电动阀()，使清管器发送出站。")
    text2 = st.text_area("标准答案(多空用 ; 分隔)", value="3209;排气阀;3210")
    text3 = st.text_area("用户填空(多空用 ; 分隔)", placeholder="例如：3209;排气阀;3210")
    buttonJudge = st.button("开始判断", type="primary")
    if buttonJudge:
        if text1 == "" or text2 == "" or text3 == "":
            st.warning("请完整填写挖空题干、标准答案和用户填空")
        else:
            with st.spinner(f"正在使用 :red[{AIModelName}] 进行整体判断..."):
                result = fibJudgeJson_AI(text1, text2, text3, AIModelName)
            if not result:
                st.error("判断失败, 请检查对应模型的 API 密钥配置或稍后重试")
            elif result.get("_error"):
                st.error(result.get("_error"))
            elif result.get("reportMarkdown"):
                st.markdown(result.get("reportMarkdown"))
            else:
                st.error("判断结果格式异常, 请稍后重试")


def demo2():
    st.subheader(":orange[A.I. 简答题答案判断]", divider="rainbow")
    st.caption("整体语义判断并核对关键点覆盖情况。A.I. 返回结构化 JSON, 页面以 Markdown 展示 (Demo)")
    AIModelName = st.radio("选择判断模型", ("通义千问", "DeepSeek"), horizontal=False, key="demo2_model")
    text1 = st.text_area("简答题题干", value="请简述发送清管器出站的操作流程。")
    text2 = st.text_area("参考答案(含关键要点)", value="1. 手动开启电动阀3209，开度约10%，向发球筒内充油。\n2. 发球筒充满油后，打开发球筒上端排气阀放气，注意控制开度，使其缓慢充油。\n3. 开启电动阀3209、3211，关闭电动阀3210，使清管器发送出站。")
    text3 = st.text_area("用户回答", placeholder="请输入你的回答，例如：先开电动阀3209充油，充满后打开排气阀放气，最后开启3209、3211并关闭3210发球。")
    buttonJudge = st.button("开始判断", type="primary")
    if buttonJudge:
        if text1 == "" or text2 == "" or text3 == "":
            st.warning("请完整填写题干、参考答案和用户回答")
        else:
            with st.spinner(f"正在使用 :red[{AIModelName}] 进行判断..."):
                result = shortAnswerJudgeJson_AI(text1, text2, text3, AIModelName)
            if not result:
                st.error("判断失败, 请检查对应模型的 API 密钥配置或稍后重试")
            elif result.get("_error"):
                st.error(result.get("_error"))
            elif result.get("reportMarkdown"):
                st.markdown(result.get("reportMarkdown"))
            else:
                st.error("判断结果格式异常, 请稍后重试")


def demo3_split_answer(value):
    text = "" if value is None else str(value)
    return [x.strip() for x in text.replace("；", ";").split(";") if x.strip()]


def demo3_format_answer(qType, qOption, answer):
    parts = demo3_split_answer(answer)
    if qType == "判断题":
        labels = ("正确", "错误")
        return "、".join(labels[int(p)] if p.isdigit() and int(p) < len(labels) else p for p in parts)
    if qType in ("单选题", "多选题", "选择题"):
        options = [o.strip() for o in str(qOption or "").replace("；", ";").split(";")]
        texts = []
        for p in parts:
            if p.isdigit() and 0 <= int(p) < len(options):
                idx = int(p)
                letter = chr(65 + idx) if idx < 26 else str(idx + 1)
                texts.append(f"{letter}. {options[idx]}")
            else:
                texts.append(p)
        return "、".join(texts)
    return "；".join(parts)


def project_qa_normalize(value):
    text = str(value or "").lower()
    text = re.sub(r"\s+", "", text)
    return re.sub(r"[，。？！、；：,.?!;:'“”‘’（）()《》<>【】\[\]{}]+", "", text)


def project_qa_bigrams(text):
    return {text[i:i + 2] for i in range(len(text) - 1)}


def project_qa_load():
    path = os.path.join(".", "Demo", "project_qa_kb.json")
    try:
        with open(path, "r", encoding="utf-8") as f:
            kb = json.load(f)
        return kb.get("items", []), kb.get("categories", [])
    except Exception:
        return [], []


def project_qa_match(question, items):
    q = project_qa_normalize(question)
    if not q:
        return None, 0

    qChars = set(q)
    qBigrams = project_qa_bigrams(q)
    bestItem, bestScore = None, 0

    for item in items:
        score = 0
        candidates = [item.get("question", "")] + [str(x) for x in item.get("aliases", [])]
        candidates = [project_qa_normalize(x) for x in candidates]
        candidates = [x for x in candidates if x]

        for cand in candidates:
            if q == cand:
                score = max(score, 120)
            elif len(cand) >= 4 and len(q) >= 4 and (q in cand or cand in q):
                score = max(score, 85)
            score += len(qChars & set(cand)) * 2
            score += len(qBigrams & project_qa_bigrams(cand)) * 3

        for keyword in item.get("keywords", []):
            keyword = project_qa_normalize(keyword)
            if keyword and keyword in q:
                score += 15

        if score > bestScore:
            bestItem, bestScore = item, score

    return bestItem, bestScore


def project_qa_answer(question, items):
    item, score = project_qa_match(question, items)
    if item is None or score < 20:
        answer = ("我暂时没有把这个问题整理进演示知识库。\n\n"
                  "可以从上方推荐问题中选择，或换个说法，例如“项目亮点”“技术栈”“智能练习”“安全机制”。")
        return answer, [], None

    sources = [str(x) for x in item.get("sources", []) if x]
    answer = str(item.get("answer", "")).strip()
    return answer, sources, item.get("question", "")


def demo4():
    st.subheader(":orange[企业知识库]", divider="rainbow")
    st.caption("支持项目问答、知识库+Qwen 和知识库+本地大模型三种模式。")
    st.markdown("""
    <style>
    div[data-testid="stChatMessage"] p,
    div[data-testid="stChatMessage"] li,
    div[data-testid="stChatMessage"] td,
    div[data-testid="stChatMessage"] th {
        font-size: 1.12rem !important;
        line-height: 1.8 !important;
    }
    div[data-testid="stChatMessage"] h1,
    div[data-testid="stChatMessage"] h2,
    div[data-testid="stChatMessage"] h3,
    div[data-testid="stChatMessage"] h4 {
        font-size: 1.18rem !important;
        line-height: 1.6 !important;
    }
    div[data-testid="stChatMessage"] div[data-testid="stCaptionContainer"] {
        font-size: 0.95rem !important;
        line-height: 1.6 !important;
    }
    </style>
    """, unsafe_allow_html=True)
    st.html(
        "<style>"
        ".st-key-project_qa_chat_input textarea "
        "{font-size:1.15rem!important;line-height:1.7!important}"
        "</style>"
    )

    items, categories = project_qa_load()
    if not items:
        st.error("未找到 Demo/project_qa_kb.json，请检查知识库数据文件。")
        return

    localMode = is_local_mode()
    localAvailable = bool(st.session_state.get(K.local_llm_available, False))
    modes = ("项目问答", "知识库+本地大模型") if localMode else ("项目问答", "知识库+Qwen", "知识库+本地大模型")
    if st.session_state.get(K.project_qa_mode) not in modes:
        st.session_state[K.project_qa_mode] = "项目问答"
    if st.session_state[K.project_qa_mode] == "知识库+本地大模型" and not localAvailable:
        st.session_state[K.project_qa_mode] = "项目问答" if localMode else "知识库+Qwen"
    if localMode:
        st.caption(":gray[本地模式：仅本地知识库问答可用，在线 Qwen 问答已停用，数据不出本机]")
    if K.project_qa_messages not in st.session_state:
        st.session_state[K.project_qa_messages] = []
    if K.project_local_messages not in st.session_state:
        st.session_state[K.project_local_messages] = []
    if K.project_local_llm_messages not in st.session_state:
        st.session_state[K.project_local_llm_messages] = []

    def submit_project_qa(question):
        question = str(question or "").strip()
        if not question:
            return
        answer, sources, matched = project_qa_answer(question, items)
        st.session_state[K.project_qa_messages].append({"role": "user", "content": question})
        st.session_state[K.project_qa_messages].append({
            "role": "assistant",
            "content": answer,
            "sources": sources,
            "matched": matched,
        })
        st.rerun()

    def submit_project_local(question):
        question = str(question or "").strip()
        if not question:
            return
        with st.spinner("正在检索本地知识库并调用 Qwen 生成回答..."):
            result = project_rag.local_rag_answer(question)
        st.session_state[K.project_local_messages].append({"role": "user", "content": question})
        st.session_state[K.project_local_messages].append({
            "role": "assistant",
            "content": result.get("answer", ""),
            "references": result.get("references", []),
            "error": result.get("error", False),
        })
        st.rerun()

    def submit_project_local_llm(question):
        question = str(question or "").strip()
        if not question:
            return
        with st.spinner("正在检索本地知识库并调用本地大模型生成回答，请稍候..."):
            result = project_rag.local_model_rag_answer(question)
        st.session_state[K.project_local_llm_messages].append({"role": "user", "content": question})
        st.session_state[K.project_local_llm_messages].append({
            "role": "assistant",
            "content": result.get("answer", ""),
            "references": result.get("references", []),
            "error": result.get("error", False),
        })
        st.rerun()

    mode_items = [sac.SegmentedItem(label="项目问答", icon="patch-check")]
    if not localMode:
        mode_items.append(sac.SegmentedItem(label="知识库+Qwen", icon="robot"))
    mode_items.append(sac.SegmentedItem(
        label="知识库+本地大模型", icon="lightning-charge", disabled=not localAvailable))
    mode = sac.segmented(
        items=mode_items,
        align="center", color="orange", key=K.project_qa_mode,
    )
    if not mode:
        mode = st.session_state.get(K.project_qa_mode) or "项目问答"

    if mode == "项目问答":
        metricCols = st.columns(4)
        metricCols[0].metric("知识条目", len(items))
        metricCols[1].metric("知识分类", len(categories))
        metricCols[2].metric("覆盖来源", len({s for item in items for s in item.get("sources", [])}))
        metricCols[3].metric("演示模式", "离线可运行")
    else:
        metricCols = st.columns(3)
        metricCols[0].metric("检索方式", "本地知识库检索")
        metricCols[1].metric("生成模型", "本地大模型" if mode == "知识库+本地大模型" else project_rag.CHAT_MODEL)
        metricCols[2].metric("引用", "带出处标注")
    style_metric_cards(border_left_color="#FF8C00")

    filterCol, clearCol = st.columns([5, 1])
    with filterCol:
        if mode == "项目问答":
            selectedCategory = st.radio("按主题筛选", ["全部"] + categories,
                                        horizontal=True, key="project_qa_category")
    with clearCol:
        if st.button("清空对话", key=f"project_qa_clear_{mode}"):
            if mode == "项目问答":
                st.session_state[K.project_qa_messages] = []
            elif mode == "知识库+本地大模型":
                st.session_state[K.project_local_llm_messages] = []
            else:
                st.session_state[K.project_local_messages] = []
            st.rerun()

    st.markdown("##### 推荐问题")
    quickCols = st.columns(3)
    if mode in ("知识库+Qwen", "知识库+本地大模型"):
        localQuestions = [
            "清管器发送出站的操作步骤是什么？",
            "储油罐高低液位报警带油测试如何操作？",
            "过滤器滤芯更换前需要做哪些检查？",
            "交接班需要检查哪些内容？",
            "收球操作的主要步骤有哪些？",
            "中心控制输油时如何监控运行参数？",
        ]
        for idx, question in enumerate(localQuestions):
            with quickCols[idx % 3]:
                if st.button(question, key=f"project_local_quick_{idx}", width="stretch"):
                    if mode == "知识库+本地大模型":
                        submit_project_local_llm(question)
                    else:
                        submit_project_local(question)
    else:
        filteredItems = items if selectedCategory == "全部" else [
            item for item in items if item.get("category") == selectedCategory
        ]
        for idx, item in enumerate(filteredItems[:6]):
            with quickCols[idx % 3]:
                question = item.get("question", "")
                key = f"project_qa_quick_{mode}_{item.get('id', idx)}"
                if st.button(question, key=key, width="stretch"):
                    submit_project_qa(question)

    st.divider()
    if mode == "项目问答":
        messages = st.session_state[K.project_qa_messages]
    elif mode == "知识库+本地大模型":
        messages = st.session_state[K.project_local_llm_messages]
    else:
        messages = st.session_state[K.project_local_messages]
    if not messages:
        with st.chat_message("assistant"):
            if mode == "项目问答":
                st.markdown("您好，我是 E-Test 项目知识库助手。您可以问我项目定位、功能模块、技术架构、AI 能力、安全机制等问题。")
            elif mode == "知识库+本地大模型":
                st.markdown("您好，当前是知识库+本地大模型模式。我会从本地知识库检索相关条款，再由本机大模型生成答案，并展示引用依据。")
            else:
                st.markdown("您好，当前是知识库+Qwen模式。我会从本地知识库检索相关条款，再由 Qwen 生成答案，并展示引用依据。")
            st.caption("点击上方推荐问题，或直接在下方输入问题。")

    for msg in messages:
        with st.chat_message(msg.get("role", "assistant")):
            st.markdown(msg.get("content", ""))
            if msg.get("matched"):
                st.caption(f"匹配条目：{msg['matched']}")
            if msg.get("sources"):
                st.caption("来源：" + "；".join(f"`{s}`" for s in msg["sources"]))
            if msg.get("references"):
                with st.expander(f"召回依据（{len(msg['references'])}）", expanded=False):
                    scoreLabel = "相关度" if mode in ("知识库+Qwen", "知识库+本地大模型") else "相似度"
                    for ref in msg["references"]:
                        st.markdown(
                            f"**[{ref['rank']}] {ref['source']} / {ref['section']}** "
                            f"（{scoreLabel} {ref['score']:.3f}）"
                        )
                        text = ref["text"]
                        st.markdown(text[:600] + ("..." if len(text) > 600 else ""))
            if msg.get("error"):
                if mode in ("知识库+Qwen", "知识库+本地大模型"):
                    st.caption("本次回答未能正常完成，请确认本地知识库检索服务已启动；本地大模型模式还需确认本地模型服务已启动。")
                else:
                    st.caption("本次回答未能正常完成，可切换“项目问答”模式继续演示。")

    userQuestion = st.chat_input(
        "请输入问题，例如：项目有哪些亮点？", key="project_qa_chat_input"
    )
    if userQuestion:
        if mode == "项目问答":
            submit_project_qa(userQuestion)
        elif mode == "知识库+本地大模型":
            submit_project_local_llm(userQuestion)
        else:
            submit_project_local(userQuestion)
