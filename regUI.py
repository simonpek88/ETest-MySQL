# coding utf-8
"""规章学习模块 UI：管理员录入/维护 + 所有用户学习/练习。"""
import math
import os
import time

import streamlit as st
import streamlit_antd_components as sac

import regFunc as rf


def _save_upload(uploaded_file):
    """把上传的Word保存到 ./QuesRefer/RegWord/ 下，返回路径。"""
    save_dir = "./QuesRefer/RegWord"
    os.makedirs(save_dir, exist_ok=True)
    path = os.path.join(save_dir, f"{int(time.time())}_{uploaded_file.name}")
    with open(path, "wb") as f:
        f.write(uploaded_file.getbuffer())
    return path


def regAdminPage(conn, cur):
    """管理员：规章录入与维护。"""
    st.subheader(":orange[规章学习 - 录入与维护]", divider="blue")
    rf.ensure_reg_tables(conn, cur)

    tab = sac.segmented(items=[
        sac.SegmentedItem(label="规章录入", icon="upload"),
        sac.SegmentedItem(label="分类管理", icon="tags"),
        sac.SegmentedItem(label="按ID修改", icon="pencil-square"),
        sac.SegmentedItem(label="规章管理", icon="list-check"),
    ], align="center", color="blue")

    if tab == "规章录入":
        _regImport(conn, cur)
    elif tab == "分类管理":
        _regCategory(conn, cur)
    elif tab == "按ID修改":
        _regModifyById(conn, cur)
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
        if st.session_state.get("_reg_last_file") != fname:
            st.session_state["reg_name"] = os.path.splitext(fname)[0]
            st.session_state["_reg_last_file"] = fname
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
    target_single = tc1.number_input("单选目标数", 0, 200, 40, help="该规章题库单选题总量目标")
    target_multi = tc2.number_input("多选目标数", 0, 200, 20)
    target_judge = tc3.number_input("判断目标数", 0, 200, 20)

    gen_points = st.toggle("同时提炼知识点", value=True)
    gen_questions = st.toggle("同时生成练习题", value=True)

    if st.button("开始导入", type="primary", disabled=not (uploaded and reg_name.strip())):
        name = reg_name.strip()
        path = _save_upload(uploaded)
        with st.spinner("解析Word..."):
            text = rf.extract_docx_text(path)
        if not text:
            st.error("Word未提取到文字内容")
            return
        st.caption(f"提取正文 {len(text)} 字")

        reg_row = next((r for r in existing if r[1] == name), None)
        if reg_row:
            reg_id = reg_row[0]
            rf.append_regulation_content(conn, cur, reg_id, text, uploaded.name)
            st.info(f"追加到已有规章 [{name}] ID={reg_id}")
        else:
            reg_id = rf.add_regulation(conn, cur, name, cat_id_map[chosen_cat], uploaded.name, text)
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
                    total_q += rf.insert_questions(conn, cur, reg_id, all_q, pid, ai_model)
            progress.progress((idx + 1) / n_chunks)

        st.success(f"导入完成：新增知识点 {total_points} 条，题目 {total_q} 道")
        st.caption("题目已直接入库，可在【按ID修改】中检索修正")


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


def _regModifyById(conn, cur):
    st.markdown("##### 按ID检索修改")
    mod_type = st.radio("对象", ["知识点", "题目"], horizontal=True)
    obj_id = st.number_input(f"{mod_type}ID", min_value=1, step=1)
    if st.button("显示", key="regmod_show"):
        if mod_type == "知识点":
            row = rf.get_point(conn, cur, obj_id)
            if not row:
                st.error("未找到该知识点")
                return
            title = st.text_input("标题", value=row[2], key="pmod_title")
            content = st.text_area("内容", value=row[3], height=200, key="pmod_content")
            c1, c2 = st.columns(2)
            if c1.button("更新"):
                rf.update_point(conn, cur, obj_id, title, content)
                st.success("已更新")
            if c2.button("删除"):
                rf.delete_point(conn, cur, obj_id)
                st.success("已删除")
                st.rerun()
        else:
            row = rf.get_question(conn, cur, obj_id)
            if not row:
                st.error("未找到该题目")
                return
            question = st.text_area("题目", value=row[3], key="qmod_q")
            qOption = st.text_input("选项(分号分隔)", value=row[4] or "", key="qmod_o")
            qAnswer = st.text_input("答案(单选填数字;多选填0;1;判断填0或1)", value=row[5] or "", key="qmod_a")
            qType = st.selectbox("题型", ["单选题", "多选题", "判断题"],
                                 index=["单选题","多选题","判断题"].index(row[6]) if row[6] in ("单选题","多选题","判断题") else 0, key="qmod_t")
            qAnalysis = st.text_area("解析", value=row[7] or "", height=120, key="qmod_an")
            c1, c2 = st.columns(2)
            if c1.button("更新"):
                rf.update_question(conn, cur, obj_id, question, qOption, qAnswer, qType, qAnalysis)
                st.success("已更新")
            if c2.button("删除"):
                rf.delete_question(conn, cur, obj_id)
                st.success("已删除")
                st.rerun()


def _regManage(conn, cur):
    st.markdown("##### 规章列表")
    keyword = st.text_input("按规章名检索", key="regm_kw")
    regs = rf.get_regulations(conn, cur, keyword=keyword or None)
    if not regs:
        st.info("暂无规章")
        return
    for r in regs:
        with st.expander(f"{r[1]}  [{r[3]}]  知识点{r[7]}条 / 题目{r[6]}道"):
            st.caption(f"ID={r[0]}  来源文件={r[2] or '-'}")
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
        cur.execute("SELECT DISTINCT regID FROM reg_points WHERE pointTitle LIKE %s OR pointContent LIKE %s",
                    (f"%{keyword}%", f"%{keyword}%"))
        ids = [r[0] for r in cur.fetchall()]
        cur.execute("SELECT DISTINCT regID FROM reg_questions WHERE question LIKE %s", (f"%{keyword}%",))
        ids += [r[0] for r in cur.fetchall()]
        for rid in set(ids):
            row = rf.get_regulation(conn, cur, rid)
            if row:
                regs.append((row[0], row[1], row[2], None, row[3], row[5], 0, 0))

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

    state = st.session_state["reg_practice"]
    # 切换规章或重新抽题时重置
    if st.button("重新抽题", key="reg_prac_redraw") or state["regID"] != reg_id:
        state["questions"] = rf.draw_practice_questions(conn, cur, reg_id, 10, 5, 5)
        state["answers"] = {}
        state["submitted"] = False
        state["regID"] = reg_id
        st.rerun()

    questions = state["questions"]
    if not questions:
        st.info("题库不足，请联系管理员补充题目")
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
