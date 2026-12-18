# coding utf-8
"""职鉴学习模块 UI：工种/职级筛选 + 知识点/练习（不考试、不留痕）。"""
import streamlit as st

import profCategory as pc
import profFunc as pf
from app.state import K

N_SINGLE = 10
N_MULTI = 5
N_JUDGE = 5


def _init_practice_state():
    if K.prof_practice not in st.session_state:
        st.session_state[K.prof_practice] = {
            "questions": [],
            "answers": {},
            "submitted": False,
            "combo": None,
        }


def profLearnPage(conn, cur):
    st.subheader(":green[职鉴理论学习]", divider="blue")
    st.caption("仅用于理论知识学习和练习，不组织考试，不记录成绩。")
    if K.prof_ready not in st.session_state:
        pf.ensure_prof_tables(conn, cur)
        st.session_state[K.prof_ready] = True
    _init_practice_state()

    trades = pf.get_trades(conn, cur)
    levels = pf.get_levels(conn, cur)
    if not trades or not levels:
        st.error("工种或职级字典初始化失败，请联系管理员。")
        return

    trade_names = [r[1] for r in trades]
    level_names = [r[1] for r in levels]

    col1, col2 = st.columns([1, 3])
    with col1:
        trade_name = st.selectbox("工种", trade_names, key="prof_learn_trade")
        category = st.selectbox(
            "大类", [pc.ALL_CATEGORIES] + list(pc.CATEGORIES),
            key="prof_learn_cat",
        )
    with col2:
        level_name = st.segmented_control(
            "职级", level_names, default=level_names[0], key="prof_learn_level"
        )
        keyword = st.text_input("检索知识点关键词", key="prof_learn_kw")
    level_name = level_name or level_names[0]

    trade_id = next(r[0] for r in trades if r[1] == trade_name)
    level_id = next(r[0] for r in levels if r[1] == level_name)

    tab1, tab2 = st.tabs(["知识点", "练习"], on_change="rerun")
    if tab1.open:
        with tab1:
            pts = pf.get_points(conn, cur, trade_id, level_id, keyword or None, category)
            if not pts:
                st.info("当前筛选条件下暂无已审核知识点，请联系管理员导入学习资料。")
            for p in pts:
                with st.expander(f"**{p[1]}**", expanded=False):
                    st.markdown(p[2])

    if tab2.open:
        with tab2:
            _profPractice(conn, cur, trade_id, level_id, category)


def _ans_display(qAnswer, qType):
    ans = str(qAnswer or "").strip()
    if not ans:
        return "未作答"
    if qType == "判断题":
        return "正确" if ans == "1" else "错误"
    return ";".join(chr(65 + int(i)) for i in ans.split(";") if i != "")


def _profPractice(conn, cur, trade_id, level_id, category):
    total = N_SINGLE + N_MULTI + N_JUDGE
    st.markdown(f"##### 练习：单选{N_SINGLE} / 多选{N_MULTI} / 判断{N_JUDGE}，共{total}题")
    st.caption("练习仅用于学习，不记分、不留痕；可随时重新抽题")

    state = st.session_state[K.prof_practice]
    combo = (trade_id, level_id, category)

    if st.button("重新抽题", key="prof_prac_redraw") or state["combo"] != combo:
        state["questions"] = pf.draw_practice_questions(
            conn, cur, trade_id, level_id, N_SINGLE, N_MULTI, N_JUDGE, category
        )
        state["answers"] = {}
        state["submitted"] = False
        state["combo"] = combo
    elif not state["questions"]:
        state["questions"] = pf.draw_practice_questions(
            conn, cur, trade_id, level_id, N_SINGLE, N_MULTI, N_JUDGE, category
        )
        state["combo"] = combo

    questions = state["questions"]
    counts = pf.count_reviewed_questions(conn, cur, trade_id, level_id, category)
    short = [
        f"{name}需{need}道(现有{counts.get(name, 0)}道)"
        for name, need in (("单选题", N_SINGLE), ("多选题", N_MULTI), ("判断题", N_JUDGE))
        if counts.get(name, 0) < need
    ]
    if short:
        st.warning("已审核题不足：" + "、".join(short) + "，请先导入并审核题目。")
    if not questions:
        st.info("当前工种/职级暂无可练习的已审核题目，请联系管理员导入学习资料。")
        return

    if not state["submitted"]:
        with st.form("prof_practice_form", border=False):
            for idx, q in enumerate(questions):
                qid, question, qOption, qAnswer, qType, qAnalysis = q
                with st.container(border=True):
                    st.markdown(f"**第{idx+1}题 [{qType}]** {question}")
                    options = qOption.split(";") if qOption else []
                    answer_key = f"profans_{trade_id}_{level_id}_{category}_{qid}"
                    if qType == "多选题":
                        picked = []
                        for i, o in enumerate(options):
                            if st.checkbox(f"{chr(65+i)}. {o}", key=f"{answer_key}_{i}"):
                                picked.append(str(i))
                        state["answers"][qid] = ";".join(picked)
                    elif qType == "判断题":
                        chosen = st.radio(
                            "选择答案", ["正确", "错误"], index=None,
                            key=answer_key, horizontal=True,
                        )
                        state["answers"][qid] = (
                            "1" if chosen == "正确" else "0"
                        ) if chosen is not None else ""
                    else:
                        display = [f"{chr(65+i)}. {o}" for i, o in enumerate(options)]
                        chosen = st.radio(
                            "选择答案", display, index=None,
                            key=answer_key, horizontal=True,
                        )
                        state["answers"][qid] = (
                            str(display.index(chosen)) if chosen is not None else ""
                        )
            submitted = st.form_submit_button("提交练习", type="primary")
        if submitted:
            state["submitted"] = True
            st.rerun()
    else:
        correct = 0
        for idx, q in enumerate(questions):
            qid, question, qOption, qAnswer, qType, qAnalysis = q
            user_ans = state["answers"].get(qid, "")
            ok = set(filter(None, str(user_ans).split(";"))) == set(
                filter(None, str(qAnswer).split(";"))
            )
            if ok:
                correct += 1
            icon = ":green[✔]" if ok else ":red[✘]"
            with st.container(border=True):
                st.markdown(f"{icon} **第{idx+1}题 [{qType}]** {question}")
                st.caption(
                    f"正确答案: {_ans_display(qAnswer, qType)}  你的答案: {_ans_display(user_ans, qType)}"
                )
                st.markdown(f"解析: {qAnalysis}")
        st.success(f"练习完成：答对 {correct}/{len(questions)} 题")
        st.caption("练习结果不保存，重新抽题可再练")
