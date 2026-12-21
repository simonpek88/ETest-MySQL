# -*- coding: utf-8 -*-
"""知识点补充管理页：独立处理知识库缺口，不碰题库人工解析。"""
import streamlit as st

from app.db import session
from app.services.knowledge_gap import (
    add_manual_gap,
    ensure_knowledge_gaps_table,
    list_gaps,
    save_gap_content,
)
from commFunc import execute_sql

_KG_STATE_KEY = "kg_view_state"


def _init_state():
    if _KG_STATE_KEY not in st.session_state:
        st.session_state[_KG_STATE_KEY] = {"station": "全部", "index": 0}


def _advance(remaining):
    state = st.session_state[_KG_STATE_KEY]
    if state["index"] >= remaining:
        state["index"] = max(0, remaining - 1)


def page_knowledge_gaps():
    st.markdown(
        "<style>"
        "div[data-testid='stMarkdownContainer'] p,"
        "div[data-testid='stMarkdownContainer'] li,"
        "div[data-testid='stCaptionContainer'] p,"
        "div[data-testid='stCaptionContainer'] small,"
        "label, input, textarea, button{font-size:18px!important;line-height:1.6!important}"
        "</style>", unsafe_allow_html=True)
    st.header("知识点补充")
    st.caption("这里管理知识库未覆盖的考点：练习时 A.I. 解析发现的缺口会自动登记，也可手工添加（知识库问答找不到时）。补充内容会导出为独立知识点文件、重建索引后供知识库检索使用；不会修改任何题目解析或答案。")
    try:
        ensure_knowledge_gaps_table()
        _init_state()
        state = st.session_state[_KG_STATE_KEY]
        all_rows = list_gaps()
        stations = sorted({r[1] for r in all_rows if r[1]})
        _, cur = session()
        station_names = sorted({r[0] for r in execute_sql(cur, "SELECT Station FROM stations") if r[0]})

        # 手工新增
        with st.expander("➕ 手工新增知识点", expanded=False):
            st.caption("用于知识库问答时发现材料缺失的场景。题干/问题与内容初始为空，由管理员填写。")
            add_station = st.selectbox("站室（必填）", options=[""] + station_names, key="kg_add_station")
            add_chapter = st.text_input(
                "章节（选填，留空导出时归到「未分类」）", key="kg_add_chapter",
            )
            add_point = st.text_input("问题 / 知识点标题（必填）", key="kg_add_point")
            add_content = st.text_area(
                "补充知识点正文（可留空，之后在列表里填）", height=120, key="kg_add_content",
            )
            if st.button("新增", key="kg_add_btn"):
                if not add_station or not add_point.strip():
                    st.warning("站室和问题/标题必填。")
                else:
                    gid = add_manual_gap(
                        add_station, add_chapter.strip(), add_point.strip(), add_content.strip(),
                    )
                    st.success(f"已新增（ID={gid}）。" if gid else "新增失败。")
                    st.rerun()

        station = st.selectbox("站室", options=["全部"] + stations, key="kg_station_filter")
        if state["station"] != station:
            state["station"] = station
            state["index"] = 0

        rows = list_gaps(
            station=None if station == "全部" else station,
            status="待补充",
        )
        st.caption(f"待补充 {len(rows)} 条（已补充的记录保留在库里用于导出，不在此显示）")
        if not rows:
            st.info("当前筛选条件下没有知识缺口。")
            return

        if state["index"] >= len(rows):
            state["index"] = max(0, len(rows) - 1)
        idx = state["index"]
        gap_id, st_name, source, chapter, point, content, st_status, qids = rows[idx][:8]
        source_label = "手工添加" if source == "manual" else "练习解析"

        st.markdown(f"#### 第 {idx + 1} / {len(rows)} 条")
        st.caption(f"[{source_label}] 站室：{st_name}　章节：{chapter or '未分类'}")
        st.markdown("**触发题目 / 问题**")
        st.write(point if point else "（未填写）")
        if qids:
            st.caption(f"来源题 ID：{qids}")

        text = st.text_area(
            "补充知识点正文（将成为知识库原文，请核对准确性）",
            value=content or "", height=240, key=f"kg_content_{gap_id}",
        )
        if st.button("保存补充", type="primary", key="kg_save_" + str(gap_id)):
            save_gap_content(gap_id, text)
            st.success("已保存；内容有值时状态自动变为「已补充」，记录从待补充列表消失。")
            _advance(len(rows) - 1)
            st.rerun()

        st.divider()
        prev_col, next_col = st.columns(2)
        if prev_col.button("上一条", disabled=idx <= 0, key="kg_prev"):
            state["index"] -= 1
            st.rerun()
        if next_col.button("下一条", disabled=idx >= len(rows) - 1, key="kg_next"):
            state["index"] += 1
            st.rerun()
    except Exception as e:
        st.error(f"加载知识缺口失败：{e}")
