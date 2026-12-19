# -*- coding: utf-8 -*-
"""练习模式：一键练习、推荐题单、培训看板与组卷参数。"""
import datetime
import time

import pandas as pd
import streamlit as st
import streamlit_antd_components as sac

from app.db import session
from app.services.ability_profile import (ensureUserAbilityProfileTable,
                                          getUserAbilityProfile)
from app.state import K
from app.ui.common import clearAnswerWidgetState
from commFunc import (GenerAdaptiveExam, GenerExam, distributeSourceCounts,
                      execute_sql, execute_sql_and_commit, getParam,
                      normalizeSourceRatios, quote_identifier, updateActionUser)
from commModules import getStationCNALL, reviseQues


def ensureTrainingResultTable():
    # 每次练习交卷记一条完整记录, 不依赖 studyinfo 是否已学过该题
    conn, cur = session()
    sql = """CREATE TABLE IF NOT EXISTS trainingresult (
                ID INT NOT NULL AUTO_INCREMENT,
                userName INT NOT NULL,
                userCName VARCHAR(100),
                StationCN VARCHAR(100),
                trainingID VARCHAR(32) NOT NULL COMMENT '练习批次ID',
                examName VARCHAR(200),
                examDate INT NOT NULL COMMENT '交卷时间戳(秒)',
                questionCount INT NOT NULL DEFAULT 0,
                correctCount INT NOT NULL DEFAULT 0,
                wrongCount INT NOT NULL DEFAULT 0,
                examScore INT NOT NULL DEFAULT 0,
                passScore INT NOT NULL DEFAULT 0,
                flagPass TINYINT NOT NULL DEFAULT 0,
                PRIMARY KEY (ID),
                UNIQUE KEY uk_trainingresult_session (trainingID, userName),
                KEY idx_trainingresult_station (StationCN),
                KEY idx_trainingresult_user (userName),
                KEY idx_trainingresult_date (examDate)
             ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"""
    execute_sql_and_commit(conn, cur, sql)


def saveTrainingResult(userScore, passScore, correctCount, wrongCount, questionCount):
    ensureTrainingResultTable()
    conn, cur = session()
    trainingID = st.session_state.get(K.trainingID) or time.strftime('%Y%m%d%H%M%S', time.localtime())
    sql = ("INSERT IGNORE INTO trainingresult(userName, userCName, StationCN, trainingID, examName, "
           "examDate, questionCount, correctCount, wrongCount, examScore, passScore, flagPass) "
           "VALUES(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)")
    execute_sql_and_commit(conn, cur, sql,
                           (st.session_state[K.userName], st.session_state[K.userCName],
                            st.session_state[K.StationCN], trainingID,
                            st.session_state.get(K.examName, "练习题库"), int(time.time()),
                            questionCount, correctCount, wrongCount, userScore, passScore,
                            1 if userScore >= passScore else 0))


def buildProfileTrainingParams(profile, stationCN, userName):
    # 个人画像 → training组卷参数, 只读取画像, 不修改用户画像
    _, cur = session()

    scope = profile.get("trainingScope") if isinstance(profile, dict) else {}
    if not isinstance(scope, dict):
        scope = {}
    sources = scope.get("sources") if isinstance(scope.get("sources"), dict) else {}

    sql = "SELECT chapterName from questionaff where StationCN = %s order by ID"
    rows = execute_sql(cur, sql, (stationCN,))
    validChapters = [str(row[0]).strip() for row in rows if row and str(row[0]).strip()]
    specialChapters = ["公共题库", "错题集", "关注题集"]
    validSet = set(validChapters)
    for chapter in specialChapters:
        if chapter not in validSet:
            validSet.add(chapter)

    chapterAlias = {
        "错题": "错题集",
        "错题本": "错题集",
        "关注": "关注题集",
        "收藏": "关注题集",
        "公共": "公共题库",
        "公共题": "公共题库",
    }
    chapterItems = []
    for item in scope.get("chapters", []) if isinstance(scope.get("chapters"), list) else []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        name = chapterAlias.get(name, name)
        if name not in validSet:
            continue
        chapterItems.append({
            "name": name,
            "weight": int(max(1, min(10, int(float(item.get("weight") or 5))))),
            "priority": int(max(1, min(10, int(float(item.get("priority") or 5))))),
        })
    chapterItems.sort(key=lambda item: (item["priority"], -item["weight"], item["name"]))

    chapterPack, ratioPack = [], {}
    for item in chapterItems:
        if item["name"] not in chapterPack:
            chapterPack.append(item["name"])
            ratioPack[item["name"]] = item["weight"]

    wrongRatio = max(0.0, min(1.0, float(sources.get("wrong") or 0)))
    unlearnedRatio = max(0.0, min(1.0, float(sources.get("unlearned") or 0)))
    if wrongRatio > 0 and "错题集" in validSet and "错题集" not in chapterPack:
        chapterPack.append("错题集")
        ratioPack["错题集"] = max(2, int(round(wrongRatio * 10)))

    if not chapterPack:
        chapterPack = [chapter for chapter in validChapters if chapter not in specialChapters]
        if not chapterPack:
            chapterPack = [chapter for chapter in validChapters if chapter in specialChapters]

    quotedSetup = quote_identifier(f"setup_{stationCN}")
    sql = f"SELECT paramName from {quotedSetup} where paramType = 'questype' and param = 1 order by ID"
    allowedRows = execute_sql(cur, sql)
    allowedTypes = [str(row[0]).strip() for row in allowedRows if row and str(row[0]).strip()]
    if not allowedTypes:
        allowedTypes = ["单选题", "多选题", "判断题", "填空题"]

    typeAlias = {
        "单选": "单选题",
        "多选题": "多选题",
        "多选": "多选题",
        "判断": "判断题",
        "填空": "填空题",
        "选择题": "单选题",
    }
    qTypeItems = []
    seenTypes = set()
    for item in scope.get("questionTypes", []) if isinstance(scope.get("questionTypes"), list) else []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        name = typeAlias.get(name, name)
        if name not in allowedTypes or name in seenTypes:
            continue
        seenTypes.add(name)
        qTypeItems.append({
            "name": name,
            "weight": int(max(1, min(10, int(float(item.get("weight") or 5))))),
            "priority": int(max(1, min(10, int(float(item.get("priority") or 5))))),
        })
    qTypeItems.sort(key=lambda item: (item["priority"], -item["weight"], item["name"]))

    suggestedCount = int(max(1, min(100, int(float(scope.get("suggestedCount") or 20)))))
    if qTypeItems:
        counts = distributeCounts(
            [item["name"] for item in qTypeItems],
            [item["weight"] for item in qTypeItems],
            suggestedCount,
        )
        quesType = [[item["name"], count] for item, count in zip(qTypeItems, counts)]
    else:
        sql = "SELECT mcq, mmcq, tfq, fibq from indivquescount where userName = %s"
        rows = execute_sql(cur, sql, (userName,))
        if rows:
            fallbackNames = ["单选题", "多选题", "判断题", "填空题"]
            fallbackWeights = [max(0, int(row or 0)) for row in rows[0]]
            usable = [(name, weight) for name, weight in zip(fallbackNames, fallbackWeights) if weight > 0 and name in allowedTypes]
            if usable:
                usable.sort(key=lambda item: -item[1])
                counts = distributeCounts([name for name, _ in usable], [weight for _, weight in usable], suggestedCount)
                quesType = [[name, count] for (name, _), count in zip(usable, counts)]
            else:
                quesType = [["单选题", suggestedCount]]
        else:
            quesType = [["单选题", suggestedCount]]

    quesType = [[name, int(count)] for name, count in quesType if int(count) > 0]
    flagNewOnly = unlearnedRatio >= 0.4 and unlearnedRatio >= wrongRatio
    return chapterPack, quesType, ratioPack, flagNewOnly, normalizeSourceRatios(sources)


def distributeCounts(names, weights, total):
    # 按权重分配题量, names/weights 已按优先级排好序
    if not names or total <= 0:
        return []
    count = min(len(names), total)
    chosenNames = names[:count]
    chosenWeights = [max(1, int(weights[i])) for i in range(count)]
    result = [1] * count
    remain = total - count
    if remain <= 0:
        return result
    weightSum = sum(chosenWeights)
    raw = [remain * weight / weightSum for weight in chosenWeights]
    for index in range(count):
        result[index] += int(raw[index])
    left = remain - sum(int(value) for value in raw)
    order = sorted(range(count), key=lambda i: (-(raw[i] - int(raw[i])), -chosenWeights[i], i))
    for index in order[:left]:
        result[index] += 1
    return result


def applyGeneratedExamSession(genResult, actionName):
    st.session_state[K.examTable] = genResult[2]
    st.session_state[K.examFinalTable] = genResult[3]
    st.session_state[K.curQues] = 0
    st.session_state[K.examStartTime] = int(time.time())
    st.session_state[K.confirmSubmit] = False
    st.session_state[K.flagCompleted] = False
    clearAnswerWidgetState()
    st.session_state[K.goto] = False
    st.session_state[K.radioCompleted] = False
    st.session_state[K.calcScore] = False
    st.session_state[K.delExam] = False
    st.session_state[K.trainingID] = str(time.strftime('%Y%m%d%H%M%S', time.localtime(int(time.time()))))
    st.session_state[K.examChosen] = False
    updateActionUser(st.session_state[K.userName], actionName, st.session_state[K.loginTime])


def training():
    conn, cur = session()

    flagProc, failInfo = True, ""
    if st.session_state[K.examType] == "exam":
        quesType = []
        sql = f"SELECT paramName from setup_{st.session_state[K.StationCN]} where paramType = 'questype' and param = 1 order by ID"
        rows = execute_sql(cur, sql)
        for row in rows:
            quesType.append([row[0], getParam(f"{row[0]}数量", st.session_state[K.StationCN])])
        for each in quesType:
            quesTypeCount = 0
            tmp = each[0].replace("数量", "")
            sql = "SELECT count(ID) from questions where qType = %s and StationCN = %s"
            quesTypeCount += int(execute_sql(cur, sql,
                                             (tmp, st.session_state[K.StationCN]))[0][0])
            sql = "SELECT count(ID) from commquestions where qType = %s"
            quesTypeCount += int(execute_sql(cur, sql, (tmp,))[0][0])
            if quesTypeCount < each[1]:
                flagProc = False
                failInfo = failInfo + f"{tmp}/"
    elif st.session_state[K.examType] == "training":
        quesType = [["单选题", 30], ["多选题", 10], ["判断题", 10], ["填空题", 0]]
        sql = "SELECT mcq, mmcq, tfq, fibq from indivquescount where userName = %s"
        rows = execute_sql(cur, sql, (st.session_state[K.userName],))
        if rows:
            row = rows[0]
            for i in range(4):
                quesType[i][1] = row[i]
        else:
            sql = ("INSERT INTO indivquescount (userName, mcq, mmcq, tfq, fibq) "
                   "VALUES(%s, %s, %s, %s, %s)")
            execute_sql_and_commit(conn, cur, sql,
                                   (st.session_state[K.userName], quesType[0][1], quesType[1][1],
                                    quesType[2][1], quesType[3][1]))
    if flagProc:
        generPack, examIDPack, chapterPack, genResult = [], [], [], []
        generQues = st.empty()
        with generQues.container():
            if st.session_state[K.examType] == "exam":
                date = int(time.time())
                sql = ("SELECT examName from examidd where StationCN = %s "
                       "and validDate >= %s order by validDate")
                rows = execute_sql(cur, sql, (st.session_state[K.StationCN], date))
                for row in rows:
                    examIDPack.append(row[0])
                examName = st.selectbox("请选择考试场次", examIDPack, index=None)
                if examName:
                    generButtonQues = st.button("开始考试")
                    if generButtonQues:
                        st.session_state[K.examName] = examName
                        st.spinner("正在生成题库...")
                        reviseQues()
                        sql = ("SELECT chapterName from questionaff where chapterName <> '错题集' "
                               "and chapterName <> '关注题集' and StationCN = %s")
                        rows = execute_sql(cur, sql, (st.session_state[K.StationCN],))
                        for row in rows:
                            chapterPack.append(row[0])
                        genResult = GenerExam(chapterPack, st.session_state[K.StationCN], st.session_state[K.userName], st.session_state[K.examName], st.session_state[K.examType], quesType, st.session_state[K.examRandom], False)
            elif st.session_state[K.examType] == "training":
                tCol1, tCol2, tCol3 = st.columns(3)
                generButtonQues = tCol1.button("生成题库")
                sql = "SELECT pyLM from verinfo where pyFile = 'chapterChosenType'"
                chapterChosenType = execute_sql(cur, sql)[0][0]
                with tCol2:
                    uCCT = sac.segmented(
                        items=[
                            sac.SegmentedItem(label="默认"),
                            sac.SegmentedItem(label="全选"),
                            sac.SegmentedItem(label="全不选"),
                        ], index=chapterChosenType, align="start", color="orange", return_index=True, size="sm",
                    )
                if uCCT != 0:
                    sql = "UPDATE verinfo set pyLM = %s where pyFile = 'chapterChosenType'"
                    execute_sql_and_commit(conn, cur, sql, (uCCT,))
                tCol3.checkbox(":red[**仅未学习试题**]", value=False, key="GenerNewOnly", help="仅从未学习试题中生成")
                indivCols = st.columns(4)
                for i in range(4):
                    quesType[i][1] = indivCols[i].number_input(quesType[i][0], min_value=0, max_value=100, value=quesType[i][1], step=1)
                ddCol1, ddCol2 = st.columns(2)
                ddCol1.write("**章节**")
                ddCol2.write("**权重**")
                for each in ["公共题库", "错题集", "关注题集"]:
                    ddCol1, ddCol2 = st.columns(2)
                    sql = ("SELECT chapterName, chapterRatio, ID from questionaff "
                           "where StationCN = %s and chapterName = %s")
                    row = execute_sql(cur, sql, (st.session_state[K.StationCN], each))[0]
                    if uCCT == 0:
                        if each == "公共题库":
                            generPack.append(ddCol1.checkbox(f"**:blue[{row[0]}]**", value=False))
                        else:
                            generPack.append(ddCol1.checkbox(f"**:blue[{row[0]}]**", value=False))
                    elif uCCT == 1:
                        generPack.append(ddCol1.checkbox(f"**:blue[{row[0]}]**", value=True))
                    elif uCCT == 2:
                        generPack.append(ddCol1.checkbox(f"**:blue[{row[0]}]**", value=False))
                    ddCol2.slider("章节权重", min_value=1, max_value=10, value=row[1], step=1, key=f"tempCR_{row[2]}", on_change=updateCRTraining, label_visibility="collapsed")
                sql = ("SELECT chapterName, chapterRatio, ID from questionaff "
                       "where StationCN = %s and chapterName <> '公共题库' "
                       "and chapterName <> '错题集' and chapterName <> '关注题集' order by chapterName")
                rows = execute_sql(cur, sql, (st.session_state[K.StationCN],))
                for row in rows:
                    ddCol1, ddCol2 = st.columns(2)
                    if uCCT == 0 or uCCT == 1:
                        generPack.append(ddCol1.checkbox(f"**:blue[{row[0]}]**", value=True))
                    elif uCCT == 2:
                        generPack.append(ddCol1.checkbox(f"**:blue[{row[0]}]**", value=False))
                    ddCol2.slider("章节权重", min_value=1, max_value=10, value=row[1], step=1, key=f"tempCR_{row[2]}", on_change=updateCRTraining, label_visibility="collapsed")
                if generButtonQues:
                    # 点击生成题库时按当前站室+章节重算题量
                    sql = ("UPDATE questionaff qa "
                           "LEFT JOIN (SELECT StationCN, chapterName, COUNT(*) AS cnt FROM questions GROUP BY StationCN, chapterName) q "
                           "ON q.StationCN = qa.StationCN AND q.chapterName = qa.chapterName "
                           "SET qa.questionCount = COALESCE(q.cnt, 0) "
                           "WHERE qa.StationCN = %s")
                    execute_sql_and_commit(conn, cur, sql, (st.session_state[K.StationCN],))
                    st.session_state[K.examName] = "练习题库"
                    sql = ("UPDATE indivquescount set mcq = %s, mmcq = %s, tfq = %s, fibq = %s "
                           "where userName = %s")
                    execute_sql_and_commit(conn, cur, sql,
                                           (quesType[0][1], quesType[1][1], quesType[2][1],
                                            quesType[3][1], st.session_state[K.userName]))
                    for index, value in enumerate(generPack):
                        if value:
                            if index == 0:
                                chapterPack.append("公共题库")
                            elif index == 1:
                                chapterPack.append("错题集")
                            elif index == 2:
                                chapterPack.append("关注题集")
                            else:
                                chapterPack.append(rows[index - 3][0])
                    if chapterPack:
                        st.spinner("正在生成题库...")
                        reviseQues()
                        genResult = GenerExam(chapterPack, st.session_state[K.StationCN], st.session_state[K.userName], st.session_state[K.examName], st.session_state[K.examType], quesType, st.session_state[K.examRandom], st.session_state[K.GenerNewOnly])
                    else:
                        st.warning("请至少选择一个章节")
        if genResult:
            if genResult[0]:
                generQues.empty()
                if st.session_state[K.examType] == "exam":
                    st.success(f"题库生成完毕, 总共生成{genResult[1]}道试题, 请在👈左侧边栏选择开始考试")
                else:
                    st.success(f"题库生成完毕, 总共生成{genResult[1]}道试题, 请在👈左侧边栏选择题库练习")
                st.session_state[K.examTable] = genResult[2]
                st.session_state[K.examFinalTable] = genResult[3]
                st.session_state[K.curQues] = 0
                st.session_state[K.examStartTime] = int(time.time())
                st.session_state[K.confirmSubmit] = False
                st.session_state[K.flagCompleted] = False
                clearAnswerWidgetState()
                st.session_state[K.goto] = False
                st.session_state[K.radioCompleted] = False
                st.session_state[K.calcScore] = False
                st.session_state[K.delExam] = False
                st.session_state[K.trainingID] = str(time.strftime('%Y%m%d%H%M%S', time.localtime(int(time.time()))))
                if st.session_state[K.examType] != "training":
                    st.session_state[K.examChosen] = True
                    updateActionUser(st.session_state[K.userName], "生成考试试题", st.session_state[K.loginTime])
                else:
                    st.session_state[K.examChosen] = False
                    updateActionUser(st.session_state[K.userName], "生成练习试题", st.session_state[K.loginTime])
            else:
                st.session_state[K.examChosen] = False
                st.error("题库生成试题不满足要求, 请检查考试参数设置, 或个别题型试题候选数量不够, 或请联系管理员")
    else:
        st.error(f":red[⚠️] **{st.session_state[K.StationCN]}试卷生成失败, :red[{failInfo[:-1]}] 试题数量不足, 请检查题库设置或增加以上题型候选试题**")


def smartTraining():
    st.subheader(":violet[一键练习]", divider="rainbow")
    st.caption("根据个人能力画像设置练习范围、题型和题源比例；没有画像时使用普通练习题库生成方式。")

    if st.session_state[K.examType] != "training":
        st.warning("智能练习只在练习模式可用, 请先切换到练习模式")
        return

    profile = getUserAbilityProfile(st.session_state[K.userName])
    if not profile:
        st.info("当前用户暂无个人画像, 已切换到普通练习题库生成方式")
        st.caption("完成几次普通练习并积累错题后, 可到“个人画像”生成画像, 再使用一键练习。")
        training()
        return

    st.markdown(profile.get("reportMarkdown", ""))

    if not st.button("按画像生成练习", type="primary", key="smart_training_generate"):
        return

    chapterPack, quesType, ratioPack, flagNewOnly, sources = buildProfileTrainingParams(
        profile,
        st.session_state[K.StationCN],
        st.session_state[K.userName],
    )
    totalCount = sum(int(item[1]) for item in quesType)
    if not chapterPack or totalCount <= 0:
        st.error("画像中的练习范围无法转换为有效题库, 请重新生成个人画像")
        return

    st.session_state[K.examName] = "练习题库"
    reviseQues()
    genResult = GenerAdaptiveExam(
        chapterPack,
        st.session_state[K.StationCN],
        st.session_state[K.userName],
        st.session_state[K.examName],
        quesType,
        sources,
        ratioPack,
    )
    if not genResult or not genResult[0]:
        st.error("智能练习题库生成失败, 请检查题库候选题数量或重新生成个人画像")
        return

    applyGeneratedExamSession(genResult, "生成画像练习试题")
    st.success(f"智能练习题库生成完毕, 共 {genResult[1]} 道题, 请到左侧“题库练习”开始答题")
    st.markdown(
        "本次范围由画像自动设置："
        + "、".join(chapterPack)
        + f"；题型题量："
        + "、".join(f"{name} {count}题" for name, count in quesType)
        + f"；题源比例：错题{sources['wrong']:.0%} / 未学习{sources['unlearned']:.0%} / 普通题库{sources['normal']:.0%}"
    )


def _recommend_answer_correct(qType, qAnswer, userAnswer):
    """判用户作答是否正确（与 demo3 判题口径一致，0-based 下标）。"""
    if qType == "填空题":
        std = "" if qAnswer is None else str(qAnswer)
        user = "" if userAnswer is None else str(userAnswer)
        return std.replace(" ", "").lower() == user.replace(" ", "").lower()

    def split_answer(value):
        return [p.strip() for p in str(value or "").replace("；", ";").split(";") if p.strip()]

    std, user = split_answer(qAnswer), split_answer(userAnswer)
    if not std or not user:
        return False
    if qType == "多选题":
        return sorted(set(std)) == sorted(set(user))
    return std == user


def readExamFinalFeedback(stationCN, userName):
    """读最近一次练习卷的作答反馈，返回 (章节提权, 排除的 SourceID 集合)。

    表名 = exam_final_{stationCN}_{userName}_练习题库；表不存在返回空，不影响推荐。
    有作答且答错 → 反查章节提权；未作答题 → 只加入排除集，不提权。
    """
    empty = ({}, set())
    _, cur = session()
    table = f"exam_final_{stationCN}_{userName}_练习题库"
    exists = execute_sql(
        cur,
        "SELECT TABLE_NAME FROM information_schema.TABLES "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s",
        (table,),
    )
    if not exists:
        return empty

    quoted = quote_identifier(table)
    try:
        rows = execute_sql(
            cur,
            f"SELECT qType, qAnswer, userAnswer, SourceTable, SourceID FROM {quoted} "
            "WHERE SourceID IS NOT NULL AND SourceID > 0",
        )
    except Exception:
        return empty

    boosts, excluded = {}, set()
    for qType, qAnswer, userAnswer, sourceTable, sourceID in rows:
        src = str(sourceTable or "")
        try:
            sid = int(sourceID)
        except (TypeError, ValueError):
            continue
        if src == "questions":
            excluded.add(sid)
            user_ans = str(userAnswer or "").strip()
            if not user_ans:
                continue  # 未作答：只排除，不提权
            if _recommend_answer_correct(qType, qAnswer, user_ans):
                continue
            ch = execute_sql(cur, "SELECT chapterName FROM questions WHERE ID = %s", (sid,))
            chapter = str(ch[0][0]) if ch and ch[0] and ch[0][0] else ""
            if chapter:
                boosts[chapter] = boosts.get(chapter, 0) + 1
    return boosts, excluded


def getRecommendedQuestionRows(profile, stationCN, userName, limit=50):
    _, cur = session()

    chapterPack, quesType, ratioPack, flagNewOnly, sources = buildProfileTrainingParams(
        profile, stationCN, userName
    )
    # 最近一次练习卷反馈：答错章节提权，未作答题仅排除原题
    boosts, excluded_ids = readExamFinalFeedback(stationCN, userName)
    for chapter, times in boosts.items():
        ratioPack[chapter] = ratioPack.get(chapter, 5) + times * 3
    normalChapters = [each for each in chapterPack if each not in ("错题集", "公共题库", "关注题集")]
    includePublic = "公共题库" in chapterPack
    includeWrong = "错题集" in chapterPack
    seen = set()
    result = []

    def addRows(rows, sourceName, quota, reasonBuilder):
        ranked = sorted(rows, key=lambda row: (-float(ratioPack.get(row[5], 5)), str(row[0])))
        for row in ranked:
            if len(result) >= limit:
                break
            key = (str(row[0]), str(row[3]))
            if key in seen:
                continue
            # 最近一次练习卷里出现过的题不再重复推荐（含未作答的题）
            try:
                if row[-1] is not None and int(row[-1]) in excluded_ids:
                    continue
            except (TypeError, ValueError):
                pass
            seen.add(key)
            chapter = str(row[5] or "未分类")
            reason = reasonBuilder(row)
            if chapter in boosts:
                reason += "；上次练习答错，本章节重点巩固"
            result.append({
                "来源": sourceName,
                "章节": chapter,
                "题型": str(row[3] or "未分类"),
                "题干": str(row[0] or "")[:120],
                "推荐理由": reason,
            })

    for qType, count in quesType:
        quotaPack = distributeSourceCounts(min(int(count), limit), sources)
        if includeWrong:
            sql = ("SELECT Question, qOption, qAnswer, qType, qAnalysis, %s, SourceType, WrongTime, ID "
                   "from morepractise where qType = %s and userName = %s order by WrongTime DESC")
            rows = execute_sql(cur, sql, ("错题集", qType, userName))
            addRows(rows, "错题巩固", quotaPack["wrong"], lambda row: f"错题，错误频次 {int(row[7] or 0)}")

        if normalChapters:
            sql = ("SELECT Question, qOption, qAnswer, qType, qAnalysis, chapterName, SourceType, ID from questions "
                   "where ID not in (SELECT cid from studyinfo where questable = 'questions' and userName = %s) "
                   "and StationCN = %s and qType = %s and ("
                   + " or ".join(["chapterName = %s"] * len(normalChapters)) + ")")
            params = [userName, stationCN, qType] + normalChapters
            rows = execute_sql(cur, sql, tuple(params))
            addRows(rows, "未学习题", quotaPack["unlearned"], lambda row: "画像范围内未学习题，优先覆盖")

            sql = ("SELECT Question, qOption, qAnswer, qType, qAnalysis, chapterName, SourceType, ID from questions "
                   "where StationCN = %s and qType = %s and ("
                   + " or ".join(["chapterName = %s"] * len(normalChapters)) + ")")
            params = [stationCN, qType] + normalChapters
            rows = execute_sql(cur, sql, tuple(params))
            addRows(rows, "普通题库", quotaPack["normal"], lambda row: "画像范围内普通题，保持基础覆盖")

        if includePublic:
            sql = ("SELECT Question, qOption, qAnswer, qType, qAnalysis, %s, SourceType, ID from commquestions "
                   "where ID not in (SELECT cid from studyinfo where questable = 'commquestions' and userName = %s) "
                   "and qType = %s")
            rows = execute_sql(cur, sql, ("公共题库", userName, qType))
            addRows(rows, "未学习题", quotaPack["unlearned"], lambda row: "公共题库未学习题，优先覆盖")

    return result[:limit], chapterPack, quesType, sources, ratioPack


def recommendedQuestions():
    st.subheader(":violet[推荐题单]", divider="rainbow")
    st.caption("结合个人画像与最近一次练习卷的作答情况, 推荐该练什么和为什么练, 也可按此题单生成练习卷。")

    if st.session_state[K.examType] != "training":
        st.warning("推荐题单只在练习模式可用, 请先切换到练习模式")
        return

    profile = getUserAbilityProfile(st.session_state[K.userName])
    if not profile:
        st.info("当前用户暂无个人画像, 请先到“个人画像”生成画像")
        return

    rows, chapterPack, quesType, sources, ratioPack = getRecommendedQuestionRows(
        profile,
        st.session_state[K.StationCN],
        st.session_state[K.userName],
        limit=40,
    )
    if not rows:
        st.warning("暂未生成推荐题单, 请检查画像范围或题库候选题数量")
        return

    st.caption(
        "画像范围: " + "、".join(chapterPack)
        + f"；题源比例: 错题{sources['wrong']:.0%} / 未学习{sources['unlearned']:.0%} / 普通题库{sources['normal']:.0%}"
    )
    st.dataframe(
        pd.DataFrame(rows), hide_index=True, width="stretch",
        alt="按画像与最近一次练习卷作答情况排序的推荐题目清单",
    )

    if st.button("按此题单生成练习卷", type="primary", key="recommended_generate"):
        st.session_state[K.examName] = "练习题库"
        reviseQues()
        genResult = GenerAdaptiveExam(
            chapterPack,
            st.session_state[K.StationCN],
            st.session_state[K.userName],
            st.session_state[K.examName],
            [[item[0], int(item[1])] for item in quesType],
            sources,
            ratioPack,
        )
        if not genResult or not genResult[0]:
            st.error("按题单生成练习卷失败, 请检查候选题数量")
            return
        applyGeneratedExamSession(genResult, "生成推荐题单练习卷")
        st.success(f"练习卷生成完毕, 共 {genResult[1]} 道题, 请到左侧“题库练习”开始答题")


def buildProfileDataSourceText(userName):
    _, cur = session()

    lines = []
    hasData = False

    rows = execute_sql(cur, "SELECT COUNT(*), COUNT(DISTINCT chapterName), MAX(startTime) FROM studyinfo WHERE userName = %s", (userName,))
    if rows:
        learnCount = int(rows[0][0] or 0)
        chapterCount = int(rows[0][1] or 0)
        lastTime = rows[0][2]
        if learnCount:
            hasData = True
            lastText = datetime.datetime.fromtimestamp(int(lastTime)).strftime("%Y-%m-%d %H:%M:%S") if lastTime else "未知"
            lines.append(f"学习记录: 学习记录数 {learnCount} | 覆盖章节 {chapterCount} | 最近学习时间 {lastText}")

    rows = execute_sql(cur, "SELECT chapterName, COUNT(*) FROM studyinfo WHERE userName = %s GROUP BY chapterName ORDER BY COUNT(*) DESC LIMIT 8", (userName,))
    if rows:
        lines.append("学习章节分布: " + "、".join(f"{row[0]} {int(row[1] or 0)}次" for row in rows))

    rows = execute_sql(cur, "SELECT mcq, mmcq, tfq, fibq FROM indivquescount WHERE userName = %s", (userName,))
    if rows:
        lines.append("个人题型设置: 单选题 {0} / 多选题 {1} / 判断题 {2} / 填空题 {3}".format(*[int(value or 0) for value in rows[0]]))

    rows = execute_sql(cur, "SELECT userRanking FROM users WHERE userName = %s", (userName,))
    if rows:
        lines.append(f"学习积分(userRanking): {int(rows[0][0] or 0)}")

    rows = execute_sql(cur, "SELECT COUNT(*), AVG(examScore), MAX(examScore), SUM(CASE WHEN examPass = 1 THEN 1 ELSE 0 END) FROM examresult WHERE userName = %s", (userName,))
    if rows and int(rows[0][0] or 0) > 0:
        hasData = True
        examCount = int(rows[0][0] or 0)
        avgScore = float(rows[0][1] or 0)
        maxScore = int(rows[0][2] or 0)
        passCount = int(rows[0][3] or 0)
        lines.append(
            f"历史考试辅助数据(仅作参考): 考试次数 {examCount} | 平均分 {avgScore:.1f} | 最高分 {maxScore} | 合格次数 {passCount}"
        )

    return "\n\n".join(lines), hasData


def trainingDashboard():
    _, cur = session()

    st.subheader(":violet[培训效果看板]", divider="rainbow")
    st.caption("以个人练习、错题收敛和学习覆盖为主, 不考试化统计；可按站室和时间范围查看培训重点。")

    ensureUserAbilityProfileTable()
    ensureTrainingResultTable()
    stationOptions = getStationCNALL(flagALL=True)
    if st.session_state[K.userType] == "supervisor":
        selectedStation = st.session_state[K.StationCN]
        st.caption(f"当前站室: {selectedStation}")
    else:
        defaultValue = st.session_state[K.StationCN] if st.session_state[K.StationCN] in stationOptions else stationOptions[0]
        selectedStation = st.selectbox("站室", stationOptions, index=stationOptions.index(defaultValue))

    rangeText = st.selectbox("时间范围", ("近7天", "近30天", "近90天", "全部"), index=1)
    daysMap = {"近7天": 7, "近30天": 30, "近90天": 90}
    stationWhere = "" if selectedStation == "全站" else " and u.StationCN = %s"
    stationParams = [] if selectedStation == "全站" else [selectedStation]

    if rangeText in daysMap:
        cutoff = int(time.time()) - daysMap[rangeText] * 86400
        studyWhere = " and si.startTime >= %s" + stationWhere
        studyParams = [cutoff] + stationParams
    else:
        studyWhere = stationWhere
        studyParams = list(stationParams)

    resultWhere = "" if selectedStation == "全站" else " and tr.StationCN = %s"
    resultParams = [] if selectedStation == "全站" else [selectedStation]
    if rangeText in daysMap:
        resultWhere += " and tr.examDate >= %s"
        resultParams.append(cutoff)

    sql = ("SELECT COUNT(*), COUNT(DISTINCT si.userName), COUNT(DISTINCT si.chapterName) "
           "from studyinfo si JOIN users u on si.userName = u.userName where 1 = 1" + studyWhere)
    rows = execute_sql(cur, sql, tuple(studyParams))
    learnCount, activeUsers, coveredChapters = (0, 0, 0)
    if rows:
        learnCount, activeUsers, coveredChapters = int(rows[0][0] or 0), int(rows[0][1] or 0), int(rows[0][2] or 0)

    wrongWhere = "" if selectedStation == "全站" else " and u.StationCN = %s"
    wrongParams = [] if selectedStation == "全站" else [selectedStation]
    sql = ("SELECT COUNT(*), SUM(CASE WHEN m.WrongTime >= 3 THEN 1 ELSE 0 END), COUNT(DISTINCT m.userName) "
           "from morepractise m JOIN users u on m.userName = u.userName where m.WrongTime >= 1" + wrongWhere)
    rows = execute_sql(cur, sql, tuple(wrongParams))
    wrongCount, stubbornCount, wrongUsers = (0, 0, 0)
    if rows:
        wrongCount = int(rows[0][0] or 0)
        stubbornCount = int(rows[0][1] or 0)
        wrongUsers = int(rows[0][2] or 0)

    sql = ("SELECT COUNT(*), AVG(p.overallScore) from user_ability_profile p JOIN users u on p.userName = u.userName "
           "where 1 = 1" + wrongWhere)
    rows = execute_sql(cur, sql, tuple(wrongParams))
    profileCount, avgScore = (0, 0.0)
    if rows:
        profileCount = int(rows[0][0] or 0)
        avgScore = float(rows[0][1] or 0)

    sql = ("SELECT COUNT(*), COUNT(DISTINCT tr.userName), AVG(tr.examScore), SUM(tr.flagPass) "
           "from trainingresult tr where 1 = 1" + resultWhere)
    rows = execute_sql(cur, sql, tuple(resultParams))
    practiceCount, practiceUsers, avgPracticeScore, practicePassCount = (0, 0, 0.0, 0)
    if rows:
        practiceCount = int(rows[0][0] or 0)
        practiceUsers = int(rows[0][1] or 0)
        avgPracticeScore = float(rows[0][2] or 0)
        practicePassCount = int(rows[0][3] or 0)

    mcol1, mcol2, mcol3, mcol4, mcol5 = st.columns(5)
    mcol1.metric("学习记录", learnCount)
    mcol2.metric("活跃员工", activeUsers)
    mcol3.metric("覆盖章节", coveredChapters)
    mcol4.metric("错题数", wrongCount)
    mcol5.metric("高频错题", stubbornCount)

    pcol1, pcol2, pcol3, pcol4, pcol5 = st.columns(5)
    pcol1.metric("练习场次", practiceCount)
    pcol2.metric("练习人数", practiceUsers)
    pcol3.metric("练习平均分", f"{avgPracticeScore:.1f}")
    pcol4.metric("练习合格次数", practicePassCount)
    pcol5.metric("练习合格率", f"{practicePassCount / practiceCount * 100:.1f}%" if practiceCount else "-")

    sql = ("SELECT si.chapterName, COUNT(*) as learn_count, COUNT(DISTINCT si.userName) as user_count "
           "from studyinfo si JOIN users u on si.userName = u.userName where 1 = 1" + studyWhere +
           " GROUP BY si.chapterName ORDER BY learn_count DESC LIMIT 12")
    rows = execute_sql(cur, sql, tuple(studyParams))
    if rows:
        chapterDf = pd.DataFrame(rows, columns=["章节", "学习次数", "学习人数"])
        st.markdown("### 章节练习分布")
        st.bar_chart(chapterDf.set_index("章节")["学习次数"])

    sql = ("SELECT COALESCE((SELECT q.chapterName from questions q where q.Question = m.Question "
           "and q.qType = m.qType and q.qAnswer = m.qAnswer and q.StationCN = m.StationCN ORDER BY q.ID LIMIT 1), '未分类') as chapterName, "
           "COUNT(*) as wrong_count, SUM(m.WrongTime) as wrong_times "
           "from morepractise m JOIN users u on m.userName = u.userName where m.WrongTime >= 1" + wrongWhere +
           " GROUP BY chapterName ORDER BY wrong_times DESC LIMIT 12")
    rows = execute_sql(cur, sql, tuple(wrongParams))
    if rows:
        st.markdown("### 高频薄弱章节")
        st.dataframe(pd.DataFrame(rows, columns=["章节", "错题数", "错误频次合计"]), hide_index=True, width="stretch")

    sql = ("SELECT tr.StationCN, tr.userName, tr.userCName, tr.examName, tr.examDate, "
           "tr.questionCount, tr.correctCount, tr.wrongCount, tr.examScore, tr.passScore, tr.flagPass "
           "from trainingresult tr where 1 = 1" + resultWhere +
           " ORDER BY tr.examDate DESC LIMIT 20")
    rows = execute_sql(cur, sql, tuple(resultParams))
    if rows:
        st.markdown("### 最近练习交卷记录")
        table = []
        for row in rows:
            table.append({
                "站室": row[0] or "",
                "用户编码": row[1],
                "姓名": row[2] or "",
                "练习名称": row[3] or "",
                "交卷时间": datetime.datetime.fromtimestamp(int(row[4])).strftime("%Y-%m-%d %H:%M"),
                "题数": int(row[5] or 0),
                "答对": int(row[6] or 0),
                "答错": int(row[7] or 0),
                "得分": int(row[8] or 0),
                "合格线": int(row[9] or 0),
                "结果": "合格" if row[10] else "不合格",
            })
        st.dataframe(pd.DataFrame(table), hide_index=True, width="stretch")

    sql = ("SELECT u.userName, u.userCName, u.StationCN, "
           "COALESCE(s.learn_count, 0), COALESCE(w.wrong_count, 0), COALESCE(w.stubborn_count, 0), "
           "p.overallLevel, p.overallScore, s.last_time, "
           "COALESCE(t.practice_count, 0), t.last_practice "
           "from users u "
           "LEFT JOIN (SELECT userName, COUNT(*) learn_count, MAX(startTime) last_time FROM studyinfo GROUP BY userName) s on u.userName = s.userName "
           "LEFT JOIN (SELECT userName, COUNT(*) wrong_count, SUM(CASE WHEN WrongTime >= 3 THEN 1 ELSE 0 END) stubborn_count FROM morepractise WHERE WrongTime >= 1 GROUP BY userName) w on u.userName = w.userName "
           "LEFT JOIN user_ability_profile p on u.userName = p.userName "
           "LEFT JOIN (SELECT userName, COUNT(*) practice_count, MAX(examDate) last_practice FROM trainingresult GROUP BY userName) t on u.userName = t.userName "
           "where 1 = 1" + wrongWhere +
           " ORDER BY stubborn_count DESC, wrong_count DESC, learn_count DESC, u.userName")
    rows = execute_sql(cur, sql, tuple(wrongParams))
    if rows:
        st.markdown("### 员工培训概览")
        table = []
        for row in rows:
            lastTime = row[8]
            lastText = datetime.datetime.fromtimestamp(int(lastTime)).strftime("%Y-%m-%d") if lastTime else ""
            lastPractice = row[10]
            lastPracticeText = datetime.datetime.fromtimestamp(int(lastPractice)).strftime("%Y-%m-%d") if lastPractice else ""
            table.append({
                "用户编码": row[0],
                "姓名": row[1],
                "站室": row[2],
                "学习记录": int(row[3] or 0),
                "错题数": int(row[4] or 0),
                "高频错题": int(row[5] or 0),
                "画像等级": row[6] or "",
                "画像分": row[7] if row[7] is not None else 0,
                "最近学习": lastText,
                "练习场次": int(row[9] or 0),
                "最近练习": lastPracticeText,
            })
        st.dataframe(pd.DataFrame(table), hide_index=True, width="stretch")


@st.fragment
def updateCRTraining():
    conn, cur = session()

    for key in st.session_state.keys():
        if key.startswith("tempCR_"):
            upID = key[key.find("_") + 1:]
            sql = "UPDATE questionaff SET chapterRatio = %s WHERE ID = %s"
            execute_sql_and_commit(conn, cur, sql, (st.session_state[key], upID))


def page_generate():
    conn, cur = session()

    if st.session_state[K.examType] == "training":
        #st.write("### :red[生成练习题库]")
        #st.markdown("<font face='微软雅黑' color=blue size=20><center>**生成练习题库**</center></font>", unsafe_allow_html=True)
        st.markdown("### <font face='微软雅黑' color=teal><center>生成练习题库</center></font>", unsafe_allow_html=True)
    elif st.session_state[K.examType] == "exam":
        #st.markdown("<font face='微软雅黑' color=red size=20><center>**选择考试**</center></font>", unsafe_allow_html=True)
        st.markdown("### <font face='微软雅黑' color=red><center>选择考试</center></font>", unsafe_allow_html=True)
    if not st.session_state[K.examChosen] or not st.session_state[K.calcScore]:
        sql = "UPDATE verinfo set pyLM = 0 where pyFile = 'chapterChosenType'"
        execute_sql_and_commit(conn, cur, sql)
        training()
    else:
        st.error("你不能重复选择考试场次")
