# -*- coding: utf-8 -*-
"""企业知识库问答页：项目问答、知识库+Qwen、知识库+本地大模型。

从 demo.py 拆出，避免正式功能继续堆在 Demo 文件里。
页面内 session_state key 保持原有命名，避免聊天状态与 CSS 选择器失效。
"""
import hashlib
import json
import re

import streamlit as st
import streamlit_antd_components as sac
from streamlit_extras.metric_cards import style_metric_cards

import project_rag
from app.paths import PROJECT_OVERVIEW
from app.services.ai_mode import is_local_mode
from app.services.knowledge_gap import upsert_gap
from app.services.qa_log import log_qa
from app.services.rag_client import displaySource, displayifyText
from app.state import K

# 模型自报"目标参数/资料缺失"或"相关参数不等同"的标记，语义级判断，优先于词项匹配
_GAP_MARKERS = (
    "资料未给出该目标参数", "资料未给出", "资料中没有明确说明",
    "不等同于所问参数", "未能获取条款",
)


def answerSaysGap(answer):
    """模型回答里是否自报目标参数/资料缺失。"""
    text = str(answer or "")
    return any(marker in text for marker in _GAP_MARKERS)


def gapLevel(references, answer="", error=False):
    """问答缺口分档：0=已覆盖/服务异常，1=模型自报缺失，2=检索正常但无召回。

    服务不可用时返回 0，不登记缺口——那是基础设施故障，不是业务知识缺失。
    """
    if error:
        return 0
    if not references:
        return 2
    return 1 if answerSaysGap(answer) else 0


def registerGap(question, station, references, answer="", error=False):
    """问答缺依据时自动登记知识缺口；source 与练习解析分开，由审核人把关。"""
    level = gapLevel(references, answer, error)
    if level == 0 or not str(question or "").strip():
        return 0
    try:
        qid = "qa:" + hashlib.sha256(str(question).strip().encode("utf-8")).hexdigest()[:16]
        chapter = ""
        for ref in references or []:
            candidate = str(ref.get("chapter", "") or "").strip()
            if candidate and not candidate.startswith("知识点"):
                chapter = candidate
                break
        return upsert_gap(station, chapter, str(question).strip(), qid, source="knowledge_qa")
    except Exception:
        return 0


def project_qa_normalize(value):
    text = str(value or "").lower()
    text = re.sub(r"\s+", "", text)
    return re.sub(r"[，。？！、；：,.?!;:'“”‘’（）()《》<>【】\[\]{}]+", "", text)


def project_qa_bigrams(text):
    return {text[i:i + 2] for i in range(len(text) - 1)}


def project_qa_load():
    path = PROJECT_OVERVIEW / "project_qa_kb.json"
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


def page_knowledge_qa():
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
        st.error("未找到 Project_Overview/project_qa_kb.json，请检查知识库数据文件。")
        return

    localMode = is_local_mode()
    localAvailable = bool(st.session_state.get(K.local_llm_available, False))
    modeLabels = ["项目问答"]
    if not localMode:
        modeLabels.append("知识库+Qwen")
        modeLabels.append("知识库+Hy4-Flash")
        modeLabels.append("知识库+DeepSeek")
    modeLabels.append("知识库+本地大模型")
    defaultMode = "项目问答" if localMode else "知识库+Qwen"
    defaultIndex = modeLabels.index(defaultMode)
    resetMode = st.session_state.pop(K.project_qa_enter, False)
    currentMode = st.session_state.get(K.project_qa_mode)
    if (resetMode or currentMode not in modeLabels
            or (currentMode == "知识库+本地大模型" and not localAvailable)):
        st.session_state.pop(K.project_qa_mode, None)
    if localMode:
        st.caption(":gray[本地模式：仅本地知识库问答可用，在线问答已停用，数据不出本机]")
    if K.project_qa_messages not in st.session_state:
        st.session_state[K.project_qa_messages] = []
    if K.project_local_messages not in st.session_state:
        st.session_state[K.project_local_messages] = []
    if K.project_local_llm_messages not in st.session_state:
        st.session_state[K.project_local_llm_messages] = []
    if K.project_hy4_messages not in st.session_state:
        st.session_state[K.project_hy4_messages] = []
    if K.project_ds_messages not in st.session_state:
        st.session_state[K.project_ds_messages] = []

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

    def submit_project_local(question, client_type="qwen", messages_key=None):
        question = str(question or "").strip()
        if not question:
            return
        messages_key = messages_key or K.project_local_messages
        modelLabel = {"hy4": "Hy4-Flash", "deepseek": "DeepSeek"}.get(client_type, "Qwen")
        station = str(st.session_state.get(K.StationCN, "") or "")
        with st.spinner(f"正在检索本地知识库并调用 {modelLabel} 生成回答..."):
            result = project_rag.local_rag_answer(
                question, station=station, client_type=client_type, thinking=client_type == "hy4"
            )
        answer = result.get("answer", "")
        references = result.get("references", [])
        error = bool(result.get("error"))
        gapId = registerGap(question, station, references, answer, error)
        abandoned = error or "知识库问答调用失败" in answer or answerSaysGap(answer)
        try:
            log_qa(
                question, answer,
                queries=result.get("queries"),
                references=references,
                station=station,
                user=st.session_state.get(K.userName, ""),
                abandoned=abandoned,
                gapId=gapId,
            )
        except Exception:
            pass
        st.session_state[messages_key].append({"role": "user", "content": question})
        st.session_state[messages_key].append({
            "role": "assistant",
            "content": answer,
            "references": references,
            "gapLevel": gapLevel(references, answer, error),
            "gapId": gapId,
            "error": result.get("error", False),
        })
        st.rerun()

    def submit_project_hy4(question):
        submit_project_local(question, client_type="hy4", messages_key=K.project_hy4_messages)

    def submit_project_ds(question):
        submit_project_local(question, client_type="deepseek", messages_key=K.project_ds_messages)

    def submit_project_local_llm(question):
        question = str(question or "").strip()
        if not question:
            return
        station = str(st.session_state.get(K.StationCN, "") or "")
        with st.spinner("正在检索本地知识库并调用本地大模型生成回答，请稍候..."):
            result = project_rag.local_model_rag_answer(question)
        answer = result.get("answer", "")
        references = result.get("references", [])
        error = bool(result.get("error"))
        gapId = registerGap(question, station, references, answer, error)
        abandoned = error or "知识库问答调用失败" in answer or answerSaysGap(answer)
        try:
            log_qa(
                question, answer,
                queries=result.get("queries"),
                references=references,
                station=station,
                user=st.session_state.get(K.userName, ""),
                abandoned=abandoned,
                gapId=gapId,
            )
        except Exception:
            pass
        st.session_state[K.project_local_llm_messages].append({"role": "user", "content": question})
        st.session_state[K.project_local_llm_messages].append({
            "role": "assistant",
            "content": answer,
            "references": references,
            "gapLevel": gapLevel(references, answer, error),
            "gapId": gapId,
            "error": error,
        })
        st.rerun()

    mode_items = [sac.SegmentedItem(label="项目问答", icon="patch-check")]
    if not localMode:
        mode_items.append(sac.SegmentedItem(label="知识库+Qwen", icon="robot"))
        mode_items.append(sac.SegmentedItem(label="知识库+Hy4-Flash", icon="robot"))
        mode_items.append(sac.SegmentedItem(label="知识库+DeepSeek", icon="robot"))
    mode_items.append(sac.SegmentedItem(
        label="知识库+本地大模型", icon="lightning-charge", disabled=not localAvailable))
    mode = sac.segmented(
        items=mode_items,
        index=defaultIndex,
        align="center", color="orange", key=K.project_qa_mode,
    )
    if not mode:
        mode = st.session_state.get(K.project_qa_mode) or defaultMode
    onlineModes = ("知识库+Qwen", "知识库+Hy4-Flash", "知识库+DeepSeek", "知识库+本地大模型")

    if mode == "项目问答":
        metricCols = st.columns(4)
        metricCols[0].metric("知识条目", len(items))
        metricCols[1].metric("知识分类", len(categories))
        metricCols[2].metric("覆盖来源", len({s for item in items for s in item.get("sources", [])}))
        metricCols[3].metric("演示模式", "离线可运行")
    else:
        metricCols = st.columns(3)
        metricCols[0].metric("检索方式", "本地知识库检索")
        modelLabel = {
            "知识库+Hy4-Flash": project_rag.HY4_MODEL,
            "知识库+DeepSeek": project_rag.DS_MODEL,
            "知识库+本地大模型": "本地大模型",
        }.get(mode, project_rag.CHAT_MODEL)
        metricCols[1].metric("生成模型", modelLabel)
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
            elif mode == "知识库+Hy4-Flash":
                st.session_state[K.project_hy4_messages] = []
            elif mode == "知识库+DeepSeek":
                st.session_state[K.project_ds_messages] = []
            else:
                st.session_state[K.project_local_messages] = []
            st.rerun()

    st.markdown("##### 推荐问题")
    quickCols = st.columns(3)
    if mode in onlineModes:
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
                    elif mode == "知识库+Hy4-Flash":
                        submit_project_hy4(question)
                    elif mode == "知识库+DeepSeek":
                        submit_project_ds(question)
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
    elif mode == "知识库+Hy4-Flash":
        messages = st.session_state[K.project_hy4_messages]
    elif mode == "知识库+DeepSeek":
        messages = st.session_state[K.project_ds_messages]
    else:
        messages = st.session_state[K.project_local_messages]
    if not messages:
        with st.chat_message("assistant"):
            if mode == "项目问答":
                st.markdown("您好，我是 E-Test 项目知识库助手。您可以问我项目定位、功能模块、技术架构、AI 能力、安全机制等问题。")
            elif mode == "知识库+本地大模型":
                st.markdown("您好，当前是知识库+本地大模型模式。我会从本地知识库检索相关条款，再由本机大模型生成答案，并展示引用依据。")
            elif mode == "知识库+Hy4-Flash":
                st.markdown("您好，当前是知识库+Hy4-Flash模式。我会从本地知识库检索相关条款，再由 Hy4-Flash 生成答案，并展示引用依据。")
            elif mode == "知识库+DeepSeek":
                st.markdown("您好，当前是知识库+DeepSeek模式。我会从本地知识库检索相关条款，再由 DeepSeek 生成答案，并展示引用依据。")
            else:
                st.markdown("您好，当前是知识库+Qwen模式。我会从本地知识库检索相关条款，再由 Qwen 生成答案，并展示引用依据。")
            st.caption("点击上方推荐问题，或直接在下方输入问题。")

    for msg in messages:
        with st.chat_message(msg.get("role", "assistant")):
            st.markdown(displayifyText(msg.get("content", "")))
            if msg.get("role") == "assistant" and mode in onlineModes:
                level = msg.get("gapLevel")
                if level == 1:
                    st.caption(":orange[知识库材料未覆盖该考点，回答中的参数仅供参考、不等同于所问内容]")
                elif level == 2:
                    st.caption(":orange[知识库无相关召回内容，未收录该考点]")
                if msg.get("gapId"):
                    st.markdown(":color[已登记知识缺口，管理员审核后可在「知识点补充」中补充材料（ ID=%s ）]{foreground=\"#0B4F9C\"}" % msg["gapId"])
            if msg.get("matched"):
                st.caption(f"匹配条目：{msg['matched']}")
            if msg.get("sources"):
                st.caption("来源：" + "；".join(f"`{displaySource(s)}`" for s in msg["sources"]))
            if msg.get("references"):
                with st.expander(f"召回依据（{len(msg['references'])}）", expanded=False):
                    scoreLabel = "相关度" if mode in onlineModes else "相似度"
                    for ref in msg["references"]:
                        st.markdown(
                            f"**[{ref['rank']}] {displaySource(ref['source'])} / {ref['section']}** "
                            f"（{scoreLabel} {ref['score']:.3f}）"
                        )
                        text = ref["text"]
                        st.markdown(text[:600] + ("..." if len(text) > 600 else ""))
            if msg.get("error"):
                if mode in onlineModes:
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
        elif mode == "知识库+Hy4-Flash":
            submit_project_hy4(userQuestion)
        elif mode == "知识库+DeepSeek":
            submit_project_ds(userQuestion)
        else:
            submit_project_local(userQuestion)
