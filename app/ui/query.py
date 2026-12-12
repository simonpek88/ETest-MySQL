# -*- coding: utf-8 -*-
"""信息查询、用户状态与操作日志页面。"""
import time

import pandas as pd
import streamlit as st
import streamlit_antd_components as sac

from app.audit import updateKeyAction
from app.db import session
from app.state import K
from app.ui.common import highlight_max
from app.ui.login import verifyUserPW
from commFunc import execute_sql, execute_sql_and_commit, updateActionUser


def resetActiveUser():
    conn, cur = session()
    sql = "UPDATE users set activeUser = 0 where userName <> %s"
    execute_sql_and_commit(conn, cur, sql, (st.session_state[K.userName],))
    st.success("已重置所有用户状态")
    updateKeyAction("重置所有用户状态")


def userStatus():
    # 设置子标题和分隔线颜色
    st.subheader(":violet[在线用户状态]", divider="green")

    # 判断是否需要重新检查用户密码
    if st.session_state[K.userPwRecheck]:
        # 创建分段选择组件
        bc = sac.segmented(
            items=[
                # 在线用户状态选项
                sac.SegmentedItem(label="在线用户状态", icon="people"),
                # 重置所有用户状态选项
                sac.SegmentedItem(label="重置所有用户状态", icon="person-slash"),
            ], align="start", color="red"
        )

        # 判断用户选择的是哪个选项
        if bc == "在线用户状态":
            actionUserStatus()
        elif bc == "重置所有用户状态":
            # 创建重置所有用户状态的按钮
            buttonReset = st.button("重置所有用户状态", type="primary")
            if buttonReset:
                # 确认重置按钮
                st.button("确认重置", type="secondary", on_click=resetActiveUser)

        # 如果用户选择了某个选项，则更新用户状态
        if bc is not None:
            updateActionUser(st.session_state[K.userName], bc, st.session_state[K.loginTime])
    else:
        # 如果需要重新检查密码，则显示密码输入框
        vUserPW = st.text_input("请输入密码", max_chars=8, placeholder="请输入管理员密码, 以验证身份", type="password", autocomplete="off")

        # 判断用户是否输入了密码
        if vUserPW:
            # 验证用户输入的密码是否正确
            if verifyUserPW(st.session_state[K.userName], vUserPW)[0]:
                # 如果密码正确，重新运行当前函数
                st.rerun()
            else:
                # 如果密码错误，显示错误信息
                st.error("密码错误, 请重新输入")


def actionUserStatus():
    _, cur = session()
    # SQL查询语句，获取活跃用户的信息
    sql = "SELECT userCName, userType, StationCN, actionUser, loginTime, activeTime_session, activeTime from users where activeUser = 1 order by loginTime desc, activeTime_session desc, activeTime desc, ID"
    # 执行SQL查询
    rows = execute_sql(cur, sql)
    # 将查询结果转换为DataFrame
    df = pd.DataFrame(rows, dtype=str)
    # 设置DataFrame的列名
    df.columns = ["姓名", "类型", "站室", "用户操作", "登录时间", "活动时间", "累计活动时间"]

    # 遍历查询结果
    for index, value in enumerate(rows):
        # 将登录时间转换为可读格式
        df.loc[index, "登录时间"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(int(df["登录时间"][index])))

        # 获取活动时间并转换为小时、分钟、秒格式
        activeTime = int(df.loc[index, "活动时间"])
        hTime = int(activeTime / 3600)
        mTime = int((activeTime % 3600) / 60)
        if mTime < 10:
            mTime = "0" + str(mTime)
        sTime = int(activeTime % 60)
        if sTime < 10:
            sTime = "0" + str(sTime)
        df.loc[index, "活动时间"] = f"{hTime}小时{mTime}分{sTime}秒"

        # 获取累计活动时间并转换为小时、分钟、秒格式
        activeTime = int(df.loc[index, "累计活动时间"])
        hTime = int(activeTime / 3600)
        mTime = int((activeTime % 3600) / 60)
        if mTime < 10:
            mTime = "0" + str(mTime)
        sTime = int(activeTime % 60)
        if sTime < 10:
            sTime = "0" + str(sTime)
        df.loc[index, "累计活动时间"] = f"{hTime}小时{mTime}分{sTime}秒"

    # 使用Streamlit显示DataFrame
    st.dataframe(df, width="stretch")


def queryExamAnswer(tablename):
    _, cur = session()
    if tablename == "morepractise":
        chosenType = ["错题"]
    else:
        chosenType = ["对题", "错题"]
    options = st.multiselect(
        "查询类型",
        chosenType,
        ["错题"],
    )
    if options:
        searchButton = st.button("查询")
        if searchButton:
            userName = st.session_state[K.userName]
            if len(options) == 2:
                sql = f"SELECT Question, qOption, qAnswer, qType, qAnalysis, userAnswer, ID from {tablename} where userAnswer <> '' and userName = %s order by ID"
            elif len(options) == 1:
                if options[0] == "对题":
                    sql = f"SELECT Question, qOption, qAnswer, qType, qAnalysis, userAnswer, ID from {tablename} where userAnswer <> '' and qAnswer = userAnswer and userName = %s order by ID"
                elif options[0] == "错题":
                    sql = f"SELECT Question, qOption, qAnswer, qType, qAnalysis, userAnswer, ID from {tablename} where userAnswer <> '' and qAnswer <> userAnswer and userName = %s order by ID"
                else:
                    sql = ""
            else:
                sql = ""
            rows = execute_sql(cur, sql, (userName,)) if sql else []
            if rows:
                for row in rows:
                    if row[2] != row[5]:
                        flagAnswer = "错误"
                        st.subheader("", divider="red")
                    else:
                        flagAnswer = "正确"
                        st.subheader("", divider="green")
                    st.subheader(f"题目: :grey[{row[0]}]")
                    if row[3] == "单选题":
                        st.write(":red[标准答案:]")
                        option, userAnswer = [], ["A", "B", "C", "D"]
                        tmp = row[1].replace("；", ";").split(";")
                        for index, each in enumerate(tmp):
                            each = each.replace("\n", "").replace("\t", "").strip()
                            option.append(f"{userAnswer[index]}. {each}")
                        st.radio(" ", option, key=f"compare_{row[6]}", index=int(row[2]), horizontal=True, label_visibility="collapsed", disabled=True)
                        st.write(f"你的答案: :red[{userAnswer[int(row[5])]}] 你的选择为: :blue[[{flagAnswer}]]")
                    elif row[3] == "多选题":
                        userOption = ["A", "B", "C", "D", "E", "F", "G", "H"]
                        st.write(":red[标准答案:]")
                        option = row[1].replace("；", ";").split(";")
                        orgOption = row[2].replace("；", ";").split(";")
                        for index, value in enumerate(option):
                            value = value.replace("\n", "").replace("\t", "").strip()
                            if str(index) in orgOption:
                                st.checkbox(f"{userOption[index]}. {value}:", value=True, disabled=True)
                            else:
                                st.checkbox(f"{userOption[index]}. {value}:", value=False, disabled=True)
                        userAnswer = row[5].replace("；", ";").split(";")
                        tmp = ""
                        for each in userAnswer:
                            tmp = tmp + userOption[int(each)] + ", "
                        st.write(f"你的答案: :red[{tmp[:-2]}] 你的选择为: :blue[[{flagAnswer}]]")
                    elif row[3] == "判断题":
                        st.write(":red[标准答案:]")
                        option = ["A. 正确", "B. 错误"]
                        tmp = int(row[2]) ^ 1
                        st.radio(" ", option, key=f"compare_{row[6]}", index=tmp, horizontal=True, label_visibility="collapsed", disabled=True)
                        tmp = int(row[5]) ^ 1
                        st.write(f"你的答案: :red[{option[tmp]}] 你的选择为: :blue[[{flagAnswer}]]")
                    elif row[3] == "填空题":
                        option = row[2].replace("；", ";").split(";")
                        userAnswer = row[5].replace("；", ";").split(";")
                        st.write(":red[标准答案:]")
                        for index, value in enumerate(option):
                            st.write(f"第{index + 1}个填空: :green[{value}]")
                        st.write("你的答案:")
                        for index, value in enumerate(userAnswer):
                            st.write(f"第{index + 1}个填空: :red[{value}]")
                        st.write(f"你的填写为: :blue[[{flagAnswer}]]")
                    if row[4] != "":
                        st.markdown(f"答案解析: :green[{row[4]}]")
            else:
                st.info("暂无数据")
    else:
        st.warning("请设置查询类型")


def queryExamResult():
    _, cur = session()
    # 初始化查询选项列表
    searchOption = []

    # 构建SQL查询语句
    sql = "SELECT ID, examName from examidd where StationCN = %s order by ID"
    # 执行SQL查询
    rows = execute_sql(cur, sql, (st.session_state[K.StationCN],))

    # 遍历查询结果，将考试名称添加到查询选项列表中
    for row in rows:
        searchOption.append(row[1])

    # 创建下拉选择框，供用户选择考试场次
    searchExamName = st.selectbox("请选择考试场次", searchOption, index=None)

    # 创建多选框，供用户选择查询类型
    options = st.multiselect(
        "查询类型",
        ["通过", "未通过"],
        ["未通过"],
    )

    # 根据用户是否选择了考试场次，设置查询按钮的可用状态
    if searchExamName:
        searchButton = st.button("查询")
    else:
        searchButton = st.button("查询", disabled=True)

    # 当用户点击查询按钮且选择了考试场次时，执行查询逻辑
    if searchButton and searchExamName:
        if options:
            # 创建标签页
            tab1, tab2 = st.tabs(["简报", "详情"])

            # 构建SQL查询语句
            sql = "SELECT userName, userCName, examScore, examDate, examPass from examresult where examName = %s and ("
            for each in options:
                if each == "通过":
                    sql = sql + " examPass = 1 or "
                elif each == "未通过":
                    sql = sql + " examPass = 0 or "
            if sql.endswith(" or "):
                sql = sql[:-4] + ") order by ID DESC"

            # 执行SQL查询
            rows = execute_sql(cur, sql, (searchExamName,))

            # 处理查询结果
            if rows:
                df = pd.DataFrame(rows, dtype=str)
                df.columns = ["编号", "姓名", "成绩", "考试日期", "考试结果"]
                for index, value in enumerate(rows):
                    df.loc[index, "考试日期"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(int(df["考试日期"][index])))
                    df.loc[index, "考试结果"] = "通过" if int(df["考试结果"][index]) == 1 else "未通过"

                # 在详情标签页中显示查询结果
                tab2.dataframe(df.style.apply(highlight_max, backcolor='yellow', subset=["成绩", "考试结果"]))

            # 在简报标签页中显示查询结果的摘要信息
            if rows:
                for row in rows:
                    tab1.markdown(f"考生ID:  :red[{row[0]}] 考生姓名: :red[{row[1]}] 考试时间: :red[{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(row[3]))}]")
                    tab1.subheader(f"考试成绩: {row[2]} 分")
                    if row[4] == 1:
                        tab1.subheader("考试结果: :blue[通过] 👏")
                        tab1.subheader("", divider="orange")
                    else:
                        tab1.subheader("考试结果: :red[未通过] 😝")
                        tab1.subheader("", divider="red")
            else:
                st.info("暂无数据")
        else:
            st.warning("请设置查询类型")


def queryExamResultUsers():
    _, cur = session()
    # 初始化一个空列表，用于存储考试名称
    ExamNamePack = []

    # 构建SQL查询语句，获取指定站室的考试名称
    sql = "SELECT ID, examName from examidd where StationCN = %s order by ID"
    # 执行SQL查询，获取考试名称
    rows = execute_sql(cur, sql, (st.session_state[K.StationCN],))

    # 遍历查询结果，将考试名称添加到ExamNamePack列表中
    for row in rows:
        ExamNamePack.append(row[1])

    # 使用streamlit的selectbox组件，让用户选择考试场次
    searchExamName = st.selectbox("请选择考试场次", ExamNamePack, index=None)

    # 使用streamlit的multiselect组件，让用户选择查询类型
    options = st.multiselect(
        "查询类型",
        ["已参加考试", "未参加考试"],
        ["未参加考试"],
    )

    # 使用streamlit的button组件，让用户点击查询按钮
    searchButton = st.button("查询")

    # 如果用户点击了查询按钮并选择了考试场次
    if searchButton and searchExamName:
        if options:
            # 使用streamlit的tabs组件，创建两个标签页
            tab1, tab2 = st.tabs(["简报", "详情"])

            # 根据用户选择的查询类型构建不同的SQL查询语句
            stationCN = st.session_state[K.StationCN]
            sqlParams = ()
            if len(options) == 2:
                sql = ("SELECT userName, userCName, StationCN from users where StationCN = %s "
                       "and userType <> 'supervisor' order by ID")
                sqlParams = (stationCN,)
            elif len(options) == 1:
                if options[0] == "已参加考试":
                    sql = ("SELECT users.userName, users.userCName, users.StationCN from users, examresult "
                           "where users.userType <> 'supervisor' and examresult.examName = %s "
                           "and examresult.userName = users.userName and users.StationCN = %s")
                    sqlParams = (searchExamName, stationCN)
                elif options[0] == "未参加考试":
                    sql = ("SELECT userName, userCName, StationCN from users where userType <> 'supervisor' "
                           "and userName not in (SELECT users.userName from users, examresult "
                           "where examresult.examName = %s and examresult.userName = users.userName) "
                           "and StationCN = %s")
                    sqlParams = (searchExamName, stationCN)

            # 执行SQL查询，获取用户信息
            rows = execute_sql(cur, sql, sqlParams)

            # 如果查询结果不为空
            if rows:
                # 将查询结果转换为DataFrame，并设置列名
                df = pd.DataFrame(rows)
                df.columns = ["编号", "姓名", "站室"]
                # 在第二个标签页中显示查询结果
                tab2.dataframe(df)

            # 再次遍历查询结果，获取每个考生的详细信息
            if rows:
                for row in rows:
                    # 构建SQL查询语句，获取每个考生的考试成绩
                    sql = ("SELECT userName, userCName, examScore, examDate, examPass from examresult "
                           "where examName = %s and userName = %s")
                    rows2 = execute_sql(cur, sql, (searchExamName, row[0]))

                    # 如果查询到考试成绩
                    if rows2:
                        # 在第一个标签页中显示考生的考试成绩和考试结果
                        tab1.markdown(f"考生ID:  :red[{rows2[0][0]}] 考生姓名: :red[{rows2[0][1]}] 考试时间: :red[{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(rows2[0][3]))}]")
                        tab1.subheader(f"考试成绩: {rows2[0][2]} 分")
                        if rows2[0][4] == 1:
                            tab1.subheader("考试结果: :blue[通过] 👏")
                            tab1.subheader("", divider="orange")
                        else:
                            tab1.subheader("考试结果: :red[未通过] 🤪")
                            tab1.subheader("", divider="red")
                    else:
                        # 如果未查询到考试成绩，显示未参加考试的信息
                        tab1.subheader("未参加考试", divider="red")
                        tab1.markdown(f"考生ID:  :red[{row[0]}] 考生姓名: :red[{row[1]}] 站室: :red[{row[2]}]")
            else:
                # 如果没有查询到任何数据，显示提示信息
                st.info("暂无数据")
        else:
            # 如果用户未选择任何查询类型，显示警告信息
            st.warning("请设置查询类型")


def displayKeyAction():
    _, cur = session()
    # 显示标题和操作日志分隔线
    st.subheader(":violet[操作日志]", divider="red")

    # 检查会话状态中的用户密码是否已重新检查
    if st.session_state[K.userPwRecheck]:
        # 构造SQL查询语句，从keyactionlog表中查询操作日志
        sql = "SELECT userName, userCName, StationCN, userAction, FROM_UNIXTIME(actionDate) from keyactionlog order by actionDate DESC"
        # 执行SQL查询
        rows = execute_sql(cur, sql)
        # 如果查询结果不为空
        if rows:
            # 将查询结果转换为DataFrame，并设置列名
            df = pd.DataFrame(rows, columns=["用户编码", "用户姓名", "所属站室", "操作内容", "操作时间"])
            # 显示DataFrame
            st.write(df)
    else:
        # 提示用户输入密码
        vUserPW = st.text_input("请输入密码", max_chars=8, placeholder="请输入管理员密码, 以验证身份", type="password", autocomplete="off")
        # 如果用户输入密码
        if vUserPW:
            # 验证用户密码
            if verifyUserPW(st.session_state[K.userName], vUserPW)[0]:
                # 密码验证成功，重新运行函数
                st.rerun()
            else:
                # 密码验证失败，显示错误信息
                st.error("密码错误, 请重新输入")


def page_query():
    _, cur = session()
    st.subheader(":violet[信息查询]", divider="orange")
    selectFunc = st.selectbox("查询项目", ["考试信息", "未参加考试人员", "答题解析"], index=None)
    if selectFunc == "考试信息":
        queryExamResult()
    elif selectFunc == "未参加考试人员":
        queryExamResultUsers()
    elif selectFunc == "答题解析":
        queryExamName = st.selectbox("请选择考试场次", ["练习题库", "错题集"], index=0)
        if queryExamName:
            if queryExamName == "错题集":
                tablename = "morepractise"
            else:
                tablename = f"exam_final_{st.session_state[K.StationCN]}_{st.session_state[K.userName]}_{queryExamName}"
            sql = ("SELECT TABLE_NAME FROM information_schema.TABLES "
                   "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s")
            tempTable = execute_sql(cur, sql, (tablename,))
            if tempTable:
                queryExamAnswer(tablename)
            else:
                st.info("暂无数据")
    if selectFunc is not None:
        updateActionUser(st.session_state[K.userName], f"查询{selectFunc}", st.session_state[K.loginTime])
