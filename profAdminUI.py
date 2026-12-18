# coding utf-8
"""职鉴管理 UI：文件导入、预审结果查看、人工审核与统计。"""
import hashlib
import time

import pandas as pd
import streamlit as st
import streamlit_antd_components as sac

import profAudit
import profCategory as pc
import profFunc as pf
import profImport as pi
from app.state import K
from commModules import answer_to_letters, letters_to_answer


def _set_default(key, value, marker_key, marker_value):
    """按对象 ID 初始化控件状态，避免同时传 value 和 key。"""
    if st.session_state.get(marker_key) != marker_value:
        st.session_state[key] = value
        st.session_state[marker_key] = marker_value


def profAdminPage(conn, cur):
    st.subheader(":orange[职鉴管理]", divider="blue")
    st.caption("Excel 文件导入 → 规则/AI 预审 → 人工终审；未审核内容不会进入职鉴学习。")
    pf.ensure_prof_tables(conn, cur)

    tab = sac.segmented(items=[
        sac.SegmentedItem(label="文件导入", icon="upload"),
        sac.SegmentedItem(label="试题审核", icon="clipboard-check"),
        sac.SegmentedItem(label="知识点审核", icon="check2-square"),
        sac.SegmentedItem(label="分类映射", icon="tags"),
        sac.SegmentedItem(label="统计", icon="bar-chart-line-fill"),
    ], align="center", color="blue")

    if tab == "文件导入":
        _importTab(conn, cur)
    elif tab == "试题审核":
        _reviewTab(conn, cur)
    elif tab == "知识点审核":
        _reviewTab(conn, cur, obj_type="知识点")
    elif tab == "分类映射":
        _categoryTab(conn, cur)
    else:
        _statsTab(conn, cur)


# ==================== 文件导入 ====================

def _importTab(conn, cur):
    st.markdown("##### 上传 Excel，按 sheet 名识别级别和内容")

    trades = pf.get_trades(conn, cur)
    levels = pf.get_levels(conn, cur)
    if not trades or not levels:
        st.error("工种或职级字典初始化失败")
        return
    level_by_code = {r[2]: r for r in levels}
    trade_names = [r[1] for r in trades]

    col1, col2 = st.columns([1, 2])
    with col1:
        trade_name = st.selectbox("工种", trade_names, key="prof_imp_trade")
    with col2:
        do_pre = st.checkbox("导入后立即运行预审", value=True, key="prof_imp_pre")

    uploaded = st.file_uploader("选择 Excel 文件", type=["xlsx"], key="prof_imp_file")
    if uploaded is None:
        return

    file_sig = hashlib.sha256(
        uploaded.getvalue() + trade_name.encode("utf-8")
    ).hexdigest()
    if st.session_state.get(K.prof_import_signature) == file_sig:
        st.success(st.session_state.get(K.prof_import_summary, "该文件已导入。"))
        st.info("该文件已导入，已隐藏导入按钮。")
        if st.button("重置导入状态", key="prof_imp_reset"):
            st.session_state.pop(K.prof_import_signature, None)
            st.session_state.pop(K.prof_import_summary, None)
            st.rerun()
        st.caption("也可以直接更换文件或工种后重新导入。")
        return

    parsed = pi.parse_workbook(uploaded.getvalue(), uploaded.name)
    sheets = parsed["sheets"]
    if not sheets:
        st.warning("未识别到符合规则的 sheet。sheet 名应为：五级题库、三级知识点 等。")
        return

    guessed_trade = pi.guess_trade(uploaded.name, [s["title"] for s in sheets])
    if guessed_trade and guessed_trade != trade_name:
        st.warning(f"文件看起来属于【{guessed_trade}】，当前选择的是【{trade_name}】。")
        if not st.checkbox("我确认按当前工种导入", key=f"prof_imp_mismatch_{guessed_trade}"):
            st.info("请确认工种一致，或返回上方修改工种后再导入。")
            return

    summary_rows = [{
        "sheet": s["sheet"],
        "内容": s["contentType"],
        "职级": s["levelName"],
        "有效行": s["valid"],
        "错误行": len(s["errors"]),
    } for s in sheets]
    st.dataframe(
        pd.DataFrame(summary_rows),
        alt="Excel 各工作表解析结果汇总",
        hide_index=True,
    )
    if parsed["unknown"]:
        st.warning("以下 sheet 未识别，已跳过：" + "、".join(parsed["unknown"]))

    for s in sheets:
        if s["errors"]:
            with st.expander(f"{s['sheet']} 校验错误 {len(s['errors'])} 条"):
                st.dataframe(pd.DataFrame(s["errors"]), alt=f"{s['sheet']} 校验错误明细", hide_index=True)

    if not st.button("确认导入", type="primary", key="prof_imp_submit"):
        return

    trade_id = next(r[0] for r in trades if r[1] == trade_name)
    operator = st.session_state.get(K.userCName, "") or ""
    messages, total_added, total_skipped = [], 0, 0

    for s in sheets:
        level_row = level_by_code.get(s["levelCode"])
        if not level_row:
            messages.append(f"{s['sheet']}：职级编码 {s['levelCode']} 不存在，已跳过")
            continue
        level_id = level_row[0]
        if s["contentType"] == "题库":
            added, skipped = pf.insert_imported_questions(
                conn, cur, s["rows"], trade_id, level_id, uploaded.name
            )
        else:
            added, skipped = pf.insert_imported_points(
                conn, cur, s["rows"], trade_id, level_id, uploaded.name
            )
        pf.log_import(
            conn, cur, uploaded.name, trade_name, s["sheet"], s["contentType"],
            s["levelCode"], s["total"], added, skipped, len(s["errors"]), operator,
        )
        total_added += added
        total_skipped += skipped
        messages.append(f"{s['sheet']}：新增 {added}，跳过 {skipped}，错误 {len(s['errors'])}")

    if do_pre:
        stats = profAudit.run_pre_review(conn, cur, trade_id=trade_id)
        messages.append(
            f"预审：题目建议通过 {stats['qPass']} / 存疑 {stats['qDoubt']}；"
            f"知识点建议通过 {stats['pPass']} / 存疑 {stats['pDoubt']}"
        )

    st.session_state[K.prof_import_summary] = (
        f"导入完成：新增 {total_added} 条，跳过 {total_skipped} 条。" + "；".join(messages)
    )
    st.session_state[K.prof_import_signature] = file_sig
    st.rerun()


# ==================== 人工审核 ====================

def _init_review_state():
    if K.prof_review not in st.session_state:
        st.session_state[K.prof_review] = {
            "sig": None,
            "objType": "题目",
            "tradeID": None,
            "levelID": None,
            "module": "全部模块",
            "category": pc.ALL_CATEGORIES,
            "pre": "全部结论",
            "index": 0,
        }


def _reviewTab(conn, cur, obj_type=None):
    _init_review_state()
    state = st.session_state[K.prof_review]
    st.markdown("##### 待审核内容")
    st.caption("预审只是建议；只有点“通过”或“保存并审核”才会进入职鉴学习。")

    trades = pf.get_trades(conn, cur)
    levels = pf.get_levels(conn, cur)
    trade_map = {"全部工种": None}
    trade_map.update({r[1]: r[0] for r in trades})
    level_map = {"全部职级": None}
    level_map.update({r[1]: r[0] for r in levels})

    all_questions = pf.get_review_questions(conn, cur)
    all_points = pf.get_review_points(conn, cur)
    modules = sorted({r[3] for r in all_questions if r[3]} | {r[3] for r in all_points if r[3]})

    c1, c2, c3 = st.columns([1, 1, 1])
    with c1:
        chosen_type = obj_type or st.radio(
            "对象", ["题目", "知识点"], horizontal=True, key="prof_rev_type"
        )
    with c2:
        trade_name = st.selectbox("工种", list(trade_map), key="prof_rev_trade")
    with c3:
        level_name = st.selectbox("职级", list(level_map), key="prof_rev_level")

    c4, c5, c6 = st.columns([1, 1, 1])
    with c4:
        category = st.selectbox(
            "大类", [pc.ALL_CATEGORIES] + list(pc.CATEGORIES),
            key="prof_rev_category",
        )
    with c5:
        module = st.selectbox("模块", ["全部模块"] + modules, key="prof_rev_module")
    with c6:
        pre = st.selectbox(
            "预审结论", ["全部结论", pf.PRE_PASS, pf.PRE_DOUBT, pf.PRE_NONE],
            key="prof_rev_pre",
        )

    trade_id = trade_map[trade_name]
    level_id = level_map[level_name]
    sig = (chosen_type, trade_id, level_id, category, module, pre)
    if state["sig"] != sig:
        state.update({
            "sig": sig, "objType": chosen_type, "tradeID": trade_id,
            "levelID": level_id, "category": category, "module": module,
            "pre": pre, "index": 0,
        })

    rows = (
        pf.get_review_questions(conn, cur, trade_id, level_id, module, pre, category)
        if chosen_type == "题目"
        else pf.get_review_points(conn, cur, trade_id, level_id, module, pre, category)
    )
    if not rows:
        st.info("当前筛选下没有待审核内容")
        return
    if state["index"] >= len(rows):
        state["index"] = max(0, len(rows) - 1)
    idx = state["index"]
    row = rows[idx]
    st.caption(f"第 {idx + 1} / {len(rows)} 条　ID={row[0]}")
    if chosen_type == "题目":
        pre_result, pre_note = row[11], row[12]
    else:
        pre_result, pre_note = row[7], row[8]
    st.caption(f"预审：{pre_result or pf.PRE_NONE}　{pre_note or ''}")

    if chosen_type == "题目":
        _reviewQuestion(conn, cur, row)
    else:
        _reviewPoint(conn, cur, row)


def _reviewQuestion(conn, cur, row):
    (qid, _trade_id, _level_id, module_name, question, q_option, q_answer, q_type,
     q_analysis, source_ref, q_context, pre_result, pre_note, _manual) = row
    marker = ("q", qid)

    pending = st.session_state.pop(f"prof_rev_ai_pending_{qid}", None)
    if pending is not None:
        st.session_state[f"prof_rev_an_{qid}"] = pending
    doubt = st.session_state.pop(f"prof_rev_doubt_{qid}", "")
    if doubt:
        st.warning(doubt)

    _set_default(f"prof_rev_q_{qid}", question, f"prof_rev_q_m_{qid}", marker)
    _set_default(f"prof_rev_an_{qid}", q_analysis, f"prof_rev_an_m_{qid}", marker)
    _set_default(f"prof_rev_note_{qid}", "", f"prof_rev_note_m_{qid}", marker)

    st.caption(f"模块：{module_name or '-'}　题型：{q_type}　预审：{pre_result}")
    st.text_area("题干", key=f"prof_rev_q_{qid}", height=120)

    source_options = [o for o in (q_option or "").split(";") if o]
    edited_options = []
    if q_type == "判断题":
        edited_options = ["正确", "错误"]
        st.caption(f"依据：{source_ref or '-'}")
    else:
        for i, opt in enumerate(source_options):
            _set_default(f"prof_rev_o_{qid}_{i}", opt, f"prof_rev_o_m_{qid}_{i}", marker)
            edited_options.append(
                (st.text_input(f"{chr(65 + i)} 选项", key=f"prof_rev_o_{qid}_{i}") or "").strip()
            )
    q_option_new = ";".join(edited_options)
    valid_letters = [chr(65 + i) for i, opt in enumerate(edited_options) if opt]

    default_answer = answer_to_letters(q_answer, q_type, len(source_options))
    ans_key = f"prof_rev_ans_{qid}"
    _set_default(ans_key, default_answer, f"prof_rev_ans_m_{qid}", marker)
    if q_type == "单选题":
        chosen = st.segmented_control("答案", valid_letters, key=ans_key) if valid_letters else None
    elif q_type == "多选题":
        chosen = st.pills("答案", valid_letters, selection_mode="multi", key=ans_key) if valid_letters else []
    else:
        chosen = st.segmented_control("答案", ["正确", "错误"], key=ans_key)
    if q_type == "单选题" and chosen not in valid_letters:
        chosen = None
    elif q_type == "多选题":
        chosen = [c for c in (chosen or []) if c in valid_letters]
    q_answer_new = letters_to_answer(chosen, q_type)

    st.text_area("解析", key=f"prof_rev_an_{qid}", height=240)
    with st.expander("依据材料", expanded=False):
        st.markdown(q_context or source_ref or "（无）")
    review_note = st.text_input("审核备注", key=f"prof_rev_note_{qid}")

    model = st.selectbox("解析模型", list(pf.ANALYSIS_MODELS), key=f"prof_rev_model_{qid}")
    if st.button("AI重新解析", key=f"prof_rev_ai_{qid}"):
        result = pf.generate_prof_analysis(
            cur, qid, st.session_state[f"prof_rev_q_{qid}"], q_option_new,
            q_answer_new, q_type, q_context or source_ref, model,
        )
        if result["error"]:
            st.error(result["error"])
        else:
            new_an = result["analysis"] + (
                f"\n\n【AI解析：{model}｜{time.strftime('%Y-%m-%d %H:%M')}】"
            )
            st.session_state[f"prof_rev_ai_pending_{qid}"] = new_an
            if result["doubt_text"]:
                st.session_state[f"prof_rev_doubt_{qid}"] = result["doubt_text"]
            st.rerun()

    with st.container(horizontal=True):
        if st.button("通过", type="primary", key=f"prof_rev_pass_{qid}"):
            pf.approve_question(conn, cur, qid, review_note)
            st.rerun()
        if st.button("保存并审核", key=f"prof_rev_save_{qid}"):
            pf.save_question_review(
                conn, cur, qid,
                st.session_state[f"prof_rev_q_{qid}"], q_option_new, q_answer_new,
                q_type, st.session_state[f"prof_rev_an_{qid}"], review_note,
            )
            st.rerun()
        if st.button("存疑", key=f"prof_rev_doubt_{qid}"):
            pf.doubt_question(conn, cur, qid, review_note)
            st.rerun()
        if st.button("删除", key=f"prof_rev_del_{qid}"):
            pf.delete_question(conn, cur, qid)
            st.rerun()


def _reviewPoint(conn, cur, row):
    (pid, _trade_id, _level_id, module_name, title, content, mastery,
     pre_result, pre_note, _manual) = row
    marker = ("p", pid)
    _set_default(f"prof_rev_pt_{pid}", title, f"prof_rev_pt_m_{pid}", marker)
    _set_default(f"prof_rev_pc_{pid}", content, f"prof_rev_pc_m_{pid}", marker)
    _set_default(f"prof_rev_pm_{pid}", mastery or "掌握", f"prof_rev_pm_m_{pid}", marker)
    _set_default(f"prof_rev_pnote_{pid}", "", f"prof_rev_pnote_m_{pid}", marker)

    st.caption(f"模块：{module_name or '-'}　预审：{pre_result}　{pre_note or ''}")
    st.text_input("知识点", key=f"prof_rev_pt_{pid}")
    st.text_area("要点说明", key=f"prof_rev_pc_{pid}", height=180)
    st.segmented_control("掌握要求", list(pf.MASTERY_LEVELS), key=f"prof_rev_pm_{pid}")
    note = st.text_input("审核备注", key=f"prof_rev_pnote_{pid}")

    with st.container(horizontal=True):
        if st.button("通过", type="primary", key=f"prof_rev_p_pass_{pid}"):
            pf.approve_point(conn, cur, pid, note)
            st.rerun()
        if st.button("保存并审核", key=f"prof_rev_p_save_{pid}"):
            pf.save_point_review(
                conn, cur, pid,
                st.session_state[f"prof_rev_pt_{pid}"],
                st.session_state[f"prof_rev_pc_{pid}"],
                st.session_state[f"prof_rev_pm_{pid}"],
                note,
            )
            st.rerun()
        if st.button("存疑", key=f"prof_rev_p_doubt_{pid}"):
            pf.doubt_point(conn, cur, pid, note)
            st.rerun()
        if st.button("删除", key=f"prof_rev_p_del_{pid}"):
            pf.delete_point(conn, cur, pid)
            st.rerun()


# ==================== 分类映射 ====================

def _categoryTab(conn, cur):
    st.markdown("##### 模块与大类映射")
    st.caption("大类固定为 7 类；未命中的模块暂归「专业基础与技术发展」，可在这里改为正确大类。")

    mapped = dict(pf.get_category_map(conn, cur))
    modules = pf.get_modules(conn, cur)
    if not modules:
        st.info("暂无知识点或题目模块")
        return

    unmapped = [m for m in modules if m not in mapped]
    st.caption(f"共 {len(modules)} 个模块，其中 {len(unmapped)} 个尚未人工确认归类。")

    rows = [{
        "模块": m,
        "当前大类": mapped.get(m, pc.DEFAULT_CATEGORY),
        "映射状态": "已确认" if m in mapped else "兜底待确认",
    } for m in modules]
    st.dataframe(pd.DataFrame(rows), alt="模块与大类映射表", hide_index=True)

    selected = st.selectbox(
        "选择模块", modules,
        format_func=lambda m: f"{m}（当前：{mapped.get(m, pc.DEFAULT_CATEGORY)}）",
    )
    options = list(pc.CATEGORIES)
    default_category = mapped.get(selected, pc.DEFAULT_CATEGORY)
    new_category = st.selectbox(
        "归类到", options,
        index=options.index(default_category) if default_category in options else 0,
    )
    if st.button("保存映射", type="primary"):
        if pf.set_category_override(conn, cur, selected, new_category):
            st.success(f"已将「{selected}」归类到「{new_category}」")
            st.rerun()
        st.error("归类失败")


# ==================== 统计 ====================

def _statsTab(conn, cur):
    st.markdown("##### 职鉴数据概览")
    stats_rows = pf.get_prof_stats(conn, cur)
    stats = pd.DataFrame(
        [list(r[:2]) + list(r[3:]) for r in stats_rows],
        columns=["工种", "职级", "已审题", "待审题", "存疑题", "已审知识点", "待审知识点"],
    )
    st.dataframe(stats, alt="各工种各职级的题目和知识点审核统计", hide_index=True)

    st.markdown("##### 导入日志")
    logs = []
    for r in pf.get_import_logs(conn, cur):
        logs.append(
            list(r[:4]) + list(r[5:10]) +
            [time.strftime("%Y-%m-%d %H:%M", time.localtime(r[10] or 0))]
        )
    log_df = pd.DataFrame(
        logs,
        columns=["文件", "工种", "sheet", "内容", "总行", "新增", "跳过", "错误", "操作人", "时间"],
    )
    st.dataframe(log_df, alt="职鉴 Excel 导入历史记录", hide_index=True)
