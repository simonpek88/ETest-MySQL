# -*- coding: utf-8 -*-
"""企业知识库问答页。"""
import hashlib
import logging
import time
from datetime import datetime

import streamlit as st
import streamlit_antd_components as sac
from streamlit.logger import get_logger

import project_rag
from app.services.ai_local import local_server_available
from app.services.ai_mode import is_local_mode
from app.services.knowledge_gap import upsert_gap
from app.services.qa_log import (
    get_cached_qa,
    log_qa,
    recent_qa_questions,
    record_qa_hit,
)
from app.services.qa_timing import log_qa_phase
from app.services.rag_client import displayifyText, displaySource, loaded_index_id
from app.state import K
from app.ui.knowledge_qa_settings import render_knowledge_live_setting

logger = logging.getLogger(__name__)
get_logger("app.services.qa_timing")

_LOCAL_MODEL_MODE = "知识库+本地大模型"
_MODEL_MODES = {
    "知识库+Qwen": ("qwen", "Qwen", K.project_local_messages),
    "知识库+Hy4-Flash": ("hy4", "Hy4-Flash", K.project_hy4_messages),
    "知识库+DeepSeek": ("deepseek", "DeepSeek", K.project_ds_messages),
    _LOCAL_MODEL_MODE: ("local", "本地大模型", K.project_local_llm_messages),
}

_REUSE_FAILURE_MESSAGES = {
    "answer_ineligible": "本次答复未能覆盖所问内容",
    "index_unavailable": "未能确认检索前后的知识库版本",
    "index_changed": "问答期间运行中的知识库索引发生变化",
    "scope_mismatch": "引用来源超出了答案的适用站室",
    "evidence_unverified": "引用切片无法在已发布的知识库中核验",
    "published_index_mismatch": "运行中的索引与已发布索引版本不同",
}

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


def page_knowledge_qa():
    st.subheader(":orange[企业知识库]", divider="rainbow")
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

    localMode = is_local_mode()
    modeLabels = [_LOCAL_MODEL_MODE] if localMode else list(_MODEL_MODES)
    defaultMode = modeLabels[0]
    resetMode = st.session_state.pop(K.project_qa_enter, False)
    currentMode = st.session_state.get(K.project_qa_mode)
    if resetMode or currentMode not in modeLabels:
        st.session_state.pop(K.project_qa_mode, None)
        currentMode = defaultMode
    if localMode:
        st.caption(":gray[本地模式：仅本地知识库问答可用，在线问答已停用，数据不出本机]")
    for _, _, key in _MODEL_MODES.values():
        if key not in st.session_state:
            st.session_state[key] = []

    def submit_model_question(question):
        question = str(question or "").strip()
        if not question or model_blocked:
            return
        submitted_at = time.monotonic()
        client_type, modelLabel, messages_key = _MODEL_MODES[mode]
        station = str(st.session_state.get(K.StationCN, "") or "")
        cached = None
        history_status = "skipped"
        if not force_live:
            try:
                cached = get_cached_qa(question, station)
                history_status = "hit" if cached else "miss"
                if cached:
                    record_qa_hit(cached["id"])
            except Exception:
                history_status = "hit" if cached else "error"
                logger.exception("读取历史问答或记录命中失败")
        log_qa_phase("history", submitted_at, history_status)
        if cached:
            st.session_state[messages_key].extend([
                {"role": "user", "content": question},
                {"role": "assistant", "content": cached["answer"],
                 "references": cached["references"], "answered_at": cached["answered_at"],
                 "answer_origin": "历史答案", "scope": cached["scope"],
                 "matched_question": cached.get("matched_question"),
                 "_submission_timing": (submitted_at, "history_hit")},
            ])
            st.rerun()

        started_at = time.monotonic()
        index_id = ""
        progress = st.status("正在确认知识库版本…")
        labels = {
            "checklist": "正在查找检查表原文…",
            "planning_and_searching": "正在规划检索词，同时检索原问题…",
            "planning": "正在规划检索词…",
            "searching": "正在检索并重排知识库条款…",
            "refining": "正在补充检索相关条款…",
            "generating": f"正在使用 {modelLabel} 生成带引用的回答…",
        }

        def show_progress(stage):
            progress.update(label=labels[stage])

        try:
            index_id = loaded_index_id()
            if client_type == "local":
                result = project_rag.local_model_rag_answer(question, on_progress=show_progress)
            else:
                result = project_rag.local_rag_answer(
                    question, station=station, client_type=client_type, on_progress=show_progress,
                )
        except Exception:
            logger.exception("知识库问答流程失败")
            result = {"answer": "本次知识库问答未完成，请稍后重试。", "error": True, "status": "request_error"}
        answer = result.get("answer", "")
        references = result.get("references", [])
        error = bool(result.get("error"))
        status = result.get("status", "request_error" if error else "success")
        progress.update(label="正在核对依据并保存本次问答…")
        gap_error = error or status == "missing_citations"
        gapId = registerGap(question, station, references, answer, gap_error)
        abandoned = status != "success" or not answer.strip() or answerSaysGap(answer)
        index_id_after = loaded_index_id() if index_id and not abandoned else None
        save_started_at = time.monotonic()
        save_failed = False
        reuse_status = ""
        try:
            saved = log_qa(
                question, answer,
                queries=result.get("queries"),
                references=references,
                station=station,
                user=st.session_state.get(K.userName, ""),
                abandoned=abandoned,
                gapId=gapId,
                index_id=index_id,
                index_id_after=index_id_after,
                provider=client_type,
                result_status=status,
                duration_ms=round((time.monotonic() - started_at) * 1000),
            )
            if saved:
                reuse_status = saved.reuse_status
        except Exception:
            save_failed = True
            logger.exception("保存实时问答失败")
        log_qa_phase("history_save", save_started_at, "error" if save_failed else reuse_status or "skipped")
        st.session_state[messages_key].append({"role": "user", "content": question})
        st.session_state[messages_key].append({
            "role": "assistant",
            "content": answer,
            "references": references,
            "gapLevel": gapLevel(references, answer, gap_error),
            "gapId": gapId,
            "status": status,
            "answer_origin": "实时生成" if not error else "",
            "answered_at": datetime.now(),
            "save_failed": save_failed,
            "reuse_status": reuse_status,
            "_submission_timing": (submitted_at, status),
        })
        st.rerun()

    model_selector = st.container()
    controls, clear = st.columns([5, 1])
    with controls:
        force_live = render_knowledge_live_setting("qa")
    local_model_disabled = force_live and not local_server_available()
    with model_selector:
        mode_items = [
            sac.SegmentedItem(
                label=label,
                icon="lightning-charge" if label == _LOCAL_MODEL_MODE else "robot",
                disabled=label == _LOCAL_MODEL_MODE and local_model_disabled,
            )
            for label in modeLabels
        ]
        default_index = (
            None if currentMode == _LOCAL_MODEL_MODE and local_model_disabled else modeLabels.index(currentMode)
        )
        mode = sac.segmented(items=mode_items, index=default_index, align="center", color="orange", key=K.project_qa_mode)
        if local_model_disabled:
            st.caption("本地模型服务未启动，启动后刷新页面即可使用实时问答。")
    if mode not in modeLabels:
        mode = currentMode
    model_blocked = mode == _LOCAL_MODEL_MODE and local_model_disabled
    messages_key = _MODEL_MODES[mode][2]
    with clear:
        if st.button("清空对话", key=f"project_qa_clear_{mode}"):
            st.session_state[messages_key] = []
            st.rerun()

    station = str(st.session_state.get(K.StationCN, "") or "")
    try:
        recent_questions = recent_qa_questions(station)
    except Exception:
        logger.exception("读取最近回答的问题失败")
        recent_questions = []
    suggested_question = None
    if recent_questions:
        st.markdown("##### 推荐问题")
        for index, question in enumerate(recent_questions):
            if index % 3 == 0:
                columns = st.columns(3)
            with columns[index % 3]:
                if st.button(question, key=f"knowledge_recent_{index}", width="stretch", disabled=model_blocked):
                    suggested_question = question

    st.divider()
    messages = st.session_state[messages_key]
    if not messages and not model_blocked:
        with st.chat_message("assistant"):
            st.markdown("请输入要查询的企业规章制度问题。回答下方可展开查看所用依据。")

    for msg in messages:
        with st.chat_message(msg.get("role", "assistant")):
            references = msg.get("references", [])
            source_names = {ref["source"]: ref["source_label"] for ref in references if ref.get("source_label")}
            st.markdown(displayifyText(msg.get("content", ""), source_names or None))
            if msg.get("role") == "assistant":
                level = msg.get("gapLevel")
                if level == 1:
                    st.caption(":orange[知识库材料未覆盖该考点，回答中的参数仅供参考、不等同于所问内容]")
                elif level == 2:
                    st.caption(":orange[知识库无相关召回内容，未收录该考点]")
                if msg.get("gapId"):
                    st.markdown(":color[已登记知识缺口，管理员审核后可在「知识点补充」中补充材料（ ID=%s ）]{foreground=\"#0B4F9C\"}" % msg["gapId"])
            if msg.get("answer_origin"):
                parts = [msg["answer_origin"], msg["answered_at"].strftime("%Y-%m-%d %H:%M")]
                if msg.get("reuse_status") == "reusable":
                    parts.append("已保存为可复用历史")
                if msg.get("scope"):
                    scope = msg["scope"]
                    parts.append(f"适用范围 · {'通用' if scope == 'shared' else scope.removeprefix('station:')}")
                st.caption(" · ".join(parts))
                if msg.get("matched_question"):
                    st.caption(f"匹配的历史问题 · {msg['matched_question']}")
            if msg.get("save_failed"):
                st.caption("本次回答未能写入历史记录。")
            if msg.get("status") == "missing_citations" or msg.get("reuse_status") == "missing_citations":
                st.warning("模型正文未提供可核对的引用。这次回答不进入历史复用，下方仍可查看检索到的原文。")
            if msg.get("status") == "success":
                reuse_failure = _REUSE_FAILURE_MESSAGES.get(msg.get("reuse_status"))
                if reuse_failure:
                    st.caption(f"本次未保存为可复用历史 · {reuse_failure}。")
            if references:
                with st.expander(f"召回依据（{len(references)}）", expanded=False):
                    for ref in references:
                        source = ref.get("source_label") or displaySource(ref["source"])
                        citation = displayifyText(ref.get("id", ""), {ref["source"]: source})
                        st.markdown(
                            f"**[{ref['rank']}] {source} / {ref['section']}** "
                            f"（相关度 {ref['score']:.3f}）"
                        )
                        if ref.get("file") or citation:
                            st.caption(" · ".join(part for part in (ref.get("file"), citation) if part))
                        st.markdown(ref["text"])
        timing = msg.pop("_submission_timing", None)
        if timing:
            submitted_at, status = timing
            log_qa_phase("submit_to_render", submitted_at, status)
    userQuestion = st.chat_input(
        "请输入要查询的问题", key="project_qa_chat_input", disabled=model_blocked,
    )
    if userQuestion or suggested_question:
        submit_model_question(userQuestion or suggested_question)
