# -*- coding: utf-8 -*-
"""知识点补充管理页：独立处理知识库缺口，不碰题库人工解析。"""
import hashlib

import streamlit as st
import streamlit_antd_components as sac

from app.db import session
from app.services.knowledge_gap import (
    add_manual_gap,
    delete_gap,
    ensure_knowledge_gaps_table,
    export_gaps_by_station,
    find_similar_gaps,
    gap_snapshot,
    get_gap_index_snapshot,
    list_gaps,
    save_gap_chapter,
    save_gap_content,
    upsert_gap,
)
from app.services.qa_log import (
    QA_CANDIDATE_REASONS,
    list_qa_gap_candidates,
    mark_qa_gap,
)
from app.services.qwen_bailian import ask_qwen_rag, station_has_qwen_rag
from commFunc import execute_sql

_KG_STATE_KEY = "kg_view_state"


def _init_state():
    if _KG_STATE_KEY not in st.session_state:
        st.session_state[_KG_STATE_KEY] = {"station": "全部", "index": 0}


def _advance(remaining):
    state = st.session_state[_KG_STATE_KEY]
    if state["index"] >= remaining:
        state["index"] = max(0, remaining - 1)


def _render_add_form(station_names, state):
    """手工新增知识点（独立视图）。"""
    st.caption("用于知识库问答时发现材料缺失的场景。标题用问题式；正文按结论、逐字依据、边界与禁止情形、出处四段写，200–500 字；附常见别名问法。")
    addVersion = st.session_state.get("kg_add_form_version", 0)
    add_station = st.selectbox("站室（必填）", options=[""] + station_names, key=f"kg_add_station_{addVersion}")
    add_chapter = st.text_input(
        "章节（选填，留空导出时归到「未分类」）", key=f"kg_add_chapter_{addVersion}",
    )
    add_clause = st.text_input(
        "关联条款号（选填，如 2.4.1.4.1）", key=f"kg_add_clause_{addVersion}",
    )
    add_point = st.text_input("问题 / 知识点标题（必填）", key=f"kg_add_point_{addVersion}")
    if add_station and add_point.strip():
        similar = find_similar_gaps(add_station, add_chapter.strip(), add_point.strip())
        if similar:
            ids = "、".join(str(item["id"]) for item in similar)
            st.warning(f"已有相似缺口（ID={ids}），系统不会自动合并；确认不是同一考点后再新增。")
    add_content = st.text_area(
        "补充知识点正文（可留空，之后在审核列表里填）", height=160, key=f"kg_add_content_{addVersion}",
    )
    if st.button("新增", key="kg_add_btn"):
        if not add_station or not add_point.strip():
            st.warning("站室和问题/标题必填。")
        else:
            gid = add_manual_gap(
                add_station, add_chapter.strip(), add_point.strip(), add_content.strip(),
                clause=add_clause.strip(),
            )
            if gid:
                st.session_state["kg_add_form_version"] = addVersion + 1
                st.session_state["kg_filter_version"] = st.session_state.get("kg_filter_version", 0) + 1
                st.session_state["kg_add_notice"] = f"已新增（ID={gid}）。"
                state["station"] = "全部"
                state["index"] = 0
                st.rerun()
            st.error("新增失败。")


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
        notice = st.session_state.pop("kg_add_notice", None)
        save_notice = st.session_state.pop("kg_save_notice", None)
        notice = notice or save_notice
        if notice:
            st.success(notice)
        state = st.session_state[_KG_STATE_KEY]
        _, cur = session()
        station_names = sorted({r[0] for r in execute_sql(cur, "SELECT Station FROM stations") if r[0]})
        view = sac.segmented(
            items=[
                sac.SegmentedItem(label="缺口审核", icon="audit"),
                sac.SegmentedItem(label="手工新增", icon="file-add"),
            ],
            index=0, align="center", color="orange", key="kg_view_mode",
        )
        if view == "手工新增":
            _render_add_form(station_names, state)
            return
        all_rows = list_gaps()
        stations = sorted({r[1] for r in all_rows if r[1]})
        snapshot_rows = []
        for station_name in stations:
            for chapter, point, content, clause in export_gaps_by_station(station_name):
                snapshot_rows.append((station_name, chapter, point, content, clause))
        current_snapshot = gap_snapshot(snapshot_rows)
        indexed_snapshot = get_gap_index_snapshot()
        if indexed_snapshot:
            same = indexed_snapshot.get("sha256") == current_snapshot["sha256"]
            st.caption(
                f"入库状态：已补充 {current_snapshot['count']} 条，索引中 "
                f"{indexed_snapshot.get('count', 0)} 条；" + ("内容已同步" if same else "有更新未入库，请重新导出并重建索引")
            )
        else:
            st.caption(f"入库状态：已补充 {current_snapshot['count']} 条；索引尚未记录知识缺口快照，请重建索引。")
        st.caption("缺口登记覆盖范围：练习解析（学员端也登记）与知识库问答（无依据即登记）均自动触发；章节由检索依据自动带出，留空则归入「未分类」，无需手工编章节名。")

        qaCandidates = list_qa_gap_candidates()
        if qaCandidates:
            with st.expander("问答缺口候选（重复提问/弃答）", expanded=False):
                st.caption("同一问题被问两次以上或出现弃答时才出现；登记前请选择原因并填写章节，章节为空的补充不会进入知识库。")
                for row in qaCandidates:
                    question_key, question, qstation, asked, followup, abandoned, lastAsked, last_log_id, old_reason = row
                    cols = st.columns([5, 2])
                    cols[0].write(
                        f"**{str(question or '')[:80]}**  \n"
                        f":gray[提问 {asked} 次 · 追问 {followup} 次 · 弃答 {'是' if abandoned else '否'} · "
                        f"{qstation or '未标站室'} · 最近 {lastAsked}]"
                    )
                    key = hashlib.md5(f"{question_key}|{qstation}".encode("utf-8")).hexdigest()[:10]
                    with st.expander(f"登记为缺口：{str(question or '')[:30]}", key=f"qa_gap_box_{key}"):
                        reasonOptions = [""] + list(QA_CANDIDATE_REASONS)
                        reasonIndex = reasonOptions.index(old_reason) if old_reason in reasonOptions else 0
                        reason = st.selectbox(
                            "原因分类", options=reasonOptions, index=reasonIndex,
                            key=f"qa_gap_reason_{key}",
                        )
                        stationOptions = [""] + station_names
                        defaultStation = qstation if qstation in stationOptions else ""
                        stationIndex = stationOptions.index(defaultStation) if defaultStation else 0
                        gapStation = st.selectbox(
                            "站室", options=stationOptions, index=stationIndex,
                            key=f"qa_gap_station_{key}",
                        )
                        gapChapter = st.text_input(
                            "章节（必填）", key=f"qa_gap_chapter_{key}",
                        )
                        gapClause = st.text_input(
                            "关联条款号（选填）", key=f"qa_gap_clause_{key}",
                        )
                        if st.button("登记为缺口", key=f"qa_gap_btn_{key}"):
                            if not gapStation or not gapChapter.strip():
                                st.warning("站室和章节必填。")
                            else:
                                gid = upsert_gap(
                                    gapStation, gapChapter.strip(), str(question or ""),
                                    f"qa_log:{last_log_id}", source="qa_log",
                                    clause=gapClause.strip(),
                                )
                                if gid:
                                    mark_qa_gap(question_key, qstation or "", gid, reason)
                                    st.session_state["kg_add_notice"] = f"已将问答候选登记为缺口（ID={gid}）。"
                                    st.rerun()
                                st.error("登记知识缺口失败，请重试。")

        filterVersion = st.session_state.get("kg_filter_version", 0)
        station = st.selectbox("站室", options=["全部"] + stations, key=f"kg_station_filter_{filterVersion}")
        if state["station"] != station:
            state["station"] = station
            state["index"] = 0

        allStationRows = list_gaps(station=None if station == "全部" else station)
        rows = [r for r in allStationRows if str(r[6]) in ("待补充", "重复待删")]
        dupCount = sum(1 for r in rows if str(r[6]) == "重复待删")
        st.caption(
            f"待处理 {len(rows)} 条（其中自动查重判定重复 {dupCount} 条，可在此删除）；"
            "已补充的记录保留在库里用于导出，不在此显示"
        )
        if not rows:
            st.info("当前筛选条件下没有知识缺口。")
            return

        if state["index"] >= len(rows):
            state["index"] = max(0, len(rows) - 1)
        idx = state["index"]
        gap_id, st_name, source, chapter, point, content, st_status, qids = rows[idx][:8]
        source_label = {
            "manual": "手工添加", "qa_log": "问答候选（旧）",
            "knowledge_qa": "知识库问答", "practice_ai": "练习解析",
        }.get(source, source or "练习解析")

        st.markdown(f"#### 第 {idx + 1} / {len(rows)} 条")
        st.caption(f"[{source_label}] 站室：{st_name}")
        if str(st_status) == "重复待删":
            st.warning(":orange[自动查重判定：该知识点已被现有条款覆盖，不会进入知识库。确认无误可直接删除。]")
        st.markdown("**触发题目 / 问题**")
        st.write(point if point else "（未填写）")
        if qids:
            st.caption(f"来源题 ID：{qids}")

        editChapter = st.text_input(
            "章节（选填，留空自动归入「未分类」，可修改检索依据带出的章节）",
            value=chapter or "", key=f"kg_chapter_{gap_id}",
        )
        content_key = f"kg_content_{gap_id}"
        content_pending_key = f"kg_content_pending_{gap_id}"
        if content_pending_key in st.session_state:
            st.session_state[content_key] = st.session_state.pop(content_pending_key)
        text = st.text_area(
            "补充知识点正文（将成为知识库原文，请核对准确性）",
            value=content or "", height=240, key=content_key,
        )
        if station_has_qwen_rag(st_name) and st.button("Qwen 加强解析", key=f"kg_qwen_{gap_id}"):
            with st.spinner("Qwen 正在检索知识库生成补充知识点..."):
                gap_head = f"{st_name}，{chapter}，{point}" if chapter else f"{st_name}，{point}"
                qwen_text, qwen_err = ask_qwen_rag(
                    f"{gap_head}\n请用纯文本直接写出该知识点的补充说明，不要写「结论」「依据」"
                    "「边界」「出处」这类标题，不要使用 Markdown 格式（如 #、**、-、编号列表），"
                    "控制在 200-500 字。",
                    st_name,
                )
            if qwen_err:
                st.error(f"Qwen 加强解析失败：{qwen_err}（正文未改动）")
            else:
                st.session_state[content_pending_key] = qwen_text
                st.rerun()
        if st.button("保存补充", type="primary", key="kg_save_" + str(gap_id)):
            ok, msg = save_gap_chapter(gap_id, editChapter)
            if not ok:
                st.warning(msg)
            else:
                save_gap_content(gap_id, text)
                st.session_state["kg_save_notice"] = "已保存；内容有值时状态变为「已补充」。导出（build_index --docs）时会自动查重，重复内容不会进入知识库。"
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

        with st.popover("删除", icon=":material/delete:", width="content"):
            st.caption("删除后不可恢复。")
            if st.button("确认删除", type="primary", key=f"kg_delete_{gap_id}"):
                delete_gap(gap_id)
                st.session_state["kg_add_notice"] = f"已删除缺口（ID={gap_id}）。"
                _advance(len(rows) - 1)
                st.rerun()
    except Exception as e:
        st.error(f"加载知识缺口失败：{e}")
