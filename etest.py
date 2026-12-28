# coding utf-8
import re
import time


def _patchProactorConnReset():
    """过滤 Windows asyncio Proactor 连接被远端重置时的 shutdown 异常日志。

    对端断开后 socket.shutdown() 可能抛 ConnectionResetError（WinError 10054），
    asyncio 默认回调会打印整段 Traceback 并跳过后续关闭清理；这里吞掉该清理异常。
    """
    try:
        import asyncio.proactor_events as pe
        import socket
    except Exception:
        return
    cls = getattr(pe, "_ProactorBasePipeTransport", None)
    if cls is None or getattr(cls, "_etestConnLostPatched", False):
        return

    def _call_connection_lost(self, exc):
        if self._called_connection_lost:
            return
        try:
            self._protocol.connection_lost(exc)
        finally:
            if self._sock is not None and hasattr(self._sock, "shutdown") and self._sock.fileno() != -1:
                try:
                    self._sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            if self._sock is not None:
                try:
                    self._sock.close()
                except OSError:
                    pass
            self._sock = None
            server = self._server
            if server is not None:
                server._detach()
                self._server = None
            self._called_connection_lost = True

    cls._call_connection_lost = _call_connection_lost
    cls._etestConnLostPatched = True


_patchProactorConnReset()

import streamlit as st
import streamlit_antd_components as sac
from streamlit_extras.metric_cards import style_metric_cards

import profAdminUI
import profPracUI
import profUI
import regUI
from app.audit import updateKeyAction
from app.config import APP_VERSION, APPNAME_CN, LOGIN_TOKEN_KEY
from app.db import close_session, session
from app.paths import COMPONENTS, IMAGES
from app.services.ai_judge import (MANUAL_ANALYSIS_MARKER, aiAnalysisJson_AI,
                                   analysis_block_options,
                                   delete_question_analysis,
                                   editable_analysis_text,
                                   get_question_analysis, is_answer_consistent,
                                   normalize_markdown_text,
                                   render_option_analysis_markdown,
                                   save_manual_analysis,
                                   save_question_analysis, save_rag_analysis)
from app.services.ai_mode import is_local_mode
from app.services.auto_audit import _build_eval_q, judge_rag_hit
from app.services.exam_paper import ensureExamPaperSchema, markExamAttemptSubmitted
from app.services.knowledge_gap import upsert_gap
from app.services.rag_client import (displayifyText, displaySource,
                                     missing_targets_from_result,
                                     retrieve_for_practice,
                                     retrieve_supplement)
from app.state import K
from app.ui.account import changePassword, resetPassword
from app.ui.common import (ANSWER_WIDGET_PREFIXES, aboutInfo, changelog,
                           displayAppInfo_static, displaySmallClock,
                           displayUserManual, displayVisitCounter_static,
                           getAppVerInfo, ls_remove, ls_set)
from app.ui.demo import demo1, demo2
from app.ui.exam_session import renderExamGenerationPage
from app.ui.knowledge_gaps import page_knowledge_gaps
from app.ui.knowledge_qa import page_knowledge_qa
from app.ui.login import (check_session_timeout, get_users_portrait, login,
                          logout, render_exam_face_gate,
                          restore_login_from_token, touch_session)
from app.ui.query import displayKeyAction, page_query, userStatus
from app.ui.questions import (_ensure_question_audit_column,
                              _ensure_question_manual_verified_column, dbfunc,
                              quesModify)
from app.ui.rag_settings import get_rag_enabled, page_rag_settings
from app.ui.settings import (dbBackup, dboutput, ensureAIModelSubParams,
                             getAllStations, page_data_entry, page_settings,
                             updateAIModelSetting)
from app.ui.study import studyinfo, userRanking, wrongBookAnalysis
from app.ui.training import (page_generate, recommendedQuestions,
                             saveTrainingResult, smartTraining,
                             trainingDashboard)
from commFunc import (answers_equal, execute_sql, execute_sql_and_commit,
                      getParam, updateActionUser)

st.set_page_config(
    page_title=APPNAME_CN,
    page_icon=":open_book:",
    layout="wide",
)

# cSpell:ignoreRegExp /[^\s]{16,}/
# cSpell:ignoreRegExp /\b[A-Z]{3,15}\b/g
# cSpell:ignoreRegExp /\b[A-Z]\b/g


def cachedParam(paramName):
    """考试期间缓存考站参数, 避免每次 fragment 重跑都查 setup_ 表"""
    cache = st.session_state.get(K.paramCache)
    if cache is None:
        cache = {}
        st.session_state[K.paramCache] = cache
    key = (st.session_state[K.StationCN], paramName)
    if key not in cache:
        cache[key] = getParam(paramName, st.session_state[K.StationCN])
    return cache[key]


def getExamAIOptions():
    """练习模式的大模型下拉选项: 缓存一次, 模型切换后由 updateAIModelSetting 失效"""
    _, cur = session()
    cache = st.session_state.get(K.aiOptionCache)
    if cache is not None:
        return cache[0], cache[1]
    AIOption, AIOptionIndex = [], 0
    sql = f"SELECT paramName, param from setup_{st.session_state[K.StationCN]} where paramType = 'others' and paramName like '%大模型' order by ID"
    for index, value in enumerate(execute_sql(cur, sql) or []):
        AIOption.append(value[0])
        if value[1] == 1:
            AIOptionIndex = index
    st.session_state[K.aiOptionCache] = (AIOption, AIOptionIndex)
    return AIOption, AIOptionIndex


def getExamRows(force=False):
    """整卷缓存: fragment 每次重跑不再 SELECT 全表"""
    _, cur = session()
    table = st.session_state[K.examFinalTable]
    cache = st.session_state.get(K.examRowsCache)
    if force or not cache or cache.get("table") != table:
        # 存成 list: 后续解析保存/删除要在缓存里原地替换某一题
        rows = list(execute_sql(cur, "SELECT * from " + table + " order by ID") or [])
        cache = {"table": table, "rows": rows}
        st.session_state[K.examRowsCache] = cache
        st.session_state[K.examAnswers] = {}
        for each in rows:
            if each[6] not in (None, ""):
                st.session_state[K.examAnswers][int(each[0])] = str(each[6])
    return cache["rows"]


def updateCachedAnalysis(qid, analysisText):
    """AI 解析保存/删除后同步回整卷缓存, 否则切题回来读到的还是保存前的旧解析"""
    cache = st.session_state.get(K.examRowsCache)
    if not cache:
        return
    rows = list(cache.get("rows") or [])
    for index, each in enumerate(rows):
        if int(each[0]) == int(qid):
            merged = list(each)
            merged[5] = "" if analysisText is None else analysisText
            rows[index] = merged
            break
    cache["rows"] = rows
    st.session_state[K.examRowsCache] = cache


def effectiveAnswer(row):
    """内存答案优先于库内答案, 保证作答后统计/答题卡立即正确"""
    answers = st.session_state.get(K.examAnswers) or {}
    saved = answers.get(int(row[0]))
    if saved is not None:
        return str(saved)
    return "" if row[6] is None else str(row[6])


def rowWithAnswer(row):
    merged = list(row)
    merged[6] = effectiveAnswer(row)
    return merged


def recordAnswer(qid, answerText):
    """作答只写内存并标记待下库, 由切题/交卷统一 flush"""
    touch_session()
    answers = st.session_state.get(K.examAnswers)
    if answers is None:
        answers = {}
        st.session_state[K.examAnswers] = answers
    answers[int(qid)] = "" if answerText is None else str(answerText)
    st.session_state[K.answer] = answers[int(qid)]
    st.session_state[K.dirtyAnswerQid] = int(qid)


def flushPendingAnswer():
    """把待下库的答案写入 exam_final_ 表(切题/交卷时调用)"""
    qid = st.session_state.get(K.dirtyAnswerQid)
    if qid is None:
        return
    answers = st.session_state.get(K.examAnswers) or {}
    st.session_state[K.dirtyAnswerQid] = None
    st.session_state[K.answer] = str(answers.get(int(qid), ""))
    updateAnswer(qid)


def updateAnswer(userQuesID):
    # 注意: 不能用 @st.fragment 装饰, fragment 回调会延后到主脚本之后执行, 导致统计慢一拍
    conn, cur = session()
    sql = (f"UPDATE {st.session_state[K.examFinalTable]} set userAnswer = %s, userName = %s "
           "where ID = %s")
    execute_sql_and_commit(conn, cur, sql,
                           (str(st.session_state[K.answer]), st.session_state[K.userName], userQuesID))
    sql = (f"SELECT Question, qAnswer, qType, userAnswer, userName, qOption, qAnalysis, SourceType "
           f"from {st.session_state[K.examFinalTable]} where ID = %s")
    judTable = execute_sql(cur, sql, (userQuesID,))[0]
    if judTable[1] == judTable[3]:
        sql = ("UPDATE morepractise set WrongTime = WrongTime - 1 "
               "where Question = %s and qType = %s and userName = %s")
        execute_sql_and_commit(conn, cur, sql, (judTable[0], judTable[2], judTable[4]))
        sql = "UPDATE users set userRanking = userRanking + 1 where userName = %s"
        execute_sql_and_commit(conn, cur, sql, (st.session_state[K.userName],))
    else:
        sql = "SELECT ID from morepractise where Question = %s and qType = %s and userName = %s"
        if execute_sql(cur, sql, (judTable[0], judTable[2], judTable[4])):
            sql = ("UPDATE morepractise set WrongTime = WrongTime + 1, userAnswer = %s "
                   "where Question = %s and qType = %s and userName = %s and trainingID <> %s")
            execute_sql_and_commit(conn, cur, sql,
                                   (judTable[3], judTable[0], judTable[2], judTable[4],
                                    st.session_state[K.trainingID]))
        else:
            sql = ("INSERT INTO morepractise(Question, qOption, qAnswer, qType, qAnalysis, userAnswer, "
                   "userName, WrongTime, StationCN, SourceType, trainingID) "
                   "VALUES(%s, %s, %s, %s, %s, %s, %s, 1, %s, %s, %s)")
            execute_sql_and_commit(conn, cur, sql,
                                   (judTable[0], judTable[5], judTable[1], judTable[2], judTable[6],
                                    judTable[3], judTable[4], st.session_state[K.StationCN],
                                    judTable[7], st.session_state[K.trainingID]))
    execute_sql_and_commit(conn, cur, sql="DELETE from morepractise where WrongTime < 1")


@st.dialog("考试成绩")
def score_dialog(userScore, passScore, correctCount, wrongCount):
    conn, cur = session()
    examDate = int(time.mktime(time.strptime(time.strftime("%Y-%m-%d %H:%M:%S", time.localtime()), "%Y-%m-%d %H:%M:%S")))
    if userScore >= passScore:
        flagPass = 1
    else:
        flagPass = 0
    st.write(f"考生ID:  {st.session_state[K.userName]}")
    st.write(f"考生姓名: {st.session_state[K.userCName]}")
    st.write(f"考试时间: {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(examDate))}")
    st.divider()
    st.subheader(f"考试成绩: {userScore} 分 / 合格分数线为 {passScore} 分")
    st.write(f"答对题目数: :green[{correctCount} 题]　答错题目数: :red[{wrongCount} 题]（含未作答）")
    if flagPass == 1:
        st.subheader("考试结果: :blue[通过] 👏")
        st.balloons()
    else:
        st.subheader("考试结果: :red[未通过] 🤪")
        st.snow()
    if st.session_state[K.examType] == "training":
        st.write("练习模式成绩不计入考试记录, 已计入培训效果看板")
    if st.session_state[K.examType] == "exam" and st.session_state[K.calcScore]:
        sql = ("INSERT INTO examresult(userName, userCName, examScore, examDate, examPass, examName) "
               "VALUES(%s, %s, %s, %s, %s, %s)")
        execute_sql_and_commit(conn, cur, sql,
                               (st.session_state[K.userName], st.session_state[K.userCName],
                                userScore, examDate, flagPass, st.session_state[K.examName]))
        if st.session_state.get(K.examID):
            markExamAttemptSubmitted(
                st.session_state[K.examID],
                st.session_state[K.userName],
                st.session_state.get(K.examFinalTable, ""),
                st.session_state.get(K.examTable, ""),
            )
        updateKeyAction(f"提交考试({st.session_state[K.examName]}, 成绩{userScore}, {'通过' if flagPass else '未通过'})")
    st.session_state[K.calcScore] = False
    buttonScore = st.button("确定")
    if buttonScore:
        st.session_state[K.delExam] = True
        if st.session_state[K.examType] == "exam" and st.session_state[K.calcScore]:
            logout()
        else:
            st.rerun(scope="app")


def calcScore():
    # 交卷前把内存里的最后一题答案落库, 否则算分读不到
    conn, cur = session()
    flushPendingAnswer()
    st.session_state[K.examStartTime] = int(time.time())
    st.session_state[K.confirmSubmit] = True
    st.session_state[K.curQues] = 0
    st.session_state[K.flagCompleted] = False
    quesScore = getParam("单题分值", st.session_state[K.StationCN])
    passScore = getParam("合格分数线", st.session_state[K.StationCN])
    userScore = 0
    correctCount = 0
    sql = (f"SELECT qAnswer, qType, userAnswer, Question, qOption, qAnalysis, userName, SourceType "
           f"from {st.session_state[K.examFinalTable]} where userName = %s order by ID")
    rows = execute_sql(cur, sql, (st.session_state[K.userName],))
    # 练习模式按照生成试题的80%作为合格分线, 考试模式读取管理员设置的分数线
    if st.session_state[K.examType] == "training":
        passScore = int(len(rows) * quesScore * 0.8)
    for row in rows:
        if answers_equal(row[0], row[2], row[1]):
            correctCount += 1
            userScore += quesScore
            sql = "UPDATE users set userRanking = userRanking + 1 where userName = %s"
            execute_sql_and_commit(conn, cur, sql, (st.session_state[K.userName],))
            sql = "SELECT ID from morepractise where Question = %s and qType = %s and userName = %s"
            if execute_sql(cur, sql, (row[3], row[1], row[6])):
                sql = ("UPDATE morepractise set WrongTime = WrongTime - 1 "
                       "where Question = %s and qType = %s and userName = %s")
                execute_sql_and_commit(conn, cur, sql, (row[3], row[1], row[6]))
            execute_sql_and_commit(conn, cur, sql="DELETE from morepractise where WrongTime < 1")
        else:
            sql = "SELECT ID from morepractise where Question = %s and qType = %s and userName = %s"
            if not execute_sql(cur, sql, (row[3], row[1], row[6])):
                sql = ("INSERT INTO morepractise(Question, qOption, qAnswer, qType, qAnalysis, "
                       "userAnswer, userName, WrongTime, StationCN, SourceType, trainingID) "
                       "VALUES(%s, %s, %s, %s, %s, %s, %s, 1, %s, %s, %s)")
                execute_sql_and_commit(conn, cur, sql,
                                       (row[3], row[4], row[0], row[1], row[5], row[2], row[6],
                                        st.session_state[K.StationCN], row[7],
                                        st.session_state[K.trainingID]))
            else:
                sql = ("UPDATE morepractise set WrongTime = WrongTime + 1, userAnswer = %s "
                       "where Question = %s and qType = %s and userName = %s and trainingID <> %s")
                execute_sql_and_commit(conn, cur, sql,
                                       (row[2], row[3], row[1], row[6],
                                        st.session_state[K.trainingID]))
    wrongCount = len(rows) - correctCount
    if st.session_state[K.examType] == "training":
        saveTrainingResult(userScore, passScore, correctCount, wrongCount, len(rows))
    if st.session_state[K.calcScore]:
        score_dialog(userScore, passScore, correctCount, wrongCount)


def updateOptionAnswer(chosenID, chosen, option):
    for index, value in enumerate(option):
        if chosen == value:
            recordAnswer(chosenID, index)
            break


def updateSingleAnswer(chosenID, option, widgetKey):
    """单选题作答回调: 只记内存, 切题/交卷时才下库(避免每次点击都写库拖慢重绘)"""
    chosen = st.session_state.get(widgetKey)
    if chosen is None:
        return
    for index, value in enumerate(option):
        if chosen == value:
            recordAnswer(chosenID, index)
            break


def updateRadioAnswer(chosenID, radio_num):
    """判断题作答回调: 只记内存"""
    chosen = st.session_state.get(radio_num)
    if chosen is None:
        return
    st.session_state[K.radioCompleted] = True
    recordAnswer(chosenID, 1 if "正确" in str(chosen) else 0)


def updateMOptionAnswer(row):
    """多选题作答回调: 只收集当前题目的勾选状态, 避免跨题串答案"""
    prefix = f"moption_{row[0]}_"
    mpAnswerPack = []
    for key in st.session_state.keys():
        if key.startswith(prefix) and st.session_state[key]:
            indexText = key[len(prefix):]
            if indexText.isdigit():
                mpAnswerPack.append(int(indexText))
    mpAnswerPack.sort()
    recordAnswer(row[0], ";".join(str(each) for each in mpAnswerPack))


def getQuestionChapter(row):
    """取题目章节名（仅 questions 题源有 chapterName），供知识库章节软提示。"""
    try:
        sourceTable = str(row[9]).strip() if len(row) > 9 else ""
        sourceID = row[10] if len(row) > 10 else 0
        _, cur = session()
        if sourceTable == "questions" and sourceID:
            rows = execute_sql(cur, "SELECT chapterName FROM questions WHERE ID = %s", (sourceID,))
            if rows and rows[0][0]:
                return str(rows[0][0]).strip()
        rows = execute_sql(
            cur,
            "SELECT chapterName FROM questions WHERE Question = %s AND qType = %s AND StationCN = %s",
            (row[1], row[4], st.session_state[K.StationCN]),
        )
        if rows and rows[0][0]:
            return str(rows[0][0]).strip()
    except Exception:
        return ""
    return ""


def updateStudyInfo(studyRow):
    # 遍历题目和公共题目
    conn, cur = session()
    for each in ["questions", "commquestions"]:
        # 如果是题目
        studyParams = (studyRow[1], studyRow[4])
        if each == "questions":
            # 构建查询SQL语句
            sql = f"SELECT ID, chapterName from {each} where Question = %s and qType = %s and StationCN = %s"
            studyParams = (*studyParams, st.session_state[K.StationCN])
        # 如果是公共题目
        elif each == "commquestions":
            # 构建查询SQL语句
            sql = f"SELECT ID, '公共题库' from {each} where Question = %s and qType = %s"
        # 其他情况
        else:
            # SQL语句为空
            sql = ""
        # 执行SQL语句
        studyResult = execute_sql(cur, sql, studyParams) if sql else []
        # 如果查询结果不为空
        if studyResult:
            # 构建查询SQL语句
            sql = ("SELECT ID from studyinfo where cid = %s and questable = %s "
                   "and userName = %s and chapterName = %s")
            studyCheckParams = (studyResult[0][0], each, st.session_state[K.userName],
                                studyResult[0][1])
            # 如果查询结果为空
            if not execute_sql(cur, sql, studyCheckParams):
                # 构建插入SQL语句
                sql = ("INSERT INTO studyinfo(cid, questable, userName, userCName, chapterName, startTime) "
                       "VALUES(%s, %s, %s, %s, %s, %s)")
                execute_sql_and_commit(conn, cur, sql,
                                       (studyResult[0][0], each, st.session_state[K.userName],
                                        st.session_state[K.userCName], studyResult[0][1],
                                        int(time.time())))


def delFavQues(favRow):
    conn, cur = session()
    sql = ("DELETE from favques where Question = %s and userName = %s "
           "and qType = %s and StationCN = %s")
    execute_sql_and_commit(conn, cur, sql,
                           (favRow[1], st.session_state[K.userName], favRow[4],
                            st.session_state[K.StationCN]))
    st.session_state.pop(K.favCache, None)
    st.toast("已从关注题集中删除")


def addFavQues(favRow):
    conn, cur = session()
    sql = ("SELECT ID from favques where Question = %s and userName = %s and StationCN = %s")
    if not execute_sql(cur, sql, (favRow[1], st.session_state[K.userName],
                                  st.session_state[K.StationCN])):
        sql = ("INSERT INTO favques(Question, qOption, qAnswer, qType, qAnalysis, userName, "
               "StationCN, SourceType) VALUES(%s, %s, %s, %s, %s, %s, %s, %s)")
        execute_sql_and_commit(conn, cur, sql,
                               (favRow[1], favRow[2], favRow[3], favRow[4], favRow[5],
                                st.session_state[K.userName], st.session_state[K.StationCN],
                                favRow[8]))
        st.session_state.pop(K.favCache, None)
        st.toast("已添加到关注题集")


def exam(row):
    # 注意: 不能加 @st.fragment。fragment 只会重跑题目区, 外层的答题统计/答题卡不会刷新
    conn, cur = session()
    option, AIOption, AIOptionIndex = [], [], 0
    AIModelThinking = False
    st.session_state[K.answer] = ""
    cleanStaleAnswerKeys(row[0])
    # A.I. 解析写回题库默认开启，完整走既定流程（盲测/存疑/审核）；本地模式仍禁止写回
    flagAIUpdate = not is_local_mode()
    if st.session_state[K.examType] == "training":
        # 大模型列表只在练习模式用得到, 且缓存一次(否则每次作答都要多跑一条 SQL)
        AIOption, AIOptionIndex = getExamAIOptions()
    if row[4] == "填空题":
        reviseQues = row[1].replace("(", ":red[ ( _ ]").replace(")", ":red[ _ _ ) ]").strip()
    else:
        reviseQues = row[1].replace("( )", "").strip()
    standardAnswer = getStandardAnswer(row)
    # 只在切换到新题时记录学习痕迹: 每次 fragment 重跑都写库会拖慢作答
    if st.session_state[K.examType] != "exam" and st.session_state.get(K.lastStudyQid) != row[0]:
        st.session_state[K.lastStudyQid] = row[0]
        updateStudyInfo(row)
    st.markdown(f"##### 第{row[0]}题 :green[{reviseQues}]")
    acol = st.columns(2)
    addFavIndex = 0
    if st.session_state[K.examType] == "training":
        # 是否已收藏按题缓存: 每次作答都查一次 favques 会拖慢重绘
        favCache = st.session_state.get(K.favCache)
        if favCache is None:
            favCache = {}
            st.session_state[K.favCache] = favCache
        favKey = (row[1], st.session_state[K.userName])
        if favKey not in favCache:
            sql = ("SELECT ID from favques where Question = %s and userName = %s "
                   "and StationCN = %s")
            favCache[favKey] = bool(execute_sql(cur, sql,
                                                (row[1], st.session_state[K.userName],
                                                 st.session_state[K.StationCN])))
        if favCache[favKey]:
            acol[addFavIndex].button(label="", icon=":material/heart_minus:", on_click=delFavQues, args=(row,), help="从关注题集中删除")
        else:
            acol[addFavIndex].button(label="", icon=":material/heart_plus:", on_click=addFavQues, args=(row,), help="添加到关注题集")
    st.write(f":red[本题为{row[4]}]:")
    if row[4] == '单选题':
        for index, value in enumerate(row[2].replace("；", ";").split(";")):
            value = value.replace("\n", "").replace("\t", "").strip()
            option.append(f"{chr(65 + index)}. {value}")
        savedAnswer = "" if row[6] is None else str(row[6]).strip()
        singleKey = f"singleChosen_{row[0]}"
        st.radio(" ", option, index=int(savedAnswer) if savedAnswer != "" else None, key=singleKey,
                 on_change=updateSingleAnswer, args=(row[0], option, singleKey,),
                 label_visibility="collapsed", horizontal=True)
    elif row[4] == '多选题':
        for index, value in enumerate(row[2].replace("；", ";").split(";")):
            value = value.replace("\n", "").replace("\t", "").strip()
            option.append(f"{chr(65 + index)}. {value}")
        if row[6] != "" and row[6] is not None:
            orgOption = row[6].replace("；", ";").split(";")
        else:
            orgOption = []
        for index, value in enumerate(option):
            st.checkbox(f"{value}", value=str(index) in orgOption, key=f"moption_{row[0]}_{index}",
                        on_change=updateMOptionAnswer, args=(row,))
    elif row[4] == '判断题':
        option = ["A. 正确", "B. 错误"]
        savedRadio = "" if row[6] is None else str(row[6]).strip()
        # 单一 key + index 控制选中态: 原来答题后换 key 会让控件重新挂载并闪烁
        radioKey = f"radioChosen_{row[0]}"
        st.radio(" ", option, index=(int(savedRadio) ^ 1) if savedRadio != "" else None, key=radioKey,
                 on_change=updateRadioAnswer, args=(row[0], radioKey,),
                 label_visibility="collapsed", horizontal=True)
    elif row[4] == '填空题':
        savedText = "" if row[6] is None else row[6]
        orgOption = savedText.replace("；", ";").split(";") if savedText != "" else []
        blankCount = row[1].count("()")
        if blankCount <= 1:
            # 单空: 失焦即保存, 不会打断输入
            st.text_input(
                label=" ",
                value=orgOption[0] if orgOption else "",
                key=f"textAnswer_{row[0]}_0",
                placeholder="请输入括号内的内容",
                label_visibility="collapsed",
                on_change=updateTA,
                args=(row[0],),
            )
        else:
            # 多空: 用 form 一次性保存。逐个 on_change 会在切换焦点时触发 rerun 重建输入框, 丢失正在输入的内容
            with st.form(key=f"fibForm_{row[0]}"):
                blankValues = []
                for i in range(blankCount):
                    blankValues.append(
                        st.text_input(
                            label=" ",
                            value=orgOption[i] if i < len(orgOption) else "",
                            key=f"fibValue_{row[0]}_{i}",
                            placeholder=f"请输入第{i + 1}个括号内的内容",
                            label_visibility="collapsed",
                        )
                    )
                formSaved = st.form_submit_button("保存本题答案")
            if formSaved:
                recordAnswer(row[0], ";".join(str(v).strip() for v in blankValues))
                st.toast(f"第{row[0]}题答案已保存")
    if st.session_state[K.examType] == "training":
        canManageAnalysis = st.session_state[K.userType] in ("admin", "supervisor")
        sourceTable = str(row[9]).strip() if len(row) > 9 else ""
        sourceID = row[10] if len(row) > 10 else 0
        analysisKey = analysis_state_key(row)
        if K.deleted_analysis_keys not in st.session_state:
            st.session_state[K.deleted_analysis_keys] = set()
        existingAnalysis = "" if analysisKey in st.session_state[K.deleted_analysis_keys] else row[5]
        ensureAIModelSubParams()
        # 内部模型规格: family 是 ai_judge._callAIModelJson 的键, 不随显示名变化;
        # 显示名/写回键一律取 setup 表里的 paramName 去掉"大模型"
        _modelSpecs = [
            ("通义千问", ("Qwen", "通义千问"), "千问解析模式", [
                {"label": "Flash", "model": "qwen3.8-flash", "thinking": False, "value": 0},
                {"label": "推理", "model": "qwen3.8-flash", "thinking": True, "value": 1},
            ]),
            ("DeepSeek", ("DeepSeek",), "DeepSeek解析模式", [
                {"label": "Flash", "model": "deepseek-flash", "thinking": False, "value": 0},
                {"label": "Pro", "model": "deepseek-v4-pro", "thinking": True, "value": 1},
            ]),
            ("Hy4-Flash", ("Hy4-Flash",), "Hy4-Flash解析模式", [
                {"label": "推理", "model": "hy4-flash", "thinking": True, "value": 0},
                {"label": "快速", "model": "hy4-flash", "thinking": False, "value": 1},
            ]),
        ]
        providerOptions = []
        for paramName in AIOption:
            spec = next((s for s in _modelSpecs if any(k in paramName for k in s[1])), None)
            if spec:
                providerOptions.append({
                    "label": paramName.replace("大模型", ""),
                    "family": spec[0], "provider": paramName,
                    "subParam": spec[2], "subs": spec[3],
                })
        # 可用性在登录时探活一次并存会话, 这里不重复请求端口
        localAvailable = bool(st.session_state.get(K.local_llm_available, False))
        localMode = is_local_mode()
        if localMode:
            # 本地模式：只保留本地模型选项；服务未启动时置空，解析入口整体禁用
            providerOptions = [{
                "label": "本地模型", "family": "本地大模型", "provider": "本地大模型", "subParam": "", "subs": [
                    {"label": "Qwen3.5-4B", "model": "", "thinking": False, "value": 0},
                ],
            }] if localAvailable else []
            if not localAvailable:
                st.warning("当前为本地模式，但未检测到本机模型服务。请启动本地模型服务后刷新页面；本地模式不会回退到在线模型。")
        elif localAvailable:
            providerOptions.append({
                "label": "本地模型", "family": "本地大模型", "provider": "本地大模型", "subParam": "", "subs": [
                    {"label": "Qwen3.5-4B", "model": "", "thinking": False, "value": 0},
                ],
            })

        savedProviderIndex = AIOptionIndex if AIOptionIndex < len(providerOptions) else 0

        # 用原生 st.segmented_control: sac.segmented 是 iframe 组件, 切换时整块重挂会闪一下
        providerLabels = [item["label"] for item in providerOptions]
        analysisDisabled = localMode and not localAvailable
        if not providerLabels:
            # 本地模式且服务未启动：占位选项，解析入口整体禁用，不回退在线
            providerOptions = [{"label": "本地模型", "family": "本地大模型", "provider": "本地大模型",
                                "subParam": "", "subs": [{"label": "Qwen3.5-4B", "model": "",
                                "thinking": False, "value": 0}]}]
            providerLabels = ["本地模型"]
        if (K.aiProviderChoice in st.session_state
                and st.session_state[K.aiProviderChoice] not in providerLabels):
            # 兼容改名前的旧值，以及服务不可用时残留的本地模型选择
            st.session_state[K.aiProviderChoice] = providerLabels[savedProviderIndex] if savedProviderIndex < len(providerLabels) else providerLabels[0]
        if K.aiProviderChoice not in st.session_state:
            st.session_state[K.aiProviderChoice] = providerLabels[savedProviderIndex] if savedProviderIndex < len(providerLabels) else providerLabels[0]
        col1, col2 = st.columns(2)
        with col1:
            providerChoice = st.segmented_control(
                "A.I.解析模型",
                options=providerLabels,
                key="aiProviderChoice",
                disabled=analysisDisabled,
            )
            if analysisDisabled:
                st.caption(":gray[本地模型服务未启动，解析不可用；不会改用在线模型]")
        if not providerChoice or providerChoice not in providerLabels:
            providerChoice = st.session_state[K.aiProviderChoice]
        selectedProviderIndex = providerLabels.index(providerChoice)
        selectedProvider = providerOptions[selectedProviderIndex]

        # 首次进入某厂商时写死默认子模型(千问=Max、DeepSeek=Flash), 之后本次会话内保留用户改动
        appliedProviderIndex = st.session_state.get(K.ai_applied_provider_index, None)

        with col2:
            subLabels = [item["label"] or "默认" for item in selectedProvider["subs"]]
            subKey = f"aiSubChoice_{selectedProvider['label']}"
            if subKey not in st.session_state:
                st.session_state[subKey] = subLabels[0]
            # 只有一个模式时不渲染该控件: 两列同行, 右侧留空不会改变行高
            subChoice = None
            if len(subLabels) > 1:
                subChoice = st.segmented_control(
                    "模式",
                    options=subLabels,
                    key=subKey,
                )
        if not subChoice or subChoice not in subLabels:
            subChoice = st.session_state[subKey]
        selectedSubIndex = subLabels.index(subChoice)
        selectedSub = selectedProvider["subs"][selectedSubIndex]
        AIModelLabel = selectedProvider["label"] + ((" " + selectedSub["label"]) if selectedSub["label"] else "")
        AIModelFamily = selectedProvider["family"]
        AIModelValue = selectedSub["model"]
        AIModelThinking = selectedSub["thinking"]

        appliedSubIndex = st.session_state.get(K.ai_applied_sub_index, None)
        if canManageAnalysis and (
            selectedProviderIndex != appliedProviderIndex or selectedSubIndex != appliedSubIndex
        ):
            # 本地模型只在当前会话生效, 不写回 setup_* 表, 也不改变默认模型
            if selectedProvider["provider"] != "本地大模型":
                updateAIModelSetting(
                    selectedProvider["provider"],
                    selectedProvider["subParam"],
                    selectedSub["value"],
                )
            st.session_state[K.ai_applied_provider_index] = selectedProviderIndex
            st.session_state[K.ai_applied_sub_index] = selectedSubIndex

        # 知识库检索开关: 首次用 rag_config 默认值初始化, 之后本次会话内可随时切换便于对比
        if K.analysis_rag not in st.session_state:
            ragEnabled = get_rag_enabled(st.session_state[K.StationCN])
            st.session_state[K.analysis_rag] = ragEnabled
        st.toggle(
            "知识库背景检索",
            key=K.analysis_rag,
            help="开启后从本地知识库检索相关条款作为 A.I. 解析背景材料；关闭则只依据题干和标准答案。可随时切换对比。若服务未启动或未建索引，将无背景材料可用。",
        )
        if localMode:
            st.caption(":gray[本地模式：生成的解析仅供展示，不会自动写回题库]")

        editorIdentity = f"{row[0]}:{analysisKey}"
        with col1:
            if existingAnalysis:
                buttonAnalysis = st.button("显示答案解析")
            else:
                buttonAnalysis = st.button(
                    "A.I.解析并保存" if canManageAnalysis else "A.I.临时解析",
                    disabled=analysisDisabled,
                )
        with col2:
            if canManageAnalysis:
                with st.container(horizontal=True):
                    popSeq = st.session_state.get(K.del_analysis_popover_seq, 0)
                    with st.popover("删除解析", icon=":material/delete:", width="content",
                                    key=f"del_popover_{popSeq}"):
                        st.caption("删除后不可恢复。")
                        buttonDelAnalysis = st.button("确认删除", type="primary", key="kg_del_analysis")
                    buttonEditAnalysis = (
                        st.button("手工修改并强制保存")
                        if sourceTable and sourceID
                        and st.session_state.get(K.analysis_editor) != editorIdentity
                        else False
                    )
            else:
                buttonDelAnalysis = False
                buttonEditAnalysis = False

        def _sync_exam_and_state(savedAnalysis, toastText, aiAnswer=None, modelName=None, manual=False):
            execute_sql_and_commit(
                conn, cur,
                f"UPDATE {st.session_state[K.examFinalTable]} SET qAnalysis = %s WHERE ID = %s",
                (savedAnalysis, row[0]),
            )
            updateCachedAnalysis(row[0], savedAnalysis)
            if K.deleted_analysis_keys in st.session_state:
                st.session_state[K.deleted_analysis_keys].discard(analysisKey)
            previous = st.session_state.get(K.last_ai_analysis)
            sameQuestion = (
                previous
                and str(previous.get("qid", "")) == str(row[0])
                and previous.get("sourceID") == sourceID
            )
            if aiAnswer is None:
                aiAnswer = previous.get("aiAnswer", "人工解析") if sameQuestion else "人工解析"
            if modelName is None:
                modelName = previous.get("model", "人工") if sameQuestion else "人工"
            st.session_state[K.last_ai_analysis] = {
                "qid": row[0],
                "sourceID": sourceID,
                "standardAnswer": standardAnswer,
                "aiAnswer": aiAnswer,
                "analysis": savedAnalysis,
                "model": modelName,
                "manual": manual,
            }
            st.toast(toastText)

        editorWidgetKey = f"analysisEditorText_{editorIdentity}"
        targetLabelKey = f"analysisTargetLabel_{editorIdentity}"
        lastGenerated = st.session_state.get(K.last_ai_analysis)
        sameGenerated = bool(
            lastGenerated
            and str(lastGenerated.get("qid", "")) == str(row[0])
            and lastGenerated.get("sourceID") == sourceID
        )
        blockOptions = analysis_block_options(existingAnalysis)
        if sameGenerated:
            blockOptions = [{"key": "session:ai", "label": "本次AI解析"}] + blockOptions
        labelToKey = {item["label"]: item["key"] for item in blockOptions}

        def _prefill_for_target(target):
            if target == "session:ai" and sameGenerated:
                return editable_analysis_text(lastGenerated.get("analysis", ""))
            return editable_analysis_text(existingAnalysis, prefer=target)

        defaultTargetKey = (
            "manual" if any(item["key"] == "manual" for item in blockOptions)
            else (blockOptions[0]["key"] if blockOptions else "")
        )

        def _on_analysis_target_change():
            label = st.session_state.get(targetLabelKey, "")
            target = labelToKey.get(label, defaultTargetKey)
            st.session_state[editorWidgetKey] = _prefill_for_target(target)

        if buttonEditAnalysis:
            defaultLabel = next(
                (item["label"] for item in blockOptions if item["key"] == defaultTargetKey), ""
            )
            st.session_state[targetLabelKey] = defaultLabel
            st.session_state[editorWidgetKey] = _prefill_for_target(defaultTargetKey)
            st.session_state[K.analysis_editor] = editorIdentity

        if st.session_state.get(K.analysis_editor) == editorIdentity:
            if editorWidgetKey not in st.session_state:
                st.session_state[editorWidgetKey] = _prefill_for_target(defaultTargetKey)
            if blockOptions:
                labels = [item["label"] for item in blockOptions]
                if targetLabelKey not in st.session_state:
                    st.session_state[targetLabelKey] = next(
                        (item["label"] for item in blockOptions if item["key"] == defaultTargetKey),
                        labels[0],
                    )
                st.segmented_control(
                    "当前编辑", options=labels, key=targetLabelKey,
                    on_change=_on_analysis_target_change,
                )
            with st.form(key=f"analysisEditorForm_{row[0]}"):
                editedAnalysis = st.text_area(
                    "解析内容（保存后标记为人工解析并设为已审核；其余 AI 解析块会移除）",
                    key=editorWidgetKey,
                    height=280,
                )
                with st.container(horizontal=True):
                    buttonForceSave = st.form_submit_button(
                        "强制保存并审核", type="primary", icon=":material/save:"
                    )
                    buttonCancelEdit = st.form_submit_button("取消")
            if buttonCancelEdit:
                st.session_state.pop(K.analysis_editor, None)
                st.rerun(scope="fragment")
            if buttonForceSave:
                if not str(editedAnalysis or "").strip():
                    st.error("解析内容不能为空")
                elif save_manual_analysis(sourceTable, sourceID, editedAnalysis):
                    savedManual = get_question_analysis(sourceTable, sourceID)
                    savedToast = (
                        "人工解析已强制保存并设为已审核"
                        if sourceTable in ("questions", "commquestions")
                        else "人工解析已强制保存（该来源仅保存解析内容）"
                    )
                    _sync_exam_and_state(
                        savedManual,
                        savedToast,
                        modelName="人工",
                        manual=True,
                    )
                    st.session_state.pop(K.analysis_editor, None)
                    st.rerun(scope="fragment")
                else:
                    st.error("强制保存失败，请检查题目来源信息")

        lastAnalysis = st.session_state.get(K.last_ai_analysis)
        if (
            lastAnalysis
            and str(lastAnalysis.get("qid", "")) == str(row[0])
            and lastAnalysis.get("sourceID") == sourceID
        ):
            if lastAnalysis.get("manual"):
                st.info("以下为人工修改并强制保存的解析。")
                st.subheader(
                    f"标准答案：{lastAnalysis.get('standardAnswer', standardAnswer)}",
                    divider="gray",
                )
            else:
                st.info("以下为刚才生成的 AI 解析。")
                st.subheader(
                    f"标准答案：{lastAnalysis.get('standardAnswer', standardAnswer)}　｜　"
                    f"A.I.解析答案：{lastAnalysis.get('aiAnswer', '未提供')}",
                    divider="gray",
                )
            st.markdown(normalize_markdown_text(lastAnalysis.get("analysis", "")))
            if st.button("收起本次解析"):
                st.session_state.pop(K.last_ai_analysis, None)
                st.rerun(scope="fragment")

        if buttonAnalysis and existingAnalysis:
            st.subheader(f"标准答案：{standardAnswer}", divider="gray")
            st.markdown(normalize_markdown_text(existingAnalysis))
        elif buttonAnalysis and AIModelFamily:
            useRAG = bool(st.session_state.get(K.analysis_rag, False))
            ragContext, ragRefs = "", []
            chapterHint = getQuestionChapter(row)
            if useRAG:
                with st.spinner("正在检索本地知识库..."):
                    ragContext, ragRefs = retrieve_for_practice(
                        row[1], station=st.session_state[K.StationCN],
                        chapter_hint=chapterHint, options=row[2], question_type=row[4],
                    )
                if ragRefs:
                    st.caption(f":blue[知识库检索已启用 · 盲测] 本次检索到 {len(ragRefs)} 条本地知识库条款，A.I. 将依据材料独立判断，不提供题库答案。")
                else:
                    st.caption(":orange[知识库检索已启用 · 盲测，但未检索到相关条款] A.I. 将仅依据题干独立判断，请确认本地知识库服务已启动并建立索引。")
            else:
                st.caption(":gray[知识库检索已关闭] 本次提供题库标准答案，仅作参考解析。")
            with st.spinner(f"正在使用 {AIModelLabel} 生成解析..."):
                analysisResult = aiAnalysisJson_AI(
                    row[1], option, row[4], standardAnswer,
                    qid=row[0], chapter=chapterHint, existingAnalysis=existingAnalysis,
                    context=ragContext, blind=useRAG,
                    AIModelName=AIModelFamily, useModel=AIModelValue, thinking=AIModelThinking,
                    references=ragRefs if useRAG else None,
                )
            # 证据不足二次检索：首次解析标了缺失依据/无证据时，按缺选项定向补检一次重答
            if useRAG and not analysisResult.get("_error"):
                missingTargets = missing_targets_from_result(analysisResult, option, row[4])
                if missingTargets:
                    with st.spinner("首次解析证据不足，正在针对缺失选项/考点补充检索..."):
                        seenIds = [r.get("evidence_id", "") for r in ragRefs]
                        extraContext, extraRefs = retrieve_supplement(
                            row[1], station=st.session_state[K.StationCN],
                            targets=missingTargets,
                            exclude_ids=seenIds, chapter_hint=chapterHint,
                        )
                    if extraRefs:
                        ragContext = (ragContext + "\n\n" + extraContext).strip()
                        ragRefs = ragRefs + extraRefs
                        rerun = aiAnalysisJson_AI(
                            row[1], option, row[4], standardAnswer,
                            qid=row[0], chapter=chapterHint, existingAnalysis=existingAnalysis,
                            context=ragContext, blind=useRAG,
                            AIModelName=AIModelFamily, useModel=AIModelValue,
                            thinking=AIModelThinking,
                            references=ragRefs if useRAG else None,
                        )
                        if not rerun.get("_error"):
                            analysisResult = rerun
                            st.caption(f":blue[二次检索已完成] 针对缺失选项补充检索到 {len(extraRefs)} 条新条款并重新解析。")
                        else:
                            st.caption(":gray[二次检索补充到了新条款，但重新解析失败，保留首次结果。]")
            if analysisResult.get("_error"):
                st.error(analysisResult["_error"])
            else:
                analysisText = analysisResult.get("analysisMarkdown", "")
                aiAnswer = analysisResult.get("conclusionAnswer", "")
                answerOk = is_answer_consistent(aiAnswer, standardAnswer, row[4])
                basisCheck = analysisResult.get("_basisCheck", {})
                numberCheck = analysisResult.get("_numberCheck", {})
                structCheck = analysisResult.get("_structCheck", {})
                basisOk = basisCheck.get("ok", True) if basisCheck else True
                numberOk = numberCheck.get("ok", True) if numberCheck else True
                structOk = structCheck.get("ok", True) if structCheck else True
                if basisCheck and not basisOk:
                    st.warning(f":orange[依据校验未通过] 解析里的引用与检索材料对不上（{len(basisCheck.get('bad_quotes', []))} 处），已标记存疑等待复核")
                if numberCheck and not numberOk:
                    st.warning(f":orange[数值溯源未通过] 解析里的参数数值在材料里找不到：{'、'.join(numberCheck.get('bad_numbers', []))}，已标记存疑等待复核")
                if structCheck and structCheck.get("present") and not structOk:
                    issues = structCheck.get("issues", [])
                    st.warning(f":orange[解析结构校验未通过] 逐项答案或依据与检索材料对不上：{'；'.join(issues[:3])}，已标记存疑等待复核")
                # 先算客观命中，再和模型主观判断交叉分流（避免把检索问题误登记为知识缺口）
                ragHit, ragHitRank = False, 0
                if useRAG:
                    try:
                        evalQ = _build_eval_q(row[0], row[1], row[2], row[3], row[4], row[5])
                        ragHit, ragHitRank = judge_rag_hit(evalQ, ragRefs)
                    except Exception:
                        ragHit, ragHitRank = False, 0
                    if ragHit:
                        st.caption(f":blue[知识库命中] 判题规则在第 {ragHitRank} 条找到支持证据。")
                    else:
                        st.caption(":orange[知识库未命中] 检索条款未能匹配本题，将按未命中流程处理。")
                missingBasis = bool(analysisResult.get("missing_basis", False))
                if useRAG and missingBasis and not ragHit and not ragRefs:
                    st.caption(":gray[知识库无召回内容，可能是检索服务不可用；不登记为知识缺口。]")
                elif useRAG and missingBasis and not ragHit:
                    try:
                        upsert_gap(
                            st.session_state[K.StationCN], row[9] if len(row) > 9 else "",
                            row[1], row[0],
                        )
                        st.info(":blue[知识库缺口已登记] 管理员审核后可在「知识点补充」中补充该考点材料；不修改本题解析。")
                    except Exception:
                        pass
                elif useRAG and missingBasis and ragHit:
                    st.caption(":gray[模型称依据不足，但判题规则已在条款中命中；按提示词/上下文问题处理，不登记知识缺口。]")
                if not canManageAnalysis:
                    st.info("以下内容由 AI 临时生成，仅供学习参考，不会保存到题库。")
                if not answerOk:
                    if useRAG:
                        st.warning("【存疑】A.I. 依据知识库条款独立判断的答案与题库标准答案不一致，将追加 A.I. 解析并标记存疑入库，等待复核；学员仍按题库标准答案学习。")
                    else:
                        st.warning("提示：本次 AI 分析与题库标准答案不一致，请以题库标准答案为准。")
                elif not useRAG and ("【答案存疑】" in analysisText or analysisResult.get("answerCheck") == "存疑"):
                    st.info("AI 对题库答案提出了疑问，但本次结论答案与题库标准答案一致，按规则可保存。")

                st.subheader(
                    f"标准答案：{standardAnswer}　｜　A.I.解析答案：{aiAnswer}",
                    divider="gray",
                )
                optionMd = render_option_analysis_markdown(analysisResult, row[4], option, use_rag=useRAG)
                st.markdown(displayifyText(optionMd if optionMd else analysisText))
                if ragRefs:
                    with st.expander(f"本次引用的知识库条款（{len(ragRefs)}）", expanded=False):
                        for ref in ragRefs:
                            header = f"**{displaySource(ref.get('source', ''))}"
                            if ref.get("version"):
                                header += f" v{ref['version']}"
                            if ref.get("clause"):
                                header += f" §{ref['clause']}"
                            st.markdown(header + "**")
                            st.markdown(ref.get("text", "")[:600])

                analysisStored = False
                if canManageAnalysis and flagAIUpdate and row[4] != "简答题" and sourceTable and sourceID:
                    if not useRAG:
                        # 未开启知识库检索: 保持原有入库规则
                        if answerOk:
                            if save_question_analysis(sourceTable, sourceID, analysisText, AIModelLabel):
                                _sync_exam_and_state(
                                    get_question_analysis(sourceTable, sourceID),
                                    "A.I.答案解析内容已更新至题库",
                                    aiAnswer=aiAnswer,
                                    modelName=AIModelLabel,
                                )
                                analysisStored = True
                            else:
                                st.warning("题库中已有人工解析，AI 解析未覆盖。")
                    else:
                        stamp = time.strftime("%Y-%m-%d %H:%M")
                        manualExists = MANUAL_ANALYSIS_MARKER in existingAnalysis
                        if ragHit and manualExists:
                            # 已命中且有人工解析: 存疑时在人工解析后追加 AI 解析并标记复核
                            if not answerOk or not basisOk or not numberOk or not structOk:
                                marker = f"【AI解析｜存疑｜{AIModelLabel}｜{stamp}】"
                                if save_rag_analysis(
                                    sourceTable, sourceID, marker, analysisText, True, append=True,
                                ):
                                    _sync_exam_and_state(
                                        get_question_analysis(sourceTable, sourceID),
                                        "A.I.解析已追加并标记存疑，等待管理员复核",
                                        aiAnswer=aiAnswer,
                                        modelName=AIModelLabel,
                                    )
                                    analysisStored = True
                                else:
                                    st.warning("A.I.解析追加失败，请检查题目来源信息")
                            else:
                                st.info("已有人工解析且 A.I. 结论一致，未改动题库解析。")
                        else:
                            needDoubt = (not answerOk or not basisOk or not numberOk
                                         or not structOk)
                            if ragHit:
                                marker = f"【AI解析{'｜存疑' if needDoubt else ''}｜{AIModelLabel}｜{stamp}】"
                            else:
                                marker = (f"【AI解析｜未命中{'且存疑' if needDoubt else ''}"
                                          f"｜{AIModelLabel}｜{stamp}】")
                            appendBlock = not ragHit and manualExists
                            setDoubt = True if not ragHit else needDoubt
                            if save_rag_analysis(
                                sourceTable, sourceID, marker, analysisText, setDoubt,
                                append=appendBlock,
                            ):
                                if appendBlock:
                                    toastText = "A.I.解析已追加到题库，等待人工复核"
                                elif setDoubt:
                                    toastText = "已标记存疑入库，等待管理员复核"
                                else:
                                    toastText = "A.I.答案解析内容已更新至题库"
                                _sync_exam_and_state(
                                    get_question_analysis(sourceTable, sourceID),
                                    toastText,
                                    aiAnswer=aiAnswer,
                                    modelName=AIModelLabel,
                                )
                                analysisStored = True
                            else:
                                st.warning("题库解析写入失败，请检查题目来源信息")
                elif canManageAnalysis and row[4] == "简答题" and answerOk:
                    st.info("简答题不自动入库，如需保存请由管理员人工确认。")
                if canManageAnalysis and not analysisStored and sourceTable and sourceID:
                    # 未自动入库时保留本次生成结果，供“手工修改并强制保存”预填
                    st.session_state[K.last_ai_analysis] = {
                        "qid": row[0],
                        "sourceID": sourceID,
                        "standardAnswer": standardAnswer,
                        "aiAnswer": aiAnswer,
                        "analysis": analysisText,
                        "model": AIModelLabel,
                        "manual": False,
                    }
        if buttonDelAnalysis:
            delAnalysis(row)
        if st.session_state.get(K.analysis_editor) not in (None, editorIdentity):
            st.session_state.pop(K.analysis_editor, None)
        lastAnalysis = st.session_state.get(K.last_ai_analysis)
        if lastAnalysis and str(lastAnalysis.get("qid", "")) != str(row[0]):
            st.session_state.pop(K.last_ai_analysis, None)
    st.session_state[K.curQues] = row[0]


def analysis_state_key(row):
    sourceTable = str(row[9]).strip() if len(row) > 9 else ""
    sourceID = row[10] if len(row) > 10 else 0
    if sourceTable and sourceID:
        return f"{sourceTable}:{sourceID}"
    return f"qid:{row[0]}"


def delAnalysis(row):
    conn, cur = session()
    if st.session_state[K.userType] not in ("admin", "supervisor"):
        st.warning("普通用户不能删除题库解析")
        return
    sourceTable = str(row[9]).strip() if len(row) > 9 else ""
    sourceID = row[10] if len(row) > 10 else 0
    if not sourceTable or not sourceID:
        st.warning("当前题目缺少来源信息，无法删除解析")
        return
    if delete_question_analysis(sourceTable, sourceID):
        execute_sql_and_commit(
            conn, cur,
            f"UPDATE {st.session_state[K.examFinalTable]} SET qAnalysis = '' WHERE ID = %s",
            (row[0],),
        )
        updateCachedAnalysis(row[0], "")
        analysisKey = analysis_state_key(row)
        if K.deleted_analysis_keys not in st.session_state:
            st.session_state[K.deleted_analysis_keys] = set()
        st.session_state[K.deleted_analysis_keys].add(analysisKey)
        lastAnalysis = st.session_state.get(K.last_ai_analysis)
        if lastAnalysis and str(lastAnalysis.get("qid", "")) == str(row[0]):
            st.session_state.pop(K.last_ai_analysis, None)
        # 换 popover key 强制收起删除确认框
        st.session_state[K.del_analysis_popover_seq] = st.session_state.get(K.del_analysis_popover_seq, 0) + 1
        st.info("本题解析已删除")


def getStandardAnswer(qRow):
    radioOption, standardAnswer = ["A", "B", "C", "D", "E", "F", "G", "H"], ""
    if qRow[4] == "单选题" or qRow[4] == "多选题":
        orgOption = qRow[3].replace("；", ";").split(";")
        for value in orgOption:
            standardAnswer = standardAnswer + radioOption[int(value)] + ", "
    elif qRow[4] == "判断题":
        if qRow[3] == "1":
            standardAnswer = "正确"
        else:
            standardAnswer = "错误"
    elif qRow[4] == "填空题":
        standardAnswer = qRow[3].replace("；", ";").replace(";", ", ")
    if standardAnswer.endswith(", "):
        standardAnswer = standardAnswer[:-2]

    return standardAnswer


def updateTA(qid):
    """填空题作答回调: 只收集当前题目的输入内容, 并用题目 ID 写库"""
    prefix = f"textAnswer_{qid}_"
    textAnswerPack = []
    for key in st.session_state.keys():
        if key.startswith(prefix):
            indexText = key[len(prefix):]
            if indexText.isdigit():
                textAnswerPack.append([int(indexText), st.session_state[key]])
    textAnswerPack.sort()
    recordAnswer(qid, ";".join(str(each[1]) for each in textAnswerPack))


def cleanStaleAnswerKeys(qid):
    """只保留当前题目的答题控件状态, 其余在切题渲染时释放, 避免跨题串答案"""
    currentQid = str(qid)
    # 循环内删除键，必须先复制键列表，避免迭代中修改字典报错
    for key in list(st.session_state.keys()):
        if not key.startswith(ANSWER_WIDGET_PREFIXES):
            continue
        if f"_{currentQid}_" in key or key.endswith(f"_{currentQid}"):
            continue
        del st.session_state[key]


def changeCurQues(step, cQuesCount):
    # 切题前把当前答案落库, 这样作答本身可以零写库
    flushPendingAnswer()
    st.session_state[K.curQues] += step
    if st.session_state[K.curQues] < 1:
        st.session_state[K.curQues] = 1
    elif st.session_state[K.curQues] > cQuesCount:
        st.session_state[K.curQues] = cQuesCount


def quesGoto():
    chosen = st.session_state.get(K.chosenID)
    if chosen is None:
        return
    qid = chosen
    if isinstance(qid, str):
        digits = re.sub(r"[^0-9]", "", qid)
        qid = int(digits) if digits else None
    if qid is None:
        return
    flushPendingAnswer()
    st.session_state[K.goto] = True
    st.session_state[K.curQues] = int(qid)


_COUNTDOWN_TEMPLATE_CACHE = {}


def loadCountdownTemplate(countdownType):
    """倒计时 HTML 模板只从磁盘读一次, 避免每次 fragment 重跑都做文件 IO"""
    if countdownType in _COUNTDOWN_TEMPLATE_CACHE:
        return _COUNTDOWN_TEMPLATE_CACHE[countdownType]
    if countdownType == "Circle":
        text = open(f"{COMPONENTS}/Countdown-Circle.txt", "r", encoding="utf-8").read()
    else:
        text = ""
    _COUNTDOWN_TEMPLATE_CACHE[countdownType] = text
    return text


def renderExamCountdownBar():
    """答题区上方的倒计时条.

    只在主脚本(非 fragment)渲染: 作答时 fragment 重跑不会碰到它, iframe 不会被重新挂载,
    计时器也就不会"重置"。主脚本重跑(切场次/交卷弹窗等)时才用当下剩余秒数重建一次。
    """
    flagTime = bool(cachedParam("显示考试时间"))
    if st.session_state[K.examType] != "exam" and not flagTime:
        return
    examTimeLimit = int(cachedParam("考试时间") * 60)
    remainingTime = max(0, examTimeLimit - int(time.time() - st.session_state[K.examStartTime]))
    remindTimeText = loadCountdownTemplate("Circle")
    if remindTimeText == "":
        return
    cTime, cTip = st.columns([1, 5])
    with cTime:
        st.iframe(remindTimeText.replace("remindTime", f'"{remainingTime}"'), height=94)
    with cTip:
        st.caption(f":blue[当前场次:] {st.session_state[K.examName]}　|　:red[考试期间请勿刷新页面]")
        st.caption("剩余时间以左上角计时器为准，超时后系统将强制交卷。")


def displayTimeCountdown(answeredCount=None, unansweredCount=None):
    """答题区顶部统计 + 超时检查(倒计时 iframe 已移到 fragment 外的 renderExamCountdownBar)"""
    flagTime = bool(cachedParam("显示考试时间"))
    if st.session_state[K.examType] == "exam" or flagTime:
        examTimeLimit = int(cachedParam("考试时间") * 60)
        remainingTime = examTimeLimit - (int(time.time() - st.session_state[K.examStartTime]))
        if remainingTime < 0:
            if st.session_state[K.examType] == "exam":
                # 不能在这里直接 calcScore(): 本函数运行在答题区 fragment 内, 会在 fragment 内打开成绩弹窗
                st.session_state[K.calcScore] = True
                st.session_state[K.forceSubmit] = True
                st.rerun(scope="app")
            else:
                st.session_state[K.examStartTime] = int(time.time())
        elif remainingTime < 900:
            st.warning(f"⚠️ :red[考试剩余时间已不足{int(remainingTime / 60) + 1}分钟, 请抓紧时间完成考试!]")
    info1, info2, info3 = st.columns(3)
    if answeredCount is None or unansweredCount is None:
        # 统计走内存缓存, 不再每次重跑都查库
        rows = getExamRows()
        answeredCount = sum(1 for each in rows if effectiveAnswer(each) != "")
        unansweredCount = len(rows) - answeredCount
    info1.metric(label="已答题", value=answeredCount)
    info2.metric(label="未答题", value=unansweredCount)
    info3.metric(label="总题数", value=answeredCount + unansweredCount)
    style_metric_cards(border_left_color=st.session_state[K.tooltipColor])


@st.dialog("交卷")
def submit_dialog(prompt):
    st.write(f":red[**{prompt}**]")
    buttonSubmit = st.button("确定")
    buttonCancel = st.button("取消")
    if buttonSubmit:
        st.session_state[K.calcScore] = True
        st.rerun(scope="app")
    elif buttonCancel:
        st.session_state[K.calcScore] = False
        st.rerun(scope="app")


def buildSubmitPrompt():
    """交卷提示: 列出未作答的题号(走内存缓存, 不查库)"""
    rows2 = [each for each in getExamRows() if effectiveAnswer(each) == ""]
    if not rows2:
        return "你的所有题目均已作答, 确认交卷吗?"
    unanswered = ", ".join(str(r[0]) for r in rows2)
    return f"你没有作答的题为:第{unanswered}题, 请检查或直接交卷!"


@st.fragment
def renderExamArea():
    """答题区(统计/按钮/答题卡/题目)整体渲染: 作答只重绘本区, 不再触发整页 rerun"""
    # 整卷走缓存: 作答引起的 fragment 重跑不再重复 SELECT 全表
    rows = getExamRows()
    quesCount = len(rows)
    # curQues 存题目 ID；初始 0 规范化为首题 ID，避免首次点“下题”仍停在第一题
    if rows and st.session_state[K.curQues] == 0:
        st.session_state[K.curQues] = rows[0][0]
    # 统计与答题卡数据先算好(全部来自缓存 + 内存答案), 无需等题目渲染完
    cardIDs = [each[0] for each in rows]
    typeMap = {each[0]: each[4] for each in rows}
    doneIDs = {each[0] for each in rows if effectiveAnswer(each) != ""}
    unansweredIDs = [str(each[0]) for each in rows if effectiveAnswer(each) == ""]
    cpCount = len(doneIDs)
    # 统计就地渲染: 原来用 st.empty() 占位再回填, 会让顶部先塌陷后展开, 观感就像整块在刷新
    displayTimeCountdown(cpCount, quesCount - cpCount)
    qcol1, qcol2, qcol3, qcol4 = st.columns(4)
    submitButton = False
    if st.session_state[K.flagCompleted]:
        if st.session_state[K.curQues] == 1:
            qcol3.button("上题", icon=":material/arrow_back_ios:", disabled=True)
        else:
            qcol3.button("上题", icon=":material/arrow_back_ios:", on_click=changeCurQues, args=(-1, quesCount,))
        if st.session_state[K.curQues] == quesCount:
            qcol4.button("下题", icon=":material/arrow_forward_ios:", disabled=True)
        else:
            qcol4.button("下题", icon=":material/arrow_forward_ios:", on_click=changeCurQues, args=(1, quesCount,))
        submitButton = qcol1.button("交卷", icon=":material/publish:")
    elif st.session_state[K.confirmSubmit]:
        qcol3.button("上题", icon=":material/arrow_back_ios:", disabled=True)
        qcol4.button("下题", icon=":material/arrow_forward_ios:", disabled=True)
        submitButton = qcol1.button("交卷", icon=":material/publish:", disabled=True)
    elif st.session_state[K.curQues] in (0, 1):
        qcol3.button("上题", icon=":material/arrow_back_ios:", disabled=True)
        qcol4.button("下题", icon=":material/arrow_forward_ios:", on_click=changeCurQues, args=(1, quesCount,))
        submitButton = qcol1.button("交卷", icon=":material/publish:", disabled=True)
    elif st.session_state[K.curQues] == quesCount:
        qcol3.button("上题", icon=":material/arrow_back_ios:", on_click=changeCurQues, args=(-1, quesCount,))
        qcol4.button("下题", icon=":material/arrow_forward_ios:", disabled=True)
        submitButton = qcol1.button("交卷", icon=":material/publish:")
        st.session_state[K.flagCompleted] = True
    elif 1 < st.session_state[K.curQues] < quesCount:
        qcol3.button("上题", icon=":material/arrow_back_ios:", on_click=changeCurQues, args=(-1, quesCount,))
        qcol4.button("下题", icon=":material/arrow_forward_ios:", on_click=changeCurQues, args=(1, quesCount,))
        submitButton = qcol1.button("交卷", icon=":material/publish:", disabled=True)
    # 答题卡: 按题号固定排序, 作答后不再整表重排; 同样就地渲染, 不再回填占位
    iCol1, iCol2 = st.columns(2)
    # 跳转目标一旦作答, 立即清空下拉选中, 避免显示"未作答"这类过期状态
    chosenCard = st.session_state.get(K.chosenID)
    if chosenCard not in cardIDs or chosenCard in doneIDs:
        st.session_state[K.chosenID] = None
    if cpCount == quesCount:
        iCol1.caption(":orange[作答提示: 全部题目已作答]")
    elif quesCount - cpCount > 40:
        iCol1.caption(f":blue[作答提示:] :red[你还有{quesCount - cpCount}道题未作答, 请尽快完成]")
    elif quesCount - cpCount > 0:
        unansweredText = "、".join(unansweredIDs)
        iCol1.caption(f":blue[作答提示:] :red[还有{quesCount - cpCount}题未作答(第{unansweredText}题), 可以在👉右侧下拉列表中跳转]")
    else:
        iCol1.caption(":red[你还未开始答题]")
    iCol2.selectbox(
        ":green[答题卡] :red[[题号顺序]]",
        options=cardIDs,
        index=None,
        placeholder="选择题目跳转",
        format_func=lambda cid: f"第{cid}题 [{typeMap.get(cid, '')}] {'已作答' if cid in doneIDs else '未作答'}",
        on_change=quesGoto,
        key="chosenID",
    )
    st.divider()
    if not st.session_state[K.confirmSubmit]:
        currentRow = next((each for each in rows if int(each[0]) == int(st.session_state[K.curQues])), None)
        if currentRow is not None:
            if st.session_state[K.goto]:
                st.session_state[K.goto] = False
                st.write("#### :blue[跳转到指定题号: ]")
            # 用内存答案覆盖库内答案, 保证作答后回显/统计立刻正确
            exam(rowWithAnswer(currentRow))
        if submitButton:
            # 交卷前先把内存答案落库, 主脚本打开的弹窗要读库
            flushPendingAnswer()
            # dialog 由主脚本打开: 在 fragment 内打开 dialog 可能导致弹窗不显示
            st.session_state[K.pendingSubmit] = True
            st.rerun(scope="app")


def _ensure_audit_schema():
    """题库表幂等建列：连接可能因 maxusage 退役, 失败时重取连接重试一次。"""
    for attempt in range(2):
        try:
            conn, cur = session()
            _ensure_question_audit_column(conn, cur)
            _ensure_question_manual_verified_column(conn, cur)
            return
        except Exception:
            if attempt == 1:
                raise
            close_session()


def _ensure_exam_paper_schema():
    """考试场次开始日期列与考试进度表幂等初始化。"""
    for attempt in range(2):
        try:
            ensureExamPaperSchema()
            return
        except Exception:
            if attempt == 1:
                raise
            close_session()


_ensure_audit_schema()
_ensure_exam_paper_schema()

if st.session_state.get(K.pending_login_token):
    ls_set(LOGIN_TOKEN_KEY, st.session_state.pop(K.pending_login_token))

st.logo(f"{IMAGES}/etest-logo.svg", icon_image=f"{IMAGES}/exam.svg", size="medium")

selected = None
MENUITEMHIGHT = 460
if K.logged_in not in st.session_state:
    st.session_state[K.logged_in] = False
if not st.session_state[K.logged_in]:
    if st.session_state.pop(K.skip_login_restore, False):
        ls_remove(LOGIN_TOKEN_KEY)
        login()
    elif not restore_login_from_token():
        login()

if st.session_state[K.logged_in]:
    check_session_timeout()
    with st.sidebar:
        displaySmallClock()
        if st.session_state[K.examType] == "exam":
            examMenuItems = [
                sac.MenuItem('考试', icon='grid-3x3-gap', children=[
                    sac.MenuItem('选择考试', icon='list-task'),
                    sac.MenuItem('开始考试', icon='pencil-square'),
                ]),
                sac.MenuItem('账户', icon='person-gear', children=[
                    sac.MenuItem('登出', icon='box-arrow-right'),
                ]),
                sac.MenuItem('关于', icon='layout-wtf', children=[
                    sac.MenuItem('使用手册', icon='question-diamond'),
                    sac.MenuItem('关于...', icon='link-45deg'),
                ]),
            ]
            selected = sac.menu(examMenuItems, open_all=True, height=MENUITEMHIGHT)
        elif st.session_state[K.examType] == "training":
            if st.session_state[K.userType] == "admin" or st.session_state[K.userType] == 'supervisor':
                selected = sac.menu([
                    sac.MenuItem('主页', icon='house'),
                    sac.MenuItem('练习与培训', icon='grid-3x3-gap', children=[
                        sac.MenuItem('生成题库', icon='list-task'),
                        sac.MenuItem('题库练习', icon='pencil-square'),
                        sac.MenuItem('规章学习', icon='book'),
                        sac.MenuItem('职鉴理论学习', icon='award'),
                        sac.MenuItem('职鉴实操模拟', icon='pencil-square'),
                        sac.MenuItem('企业知识库', icon='robot'),
                    ]),
                    sac.MenuItem('智能练习', icon='magic', children=[
                        sac.MenuItem('个人画像', icon='person-badge'),
                        sac.MenuItem('一键练习', icon='lightning-charge'),
                        sac.MenuItem('推荐题单', icon='list-check'),
                    ]),
                    sac.MenuItem('管理', icon='gear', children=[
                        sac.MenuItem('培训看板', icon='bar-chart-line-fill'),
                        sac.MenuItem('数据录入', icon='database-add'),
                        sac.MenuItem('生成试卷', icon='file-earmark-plus'),
                        sac.MenuItem('文件导出', icon='journal-arrow-down'),
                        sac.MenuItem('题库功能', icon='database-gear'),
                        sac.MenuItem('试题审核', icon='clipboard-check'),
                        sac.MenuItem('知识点补充', icon='lightbulb'),
                        sac.MenuItem('规章管理', icon='journal-text'),
                        sac.MenuItem('职鉴管理', icon='award'),
                    ]),
                    sac.MenuItem('信息', icon='info-circle', children=[
                        sac.MenuItem('学习信息', icon='book'),
                        sac.MenuItem('证书及榜单', icon='bookmark-star'),
                    ]),
                    sac.MenuItem('系统维护', icon='gear-wide-connected', children=[
                        sac.MenuItem('参数设置', icon='gear'),
                        sac.MenuItem('知识库检索设置', icon='database-fill-gear'),
                        sac.MenuItem('数据库备份', icon='database-down'),
                        sac.MenuItem('信息查询', icon='info-lg'),
                        sac.MenuItem('用户状态', icon='people'),
                        sac.MenuItem('操作日志', icon='incognito'),
                    ]),
                    sac.MenuItem('账户', icon='person-gear', children=[
                        sac.MenuItem('密码修改', icon='key'),
                        sac.MenuItem('密码重置', icon='bootstrap-reboot'),
                        sac.MenuItem('人脸识别数据录入', icon='person-bounding-box'),
                        sac.MenuItem('登出', icon='box-arrow-right'),
                    ]),
                    sac.MenuItem('关于', icon='layout-wtf', children=[
                        sac.MenuItem('Changelog', icon='view-list'),
                        sac.MenuItem('使用手册', icon='question-diamond'),
                        sac.MenuItem('关于...', icon='link-45deg'),
                    ]),
                ], height=MENUITEMHIGHT)
            elif st.session_state[K.userType] == "user":
                selected = sac.menu([
                    sac.MenuItem('主页', icon='house'),
                    sac.MenuItem('练习与培训', icon='grid-3x3-gap', children=[
                        sac.MenuItem('生成题库', icon='list-task'),
                        sac.MenuItem('题库练习', icon='pencil-square'),
                        sac.MenuItem('规章学习', icon='book'),
                        sac.MenuItem('职鉴理论学习', icon='award'),
                        sac.MenuItem('职鉴实操模拟', icon='pencil-square'),
                        sac.MenuItem('企业知识库', icon='robot'),
                    ]),
                    sac.MenuItem('智能练习', icon='magic', children=[
                        sac.MenuItem('个人画像', icon='person-badge'),
                        sac.MenuItem('一键练习', icon='lightning-charge'),
                        sac.MenuItem('推荐题单', icon='list-check'),
                    ]),
                    sac.MenuItem('信息', icon='info-circle', children=[
                        sac.MenuItem('学习信息', icon='book'),
                        sac.MenuItem('证书及榜单', icon='bookmark-star'),
                    ]),
                    sac.MenuItem('账户', icon='person-gear', children=[
                        sac.MenuItem('密码修改', icon='key'),
                        sac.MenuItem('登出', icon='box-arrow-right'),
                    ]),
                    sac.MenuItem('关于', icon='layout-wtf', children=[
                        sac.MenuItem('Changelog', icon='view-list'),
                        sac.MenuItem('使用手册', icon='question-diamond'),
                        sac.MenuItem('关于...', icon='link-45deg'),
                    ]),
                ], height=MENUITEMHIGHT)
        if st.session_state[K.userType] == "supervisor":
            spv = getAllStations()
            st.session_state[K.StationCN] = st.selectbox("请选择站室", options=spv[0], index=spv[1])
            sql = "UPDATE users set StationCN = %s where userName = %s"
            spv_conn, spv_cur = session()
            execute_sql_and_commit(spv_conn, spv_cur, sql,
                                   (st.session_state[K.StationCN], st.session_state[K.userName]))
            preExamTypeIndex = 0
            if st.session_state[K.examType] == "training":
                preExamTypeIndex = 0
            elif st.session_state[K.examType] == "exam":
                preExamTypeIndex = 1
            tmpExamType = st.selectbox("请选择模式类型", options=["练习", "考试"], index=preExamTypeIndex)
            if tmpExamType == "练习":
                st.session_state[K.examType] = "training"
                st.session_state[K.examName] = "练习题库"
                st.session_state[K.examRandom] = True
            elif tmpExamType == "考试":
                st.session_state[K.examType] = "exam"
                st.session_state[K.examRandom] = bool(getParam("考试题库每次随机生成", st.session_state[K.StationCN]))
        st.write(f"### 姓名: :orange[{st.session_state[K.userCName]}] 站室: :orange[{st.session_state[K.StationCN]}]")
        st.caption("📢:red[**考试期间请勿切换账号；如断线/刷新，重新进入原场次可继续作答**]")
        verinfo, verLM, likeCM = getAppVerInfo()
        st.caption(f"Ver.{APP_VERSION}.{verinfo}")
    if selected != "密码重置" and selected != "用户状态" and selected != "操作日志":
        st.session_state[K.userPwRecheck] = False


def page_home():
    # 版本统计已由 getAppVerInfo() 在本次重跑内统一刷新
    displayAppInfo_static()
    st.divider()
    displayVisitCounter_static()


def page_reg_learn():
    conn, cur = session()
    regUI.regLearnPage(conn, cur)


def page_prof_learn():
    conn, cur = session()
    profUI.profLearnPage(conn, cur)


def page_prof_prac():
    conn, cur = session()
    profPracUI.profPracPage(conn, cur)


def page_prof_admin():
    conn, cur = session()
    profAdminUI.profAdminPage(conn, cur)


def page_reg_admin():
    conn, cur = session()
    if st.session_state[K.userType] in ("admin", "supervisor"):
        regUI.regAdminPage(conn, cur)
    else:
        st.error("无权访问")


def page_exam():
    _, cur = session()
    if st.session_state[K.examType] == "exam":
        updateActionUser(st.session_state[K.userName], "考试", st.session_state[K.loginTime])
    elif st.session_state[K.examType] == "training":
        updateActionUser(st.session_state[K.userName], "练习", st.session_state[K.loginTime])
    if K.confirmSubmit not in st.session_state:
        st.session_state[K.confirmSubmit] = False
    if K.examFinalTable in st.session_state and K.examName in st.session_state and not st.session_state[K.confirmSubmit]:
        sql = ("SELECT userName, examName from examresult GROUP BY userName, examName "
               "HAVING Count(examName) >= %s and userName = %s and examName = %s")
        examLimitRows = execute_sql(cur, sql,
                                    (st.session_state[K.examLimit], st.session_state[K.userName],
                                     st.session_state[K.examName]))
        if not examLimitRows or st.session_state[K.examType] == "training":
            # 正式考试开启防替考：进入答题前 1:1 人脸核验（练习不做）
            if st.session_state[K.examType] == "exam" and not render_exam_face_gate():
                return
            if st.session_state.pop(K.forceSubmit, False):
                st.warning("⚠️ 考试时间已到, 系统已强制交卷")
            if st.session_state[K.calcScore]:
                calcScore()
            # 交卷弹窗由主脚本打开, 避开 fragment 内 dialog
            if st.session_state.pop(K.pendingSubmit, False):
                submit_dialog(buildSubmitPrompt())
            # 倒计时在主脚本渲染: 作答只重跑答题区 fragment, 不会重载计时器 iframe
            renderExamCountdownBar()
            renderExamArea()
        elif st.session_state[K.examType] == "exam":
            st.info("你本场考试已达到次数限制, 无法再次进行, 如有疑问请联系管理员", icon="ℹ️")
    else:
        if st.session_state[K.examType] == "training":
            st.info("请先生成新的题库", icon="ℹ️")
        elif st.session_state[K.examType] == "exam":
            st.info("请先选择考试场次并点击开始考试", icon="ℹ️")


# 菜单项 -> 页面处理函数的映射；新增页面只需在此登记一行
ROUTES = {
    "主页": page_home,
    "生成题库": page_generate,
    "选择考试": page_generate,
    "生成试卷": renderExamGenerationPage,
    "规章学习": page_reg_learn,
    "职鉴学习": page_prof_learn,
    "职鉴理论学习": page_prof_learn,
    "职鉴实操模拟": page_prof_prac,
    "职鉴管理": page_prof_admin,
    "规章管理": page_reg_admin,
    "一键练习": smartTraining,
    "推荐题单": recommendedQuestions,
    "题库练习": page_exam,
    "开始考试": page_exam,
    "培训看板": trainingDashboard,
    "数据录入": page_data_entry,
    "试题审核": quesModify,
    "数据库备份": dbBackup,
    "文件导出": dboutput,
    "题库功能": dbfunc,
    "参数设置": page_settings,
    "知识库检索设置": page_rag_settings,
    "知识点补充": page_knowledge_gaps,
    "信息查询": page_query,
    "用户状态": userStatus,
    "操作日志": displayKeyAction,
    "学习信息": studyinfo,
    "个人画像": wrongBookAnalysis,
    "证书及榜单": userRanking,
    "密码修改": changePassword,
    "密码重置": resetPassword,
    "人脸识别数据录入": get_users_portrait,
    "登出": logout,
    "填空题Demo": demo1,
    "简答题Demo": demo2,
    "企业知识库": page_knowledge_qa,
    "违章AI识别Demo": lambda: __import__("ViolationDemo.app", fromlist=["render_violation_demo"]).render_violation_demo(),
    "Changelog": changelog,
    "使用手册": displayUserManual,
    "关于...": aboutInfo,
}


if selected == "企业知识库" and st.session_state.get(K.current_menu) != selected:
    st.session_state[K.project_qa_enter] = True
st.session_state[K.current_menu] = selected

if selected in ROUTES:
    ROUTES[selected]()
