# coding utf-8
import importlib.metadata
import os
import re
import time

import streamlit as st
import streamlit_antd_components as sac
from docx import Document
from streamlit_extras.metric_cards import style_metric_cards

import regFunc
import regUI
from commFunc import (aiAnalysisJson_AI, deepseek_AI_GenerQues,
                      delete_question_analysis, execute_sql,
                      execute_sql_and_commit, getParam, get_question_analysis,
                      getUserEDKeys, is_answer_consistent, kimi_AI_GenerQues,
                      save_question_analysis, tongyi_AI_fib,
                      tongyi_AI_GenerQues, updateActionUser, updatePyFileinfo)
from commModules import (ClearTables, clearModifyQues, get_update_content,
                         getVerInfo, reviseQues)
from gen_badges import gen_badge

from app.config import APPNAME_CN, APPNAME_EN, APP_VERSION, EMOJI, LOGIN_TOKEN_KEY
from app.db import session
from app.paths import (CHANGELOG_FILE, COMPONENTS, IMAGES, QUES_REFER,
                       README_FILE)
from app.state import K
from app.ui.common import (ANSWER_WIDGET_PREFIXES, changelog, displaySmallClock,
                           displaySmallTime, displayUserManual,
                           displayVisitCounter_static, display_weather,
                           get_station_ad_code, ls_remove, ls_set)
from app.ui.demo import demo1, demo2, demo3, demo4
from app.ui.login import (get_users_portrait, login, logout,
                          restore_login_from_token, verifyUserPW)
from app.ui.query import displayKeyAction, page_query, userStatus
from app.ui.settings import (dbBackup, dbinput, dboutput, delExamTable,
                             delStaticExamTable, delUserUploadFiles,
                             ensureAIModelSubParams, getAllStations,
                             page_data_entry, page_settings,
                             updateAIModelSetting)
from app.ui.study import studyinfo, userRanking, wrongBookAnalysis
from app.ui.training import (page_generate, recommendedQuestions,
                             smartTraining, specialPractice, trainingDashboard)
from app.audit import updateKeyAction

# cSpell:ignoreRegExp /[^\s]{16,}/
# cSpell:ignoreRegExp /\b[A-Z]{3,15}\b/g
# cSpell:ignoreRegExp /\b[A-Z]\b/g


@st.fragment
def getUserCName(sUserName, sType="Digit"):
    _, cur = session()
    errorInfo = ""
    sqlParams = ()

    # 判断sType是否为"Digit"
    if sType.capitalize() == "Digit":
        # 使用正则表达式去除非数字和小数点字符
        cop = re.compile('[^0-9^.]')
        inputStr = cop.sub('', sUserName)
        # 如果原字符串长度与过滤后的字符串长度相等，说明原字符串只包含数字和小数点
        if len(sUserName) == len(inputStr):
            sql = "SELECT userCName, StationCN from users where userName = %s"
            sqlParams = (sUserName,)
        else:
            sql = ""
            errorInfo = "请输入纯数字用户编码"

    # 判断sType是否为"Str"
    elif sType.capitalize() == "Str":
        sql = "SELECT userCName, StationCN from users where userCName = %s"
        sqlParams = (sUserName,)

    # 其他情况
    else:
        sql = ""

    # 如果sql不为空
    if sql != "":
        rows = execute_sql(cur, sql, sqlParams)
        if rows:
            st.session_state[K.userCName] = rows[0][0]
            st.session_state[K.StationCN] = rows[0][1]
        else:
            st.session_state[K.userCName] = "未找到"
            st.session_state[K.StationCN] = "未找到"

    # 如果sql为空
    else:
        if errorInfo != "":
            st.error(errorInfo)
        st.session_state[K.userCName] = ""
        st.session_state[K.StationCN] = ""


def changePassword():
    # 显示密码修改页面标题
    conn, cur = session()
    st.write("### :red[密码修改]")
    # 创建一个带有边框的容器
    changePW = st.empty()
    with changePW.container(border=True):
        # 输入原密码
        oldPassword = st.text_input("请输入原密码", max_chars=8, type="password", autocomplete="off")
        # 输入新密码
        newPassword = st.text_input("请输入新密码", max_chars=8, type="password", autocomplete="off")
        # 再次输入新密码以确认
        confirmPassword = st.text_input("请再次输入新密码", max_chars=8, placeholder="请与上一步输入的密码一致", type="password", autocomplete="new-password")
        # 确认修改按钮
        buttonSubmit = st.button("确认修改")

    # 检查原密码是否为空
    if oldPassword:
        # 验证用户原密码
        verifyUPW = verifyUserPW(st.session_state[K.userName], oldPassword)
        if verifyUPW[0]:
            oldPassword = verifyUPW[1]
        # 构造SQL查询语句，验证用户名和密码是否匹配
        sql = "SELECT ID from users where userName = %s and userPassword = %s"
        if execute_sql(cur, sql, (st.session_state[K.userName], oldPassword)):
            # 检查新密码和确认密码是否填写且一致
            if newPassword and confirmPassword and newPassword != "":
                if newPassword == confirmPassword:
                    # 确认修改按钮是否被点击
                    if buttonSubmit:
                        # 加密新密码
                        newPassword = getUserEDKeys(newPassword, "enc")
                        # 构造SQL更新语句，更新用户密码
                        sql = "UPDATE users set userPassword = %s where userName = %s"
                        # 执行SQL语句并提交
                        execute_sql_and_commit(conn, cur, sql,
                                               (newPassword, st.session_state[K.userName]))
                        # 记录用户密码修改操作
                        updateKeyAction("用户密码修改")
                        # 显示密码修改成功提示，并要求重新登录
                        st.toast("密码修改成功, 请重新登录")
                        # 登出用户
                        logout()
                else:
                    # 显示密码不一致的错误信息
                    st.error("两次输入的密码不一致")
            else:
                # 显示新密码未填写的警告信息
                st.warning("请检查新密码")
        else:
            # 显示原密码错误的错误信息
            st.error("原密码不正确")
    else:
        st.warning("原密码不能为空")

    # 记录用户密码修改操作及时间
    updateActionUser(st.session_state[K.userName], "密码修改", st.session_state[K.loginTime])


def aboutInfo():
    conn, cur = session()
    updatePyFileinfo()
    st.subheader("关于本软件", divider="rainbow")
    st.caption("软件作者：Simon Lau")
    st.subheader(":blue[Powered by Python and Streamlit]")
    cols_limit = 5
    module_pack = ['Python', 'MySQL', 'Streamlit', 'Pandas', 'Python-Docx', 'Openpyxl', 'Dlib', 'DeepSeek', '通义千问', 'Kimi']
    module_img = st.columns(cols_limit)
    for index, value in enumerate(module_pack):
        module_img[index % cols_limit].caption(value)
        module_img[index % cols_limit].image(f'{IMAGES}/logos/{value.replace(" ", "_").lower()}.png')
    display_pypi()
    if st.context.theme.type == 'dark':
        st.write("###### :violet[为了获得更好的使用体验, 请使用浅色主题]")
    sac.divider(align="center", color="gray")
    stars = sac.rate(label='Please give me a star if you like it!', align='start')
    if stars > 0:
        st.write(f"I feel {EMOJI[int(stars) - 1][1]} {EMOJI[int(stars) - 1][0]}")
    sql = "UPDATE verinfo set pyMC = pyMC + 1 where pyFile = 'thumbs-up-stars' and pyLM = %s"
    execute_sql_and_commit(conn, cur, sql, (stars,))
    updateActionUser(st.session_state[K.userName], "浏览[关于]信息", st.session_state[K.loginTime])


def display_pypi():
    conn, cur = session()
    db_type = 'MySQL'
    cols_limit = 5
    pypi = st.columns(cols_limit)
    badge_pack = ['streamlit', 'pandas', 'folium', 'python-docx', 'openpyxl', 'Pybadges']
    verinfo, verLM, likeCM = getAppVerInfo()
    app_version = f'{APP_VERSION}.{verinfo}'
    app_lm = time.strftime('%Y-%m-%d %H:%M', time.localtime(verLM))
    gen_badge(conn, cur, badge_pack, db_type, APPNAME_EN, app_version, app_lm)
    badge_pack = ['Python', db_type] + badge_pack

    for index, value in enumerate(badge_pack):
        pypi[index % cols_limit].image(f'{IMAGES}/badges/{value}-badge.svg')

    pypi[0].image(f'{IMAGES}/badges/{APPNAME_EN}-badge.svg')
    pypi[1].image(f'{IMAGES}/badges/{APPNAME_EN}-lm-badge.svg')
    pypi[2].image(f'{IMAGES}/badges/build-badge.svg')
    pypi[3].image(f'{IMAGES}/badges/github-commit-activity.svg')


def dbfunc():
    if st.session_state[K.debug] and int(st.session_state[K.userName]) < 10:
        bc = sac.segmented(
            items=[
                sac.SegmentedItem(label="A.I.出题", icon="robot"),
                sac.SegmentedItem(label="题库导入", icon="database-up"),
                #sac.SegmentedItem(label="Word文件导入", icon="text-wrap"),
                sac.SegmentedItem(label="删除试卷", icon="trash3"),
                sac.SegmentedItem(label="删除静态题库", icon="trash3"),
                #sac.SegmentedItem(label="删除用户上传文件", icon="trash3"),
                sac.SegmentedItem(label="错题集重置", icon="journal-x"),
            ], align="center", color="red"
        )
    else:
        bc = sac.segmented(
            items=[
                sac.SegmentedItem(label="A.I.出题", icon="robot"),
                sac.SegmentedItem(label="题库导入", icon="database-up"),
                sac.SegmentedItem(label="删除试卷", icon="trash3"),
                sac.SegmentedItem(label="删除静态题库", icon="trash3"),
                #sac.SegmentedItem(label="删除用户上传文件", icon="trash3"),
            ], align="center", color="red"
        )
    if bc == "A.I.出题":
        AIGenerQues()
    elif bc == "题库导入":
        dbinput()
    elif bc == "Word文件导入":
        inputWord()
    elif bc == "删除试卷":
        delExamTable()
    elif bc == "删除静态题库":
        delStaticExamTable()
    elif bc == "删除用户上传文件":
        delUserUploadFiles()
    if bc is not None:
        updateActionUser(st.session_state[K.userName], bc, st.session_state[K.loginTime])


def inputWord():
    #doc = Document(f"{QUES_REFER}/2023年全国特种设备作业人员考试题库附答案.docx")
    conn, cur = session()
    doc = Document(f"{QUES_REFER}/2023年特种设备作业安全管理人员证考试题库(通用版).docx")
    chapter = "特种设备安全管理员"
    #title_rule = re.compile("\\d+、")
    #title_rule = re.compile("\\d+.")
    option_rule = re.compile("\\w+、")
    ques, qAnswer, temp2, generQuesCount, qType = "", "", "", 0, ""
    if st.session_state[K.debug]:
        os.system("cls")
    st.spinner("正在导入Word文件...")
    for i, paragraph in enumerate(doc.paragraphs[:]):
        line = paragraph.text.replace('\n', '').replace('\r', '').replace("（", "(").replace("）", ")").strip()
        if line:
            #if title_rule.search(line):
            if line[:7].find(".") != -1:
                if temp2.endswith(";"):
                    temp2 = temp2[:-1]
                    qOption = temp2
                    temp2 = ""
                if ques != "" and qAnswer != "" and qOption != "":
                    if qOption.find("正确;错误") != -1:
                        qType = "判断题"
                        qAnswer = int(qAnswer) ^ 1
                        qOption = ""
                    elif len(qAnswer) == 1:
                        qType = "单选题"
                    elif len(qAnswer) > 1:
                        qType = "多选题"
                    if st.session_state[K.debug]:
                        print(f"Record: Q: {ques} T: {qType} O: {qOption} A: {qAnswer}")
                    sql = ("SELECT ID from questions where Question = %s and qType = %s "
                           "and StationCN = %s and chapterName = %s")
                    if not execute_sql(cur, sql, (ques, qType, st.session_state[K.StationCN], chapter)):
                        sql = ("INSERT INTO questions(Question, qOption, qAnswer, qType, StationCN, "
                               "chapterName, SourceType) VALUES (%s, %s, %s, %s, %s, %s, '人工')")
                        execute_sql_and_commit(conn, cur, sql,
                                               (ques, qOption, qAnswer, qType,
                                                st.session_state[K.StationCN], chapter))
                        generQuesCount += 1
                    ques, qAnswer, qOption = "", "", ""
                if st.session_state[K.debug]:
                    print(f"Ques:{line}")
                if line[:7].find("、") != -1:
                    ques = line[line.find("、") + 1:]
                elif line[:7].find(".") != -1:
                    ques = line[line.find(".") + 1:]
                if ques.startswith("."):
                    ques = ques[1:]
                qAnswer = ""
                while True:
                    b1 = line.find('(')
                    b2 = line.find(')')
                    if b1 != -1 and b2 != -1 and line[b1 + 1:b1 + 2] in ["A", "B", "C", "D", "E", "F"]:
                        temp = line[b1 + 1:b2]
                        ques = ques.replace(temp, " " * len(temp))
                        temp = temp.replace("、", "")
                        for each in temp:
                            qAnswer = qAnswer + str(ord(each) - 65) + ";"
                        line = line[b2 + 1:]
                    else:
                        break
                if qAnswer.endswith(";"):
                    qAnswer = qAnswer[:-1]
            elif option_rule.search(line):
                if st.session_state[K.debug]:
                    print(f"{line}")
                temp2 = temp2 + line[2:] + ";"
            elif line.find("正确答案：") != -1:
                if st.session_state[K.debug]:
                    print(line)
                temp = line[line.find("正确答案：") + 5:]
                for each in temp:
                    qAnswer = qAnswer + str(ord(each) - 65) + ";"
                if qAnswer.endswith(";"):
                    qAnswer = qAnswer[:-1]
        else:
            continue
    ClearTables()
    st.success(f"共生成{generQuesCount}道试题")
    updateKeyAction("导入试题")


def AIGenerQues():
    conn, cur = session()
    quesPack, chars, chapterPack, dynaQuesType, generQuesCount = [], ["A", "B", "C", "D", "E", "F", "G", "H"], [], ["单选题", "多选题", "判断题", "填空题"], 0
    StationCNPack, chosenStationCN = [], st.session_state[K.StationCN]
    temp = f"{st.session_state[K.StationCN]}-站室题库现有: "
    for each in dynaQuesType:
        sql = "SELECT Count(ID) from questions where qType = %s and StationCN = %s"
        qCount = execute_sql(cur, sql, (each, st.session_state[K.StationCN]))[0][0]
        temp = temp + ":red[" + each + "]: " + str(qCount) + "道 "
    temp = temp + "\n\n公共题库现有: "
    for each in dynaQuesType:
        sql = "SELECT Count(ID) from commquestions where qType = %s"
        qCount = execute_sql(cur, sql, (each,))[0][0]
        temp = temp + ":red[" + each + "]: " + str(qCount) + "道 "
    temp = temp.strip()
    st.caption(temp)
    table = st.radio(label="请选择要生成的题库", options=("站室题库", "公共题库"), horizontal=True, index=None)
    if table and table != "公共题库":
        sql = "SELECT Station from stations order by ID"
        rows = execute_sql(cur, sql)
        for row in rows:
            StationCNPack.append(row[0])
        chosenStationCN = st.select_slider("请选择要导入的站室", options=StationCNPack, value=st.session_state[K.StationCN])
        col1, col2 = st.columns(2)
        sql = ("SELECT chapterName from questionaff where StationCN = %s and chapterName <> '公共题库' "
               "and chapterName <> '错题集' and chapterName <> '关注题集'")
        rows = execute_sql(cur, sql, (chosenStationCN,))
        for row in rows:
            chapterPack.append(row[0])
        with col1:
            chapter = st.selectbox(label="请选择章节", options=chapterPack, index=None)
        with col2:
            textChapter = st.text_input("请输入新章节名称", value="", placeholder="添加新的章节")
            textChapter = textChapter.strip()
    elif table == "公共题库":
        chapter, textChapter = "", ""
    refSource = st.radio("参考资料来源", ("输入参考资料", "上传Word文档"), horizontal=True, key="ai_ref_source")
    chunks = []
    if refSource == "输入参考资料":
        quesRefer = st.text_area("请输入参考资料", key="ai_ref_text")
        if quesRefer.strip():
            chunks = [quesRefer.strip()]
    else:
        uploaded = st.file_uploader("上传Word文档", type=["docx"], key="ai_ref_word")
        if uploaded is not None:
            signature = (uploaded.name, uploaded.size)
            if st.session_state.get(K.ai_word_signature) != signature:
                save_dir = f"{QUES_REFER}"
                os.makedirs(save_dir, exist_ok=True)
                wordPath = os.path.join(save_dir, f"{int(time.time())}_{uploaded.name}")
                with open(wordPath, "wb") as f:
                    f.write(uploaded.getvalue())
                try:
                    wordText = regFunc.extract_docx_text(wordPath)
                except Exception as e:
                    st.error(f"Word解析失败: {e}")
                    wordText = ""
                st.session_state[K.ai_word_path] = wordPath
                st.session_state[K.ai_word_text] = wordText
                st.session_state[K.ai_word_chunks] = regFunc.split_text(wordText)
                st.session_state[K.ai_word_signature] = signature
            wordText = st.session_state[K.ai_word_text]
            chunks = st.session_state[K.ai_word_chunks]
            st.caption(f"提取正文 {len(wordText)} 字")
            st.caption(f"分为 {len(chunks)} 片处理")
    AIModelNamePack = [st.selectbox(
        "AI模型",
        ["DeepSeek", "通义千问", "Kimi"],
        key="ai_gener_model",
    )]
    quesTypePack = st.multiselect(
        "请选择要生成的题型",
        dynaQuesType,
        ["单选题", "多选题", "判断题"],
    )
    if refSource == "上传Word文档":
        quesCount = st.number_input("请输入要生成的题目数量", min_value=1, max_value=100, value=80, step=1, key="ai_ques_count_word")
    else:
        quesCount = st.number_input("请输入要生成的题目数量", min_value=1, max_value=20, value=10, step=1, key="ai_ques_count_text")
    if table is not None and chunks and AIModelNamePack != [] and quesTypePack != []:
        buttonGener = st.button("生成试题")
        if buttonGener:
            if chapter is None and textChapter != "":
                sql = "SELECT ID from questionaff where chapterName = %s and StationCN = %s"
                if not execute_sql(cur, sql, (textChapter, chosenStationCN)):
                    sql = ("INSERT INTO questionaff(chapterName, StationCN, chapterRatio, examChapterRatio) "
                           "VALUES (%s, %s, 5, 5)")
                    execute_sql_and_commit(conn, cur, sql, (textChapter, chosenStationCN))
                    st.toast(f"新的章节: :red[{textChapter}]添加完毕")
                chapter = textChapter
            if chapter is not None and table == "站室题库" or table == "公共题库":
                if st.session_state[K.debug]:
                    os.system("cls")
                generQuesCount, displayQues, generQuesCountPack = 0, "", []
                infoArea = st.empty()
                for quesType in quesTypePack:
                    gqc = 0
                    for AIModelName in AIModelNamePack:
                        with infoArea.container(border=True):
                            st.info(f"正在使用 :red[{AIModelName}大模型] 进行:blue[{quesType}] 试题生成, 请稍等...")
                        raw_texts = []
                        requested = 0
                        chunk_base, chunk_remainder = divmod(quesCount, len(chunks))
                        for chunk_idx, chunk in enumerate(chunks):
                            if requested >= quesCount:
                                break
                            quota = chunk_base + (1 if chunk_idx < chunk_remainder else 0)
                            if quota <= 0:
                                continue
                            if refSource == "上传Word文档":
                                with infoArea.container(border=True):
                                    st.info(f"正在处理第 {chunk_idx + 1}/{len(chunks)} 片...")
                            remaining = quota
                            while remaining > 0 and requested < quesCount:
                                batch = min(8, remaining, quesCount - requested)
                                if AIModelName == "Kimi":
                                    raw = kimi_AI_GenerQues(chunk, quesType, batch)
                                elif AIModelName == "DeepSeek":
                                    raw = deepseek_AI_GenerQues(chunk, quesType, batch)
                                elif AIModelName == "通义千问":
                                    raw = tongyi_AI_GenerQues(chunk, quesType, batch)
                                else:
                                    raw = ""
                                if raw:
                                    raw_texts.append(raw)
                                requested += batch
                                remaining -= batch
                        ques = "\n".join(raw_texts)
                        quesPack = ques.split("题型")
                        for each in quesPack:
                            if each != "":
                                quesHeader, qOption, Option, qAnswer, qAnalysis, flagSuccess = "", "", [], "", "", True
                                temp = each[:10]
                                for dqt in dynaQuesType:
                                    if temp.find(dqt) != -1:
                                        quesType = dqt
                                        break
                                b1 = each.find("试题")
                                if b1 != -1:
                                    each = each[b1 + 3:]
                                    c1 = each.find("标准答案")
                                    c2 = each.find("试题解析")
                                    b2 = each.find("选项")
                                    if c1 != -1 and c2 != -1:
                                        if quesType == "填空题":
                                            quesHeader = each[:c1].replace("\n\n", "").replace("\n", "").replace("**", "").replace("无选项，填写空白处即可。", "").replace("无选项，本题为填空题", "").replace("选项：", "").strip()
                                        else:
                                            quesHeader = each[:b2].replace("\n\n", "").replace("\n", "").replace("**", "").strip()
                                        if quesHeader.startswith("*: "):
                                            quesHeader = quesHeader[3:]
                                        if quesType == "单选题" or quesType == "多选题":
                                            b3 = each.find("标准答案")
                                            if b3 != -1:
                                                Option = each[b2 + 3:b3].replace("\n\n", "").replace("正确的？ 选项：", "").replace("正确的？", "").strip().split("\n")
                                                displayOption = each[b2 + 3:b3].replace("**", "").replace("正确的？ 选项：", "").replace("正确的？", "").strip()
                                                displayOption = displayOption.replace("A. ", "\n\nA. ").replace("B. ", "\nB. ").replace("C. ", "\nC. ").replace("D. ", "\nD. ").replace("E. ", "\nE. ").replace("F. ", "\nF. ").replace("G. ", "\nG. ").replace("H. ", "\nH. ")
                                                for each2 in Option:
                                                    for each3 in chars:
                                                        each2 = each2.replace(f"{each3}.", "").strip()
                                                    qOption = qOption + each2 + ";"
                                                if AIModelName == "通义千问" and len(Option) == 1:
                                                    qOption = qOption[:-1]
                                                    qOption = qOption.replace("  ", ";")
                                                    revDisplayOption = str(displayOption)
                                                    revDisplayOption = revDisplayOption.replace("A. ", "\n\nA. ").replace("B. ", "\nB. ").replace("C. ", "\nC. ").replace("D. ", "\nD. ").replace("E. ", "\nE. ").replace("F. ", "\nF. ").replace("G. ", "\nG. ").replace("H. ", "\nH. ")
                                                    displayOption = revDisplayOption
                                                qOption = qOption.replace("；", ";")
                                                if qOption.endswith(";"):
                                                    qOption = qOption[:-1]
                                                if st.session_state[K.debug]:
                                                    print(f"Option:{Option} qOption:{qOption}")
                                                b4 = each.find("试题解析")
                                                if b4 != -1:
                                                    qAnswer = each[b3 + 5:b4].replace("\n", "").replace("*", "").strip()
                                                    displayAnswer = qAnswer
                                                    qAnalysis = each[b4 + 5:].replace("\n", "").replace("*", "").strip()
                                                    if quesType == "单选题":
                                                        m = re.search(r"[A-Ha-h]", qAnswer)
                                                        qAnswer = ord(m.group(0).upper()) - 65 if m else -1
                                                        displayAnswer = chr(65 + qAnswer) if 0 <= qAnswer <= 7 else "?"
                                                        if qAnswer < 0 or qAnswer > 7:
                                                            flagSuccess = False
                                                    elif quesType == "多选题":
                                                        letters = sorted(set(c.upper() for c in re.findall(r"[A-Ha-h]", qAnswer)))
                                                        if not letters:
                                                            flagSuccess = False
                                                        else:
                                                            qAnswer = ";".join(str(ord(c) - 65) for c in letters)
                                                            displayAnswer = "".join(letters)
                                        elif quesType == "判断题":
                                            if each[c1 + 5:c2].find("正确") != -1 or each[c1 + 5:c2].find("A") != -1:
                                                qAnswer = "1"
                                                displayAnswer = "正确"
                                            else:
                                                qAnswer = "0"
                                                displayAnswer = "错误"
                                            displayOption = "A. 正确\nB. 错误\n"
                                            qAnalysis = each[c2 + 5:].replace("\n", "").replace("*", "").strip()
                                        elif quesType == "填空题":
                                            displayOption = ""
                                            qAnswer = each[c1 + 5:c2].replace("\n", "").replace("*", "").replace("无选项", "").replace("；", ";").replace("，", ";").replace("。", "").replace("、", ";").strip()
                                            if qAnswer.startswith(":"):
                                                qAnswer = qAnswer[1:]
                                            displayAnswer = qAnswer
                                            qAnalysis = each[c2 + 5:].replace("\n", "").replace("*", "").strip()
                                            i = 12
                                            while i > 0:
                                                if quesHeader.find("_" * i) != -1:
                                                    quesHeader = quesHeader.replace("_" * i, "()")
                                                i -= 1
                                    if quesHeader.startswith(":"):
                                        quesHeader = quesHeader[1:].strip()
                                    if qAnalysis.startswith(":"):
                                        qAnalysis = qAnalysis[1:].strip()
                                    if qAnalysis.endswith("---"):
                                        qAnalysis = qAnalysis[:-3].strip()
                                    if quesType in ("单选题", "多选题"):
                                        option_count = len([x for x in qOption.split(";") if x.strip()])
                                        if option_count < 2:
                                            flagSuccess = False
                                        if quesType == "单选题":
                                            answers = [qAnswer] if isinstance(qAnswer, int) and qAnswer >= 0 else []
                                        else:
                                            answers = [int(x) for x in str(qAnswer).split(";") if x != ""]
                                        if not answers or any(a >= option_count for a in answers):
                                            flagSuccess = False
                                    if quesType == "填空题" and str(qAnswer).strip() == "":
                                        flagSuccess = False
                                    if st.session_state[K.debug]:
                                        print(f"debug: 题目:[{quesHeader}] 选项:[{qOption}], 标准答案:[{qAnswer}] 答题解析:[{qAnalysis}]")
                                    if quesType == "填空题":
                                        quesHeader = quesHeader.replace("选项未给出，需要学生在横线上填写正确答案。", "").replace("选项:", "")
                                if qAnswer != "" and quesHeader != "" and len(str(qAnswer)) < 200 and len(quesHeader) < 200 and flagSuccess:
                                    if table == "公共题库":
                                        sql = "SELECT ID from commquestions where Question = %s and qType = %s"
                                        if not execute_sql(cur, sql, (quesHeader, quesType)):
                                            sql = "INSERT INTO commquestions(Question, qOption, qAnswer, qType, qAnalysis, SourceType) VALUES(%s, %s, %s, %s, %s, %s)"
                                            params = (quesHeader, qOption, qAnswer, quesType, qAnalysis, f"AI-LLM-{AIModelName}")
                                            execute_sql_and_commit(conn, cur, sql, params)
                                            generQuesCount += 1
                                            gqc += 1
                                            displayQues = displayQues + f":blue[**第{generQuesCount}题:**]\n\n:red[题型: ]{quesType}\n\n:red[题目: ]{quesHeader}\n\n:red[选项: ]\n{displayOption}\n\n:red[答案: ]{displayAnswer}\n\n:red[解析: ]{qAnalysis}\n\n{'-' * 40}\n\n"
                                    elif table == "站室题库":
                                        sql = "SELECT ID from questions where Question = %s and qType = %s and StationCN = %s and chapterName = %s"
                                        if not execute_sql(cur, sql, (quesHeader, quesType, chosenStationCN, chapter)):
                                            sql = "INSERT INTO questions(Question, qOption, qAnswer, qType, qAnalysis, StationCN, chapterName, SourceType) VALUES(%s, %s, %s, %s, %s, %s, %s, %s)"
                                            params = (quesHeader, qOption, qAnswer, quesType, qAnalysis, chosenStationCN, chapter, f"AI-LLM-{AIModelName}")
                                            execute_sql_and_commit(conn, cur, sql, params)
                                            generQuesCount += 1
                                            gqc += 1
                                            displayQues = displayQues + f":blue[**第{generQuesCount}题:**]\n\n:red[题型: ]{quesType}\n\n:red[题目: ]{quesHeader}\n\n:red[选项: ]\n{displayOption}\n\n:red[答案: ]{displayAnswer}\n\n:red[解析: ]{qAnalysis}\n\n{'-' * 40}\n\n"
                    generQuesCountPack.append(gqc)
                infoArea.empty()
                if generQuesCount > 0:
                    tempInfo = f"试题生成完毕, 总计生成试题{generQuesCount}道, 其中"
                    for index, value in enumerate(quesTypePack):
                        tempInfo = tempInfo + f"{value}: {generQuesCountPack[index]}道, "
                    st.success(tempInfo[:-2])
                    st.subheader("具体如下:", divider="green")
                    st.markdown(displayQues)
                    if table == "公共题库":
                        updateKeyAction(f"A.I.生成试题{generQuesCount}道至{table}题库")
                    elif table == "站室题库":
                        updateKeyAction(f"A.I.生成试题{generQuesCount}道至{table}题库{chapter}章节")
                else:
                    st.info("A.I.未生成到任何试题, 请检查参考资料是否正确或是生成的试题已经在题库中")
            else:
                st.warning("站室题库请选择章节")
    else:
        st.info("请设置各选项和添加参考资料")


def _ensure_question_audit_column(conn, cur):
    """题库表幂等升级：questions / commquestions 增加审核状态列。"""
    for table in ("questions", "commquestions"):
        row = execute_sql(cur,
            "SELECT COUNT(*) FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s AND COLUMN_NAME='auditStatus'",
            (table,))
        if not row or not row[0][0]:
            execute_sql_and_commit(conn, cur,
                f"ALTER TABLE {table} ADD COLUMN auditStatus VARCHAR(10) NOT NULL "
                "DEFAULT '未审核' COMMENT '审核状态'")
        idx = execute_sql(cur,
            "SELECT COUNT(*) FROM information_schema.STATISTICS "
            "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s AND INDEX_NAME='idx_auditStatus'",
            (table,))
        if not idx or not idx[0][0]:
            execute_sql_and_commit(conn, cur,
                f"ALTER TABLE {table} ADD KEY idx_auditStatus (auditStatus)")


@st.fragment
def actionQuesModify(row):
    option = []
    if len(row) == 8:
        qQuestion, qOption, qAnswer, qType, qAnalysis, StationCN, chapterName, SourceType = row
    else:
        qQuestion, qOption, qAnswer, qType, qAnalysis, SourceType = row
    st.session_state[K.qModifyQues_qType] = qType
    st.write(f"**此题为{qType}**")
    st.text_area(":blue[**题目**]", value=qQuestion, key="qModifyQues_Question")
    if qType == "单选题":
        qOption2 = qOption.split(";")
        st.session_state[K.qModifyQues_optionCount] = len(qOption2)
        for index, value in enumerate(qOption2):
            st.text_input(f":orange[**选项{chr(65 + index)}**]", value=value, key=f"qModifyQues_{index}")
            option.append(chr(65 + index))
        st.radio(":red[**答案**]", options=option, index=int(qAnswer), key="qModifyQues_Answer", horizontal=True)
    elif qType == "多选题":
        qOption2 = qOption.split(";")
        qAnswer2 = qAnswer.split(";")
        st.session_state[K.qModifyQues_optionCount] = len(qOption2)
        for index, value in enumerate(qOption2):
            st.text_input(f":orange[**选项{chr(65 + index)}**]", value=value, key=f"qModifyQues_{index}")
            if str(index) in qAnswer2:
                st.checkbox(":blue[**选择**]", value=True, key=f"qModifyQues_Answer_{index}")
            else:
                st.checkbox(":blue[**选择**]", value=False, key=f"qModifyQues_Answer_{index}")
    elif qType == "判断题":
        st.radio(":red[**答案**]", ["A. 正确", "B. 错误"], key="qModifyQues_Answer", index=int(qAnswer) ^ 1, horizontal=True)
    elif qType == "填空题":
        qAnswer2 = qAnswer.split(";")
        st.session_state[K.qModifyQues_optionCount] = len(qAnswer2)
        for index, value in enumerate(qAnswer2):
            st.text_input(":orange[**答案**]", value=value, key=f"qModifyQues_Answer_{index}")
    st.text_area(":green[**答案解析**]", value=qAnalysis, key="qModifyQues_Answer_Analysis")


def _init_ques_review_state():
    key = "ques_review"
    if key not in st.session_state:
        st.session_state[key] = {"table": "questions", "station": "", "chapter": "", "index": 0}


def _advance_ques_review(remaining):
    state = st.session_state[K.ques_review]
    if state["index"] >= remaining:
        state["index"] = max(0, remaining - 1)


def quesModify():
    """站室/公共题库审核：只载入未审核题目，通过或修改后即变为已审核。"""
    conn, cur = session()
    st.subheader(":green[试题审核]", divider="blue")
    st.markdown(
        "<style>"
        "div[data-testid='stMarkdownContainer'] p,"
        "div[data-testid='stMarkdownContainer'] li,"
        "label, input, textarea, button{font-size:16px!important;line-height:1.6!important}"
        "</style>", unsafe_allow_html=True)
    _init_ques_review_state()
    state = st.session_state[K.ques_review]

    stat_rows = execute_sql(cur,
        "SELECT 'questions', COUNT(*) FROM questions WHERE auditStatus='未审核' "
        "UNION ALL SELECT 'commquestions', COUNT(*) FROM commquestions WHERE auditStatus='未审核'")
    stat = {r[0]: r[1] for r in stat_rows}
    st.caption(f"待审核：站室题库 {stat.get('questions', 0)} 道 / 公共题库 {stat.get('commquestions', 0)} 道")

    table_choice = st.selectbox("选择题库", ["站室题库", "公共题库"],
                                index=0 if state["table"] == "questions" else 1,
                                key="qrev_table")
    tablename = "questions" if table_choice == "站室题库" else "commquestions"
    if state["table"] != tablename:
        state["table"] = tablename
        state["station"] = ""
        state["chapter"] = ""
        state["index"] = 0
        for widget_key in ("qrev_station", "qrev_chapter"):
            if widget_key in st.session_state:
                del st.session_state[widget_key]

    station = ""
    chapter = ""
    if tablename == "questions":
        stations = [r[0] for r in execute_sql(cur,
            "SELECT DISTINCT StationCN FROM questions "
            "WHERE auditStatus='未审核' AND StationCN IS NOT NULL ORDER BY StationCN")]
        station = st.selectbox("站室", [""] + stations, key="qrev_station")
        if state["station"] != station:
            state["station"] = station
            state["chapter"] = ""
            state["index"] = 0
            if K.qrev_chapter in st.session_state:
                del st.session_state[K.qrev_chapter]
        chapter_sql = ("SELECT DISTINCT chapterName FROM questions "
                       "WHERE auditStatus='未审核' AND chapterName IS NOT NULL")
        chapter_params = []
        if station:
            chapter_sql += " AND StationCN=%s"
            chapter_params.append(station)
        chapter_sql += " ORDER BY chapterName"
        chapters = [r[0] for r in execute_sql(cur, chapter_sql, tuple(chapter_params))]
        chapter = st.selectbox("章节", [""] + chapters, key="qrev_chapter")
    if state["chapter"] != chapter:
        state["chapter"] = chapter
        state["index"] = 0

    list_params = []
    if tablename == "questions":
        sql = ("SELECT ID, Question, qOption, qAnswer, qType, qAnalysis, StationCN, chapterName, SourceType "
               "FROM questions WHERE auditStatus='未审核'")
        if station:
            sql += " AND StationCN=%s"
            list_params.append(station)
        if chapter:
            sql += " AND chapterName=%s"
            list_params.append(chapter)
    else:
        sql = ("SELECT ID, Question, qOption, qAnswer, qType, qAnalysis, SourceType "
               "FROM commquestions WHERE auditStatus='未审核'")
    sql += " ORDER BY ID"
    rows = execute_sql(cur, sql, tuple(list_params))
    if state["index"] >= len(rows):
        state["index"] = max(0, len(rows) - 1)
    if not rows:
        st.info("当前筛选下没有待审核题目")
        return

    idx = state["index"]
    row = rows[idx]
    qid = row[0]
    key = f"qrev_{tablename}_{qid}"
    st.caption(f"第 {idx + 1} / {len(rows)} 条　ID={qid}　状态=未审核")
    st.caption(f"站室: {row[6]}　章节: {row[7]}　来源: {row[8]}" if tablename == "questions"
               else f"公共题库　来源: {row[6]}")
    st.caption("通过：仅改审核状态；保存并审核：保存修改、清空解析并改为已审核")

    st.text_area("题目", value=row[1] or "", key=f"{key}_q")
    st.text_area("选项(分号分隔)", value=row[2] or "", height=100, key=f"{key}_o")
    st.text_input("答案(索引从0开始；单选填数字，0=A、1=B...；多选填0;1;2...；判断填0=错误、1=正确；填空用分号分隔)", value=str(row[3] or ""), key=f"{key}_a")
    st.text_input("题型", value=row[4] or "-", disabled=True, key=f"{key}_t")
    st.text_area("答案解析(修改后将被清空)", value=row[5] or "", disabled=True, key=f"{key}_an")

    c1, c2, c3, c4 = st.columns(4)
    if c1.button("通过", key=f"{key}_pass"):
        execute_sql_and_commit(conn, cur,
            f"UPDATE {tablename} SET auditStatus='已审核' WHERE ID=%s", (qid,))
        _advance_ques_review(len(rows) - 1)
        st.rerun()
    if c2.button("保存并审核", type="primary", key=f"{key}_save"):
        execute_sql_and_commit(conn, cur,
            f"UPDATE {tablename} SET Question=%s, qOption=%s, qAnswer=%s, qAnalysis='', auditStatus='已审核' WHERE ID=%s",
            (st.session_state[f"{key}_q"], st.session_state[f"{key}_o"],
             st.session_state[f"{key}_a"], qid))
        clearModifyQues(qid, tablename, row[1:5])
        _advance_ques_review(len(rows) - 1)
        st.rerun()
    if c3.button("删除试题", key=f"{key}_del"):
        execute_sql_and_commit(conn, cur, f"DELETE FROM {tablename} WHERE ID=%s", (qid,))
        clearModifyQues(qid, tablename, row[1:5])
        _advance_ques_review(len(rows) - 1)
        st.rerun()
    if tablename == "questions" and c4.button("移至公共题库", key=f"{key}_move"):
        execute_sql_and_commit(conn, cur, "DELETE FROM questions WHERE ID=%s", (qid,))
        execute_sql_and_commit(conn, cur,
            "INSERT INTO commquestions(Question, qOption, qAnswer, qType, qAnalysis, SourceType, auditStatus) "
            "VALUES(%s,%s,%s,%s,'',%s,'未审核')",
            (row[1], row[2], row[3], row[4], row[8]))
        clearModifyQues(qid, tablename, row[1:5])
        _advance_ques_review(len(rows) - 1)
        st.rerun()

    st.divider()
    prev_col, next_col = st.columns(2)
    if prev_col.button("上一题", disabled=idx <= 0, key="qrev_prev"):
        state["index"] -= 1
        st.rerun()
    if next_col.button("下一题", disabled=idx >= len(rows) - 1, key="qrev_next"):
        state["index"] += 1
        st.rerun()


def moveQM(quesID, tablename, mRow):
    conn, cur = session()
    sql = f"DELETE from {tablename} where ID = %s"
    execute_sql_and_commit(conn, cur, sql, (quesID,))
    sql = ("INSERT INTO commquestions(Question, qOption, qAnswer, qType, qAnalysis, SourceType) "
           "VALUES(%s, %s, %s, %s, %s, %s)")
    execute_sql_and_commit(conn, cur, sql,
                           (mRow[0], mRow[1], mRow[2], mRow[3], mRow[4], mRow[7]))
    st.toast("试题移至公共题库成功")


def actionQM(quesID, tablename, mRow):
    conn, cur = session()
    mOption, mAnswer, Option = "", "", ["A", "B", "C", "D", "E", "F", "G", "H"]
    mQues = st.session_state[K.qModifyQues_Question]
    mAnalysis = st.session_state[K.qModifyQues_Answer_Analysis]
    if st.session_state[K.qModifyQues_qType] == "单选题" or st.session_state[K.qModifyQues_qType] == "多选题":
        for i in range(st.session_state[K.qModifyQues_optionCount]):
            mOption = mOption + st.session_state[f"qModifyQues_{i}"] + ";"
        if mOption.endswith(";"):
            mOption = mOption[:-1]
        if st.session_state[K.qModifyQues_qType] == "单选题":
            for index, value in enumerate(Option):
                if value == st.session_state[K.qModifyQues_Answer]:
                    mAnswer = index
                    break
        else:
            for i in range(st.session_state[K.qModifyQues_optionCount]):
                if st.session_state[f"qModifyQues_Answer_{i}"]:
                    mAnswer = mAnswer + str(i) + ";"
            if mAnswer.endswith(";"):
                mAnswer = mAnswer[:-1]
    elif st.session_state[K.qModifyQues_qType] == "判断题":
        if "正确" in st.session_state[K.qModifyQues_Answer]:
            mAnswer = 1
        else:
            mAnswer = 0
    elif st.session_state[K.qModifyQues_qType] == "填空题":
        for i in range(st.session_state[K.qModifyQues_optionCount]):
            mAnswer = mAnswer + st.session_state[f"qModifyQues_Answer_{i}"] + ";"
        if mAnswer.endswith(";"):
            mAnswer = mAnswer[:-1]
    sql = (f"UPDATE {tablename} set Question = %s, qOption = %s, qAnswer = %s, qAnalysis = %s "
           "where ID = %s")
    execute_sql_and_commit(conn, cur, sql, (mQues, mOption, mAnswer, mAnalysis, quesID))
    clearModifyQues(quesID, tablename, mRow)
    for key in st.session_state.keys():
        if key.startswith("qModifyQues_"):
            del st.session_state[key]
    st.toast("试题修改成功")


def actionDelQM(quesID, tablename, mRow):
    conn, cur = session()
    sql = f"DELETE from {tablename} where ID = %s"
    execute_sql_and_commit(conn, cur, sql, (quesID,))
    clearModifyQues(quesID, tablename, mRow)
    for key in st.session_state.keys():
        if key.startswith("qModifyQues_"):
            del st.session_state[key]
    st.toast("试题删除成功")


def aboutReadme():
    new_content = ''
    package_pack = ['Streamlit', 'Pandas', 'Plotly', 'Openai', 'Moonshot', 'Folium', 'Python-docx', 'Openpyxl', 'XlsxWriter']
    with open(f'{README_FILE}', 'r', encoding='utf-8') as file:
        lines = file.readlines()

    verinfo, verLM, likeCM = getAppVerInfo()
    app_version = f'{APP_VERSION}.{verinfo}'
    app_lm = time.strftime('%Y-%m-%d %H:%M', time.localtime(verLM))
    for line in lines:
        if line.startswith("    ![E-Test ver]"):
            line = f"    ![E-Test ver](https://img.shields.io/badge/ver-{app_version}-blue.svg)"
        elif line.startswith("    ![E-Test updated]"):
            line = f"    ![E-Test updated](https://img.shields.io/badge/updated-{app_lm.replace('-', '/')[:10]}%20{app_lm[-5:]}-orange.svg)"
        elif line.startswith("      !["):
            for each in package_pack:
                if line.startswith(f"      ![{each}]"):
                    package_ver = importlib.metadata.version(each)
                    line = f"      ![{each}](https://img.shields.io/badge/{each.replace('-', '_')}-{package_ver}-blue.svg)"
                    break
        new_content = new_content + line + "\n"
    new_content = new_content.replace('\n\n', '\n')
    with open(f"{README_FILE}", "w", encoding='utf-8') as f:
        f.write(new_content)

    st.markdown(open(f"{README_FILE}", "r", encoding="utf-8").read(), unsafe_allow_html=True)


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
        #st.session_state[K.tooltipColor] = "#ed872d"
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
        #st.session_state[K.tooltipColor] = "#8581d9"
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
        st.write("练习模式成绩不计入记录")
    if st.session_state[K.examType] == "exam" and st.session_state[K.calcScore]:
        sql = ("INSERT INTO examresult(userName, userCName, examScore, examDate, examPass, examName) "
               "VALUES(%s, %s, %s, %s, %s, %s)")
        execute_sql_and_commit(conn, cur, sql,
                               (st.session_state[K.userName], st.session_state[K.userCName],
                                userScore, examDate, flagPass, st.session_state[K.examName]))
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
    flagUseAIFIB = bool(getParam("使用大模型评判错误的填空题答案", st.session_state[K.StationCN]))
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
        # [使用大模型评判错误的填空题答案] 该模块不稳定, 强制不使用
        flagAIScore = False
        if row[0].replace(" ", "").lower() == row[2].replace(" ", "").lower():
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
            if row[1] == "填空题":
                if flagUseAIFIB:
                    fibQues = row[3]
                    fibQues2 = row[3]
                    userAP = row[2].split(";")
                    quesAP = row[0].split(";")
                    if fibQues.count("()") == len(userAP):
                        #st.toast("正在使用 :red[通义千问大模型] 对答案进行分析, 请稍等...")
                        for index, value in enumerate(userAP):
                            b1 = fibQues.find("()")
                            c1 = fibQues2.find("()")
                            if b1 != -1:
                                fibQues = f"{fibQues[:b1]}({value}){fibQues[b1 + 2:]}"
                                fibQues2 = f"{fibQues2[:c1]}({quesAP[index]}){fibQues2[c1 + 2:]}"
                        fibAI = tongyi_AI_fib(fibQues, fibQues2)
                        if fibAI != "" and fibAI.find("无法直接回答") == -1 and fibAI.find("尚未查询") == -1 and fibAI.find("我不确定您想要表达什么意思") == -1 and fibAI.find("由于信息不足，无法给出准确答案") == -1 and fibAI.find("无法确定正确答案") == -1 and fibAI.find("无法提供准确答案") == -1:
                            if st.session_state[K.debug]:
                                print(f"debug: [{row[3]}] [Q:{row[0]} / A:{row[2]}] / A.I.判断: [{fibAI}]")
                            if fibAI == "正确":
                                correctCount += 1
                                userScore += quesScore
                                sql = "UPDATE users set userRanking = userRanking + 1 where userName = %s"
                                execute_sql_and_commit(conn, cur, sql, (st.session_state[K.userName],))
                                flagAIScore = True
                            else:
                                flagAIScore = False
                    else:
                        st.error("⚠️ 试题或是答案数量不匹配, 请检查")
            if not flagAIScore:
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
    for key in list(st.session_state.keys()):
        if key.startswith(prefix) and st.session_state[key]:
            indexText = key[len(prefix):]
            if indexText.isdigit():
                mpAnswerPack.append(int(indexText))
    mpAnswerPack.sort()
    recordAnswer(row[0], ";".join(str(each) for each in mpAnswerPack))


def delQuestion(delQuesRow):
    conn, cur = session()
    delTablePack = ["questions", "commquestions", "morepractise", "favques"]
    for delTable in delTablePack:
        sql = f"DELETE from {delTable} where Question = %s and qOption = %s and qType = %s"
        execute_sql_and_commit(conn, cur, sql, (delQuesRow[1], delQuesRow[2], delQuesRow[4]))
    updateKeyAction(f"删除试题: {delQuesRow[1]}")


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
    option, AIModelName, AIOption, AIOptionIndex = [], "", [], 0
    AIModel, AIModelThinking = "", False
    st.session_state[K.answer] = ""
    cleanStaleAnswerKeys(row[0])
    flagAIUpdate = bool(cachedParam("A.I.答案解析更新至题库"))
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
    if st.session_state[K.userType] == "admin" and st.session_state[K.examType] != "exam" and st.session_state[K.debug]:
        addFavIndex = 1
        buttonConfirm = acol[0].button("⚠️ 从所有题库中删除此题", type="primary")
        if buttonConfirm:
            st.button("确认删除", type="secondary", on_click=delQuestion, args=(row,))
    else:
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
        providerOptions = [
            {"label": "千问", "family": "通义千问", "provider": "通义千问大模型", "subParam": "千问解析模式", "subs": [
                {"label": "Max", "model": "qwen-max", "thinking": False, "value": 0},
                {"label": "推理", "model": "qwen3.8-max", "thinking": True, "value": 1},
            ]},
            {"label": "Kimi", "family": "Kimi", "provider": "Kimi大模型", "subParam": "", "subs": [
                {"label": "", "model": "kimi-k3.1-pro", "thinking": False, "value": 0},
            ]},
            {"label": "DeepSeek", "family": "DeepSeek", "provider": "DeepSeek大模型", "subParam": "DeepSeek解析模式", "subs": [
                {"label": "Flash", "model": "deepseek-flash", "thinking": False, "value": 0},
                {"label": "Pro", "model": "deepseek-v4-pro", "thinking": True, "value": 1},
            ]},
        ]

        savedProvider = AIOption[AIOptionIndex] if AIOption else "通义千问大模型"
        savedProviderIndex = {"通义千问大模型": 0, "Kimi大模型": 1, "DeepSeek大模型": 2}.get(savedProvider, 0)

        # 用原生 st.segmented_control: sac.segmented 是 iframe 组件, 切换时整块重挂会闪一下
        providerLabels = [item["label"] for item in providerOptions]
        if K.aiProviderChoice not in st.session_state:
            st.session_state[K.aiProviderChoice] = providerLabels[savedProviderIndex]
        col1, col2 = st.columns(2)
        with col1:
            providerChoice = st.segmented_control(
                "A.I.解析模型",
                options=providerLabels,
                key="aiProviderChoice",
            )
        if not providerChoice or providerChoice not in providerLabels:
            providerChoice = st.session_state[K.aiProviderChoice]
        selectedProviderIndex = providerLabels.index(providerChoice)
        selectedProvider = providerOptions[selectedProviderIndex]

        # 首次进入某厂商时写死默认子模型(千问=Max、DeepSeek=Flash、Kimi=默认), 之后本次会话内保留用户改动
        appliedProviderIndex = st.session_state.get(K.ai_applied_provider_index, None)

        with col2:
            subLabels = [item["label"] or "默认" for item in selectedProvider["subs"]]
            subKey = f"aiSubChoice_{selectedProvider['label']}"
            if subKey not in st.session_state:
                st.session_state[subKey] = subLabels[0]
            # 只有单模式(Kimi)时不渲染该控件: 两列同行, 右侧留空不会改变行高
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
            updateAIModelSetting(
                selectedProvider["provider"],
                selectedProvider["subParam"],
                selectedSub["value"],
            )
            st.session_state[K.ai_applied_provider_index] = selectedProviderIndex
            st.session_state[K.ai_applied_sub_index] = selectedSubIndex

        with col1:
            if existingAnalysis:
                buttonAnalysis = st.button("显示答案解析")
            else:
                buttonAnalysis = st.button("A.I.解析并保存" if canManageAnalysis else "A.I.临时解析")
        with col2:
            buttonDelAnalysis = st.button("删除本题答案解析") if canManageAnalysis else False

        lastAnalysis = st.session_state.get(K.last_ai_analysis)
        if (
            lastAnalysis
            and str(lastAnalysis.get("qid", "")) == str(row[0])
            and lastAnalysis.get("sourceID") == sourceID
        ):
            st.info("以下为刚才生成的 AI 解析。")
            st.subheader(
                f"标准答案：{lastAnalysis.get('standardAnswer', standardAnswer)}　｜　"
                f"A.I.解析答案：{lastAnalysis.get('aiAnswer', '未提供')}",
                divider="gray",
            )
            st.markdown(lastAnalysis.get("analysis", ""))
            if st.button("收起本次解析"):
                st.session_state.pop(K.last_ai_analysis, None)
                st.rerun(scope="fragment")

        if buttonAnalysis and existingAnalysis:
            st.subheader(f"标准答案：{standardAnswer}", divider="gray")
            st.markdown(existingAnalysis)
        elif buttonAnalysis and AIModelFamily:
            with st.spinner(f"正在使用 {AIModelLabel} 生成解析..."):
                analysisResult = aiAnalysisJson_AI(
                    row[1], option, row[4], standardAnswer,
                    qid=row[0], existingAnalysis=existingAnalysis,
                    AIModelName=AIModelFamily, useModel=AIModelValue, thinking=AIModelThinking,
                )
            if analysisResult.get("_error"):
                st.error(analysisResult["_error"])
            else:
                analysisText = analysisResult.get("analysisMarkdown", "")
                aiAnswer = analysisResult.get("conclusionAnswer", "")
                answerOk = is_answer_consistent(aiAnswer, standardAnswer, row[4])
                if not canManageAnalysis:
                    st.info("以下内容由 AI 临时生成，仅供学习参考，不会保存到题库。")
                if not answerOk:
                    st.warning("提示：本次 AI 分析与题库标准答案不一致，请以题库标准答案为准。")
                elif "【答案存疑】" in analysisText or analysisResult.get("answerCheck") == "存疑":
                    st.info("AI 对题库答案提出了疑问，但本次结论答案与题库标准答案一致，按规则可保存。")

                st.subheader(
                    f"标准答案：{standardAnswer}　｜　A.I.解析答案：{aiAnswer}",
                    divider="gray",
                )
                st.markdown(analysisText)

                if canManageAnalysis and flagAIUpdate and answerOk and row[4] != "简答题":
                    if sourceTable and sourceID:
                        if save_question_analysis(sourceTable, sourceID, analysisText, AIModelLabel):
                            savedAnalysis = get_question_analysis(sourceTable, sourceID)
                            execute_sql_and_commit(
                                conn, cur,
                                f"UPDATE {st.session_state[K.examFinalTable]} SET qAnalysis = %s WHERE ID = %s",
                                (savedAnalysis, row[0]),
                            )
                            updateCachedAnalysis(row[0], savedAnalysis)
                            if K.deleted_analysis_keys in st.session_state:
                                st.session_state[K.deleted_analysis_keys].discard(analysisKey)
                            st.session_state[K.last_ai_analysis] = {
                                "qid": row[0],
                                "sourceID": sourceID,
                                "standardAnswer": standardAnswer,
                                "aiAnswer": aiAnswer,
                                "analysis": savedAnalysis,
                                "model": AIModelLabel,
                            }
                            st.toast("A.I.答案解析内容已更新至题库")
                        else:
                            st.warning("题库中已有人工解析，AI 解析未覆盖。")
                    else:
                        st.warning("当前题目缺少来源信息，AI 解析未入库。")
                elif canManageAnalysis and row[4] == "简答题" and answerOk:
                    st.info("简答题不自动入库，如需保存请由管理员人工确认。")
        if buttonDelAnalysis:
            delAnalysis(row)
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
        st.info("本题解析已删除")


def manualFIB(rowID):
    _, cur = session()
    fibAI = ""
    sql = f"SELECT Question, qAnswer, userAnswer from {st.session_state[K.examFinalTable]} where ID = %s"
    fibRow = execute_sql(cur, sql, (rowID,))[0]
    fibQues = fibRow[0]
    userAP = fibRow[2].split(";")
    qAP = fibRow[1].split(";")
    if len(qAP) == len(userAP):
        for each in qAP:
            b1 = fibQues.find("()")
            if b1 != -1:
                fibQues = f"{fibQues[:b1]}({each}){fibQues[b1 + 2:]}"
        fibAI = tongyi_AI_fib(userAP, fibQues)

    return fibAI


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
    for key in list(st.session_state.keys()):
        if key.startswith(prefix):
            indexText = key[len(prefix):]
            if indexText.isdigit():
                textAnswerPack.append([int(indexText), st.session_state[key]])
    textAnswerPack.sort()
    recordAnswer(qid, ";".join(str(each[1]) for each in textAnswerPack))


def cleanStaleAnswerKeys(qid):
    """只保留当前题目的答题控件状态, 其余在切题渲染时释放, 避免跨题串答案"""
    currentQid = str(qid)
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
    if countdownType == "Flip":
        text = open(f"{COMPONENTS}/Countdown-NoFlip.txt", "r", encoding="utf-8").read()
    elif countdownType == "Circle":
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


_APP_VER_CACHE = None


def getAppVerInfo():
    """返回本次脚本重跑统一的版本信息 (verinfo, verLM, likeCM)。

    首次调用时刷新 pyMC 统计(updatePyFileinfo)并缓存结果,
    使侧边栏、主页、关于页的 building 显示保持一致。
    """
    global _APP_VER_CACHE
    if _APP_VER_CACHE is None:
        updatePyFileinfo()
        _APP_VER_CACHE = getVerInfo()
    return _APP_VER_CACHE


@st.fragment
def displayAppInfo(txt_height=400):
    infoStr = open(f"{COMPONENTS}/glowintext.txt", "r", encoding="utf-8").read()
    infoStr = infoStr.replace("软件名称", APPNAME_CN)
    verinfo, verLM, likeCM = getAppVerInfo()
    infoStr = infoStr.replace("软件版本", f"软件版本: {APP_VERSION} building {verinfo}")
    infoStr = infoStr.replace("更新时间", f"更新时间: {time.strftime('%Y-%m-%d %H:%M', time.localtime(verLM))}")
    #infoStr = infoStr.replace("用户评价", f"用户评价: {EMOJI[int(likeCM) - 1][0]} {likeCM} I feel {EMOJI[int(likeCM) - 1][1]}")
    update_type, update_content = get_update_content(f"{CHANGELOG_FILE}")
    infoStr = infoStr.replace("更新内容", f"更新内容: {update_type} - {update_content}")
    st.iframe(infoStr, height=txt_height)


@st.fragment
def displayAppInfo_static():
    st.markdown(f"<font face='微软雅黑' color=purple size=16><center>**{APPNAME_CN}**</center></font>", unsafe_allow_html=True)
    verinfo, verLM, likeCM = getAppVerInfo()
    st.markdown(f"<font face='微软雅黑' size=5><center>软件版本: {APP_VERSION} building {verinfo}</center></font>", unsafe_allow_html=True)
    st.markdown(f"<font face='微软雅黑' size=3><center>更新时间: {time.strftime('%Y-%m-%d %H:%M', time.localtime(verLM))}</center></font>", unsafe_allow_html=True)
    update_type, update_content = get_update_content(f"{CHANGELOG_FILE}")
    st.markdown(f"<font face='微软雅黑' color=blue size=4><center>更新内容: {update_type} - {update_content}</center></font>", unsafe_allow_html=True)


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
    # 统计与答题卡数据先算好(全部来自缓存 + 内存答案), 无需等题目渲染完
    cardIDs = [each[0] for each in rows]
    typeMap = {each[0]: each[4] for each in rows}
    doneIDs = {each[0] for each in rows if effectiveAnswer(each) != ""}
    unansweredIDs = [str(each[0]) for each in rows if effectiveAnswer(each) == ""]
    cpCount = len(doneIDs)
    # 统计就地渲染: 原来用 st.empty() 占位再回填, 会让顶部先塌陷后展开, 观感就像整块在刷新
    displayTimeCountdown(cpCount, quesCount - cpCount)
    qcol1, qcol2, qcol3, qcol4 = st.columns(4)
    preButton, nextButton, submitButton = False, False, False
    #st.write(f"Cur:{st.session_state[K.curQues]} Comp:{st.session_state[K.flagCompleted]}")
    if st.session_state[K.flagCompleted]:
        if st.session_state[K.curQues] == 1:
            preButton = qcol3.button("上题", icon=":material/arrow_back_ios:", disabled=True)
        else:
            preButton = qcol3.button("上题", icon=":material/arrow_back_ios:", on_click=changeCurQues, args=(-1, quesCount,))
        if st.session_state[K.curQues] == quesCount:
            nextButton = qcol4.button("下题", icon=":material/arrow_forward_ios:", disabled=True)
        else:
            nextButton = qcol4.button("下题", icon=":material/arrow_forward_ios:", on_click=changeCurQues, args=(1, quesCount,))
        submitButton = qcol1.button("交卷", icon=":material/publish:")
    elif st.session_state[K.confirmSubmit]:
        preButton = qcol3.button("上题", icon=":material/arrow_back_ios:", disabled=True)
        nextButton = qcol4.button("下题", icon=":material/arrow_forward_ios:", disabled=True)
        submitButton = qcol1.button("交卷", icon=":material/publish:", disabled=True)
    elif st.session_state[K.curQues] == 0:
        preButton = qcol3.button("上题", icon=":material/arrow_back_ios:", disabled=True)
        nextButton = qcol4.button("下题", icon=":material/arrow_forward_ios:", on_click=changeCurQues, args=(1, quesCount,))
        submitButton = qcol1.button("交卷", icon=":material/publish:", disabled=True)
    elif st.session_state[K.curQues] == 1:
        preButton = qcol3.button("上题", icon=":material/arrow_back_ios:", disabled=True)
        nextButton = qcol4.button("下题", icon=":material/arrow_forward_ios:", on_click=changeCurQues, args=(1, quesCount,))
        submitButton = qcol1.button("交卷", icon=":material/publish:", disabled=True)
    elif st.session_state[K.curQues] == quesCount:
        preButton = qcol3.button("上题", icon=":material/arrow_back_ios:", on_click=changeCurQues, args=(-1, quesCount,))
        nextButton = qcol4.button("下题", icon=":material/arrow_forward_ios:", disabled=True)
        submitButton = qcol1.button("交卷", icon=":material/publish:")
        st.session_state[K.flagCompleted] = True
    elif 1 < st.session_state[K.curQues] < quesCount:
        preButton = qcol3.button("上题", icon=":material/arrow_back_ios:", on_click=changeCurQues, args=(-1, quesCount,))
        nextButton = qcol4.button("下题", icon=":material/arrow_forward_ios:", on_click=changeCurQues, args=(1, quesCount,))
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
        if st.session_state[K.curQues] == 0:
            currentRow = rows[0] if rows else None
        else:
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
        preButton, nextButton, submitButton = False, False, False


    #st.success(f"{quesType} 设置更新成功")


def resetPassword():
    # 显示副标题和分隔线
    _, cur = session()
    st.subheader(":orange[密码重置及更改账户类型]", divider="red")

    # 检查是否需要重置用户信息
    if st.session_state[K.userPwRecheck]:
        # 显示重置用户信息提示
        st.write(":red[**重置用户信息**]")

        rCol1, rCol2 = st.columns(2)

        userID, userCName = [], []
        sql = """SELECT userName, userCName, StationCN from users
                 ORDER BY StationCN COLLATE utf8mb4_zh_0900_as_cs,
                          userCName COLLATE utf8mb4_zh_0900_as_cs, ID"""
        rows = execute_sql(cur, sql)
        for row in rows:
            userID.append(row[0])
            userCName.append(f'{row[1]} - {row[2]}')
        query_userCName = rCol1.selectbox("请选择用户", userCName, index=None)
        if query_userCName is not None:
            rUserName = userID[userCName.index(query_userCName)]

        if query_userCName:

            with rCol2:
                rUserType = False

                # 根据用户类型设置开关
                if rows[0][1] == "admin" or rows[0][1] == "supervisor":
                    rUserType = st.toggle("管理员", value=True)
                elif rows[0][1] == "user":
                    rUserType = st.toggle("管理员", value=False)

                # 显示重置类型提示
                st.write("重置类型")

                # 创建重置类型的复选框
                rOption1 = st.checkbox("密码", value=False)
                rOption2 = st.checkbox("账户类型", value=False)

            # 创建重置按钮
            btnResetUserPW = st.button("重置", type="primary")

            # 检查是否点击了重置按钮并选择了重置类型
            if btnResetUserPW and (rOption1 or rOption2):
                st.button("确认重置", type="secondary", on_click=actionResetUserPW, args=(rUserName, rOption1, rOption2, rUserType,))
                st.session_state[K.userPwRecheck] = False
            # 如果未选择任何重置类型，显示警告
            elif not rOption1 and not rOption2:
                st.warning("请选择重置类型")
    # 如果不需要重置用户信息，显示密码输入框
    else:
        vUserPW = st.text_input("请输入密码", max_chars=8, placeholder="请输入管理员密码, 以验证身份", type="password", autocomplete="off")

        # 检查是否输入了密码
        if vUserPW:
            # 验证密码
            if verifyUserPW(st.session_state[K.userName], vUserPW)[0]:
                st.rerun()
            # 如果密码错误，显示错误提示
            else:
                st.error("密码错误, 请重新输入")


def actionResetUserPW(rUserName, rOption1, rOption2, rUserType):
    conn, cur = session()
    rInfo = ""

    # 如果 rOption1 为真
    if rOption1:
        # 获取用户加密密钥
        resetPW = getUserEDKeys("1234", "enc")
        # 构建 SQL 更新语句
        sql = "UPDATE users SET userPassword = %s where userName = %s"
        # 执行 SQL 并提交
        execute_sql_and_commit(conn, cur, sql, (resetPW, rUserName))
        # 更新信息，表示密码已重置
        rInfo += "密码已重置为: 1234 / "
        # 更新操作日志
        updateKeyAction("密码重置")

    # 如果 rOption2 为真
    if rOption2:
        # 如果 rUserType 有值
        if rUserType:
            # 构建 SQL 更新语句，将用户类型更改为管理员
            sql = "UPDATE users SET userType = 'admin' where userName = %s"
            # 更新信息，表示账户类型已更改为管理员
            rInfo += "账户类型已更改为: 管理员 / "
            # 更新操作日志
            updateKeyAction("更改账户类型为管理员")
        else:
            # 构建 SQL 更新语句，将用户类型更改为普通用户
            sql = "UPDATE users SET userType = 'user' where userName = %s"
            # 更新信息，表示账户类型已更改为用户
            rInfo += "账户类型已更改为: 用户 / "
            # 更新操作日志
            updateKeyAction("更改账户类型为用户")
        # 执行 SQL 并提交
        execute_sql_and_commit(conn, cur, sql, (rUserName,))

    # 显示操作结果
    st.success(f"**{rInfo[:-3]}**")


def ENCYPassword():
    st.subheader(":blue[密码加密]", divider="rainbow")
    st.markdown("**请输入要加密的密码**")
    pwd_input = st.text_input("请输入要加密的密码", placeholder="请输入要加密的密码", autocomplete="off")
    if pwd_input:
        enc_pwd = getUserEDKeys(pwd_input, "enc")
        st.markdown(f"**加密后的密码为: {enc_pwd}**")


_audit_conn, _audit_cur = session()
_ensure_question_audit_column(_audit_conn, _audit_cur)

if st.session_state.get(K.pending_login_token):
    ls_set(LOGIN_TOKEN_KEY, st.session_state.pop(K.pending_login_token))

st.logo(f"{IMAGES}/etest-logo.png", icon_image=f"{IMAGES}/exam2.png", size="medium")

selected = None
if K.logged_in not in st.session_state:
    st.session_state[K.logged_in] = False
if not st.session_state[K.logged_in]:
    if st.session_state.pop(K.skip_login_restore, False):
        ls_remove(LOGIN_TOKEN_KEY)
        login()
    elif not restore_login_from_token():
        login()

if st.session_state[K.logged_in]:
    st.session_state[K.clockType] = bool(getParam("时钟样式", st.session_state[K.StationCN]))
    st.session_state[K.debug] = bool(getParam("测试模式", st.session_state[K.StationCN]))
    with st.sidebar:
        if st.session_state[K.clockType]:
            displaySmallTime()
        else:
            displaySmallClock()
        if st.session_state[K.examType] == "exam":
            examMenuItems = [
                sac.MenuItem('主页', icon='house'),
                sac.MenuItem('功能', icon='grid-3x3-gap', children=[
                    sac.MenuItem('选择考试', icon='list-task'),
                    sac.MenuItem('开始考试', icon='pencil-square'),
                ]),
            ]
            if st.session_state[K.userType] in ("admin", "supervisor"):
                examMenuItems.append(sac.MenuItem('管理', icon='gear', children=[
                    sac.MenuItem('培训看板', icon='bar-chart-line-fill'),
                    sac.MenuItem('数据录入', icon='database-add'),
                    sac.MenuItem('试题审核', icon='clipboard-check'),
                    sac.MenuItem('文件导出', icon='journal-arrow-down'),
                    sac.MenuItem('题库功能', icon='database-gear'),
                    sac.MenuItem('参数设置', icon='gear'),
                    sac.MenuItem('数据库备份', icon='database-down'),
                    ]))

            examMenuItems.extend([
                sac.MenuItem('账户', icon='person-gear', children=[
                    sac.MenuItem('密码修改', icon='key', disabled=True),
                    sac.MenuItem('登出', icon='box-arrow-right'),
                ]),
                sac.MenuItem('关于', icon='layout-wtf', children=[
                    #sac.MenuItem('Readme', icon='github'),
                    sac.MenuItem('知识库Q&A Demo', icon='robot'),
                    sac.MenuItem('使用手册', icon='question-diamond'),
                    sac.MenuItem('关于...', icon='link-45deg'),
                ]),
            ])
            selected = sac.menu(examMenuItems, open_all=True, height=500)
        elif st.session_state[K.examType] == "training":
            if st.session_state[K.userType] == "admin" or st.session_state[K.userType] == 'supervisor':
                selected = sac.menu([
                    sac.MenuItem('主页', icon='house'),
                    sac.MenuItem('功能', icon='grid-3x3-gap', children=[
                        sac.MenuItem('生成题库', icon='list-task'),
                        sac.MenuItem('题库练习', icon='pencil-square'),
                        sac.MenuItem('规章学习', icon='book'),
                    ]),
                    sac.MenuItem('智能练习', icon='magic', children=[
                        sac.MenuItem('个人画像', icon='person-badge'),
                        sac.MenuItem('一键练习', icon='lightning-charge'),
                        sac.MenuItem('推荐题单', icon='list-check'),
                        sac.MenuItem('专项练习卷', icon='file-earmark-richtext'),
                    ]),
                    sac.MenuItem('管理', icon='gear', children=[
                        sac.MenuItem('培训看板', icon='bar-chart-line-fill'),
                        sac.MenuItem('数据录入', icon='database-add'),
                        sac.MenuItem('试题审核', icon='clipboard-check'),
                        sac.MenuItem('文件导出', icon='journal-arrow-down'),
                        sac.MenuItem('题库功能', icon='database-gear'),
                        sac.MenuItem('参数设置', icon='gear'),
                        sac.MenuItem('数据库备份', icon='database-down'),
                        sac.MenuItem('规章录入', icon='journal-text'),
                    ]),
                    sac.MenuItem('信息', icon='info-circle', children=[
                        sac.MenuItem('学习信息', icon='book'),
                        sac.MenuItem('证书及榜单', icon='bookmark-star'),
                    ]),
                    sac.MenuItem('查询', icon='search', children=[
                        sac.MenuItem('信息查询', icon='info-lg'),
                        sac.MenuItem('用户状态', icon='people'),
                        sac.MenuItem('操作日志', icon='incognito'),
                    ]),
                    sac.MenuItem('账户', icon='person-gear', children=[
                        sac.MenuItem('密码修改', icon='key'),
                        sac.MenuItem('密码重置', icon='bootstrap-reboot'),
                        sac.MenuItem('密码加密', icon='lock'),
                        sac.MenuItem('人脸识别数据录入', icon='person-bounding-box'),
                        sac.MenuItem('登出', icon='box-arrow-right'),
                    ]),
                    sac.MenuItem('演示', icon='puzzle', children=[
                        sac.MenuItem('填空题Demo', icon='text-wrap'),
                        sac.MenuItem('简答题Demo', icon='chat-left-text'),
                        sac.MenuItem('练习评测Demo', icon='clipboard-check'),
                        sac.MenuItem('知识库Q&A Demo', icon='robot'),
                    ]),
                    sac.MenuItem('关于', icon='layout-wtf', children=[
                        sac.MenuItem('Changelog', icon='view-list'),
                        sac.MenuItem('Readme', icon='github'),
                        sac.MenuItem('使用手册', icon='question-diamond'),
                        sac.MenuItem('关于...', icon='link-45deg'),
                    ]),
                ], height=520)
            elif st.session_state[K.userType] == "user":
                selected = sac.menu([
                    sac.MenuItem('主页', icon='house'),
                    sac.MenuItem('功能', icon='grid-3x3-gap', children=[
                        sac.MenuItem('生成题库', icon='list-task'),
                        sac.MenuItem('题库练习', icon='pencil-square'),
                        sac.MenuItem('规章学习', icon='book'),
                    ]),
                    sac.MenuItem('智能练习', icon='magic', children=[
                        sac.MenuItem('个人画像', icon='person-badge'),
                        sac.MenuItem('一键练习', icon='lightning-charge'),
                        sac.MenuItem('推荐题单', icon='list-check'),
                        sac.MenuItem('专项练习卷', icon='file-earmark-richtext'),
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
                        sac.MenuItem('Readme', icon='github'),
                        sac.MenuItem('知识库Q&A Demo', icon='robot'),
                        sac.MenuItem('使用手册', icon='question-diamond'),
                        sac.MenuItem('关于...', icon='link-45deg'),
                    ]),
                ], height=520)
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
        st.caption("📢:red[**考试时请不要刷新页面！**]")
        verinfo, verLM, likeCM = getAppVerInfo()
        st.caption(f"Ver.{APP_VERSION}.{verinfo}")
        #st.caption("**请使用 :red[[登出]] 功能退出页面, 否则会影响下次登录**")
    if selected != "密码重置" and selected != "用户状态" and selected != "操作日志":
        st.session_state[K.userPwRecheck] = False


def page_home():
    # 版本统计已由 getAppVerInfo() 在本次重跑内统一刷新
    #displayAppInfo(400)
    displayAppInfo_static()
    display_weather(get_station_ad_code(st.session_state[K.StationCN]))
    st.divider()
    #displayVisitCounter()
    displayVisitCounter_static()


def page_reg_learn():
    conn, cur = session()
    regUI.regLearnPage(conn, cur)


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
    "规章学习": page_reg_learn,
    "规章录入": page_reg_admin,
    "一键练习": smartTraining,
    "推荐题单": recommendedQuestions,
    "专项练习卷": specialPractice,
    "题库练习": page_exam,
    "开始考试": page_exam,
    "培训看板": trainingDashboard,
    "数据录入": page_data_entry,
    "试题审核": quesModify,
    "数据库备份": dbBackup,
    "文件导出": dboutput,
    "题库功能": dbfunc,
    "参数设置": page_settings,
    "信息查询": page_query,
    "用户状态": userStatus,
    "操作日志": displayKeyAction,
    "学习信息": studyinfo,
    "个人画像": wrongBookAnalysis,
    "证书及榜单": userRanking,
    "密码修改": changePassword,
    "密码重置": resetPassword,
    "密码加密": ENCYPassword,
    "人脸识别数据录入": get_users_portrait,
    "登出": logout,
    "填空题Demo": demo1,
    "简答题Demo": demo2,
    "练习评测Demo": demo3,
    "知识库Q&A Demo": demo4,
    "Changelog": changelog,
    "Readme": aboutReadme,
    "使用手册": displayUserManual,
    "关于...": aboutInfo,
}


if selected in ROUTES:
    ROUTES[selected]()
