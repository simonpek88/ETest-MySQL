# coding utf-8
"""规章学习模块 UI：管理员录入/维护 + 所有用户学习/练习。"""
import math
import os
import tempfile
import time

import streamlit as st
import streamlit_antd_components as sac

import regFunc as rf
from commModules import (answer_to_letters, fib_blank_count,
                         letters_to_answer, normalize_fib_question,
                         validate_edited_question)

from app.services.auto_audit import scan_and_approve_reg
from app.state import K


def _save_upload(uploaded_file):
    """把上传的Word写到系统临时目录，返回路径；调用方解析后负责删除。

    企业规章文档不落项目目录，不留磁盘副本。
    """
    suffix = os.path.splitext(uploaded_file.name)[1] or ".docx"
    fd, path = tempfile.mkstemp(prefix="reg_", suffix=suffix)
    with os.fdopen(fd, "wb") as f:
        f.write(uploaded_file.getbuffer())
    return path


def regAdminPage(conn, cur):
    """管理员：规章录入与维护。"""
    st.subheader(":orange[规章学习 - 录入与维护]", divider="blue")
    rf.ensure_reg_tables(conn, cur)

    tab = sac.segmented(items=[
        sac.SegmentedItem(label="规章录入", icon="upload"),
        sac.SegmentedItem(label="分类管理", icon="tags"),
        sac.SegmentedItem(label="试题审核", icon="pencil-square"),
        sac.SegmentedItem(label="规章管理", icon="list-check"),
    ], align="center", color="blue")

    if tab == "规章录入":
        _regImport(conn, cur)
    elif tab == "分类管理":
        _regCategory(conn, cur)
    elif tab == "试题审核":
        _regReview(conn, cur)
    elif tab == "规章管理":
        _regManage(conn, cur)


def _regImport(conn, cur):
    st.markdown("##### 上传Word → AI提炼知识点与题目 → 直接入库")
    cats = rf.get_categories(conn, cur)
    if not cats:
        st.warning("请先在【分类管理】中创建分类")
        return

    col1, col2 = st.columns(2)
    cat_names = [c[1] for c in cats]
    cat_id_map = {c[1]: c[0] for c in cats}
    chosen_cat = col1.selectbox("所属分类", cat_names)

    uploaded = st.file_uploader("上传规章Word(可多次上传, 自动归入同一规章)", type=["docx"])
    # 文件名变化时自动填入规章名称（用户手动修改后若文件名不变则不覆盖）
    if uploaded is not None:
        fname = uploaded.name
        if st.session_state.get(K._reg_last_file) != fname:
            st.session_state[K.reg_name] = os.path.splitext(fname)[0]
            st.session_state[K._reg_last_file] = fname
    reg_name = col2.text_input("规章名称", key="reg_name", placeholder="默认取上传文件名, 可修改")
    existing = rf.get_regulations(conn, cur)
    reg_names = [r[1] for r in existing]
    if existing:
        picked = st.selectbox("已有规章(追加Word到该规章)", ["--新建规章--"] + reg_names, index=0)
        if picked != "--新建规章--":
            reg_name = picked

    ai_model = st.selectbox("AI模型", ["DeepSeek", "通义千问", "Kimi"])

    # 目标题量：按规章整体目标均分到各切片，小规章也能生成足够题目
    st.markdown("###### 目标题量（题库总量，按切片均分生成）")
    tc1, tc2, tc3 = st.columns(3)
    target_single = tc1.number_input("单选目标数", 0, 200, 20, help="该规章题库单选题总量目标")
    target_multi = tc2.number_input("多选目标数", 0, 200, 20)
    target_judge = tc3.number_input("判断目标数", 0, 200, 20)

    gen_points = st.toggle("同时提炼知识点", value=True)
    gen_questions = st.toggle("同时生成练习题", value=True)

    if st.button("开始导入", type="primary", disabled=not (uploaded and reg_name.strip())):
        name = reg_name.strip()
        path = _save_upload(uploaded)
        try:
            with st.spinner("解析Word..."):
                text = rf.extract_docx_text(path)
        finally:
            if os.path.exists(path):
                os.remove(path)
        if not text:
            st.error("Word未提取到文字内容")
            return
        st.caption(f"提取正文 {len(text)} 字")

        reg_row = next((r for r in existing if r[1] == name), None)
        if reg_row:
            reg_id = reg_row[0]
            rf.append_regulation_content(conn, cur, reg_id, text)
            st.info(f"追加到已有规章 [{name}] ID={reg_id}")
        else:
            reg_id = rf.add_regulation(conn, cur, name, cat_id_map[chosen_cat], text)
            if not reg_id:
                st.error("规章创建失败")
                return
            st.success(f"新建规章 [{name}] ID={reg_id}")

        chunks = rf.split_text(text)
        n_chunks = len(chunks)
        st.caption(f"分为 {n_chunks} 片处理")
        # 目标题量均分到每片（向上取整）
        per_single = math.ceil(target_single / n_chunks) if n_chunks else 0
        per_multi = math.ceil(target_multi / n_chunks) if n_chunks else 0
        per_judge = math.ceil(target_judge / n_chunks) if n_chunks else 0

        total_points = total_q = 0
        progress = st.progress(0)
        for idx, chunk in enumerate(chunks):
            with st.spinner(f"处理第 {idx+1}/{n_chunks} 片..."):
                if gen_points:
                    pts = rf.ai_extract_points(chunk, ai_model)
                    point_ids = rf.insert_points(conn, cur, reg_id, pts, idx + 1, ai_model)
                    total_points += len(point_ids)
                else:
                    point_ids = []

                if gen_questions:
                    all_q = []
                    for qtype, per in (("单选题", per_single), ("多选题", per_multi), ("判断题", per_judge)):
                        if per > 0:
                            all_q += rf.generate_reg_questions(chunk, qtype, per, ai_model)
                    pid = point_ids[0] if point_ids else 0
                    total_q += rf.insert_questions(conn, cur, reg_id, all_q, pid, ai_model, chunk, idx + 1)
            progress.progress((idx + 1) / n_chunks)

        st.success(f"导入完成：新增知识点 {total_points} 条，题目 {total_q} 道")
        st.caption("题目与知识点已直接入库，状态为【未审核】；请在【试题审核】中审核，审核后才会进入练习/展示")


def _regCategory(conn, cur):
    st.markdown("##### 分类管理")
    cats = rf.get_categories(conn, cur)
    for c in cats:
        cols = st.columns([3, 1, 1])
        cols[0].write(f"{c[0]}. {c[1]} (排序 {c[2]})")
        if cols[1].button("删", key=f"delcat_{c[0]}", help="分类下有规章时不可删"):
            if rf.delete_category(conn, cur, c[0]):
                st.success(f"已删除分类 {c[1]}")
                st.rerun()
            else:
                st.error("该分类下存在规章，不可删除")
    with st.form("add_cat_form"):
        name = st.text_input("新分类名称")
        order = st.number_input("排序", value=0, step=1)
        if st.form_submit_button("新增分类") and name.strip():
            if rf.add_category(conn, cur, name.strip(), order):
                st.success(f"分类 [{name}] 添加成功")
                st.rerun()
            else:
                st.error("分类已存在")


def _init_review_state():
    key = "reg_review"
    if key not in st.session_state:
        st.session_state[key] = {"type": "题目", "regID": None, "index": 0}


def _advance_review(state, remaining):
    """审核后列表变短：索引越界时回退到新的最后一条。"""
    if state["index"] >= remaining:
        state["index"] = max(0, remaining - 1)


def _reg_auto_audit_panel(conn, cur):
    """自动审核工具区：用出题原文判定规章题，高置信者直接入库。"""
    with st.container(border=True):
        st.markdown("###### :material/smart_toy: 自动审核（高置信题目直接放行）")
        st.caption(
            "以本题生成时的原文切片为证据，判题口径与题库自动审核一致"
            "（判断题另需题干关键词覆盖≥0.5）；命中即设为已审核并清空 A.I. 解析。"
        )
        rows = rf.get_review_questions(conn, cur, None)
        if not rows:
            st.info("当前没有待自动审核的规章试题")
            return
        st.caption(f"待扫描：{len(rows)} 道规章试题")
        if st.button("开始自动审核", type="primary", key="reg_auto_audit_start"):
            progress = st.progress(0.0, text="准备扫描...")
            status = st.status("规章试题自动审核进行中", expanded=True)
            approved = 0
            failed = []
            for ev in scan_and_approve_reg(
                    rows, lambda qid: rf.review_question_auto(conn, cur, qid)):
                if ev["type"] == "progress":
                    approved = ev["approved"]
                    progress.progress(ev["done"] / ev["total"],
                                      text=f"已扫描 {ev['done']}/{ev['total']}，入库 {approved}")
                    if ev["done"] % 25 == 0:
                        status.write(f"第 {ev['done']}/{ev['total']} 题，已入库 {approved}")
                elif ev["type"] == "error":
                    st.error(ev["message"])
                    return
                elif ev["type"] == "done":
                    failed = [d for d in ev["details"] if not d["passed"]]
            progress.progress(1.0, text=f"扫描完成：{ev['total']} 题")
            status.update(label=f"自动审核完成：入库 {approved} 道，未通过 {len(failed)} 道",
                          state="complete")
            st.success(
                f"自动审核完成：扫描 {ev['total']} 道，入库 {approved} 道，未通过 {len(failed)} 道")
            if failed:
                with st.expander("查看未通过题目"):
                    for d in failed[:100]:
                        st.caption(f"ID {d['ID']}：{d.get('note', '')}")


def _regReview(conn, cur):
    """管理员审核：只载入未审核内容，通过或保存后即变为已审核。"""
    st.markdown("##### 试题审核")
    st.markdown(
        "<style>"
        "div[data-testid='stMarkdownContainer'] p,"
        "div[data-testid='stMarkdownContainer'] li,"
        "label, input, textarea, button{font-size:18px!important;line-height:1.6!important}"
        "</style>", unsafe_allow_html=True)
    _reg_auto_audit_panel(conn, cur)
    _init_review_state()
    stats = rf.get_audit_stats(conn, cur)
    st.caption(
        f"待审核：题目 {stats['qPending']} 道 / 知识点 {stats['pPending']} 条；"
        f"已审核：题目 {stats['qReviewed']} 道 / 知识点 {stats['pReviewed']} 条"
    )

    regs = rf.get_regulations(conn, cur)
    reg_name_map = {None: "全部规章"}
    for r in regs:
        reg_name_map[r[0]] = r[1]

    def _reg_label(rid):
        if rid is None:
            total_q = sum(r[8] for r in regs)
            total_p = sum(r[10] for r in regs)
            return f"全部规章（待审：题{total_q} / 点{total_p}）"
        r = next((x for x in regs if x[0] == rid), None)
        if not r:
            return "未知规章"
        return f"{r[1]}（待审：题{r[8]} / 点{r[10]}）"

    c1, c2 = st.columns([1, 3])
    obj_type = c1.radio("对象", ["题目", "知识点"], horizontal=True, key="regrev_type")
    reg_ids = [None] + [r[0] for r in regs]
    reg_id = c2.selectbox("规章", reg_ids, format_func=_reg_label, key="regrev_reg")

    state = st.session_state[K.reg_review]
    if state["type"] != obj_type or state["regID"] != reg_id:
        state["type"] = obj_type
        state["regID"] = reg_id
        state["index"] = 0

    rows = (rf.get_review_questions(conn, cur, reg_id) if obj_type == "题目"
            else rf.get_review_points(conn, cur, reg_id))
    if state["index"] >= len(rows):
        state["index"] = max(0, len(rows) - 1)
    if not rows:
        st.info("当前筛选下没有待审核内容")
        return

    idx = state["index"]
    row = rows[idx]
    obj_id = row[0]
    st.caption(f"第 {idx + 1} / {len(rows)} 条　ID={obj_id}　规章={reg_name_map.get(row[1], '-')}　状态=未审核")
    st.caption("通过：仅改审核状态；AI重新解析：仅填入文本框，需再点保存并审核才入库；保存并审核：保存编辑并改为已审核；删除：移除当前条目")

    def _fmt_time(ts):
        if not ts:
            return "-"
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))

    if obj_type == "题目":
        (_, _, point_id, question, q_option, q_answer, q_type, q_analysis,
         source_model, create_time, q_context, chunk_no) = row

        doubt_text = st.session_state.pop(f"rev_doubt_{obj_id}", "")
        if doubt_text:
            st.warning(doubt_text)

        st.text_input("ID", value=str(obj_id), disabled=True, key=f"rev_id_{obj_id}")
        st.text_input("题型", value=q_type or "-", disabled=True, key=f"rev_t_ro_{obj_id}")
        question_new = st.text_area("题目", value=question or "", key=f"rev_q_{obj_id}")

        opt_texts = [o for o in (q_option or "").split(";")]
        option_count = len(opt_texts)
        letter_options = [chr(65 + i) for i in range(option_count)]
        if q_type in ("单选题", "多选题"):
            edited_options = []
            for i, opt_text in enumerate(opt_texts):
                with st.container(horizontal=True, vertical_alignment="center", gap="xsmall"):
                    st.html(f'<b style="font-size:18px">{chr(65 + i)}.</b>', width=24)
                    edited_options.append(st.text_input(
                        "选项", value=opt_text, label_visibility="collapsed",
                        width=680, key=f"rev_o_{obj_id}_{i}"))
            q_option_new = ";".join(edited_options)
            default_answer = answer_to_letters(q_answer, q_type, option_count)
            if q_type == "单选题":
                chosen = st.segmented_control("答案", letter_options,
                                              default=default_answer, key=f"rev_ans_{obj_id}") if letter_options else None
            else:
                chosen = st.pills("答案", letter_options, selection_mode="multi",
                                  default=default_answer, key=f"rev_ans_{obj_id}", wrap=True)
            q_answer_new = letters_to_answer(chosen, q_type)
        elif q_type == "判断题":
            q_option_new = ""
            chosen = st.segmented_control("答案", ["正确", "错误"],
                                          default=answer_to_letters(q_answer, q_type, 0),
                                          key=f"rev_ans_{obj_id}")
            q_answer_new = letters_to_answer(chosen, q_type)
        elif q_type == "填空题":
            q_option_new = ""
            normalized_q = normalize_fib_question(question_new)
            n_blanks = fib_blank_count(question_new)
            defaults = answer_to_letters(q_answer, q_type, 0)
            blank_values = [st.text_input(f"空 {i + 1}",
                                          value=(defaults[i] if i < len(defaults) else ""),
                                          key=f"rev_fib_{obj_id}_{i}")
                            for i in range(max(1, n_blanks))]
            q_answer_new = letters_to_answer(blank_values, q_type)
            question_new = normalized_q
        else:
            q_option_new = q_option or ""
            q_answer_new = str(q_answer or "")

        st.text_area("解析", value=q_analysis or "", height=120, key=f"rev_an_{obj_id}")
        st.caption(f"来源模型: {source_model or '-'}　生成时间: {_fmt_time(create_time)}　知识点ID: {point_id}　切片号: {chunk_no}")

        model_options = ["DeepSeek", "通义千问", "Kimi"]
        default_model = source_model if source_model in model_options else "DeepSeek"
        ai_col1, ai_col2 = st.columns([2, 1])
        ana_model = ai_col1.selectbox("解析模型", model_options,
                                      index=model_options.index(default_model),
                                      key=f"rev_model_{obj_id}")
        if ai_col2.button("AI重新解析", key=f"rev_ai_{obj_id}"):
            with st.spinner("AI重新解析中..."):
                result = rf.generate_reg_analysis(
                    cur, obj_id,
                    question_new, q_option_new, q_answer_new, q_type, q_context, ana_model)
            if result.get("error"):
                st.error(result["error"])
            else:
                mark = f"【AI解析：{ana_model}｜{time.strftime('%Y-%m-%d %H:%M')}】"
                new_an = result["analysis"] + "\n\n" + mark
                st.session_state[f"rev_an_{obj_id}"] = new_an
                st.session_state[f"rev_ai_marked_{obj_id}"] = new_an
                if result.get("doubt_text"):
                    st.session_state[f"rev_doubt_{obj_id}"] = result["doubt_text"]
                st.rerun()

        pass_col, save_col, del_col = st.columns(3)
        if pass_col.button("通过", key=f"rev_pass_{obj_id}"):
            rf.review_question(conn, cur, obj_id)
            _advance_review(state, len(rows) - 1)
            st.rerun()
        if del_col.button("删除", key=f"rev_del_{obj_id}"):
            rf.delete_question(conn, cur, obj_id)
            _advance_review(state, len(rows) - 1)
            st.rerun()
        if save_col.button("保存并审核", type="primary", key=f"rev_save_{obj_id}"):
            ok, err = validate_edited_question(question_new, q_option_new, q_answer_new, q_type)
            if not ok:
                st.error(f"保存失败：{err}，请修改后再保存")
                st.stop()
            cur_an = st.session_state[f"rev_an_{obj_id}"]
            ai_marked = st.session_state.get(f"rev_ai_marked_{obj_id}")
            if cur_an == ai_marked and ai_marked:
                final_an = cur_an
            elif cur_an != q_analysis:
                body = "\n".join(
                    line for line in (cur_an or "").splitlines()
                    if not line.startswith("【AI解析：") and line != "【人工解析】"
                ).strip()
                final_an = (body + "\n\n【人工解析】") if body else "【人工解析】"
            else:
                final_an = cur_an
            rf.update_question(conn, cur, obj_id,
                               question_new, q_option_new, q_answer_new, q_type, final_an)
            _advance_review(state, len(rows) - 1)
            st.rerun()
    else:
        _, _, point_title, content, chunk_no, source_model, create_time = row
        st.text_input("标题", value=point_title or "", key=f"rev_p_{obj_id}")
        st.text_area("内容", value=content or "", height=240, key=f"rev_pc_{obj_id}")
        st.caption(f"来源模型: {source_model or '-'}　生成时间: {_fmt_time(create_time)}　切片号: {chunk_no}")

        pass_col, save_col, del_col = st.columns(3)
        if pass_col.button("通过", key=f"rev_ppass_{obj_id}"):
            rf.review_point(conn, cur, obj_id)
            _advance_review(state, len(rows) - 1)
            st.rerun()
        if del_col.button("删除", key=f"rev_pdel_{obj_id}"):
            rf.delete_point(conn, cur, obj_id)
            _advance_review(state, len(rows) - 1)
            st.rerun()
        if save_col.button("保存并审核", type="primary", key=f"rev_psave_{obj_id}"):
            rf.update_point(conn, cur, obj_id,
                            st.session_state[f"rev_p_{obj_id}"],
                            st.session_state[f"rev_pc_{obj_id}"])
            _advance_review(state, len(rows) - 1)
            st.rerun()

    st.divider()
    prev_col, next_col = st.columns(2)
    if prev_col.button("上一题", disabled=idx <= 0, key="regrev_prev"):
        state["index"] -= 1
        st.rerun()
    if next_col.button("下一题", disabled=idx >= len(rows) - 1, key="regrev_next"):
        state["index"] += 1
        st.rerun()


def _regManage(conn, cur):
    st.markdown("##### 规章列表")
    keyword = st.text_input("按规章名检索", key="regm_kw")
    regs = rf.get_regulations(conn, cur, keyword=keyword or None)
    if not regs:
        st.info("暂无规章")
        return
    for r in regs:
        with st.expander(
            f"{r[1]}  [{r[3]}]  题目{r[5]}道(已审{r[7]}/待审{r[8]}) / "
            f"知识点{r[6]}条(已审{r[9]}/待审{r[10]})"
        ):
            st.caption(f"ID={r[0]}  规章名={r[1]}")
            if st.button("删除该规章及全部知识点和题目", key=f"delreg_{r[0]}"):
                rf.delete_regulation(conn, cur, r[0])
                st.success(f"已删除 {r[1]}")
                st.rerun()


# ==================== 学习端（所有用户） ====================

def _init_practice_state():
    key = "reg_practice"
    if key not in st.session_state:
        st.session_state[key] = {"questions": [], "answers": {}, "submitted": False, "regID": None}


def regLearnPage(conn, cur):
    """所有用户：规章学习（知识点 + 练习），不考试、不留痕。"""
    st.subheader(":green[规章学习]", divider="blue")
    rf.ensure_reg_tables(conn, cur)
    _init_practice_state()

    cats = rf.get_categories(conn, cur)
    if not cats:
        st.info("暂无规章分类，请联系管理员录入")
        return

    # 左侧分类目录 + 关键词检索
    col1, col2 = st.columns([1, 3])
    with col1:
        st.markdown("##### 分类目录")
        cat_names = ["全部"] + [c[1] for c in cats]
        cat_id_map = {c[1]: c[0] for c in cats}
        chosen_cat = st.radio("分类", cat_names, index=0, key="reg_learn_cat")
    with col2:
        keyword = st.text_input("检索(规章名/知识点/题目关键词)", key="reg_learn_kw")

    cat_id = cat_id_map.get(chosen_cat) if chosen_cat != "全部" else None
    regs = rf.get_regulations(conn, cur, category_id=cat_id, keyword=keyword or None)

    # 若关键词命中知识点/题目但规章名不命中，补充检索
    if keyword and not regs:
        cur.execute("SELECT DISTINCT regID FROM reg_points "
                    "WHERE (pointTitle LIKE %s OR pointContent LIKE %s) AND auditStatus=%s",
                    (f"%{keyword}%", f"%{keyword}%", rf.AUDIT_REVIEWED))
        ids = [r[0] for r in cur.fetchall()]
        cur.execute("SELECT DISTINCT regID FROM reg_questions WHERE question LIKE %s AND auditStatus=%s",
                    (f"%{keyword}%", rf.AUDIT_REVIEWED))
        ids += [r[0] for r in cur.fetchall()]
        for rid in set(ids):
            row = rf.get_regulation(conn, cur, rid)
            if row:
                regs.append((row[0], row[1], row[2], None, row[4], 0, 0, 0, 0, 0, 0))

    st.divider()
    if not regs:
        st.info("未检索到规章")
        return

    reg_names = [r[1] for r in regs]
    picked = st.selectbox("选择规章", reg_names, key="reg_learn_sel")
    reg = next((r for r in regs if r[1] == picked), None)
    if not reg:
        return
    reg_id = reg[0]

    tab1, tab2 = st.tabs(["知识点", "练习"])

    # -------- Tab1: 知识点（expander） --------
    with tab1:
        pts = rf.get_points(conn, cur, reg_id, keyword if keyword else None)
        if not pts:
            st.info("该规章暂无知识点")
        for p in pts:
            with st.expander(f"**{p[1]}**", expanded=False):
                st.markdown(p[2])

    # -------- Tab2: 练习（20题，不留痕） --------
    with tab2:
        _regPractice(conn, cur, reg_id)


def _ans_display(qAnswer, qType):
    """把索引答案转为可读文本：判断题0/1->错误/正确，选择类0;1->A;B。"""
    ans = str(qAnswer or "").strip()
    if not ans:
        return "未作答"
    if qType == "判断题":
        return "正确" if ans == "1" else "错误"
    return ";".join(chr(65 + int(i)) for i in ans.split(";") if i != "")


def _regPractice(conn, cur, reg_id):
    st.markdown("##### 练习：单选10 / 多选5 / 判断5，共20题")
    st.caption("练习仅用于学习，不记分、不留痕；可随时重新抽题")

    state = st.session_state[K.reg_practice]
    # 切换规章或重新抽题时重置；之前无题则每次进入都重试（不 rerun，避免死循环）
    if st.button("重新抽题", key="reg_prac_redraw") or state["regID"] != reg_id:
        state["questions"] = rf.draw_practice_questions(conn, cur, reg_id, 10, 5, 5)
        state["answers"] = {}
        state["submitted"] = False
        state["regID"] = reg_id
        st.rerun()
    elif not state["questions"]:
        state["questions"] = rf.draw_practice_questions(conn, cur, reg_id, 10, 5, 5)
        state["regID"] = reg_id

    questions = state["questions"]
    counts = rf.count_reviewed_questions(conn, cur, reg_id)
    short = [f"{name}需{need}道(现有{counts.get(name, 0)}道)"
             for name, need in (("单选题", 10), ("多选题", 5), ("判断题", 5))
             if counts.get(name, 0) < need]
    if short:
        st.warning("已审核题不足：" + "、".join(short) + "，请先到【试题审核】处理。")
    if not questions:
        st.info("暂无可练习的已审核题目")
        return

    if not state["submitted"]:
        for idx, q in enumerate(questions):
            qid, question, qOption, qAnswer, qType, qAnalysis = q
            with st.container(border=True):
                st.markdown(f"**第{idx+1}题 [{qType}]** {question}")
                options = qOption.split(";") if qOption else []
                if qType == "多选题":
                    picked = []
                    for i, o in enumerate(options):
                        if st.checkbox(f"{chr(65+i)}. {o}", key=f"regans_{qid}_{i}"):
                            picked.append(str(i))
                    state["answers"][qid] = ";".join(picked)
                elif qType == "判断题":
                    chosen = st.radio("选择答案", ["正确", "错误"], index=None, key=f"regans_{qid}", horizontal=True)
                    state["answers"][qid] = ("1" if chosen == "正确" else "0") if chosen is not None else ""
                else:  # 单选题
                    display = [f"{chr(65+i)}. {o}" for i, o in enumerate(options)]
                    chosen = st.radio("选择答案", display, index=None, key=f"regans_{qid}", horizontal=True)
                    state["answers"][qid] = str(display.index(chosen)) if chosen is not None else ""

        if st.button("提交练习", type="primary", key="reg_prac_submit"):
            state["submitted"] = True
            st.rerun()
    else:
        correct = 0
        for idx, q in enumerate(questions):
            qid, question, qOption, qAnswer, qType, qAnalysis = q
            user_ans = state["answers"].get(qid, "")
            ok = set(filter(None, str(user_ans).split(";"))) == set(filter(None, str(qAnswer).split(";")))
            if ok:
                correct += 1
            icon = ":green[✔]" if ok else ":red[✘]"
            with st.container(border=True):
                st.markdown(f"{icon} **第{idx+1}题 [{qType}]** {question}")
                st.caption(f"正确答案: {_ans_display(qAnswer, qType)}  你的答案: {_ans_display(user_ans, qType)}")
                st.markdown(f"解析: {qAnalysis}")
        st.success(f"练习完成：答对 {correct}/{len(questions)} 题")
        st.caption("练习结果不保存，重新抽题可再练")
