# -*- coding: utf-8 -*-
"""考试模式：共享试卷预生成（管理员/督学）与考生选场次、开始考试、断线恢复。"""
import datetime
import time

import streamlit as st

from app.audit import updateKeyAction
from app.services.exam_paper import (
    canDeleteExamSession,
    createExamSession,
    deleteExamSession,
    ensureExamPaperSchema,
    examPaperTableName,
    findDuplicateExamSession,
    formatExamDate,
    generateSharedPaperForSession,
    getExamQuesType,
    listExamSessionsForCandidate,
    listExamSessionsForGeneration,
    prepareExamEntry,
    tableExists,
    timestampToDate,
    updateExamSession,
)
from app.state import K
from app.ui.common import clearAnswerWidgetState
from commFunc import getParam, updateActionUser


def _applyExamEntryState(examID, examName, info):
    clearAnswerWidgetState()
    st.session_state.pop(K.exam_face_verified, None)
    st.session_state[K.examID] = examID
    st.session_state[K.examName] = examName
    st.session_state[K.examFinalTable] = info["examFinalTable"]
    st.session_state[K.examTable] = info.get("examTable", "")
    st.session_state[K.examStartTime] = int(info["examStartTime"])
    st.session_state[K.curQues] = 0
    st.session_state[K.confirmSubmit] = False
    st.session_state[K.flagCompleted] = False
    st.session_state[K.goto] = False
    st.session_state[K.radioCompleted] = False
    st.session_state[K.calcScore] = False
    st.session_state[K.delExam] = False
    st.session_state[K.trainingID] = str(time.strftime('%Y%m%d%H%M%S', time.localtime(int(time.time()))))
    st.session_state[K.examChosen] = True


def _renderPaperFlash():
    flash = st.session_state.pop(K.examPaperFlash, None)
    if not flash:
        return
    kind, message = flash
    if kind == "success":
        st.success(message)
    else:
        st.error(message)


def _renderCreateSessionForm(stationCN):
    nonce = st.session_state.get("exam_session_create_nonce", 0)
    with st.expander("新建考试场次", expanded=False, icon=":material/calendar_month:"):
        examName = st.text_input(
            "考试名称",
            value="",
            help="名称不能设置为练习题库(此为保留题库)；提交前自动查重",
            key=f"exam_session_create_name_{nonce}",
        )
        cleanName = examName.replace("\n", "").replace("\t", "").strip()
        dup = findDuplicateExamSession(cleanName, stationCN) if cleanName else None
        if not cleanName:
            st.caption("请输入考试名称")
        elif cleanName == "练习题库":
            st.error("考试名称不能设置为练习题库(此为保留题库)")
        elif dup:
            st.error(f"查重未通过：本站室已存在同名考试场次「{dup[1]}」（场次ID：{dup[0]}）")
        else:
            st.success("查重通过：本站室该考试名称未被使用")
        col1, col2 = st.columns(2)
        startDate = col1.date_input(
            "请设置考试开始日期",
            min_value=datetime.date.today(),
            max_value=datetime.date.today() + datetime.timedelta(days=180),
            value=datetime.date.today() + datetime.timedelta(days=1),
            help="考试生效日期，考生从该日期0点起可参加；开考前可重复生成/覆盖共享试卷",
            key=f"exam_session_create_start_{nonce}",
        )
        validDate = col2.date_input(
            "请设置考试有效期截止日期",
            min_value=datetime.date.today() + datetime.timedelta(days=1),
            max_value=datetime.date.today() + datetime.timedelta(days=180),
            value=datetime.date.today() + datetime.timedelta(days=3),
            help="有效期截止日23:59:59；开始日期不能晚于截止日期",
            key=f"exam_session_create_valid_{nonce}",
        )
        dateInvalid = startDate > validDate
        if dateInvalid:
            st.error("开始日期不能晚于有效期截止日期")
        disabled = (not cleanName) or cleanName == "练习题库" or bool(dup) or dateInvalid
        if st.button("添加考试场次", disabled=disabled):
            ok, message, _ = createExamSession(cleanName, stationCN, startDate, validDate)
            if ok:
                updateKeyAction(f"新建考试场次{cleanName}")
                updateActionUser(
                    st.session_state[K.userName], "新建考试场次", st.session_state.get(K.loginTime, int(time.time())),
                )
                st.session_state["exam_session_create_nonce"] = nonce + 1
            st.session_state[K.examPaperFlash] = ("success" if ok else "error", message)
            st.rerun()


def _renderSessionEditForm(examID, examName, startTs, validTs, stationCN, started):
    with st.expander("调整场次", expanded=False, icon=":material/tune:"):
        with st.form(f"exam_session_edit_form_{examID}"):
            newName = st.text_input("考试名称", value=examName, key=f"exam_session_edit_name_{examID}")
            col1, col2 = st.columns(2)
            today = datetime.date.today()
            oldValidDate = timestampToDate(validTs) or (today + datetime.timedelta(days=1))
            maxDate = max(today + datetime.timedelta(days=180), oldValidDate)
            if started:
                if startTs > 0:
                    col1.date_input(
                        "考试开始日期（已生效，不可调整）",
                        value=timestampToDate(startTs),
                        disabled=True,
                        key=f"exam_session_edit_start_{examID}",
                    )
                else:
                    col1.text_input(
                        "考试开始日期（已生效，不可调整）",
                        value="立即生效",
                        disabled=True,
                        key=f"exam_session_edit_start_{examID}",
                    )
                newStartDate = None
                newValidDate = col2.date_input(
                    "有效期截止日期（只能延长）",
                    min_value=oldValidDate,
                    max_value=maxDate,
                    value=oldValidDate,
                    key=f"exam_session_edit_valid_{examID}",
                )
            else:
                oldStartDate = timestampToDate(startTs) or (today + datetime.timedelta(days=1))
                newStartDate = col1.date_input(
                    "考试开始日期",
                    min_value=today,
                    max_value=max(today + datetime.timedelta(days=180), oldStartDate),
                    value=oldStartDate,
                    key=f"exam_session_edit_start_{examID}",
                )
                newValidDate = col2.date_input(
                    "有效期截止日期",
                    min_value=min(today + datetime.timedelta(days=1), oldValidDate),
                    max_value=maxDate,
                    value=oldValidDate,
                    key=f"exam_session_edit_valid_{examID}",
                )
                st.caption("开始日期设为今天将立即生效，生效后不可重新生成试卷")
            submitted = st.form_submit_button("保存调整")
        if submitted:
            ok, message = updateExamSession(examID, stationCN, newName, newStartDate, newValidDate)
            if ok:
                updateKeyAction(f"调整考试场次{examName}->{newName.strip()}")
                updateActionUser(
                    st.session_state[K.userName], "调整考试场次", st.session_state.get(K.loginTime, int(time.time())),
                )
            st.session_state[K.examPaperFlash] = ("success" if ok else "error", message)
            st.rerun()
        deletable, reason = canDeleteExamSession(examID, stationCN)
        if deletable:
            with st.popover("删除场次", icon=":material/delete:", width="content"):
                st.warning(f"确认删除场次「{examName}」？删除后不可恢复。")
                if st.button("确认删除", key=f"exam_session_delete_confirm_{examID}", type="primary"):
                    ok, message = deleteExamSession(examID, stationCN)
                    if ok:
                        updateKeyAction(f"删除考试场次{examName}")
                        updateActionUser(
                            st.session_state[K.userName], "删除考试场次", st.session_state.get(K.loginTime, int(time.time())),
                        )
                    st.session_state[K.examPaperFlash] = ("success" if ok else "error", message)
                    st.rerun()
        else:
            st.caption(f"不可删除：{reason}")


def _renderGenerationPanel(stationCN, quesType, examRandom=False):
    st.subheader("考试场次与试卷生成", divider="orange")
    st.caption("按当前站室与考试场次生成同一张试卷；开始日期之前可重复生成并覆盖旧试卷，开始后不可重新生成。")
    if examRandom:
        st.warning(
            "当前站室已开启「考试题库每次随机生成」：考生进入场次时各自随机生成不同试卷，不使用共享试卷。"
            "如需按场次生成同一张共享试卷，请先在「系统维护 → 参数设置 → 考试参数设置」关闭该开关。",
            icon="⚠️",
        )
    sessions = listExamSessionsForGeneration(stationCN)
    if not sessions:
        st.info("当前站室暂无考试场次，请先在上方「新建考试场次」添加")
        return
    now = int(time.time())
    for row in sessions:
        examID, examName, startDate, validDate = row[0], row[1], row[2], row[3]
        startTs, validTs = int(startDate or 0), int(validDate or 0)
        started = startTs <= now
        templateExists = tableExists(examPaperTableName(examID))
        with st.container(border=True):
            st.markdown(f"**{stationCN}｜{examName}**")
            st.caption(
                f"场次ID：{examID}　｜　对应试卷：{stationCN}·{examName}"
                f"　｜　开始日期：{formatExamDate(startTs)}　｜　有效期截止：{formatExamDate(validTs)}"
            )
            if examRandom:
                st.caption("状态：随机模式，考生进入该场次时各自随机生成试卷，无需生成共享试卷")
            elif now > validTs:
                st.caption("状态：已过期，不能生成试卷")
            elif templateExists and started:
                st.caption("状态：已生成（考试已生效，不能重新生成）")
            else:
                if templateExists:
                    st.caption("状态：已生成（开考前可重新生成并覆盖）")
                    buttonLabel = "重新生成试卷"
                else:
                    st.caption("状态：尚未生成")
                    buttonLabel = "生成试卷"
                if st.button(buttonLabel, key=f"exam_paper_gen_{examID}"):
                    ok, message = generateSharedPaperForSession(examID, examName, startTs, validTs, stationCN, quesType)
                    if ok:
                        updateKeyAction(f"生成考试试卷({examName})")
                        updateActionUser(
                            st.session_state[K.userName], "生成考试试卷", st.session_state.get(K.loginTime, int(time.time())),
                        )
                    st.session_state[K.examPaperFlash] = ("success" if ok else "error", message)
                    st.rerun()
            _renderSessionEditForm(examID, examName, startTs, validTs, stationCN, started)


def _renderCandidatePanel(stationCN, quesType, examRandom):
    st.subheader("参加考试", divider="blue")
    if st.session_state.get(K.examChosen) and st.session_state.get(K.examFinalTable) and tableExists(st.session_state.get(K.examFinalTable)):
        st.info(f"你正在参加场次「{st.session_state.get(K.examName, '')}」，请点击左侧「开始考试」继续作答。", icon="ℹ️")
        return
    sessions = listExamSessionsForCandidate(stationCN)
    if not sessions:
        st.info("当前没有可参加的考试场次", icon="ℹ️")
        return
    sessionMap = {row[0]: row for row in sessions}
    selectedID = st.selectbox(
        "请选择考试场次",
        options=list(sessionMap.keys()),
        index=None,
        format_func=lambda eid: (
            f"{sessionMap[eid][1]}（开始：{formatExamDate(sessionMap[eid][2])}，截止：{formatExamDate(sessionMap[eid][3])}）"
        ),
        key="exam_session_select",
    )
    if not selectedID:
        return
    if st.button("开始考试", key="exam_start_button"):
        examID, examName, startDate, validDate = sessionMap[selectedID]
        ok, message, info = prepareExamEntry(
            examID, examName, startDate, validDate, stationCN,
            st.session_state[K.userName], examRandom, quesType,
        )
        if not ok:
            st.error(message)
            return
        _applyExamEntryState(examID, examName, info)
        updateActionUser(
            st.session_state[K.userName],
            "恢复考试" if info.get("resumed") else "开始考试",
            st.session_state.get(K.loginTime, int(time.time())),
        )
        st.session_state[K.examPaperFlash] = ("success", message)
        st.rerun()


def renderExamSessionPage():
    ensureExamPaperSchema()
    st.markdown("### <font face='微软雅黑' color=red><center>选择考试</center></font>", unsafe_allow_html=True)
    stationCN = st.session_state[K.StationCN]
    examRandom = bool(getParam("考试题库每次随机生成", stationCN))
    st.session_state[K.examRandom] = examRandom
    _renderPaperFlash()
    quesType = getExamQuesType(stationCN)
    _renderCandidatePanel(stationCN, quesType, examRandom)


def renderExamGenerationPage():
    ensureExamPaperSchema()
    st.markdown("### <font face='微软雅黑' color=red><center>生成试卷</center></font>", unsafe_allow_html=True)
    if st.session_state[K.userType] not in ("admin", "supervisor"):
        st.error("无权访问")
        return
    stationCN = st.session_state[K.StationCN]
    _renderPaperFlash()
    examRandom = bool(getParam("考试题库每次随机生成", stationCN))
    st.session_state[K.examRandom] = examRandom
    quesType = getExamQuesType(stationCN)
    _renderCreateSessionForm(stationCN)
    _renderGenerationPanel(stationCN, quesType, examRandom)
