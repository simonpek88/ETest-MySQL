# -*- coding: utf-8 -*-
"""参数设置、数据录入与数据库运维页面。"""
import datetime
import io
import os
import time
import zipfile

import openpyxl
import streamlit as st
import streamlit_antd_components as sac

import db_tool
from app.audit import updateKeyAction
from app.db import session
from app.paths import INPUT_QUES, ensure_dir
from app.services.ai_mode import (AI_MODES, LOCAL_MODE, ensure_ai_mode_param,
                                  get_ai_mode, set_ai_mode)
from app.services.crypto import hash_password
from app.services.export import examResulttoExcel, questoWord, resultExcel
from app.state import K
from commFunc import (execute_sql, execute_sql_and_commit,
                      normalize_identifier_part, quote_identifier,
                      updateActionUser)
from commModules import ClearTables, getStationCNALL


def actDelTable():
    conn, cur = session()

    for each in st.session_state.keys():
        if each.startswith("delStaticExamTable_"):
            if st.session_state[each]:
                each = each.replace("delStaticExamTable_", "")
                execute_sql_and_commit(conn, cur, sql=f"DROP TABLE IF EXISTS {each}")
                st.info(f"{each} 静态题库删除成功")


def delStaticExamTable():
    _, cur = session()

    flagExistTable = False
    sql = ("SELECT TABLE_NAME FROM information_schema.TABLES "
           "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME LIKE %s")
    tempTable = execute_sql(cur, sql, ('exam_%',))
    if tempTable:
        st.subheader("删除静态题库", divider="red")
        for row in tempTable:
            if row[0].count("_") == 2:
                st.checkbox(f"{row[0]}", key=f"delStaticExamTable_{row[0]}")
                flagExistTable = True
    if flagExistTable:
        st.button("确认删除", on_click=actDelTable)
    else:
        st.info("暂无静态题库")


def actDelExamTable():
    conn, cur = session()

    for each in st.session_state.keys():
        if each.startswith("delExamTable_"):
            if st.session_state[each]:
                each = each.replace("delExamTable_", "")
                execute_sql_and_commit(conn, cur, sql=f"DROP TABLE IF EXISTS {each}")
                st.info(f"{each} 试卷删除成功")


def delExamTable():
    _, cur = session()

    flagExistTable = False
    sql = ("SELECT TABLE_NAME FROM information_schema.TABLES "
           "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME LIKE %s")
    tempTable = execute_sql(cur, sql, ('exam_%',))
    if tempTable:
        st.subheader("删除试卷", divider="red")
        for row in tempTable:
            if row[0].count("_") == 3 or row[0].count("_") == 4:
                st.checkbox(f"{row[0]}", key=f"delExamTable_{row[0]}")
                flagExistTable = True
    if flagExistTable:
        if st.session_state[K.userType] == "supervisor":
            if st.session_state[K.delExam]:
                st.button("确认删除", on_click=actDelExamTable)
            else:
                st.error("试卷正在使用, 无法删除, 请先完成考试或练习后删除")
        else:
            st.error("仅Supervisor可进行此操作")
    else:
        st.info("暂无试卷")


def delUserUploadFiles():
    flagDelUserFiles = False
    for root, dirs, files in os.walk(f"{INPUT_QUES}"):
        for file in files:
            if os.path.splitext(file)[1].lower() == '.xlsx' and "_用户上传_" in os.path.splitext(file)[0]:
                st.checkbox(os.path.splitext(file)[0], value=False, key=f"delUserFiles_{os.path.splitext(file)[0]}")
                flagDelUserFiles = True
    if flagDelUserFiles:
        buttonDel = st.button("删除", type="primary")
        if buttonDel:
            st.button("确认删除", type="secondary", on_click=actionDelUserUploadFiles)
    else:
        st.info("没有用户上传文件")


def actionDelUserUploadFiles():
    for key in st.session_state.keys():
        if key.startswith("delUserFiles_"):
            if st.session_state[key]:
                os.remove(f"{INPUT_QUES}/{key.replace('delUserFiles_', '')}.xlsx")
            del st.session_state[key]
    st.success("所选文件已经删除")
    updateKeyAction("删除用户上传文件")


def getAllStations():
    _, cur = session()

    STATIONPACK, stationIndex = [], 0
    sql = "SELECT Station from stations where Station <> '调控中心' order by ID"
    rows = execute_sql(cur, sql)
    for row in rows:
        STATIONPACK.append(row[0])
        if st.session_state[K.StationCN] == row[0]:
            stationIndex = rows.index(row)

    return STATIONPACK, stationIndex


def dbinputSubmit(tarTable, orgTable):
    conn, cur = session()

    tmpTable, sql, maxcol = "", "", 0

    # 根据目标表名设置不同的表名和SQL语句
    if tarTable == "站室题库":
        tablename = "questions"
        sql = f"INSERT INTO {tablename}(Question, qOption, qAnswer, qType, qAnalysis, StationCN, chapterName) VALUES (%s, %s, %s, %s, %s, %s, %s)"
        maxcol = 7
    elif tarTable == "公共题库":
        tablename = "commquestions"
        sql = f"INSERT INTO {tablename}(Question, qOption, qAnswer, qType, qAnalysis) VALUES (%s, %s, %s, %s, %s)"
        maxcol = 5

    # 如果SQL语句不为空，则执行以下操作
    if sql != "":
        st.spinner(f"正在向 [{tarTable}] 导入题库...")
        sql2 = f"SELECT Max(ID) from {tablename}"
        maxid = execute_sql(cur, sql2)[0][0]
        if maxid is None:
            maxid = 0

        # 遍历源表列表
        for each in orgTable:
            # 加载Excel文件
            listinsheet = openpyxl.load_workbook(f"{INPUT_QUES}/{each}.xlsx")
            datainlist = listinsheet.active

            # 遍历Excel文件中的每一行数据
            for row in datainlist.iter_rows(min_row=2, max_col=maxcol, max_row=datainlist.max_row):
                singleQues = [cell.value for cell in row]
                if singleQues[0] is not None:
                    cur.execute(sql, tuple(singleQues))
                    conn.commit()

            # 关闭Excel文件
            listinsheet.close()

            # 拼接已处理的文件名
            tmpTable = tmpTable + each + ", "

        # 更新数据库中的空字段
        sql = f"UPDATE {tablename} set qOption = '' where qOption is Null"
        execute_sql_and_commit(conn, cur, sql)
        sql = f"UPDATE {tablename} set qAnalysis = '' where qAnalysis is Null"
        execute_sql_and_commit(conn, cur, sql)
        sql = f"UPDATE {tablename} set SourceType = '人工' where SourceType is Null"
        execute_sql_and_commit(conn, cur, sql)

        # 替换分号
        sql = f"UPDATE {tablename} set qOption = replace(qOption, '；', ';'), qAnswer = replace(qAnswer, '；', ';') where (qOption like '%；%' or qAnswer like '%；%') and (qType = '单选题' or qType = '多选题' or qType = '填空题')"
        execute_sql_and_commit(conn, cur, sql)

        # 更新题型
        sql = f"UPDATE {tablename} set qType = '单选题' where qType = '选择题' and ID > %s"
        execute_sql_and_commit(conn, cur, sql, (maxid,))

        # 查询新添加的题目
        sql = (f"SELECT ID, qOption, qAnswer, qType, Question from {tablename} "
               "where ID > %s and (qType = '单选题' or qType = '多选题' or qType = '判断题')")
        rows = execute_sql(cur, sql, (maxid,))

        # 遍历查询结果，检查选项和答案序号是否相符
        for row in rows:
            sql = ""
            if row[3] == "单选题" or row[3] == "多选题":
                for each in row[2].split(";"):
                    if int(each) < 0 or int(each) >= len(row[1].split(";")) or len(row[1].split(";")) > 8:
                        sql = f"DELETE from {tablename} where ID = {row[0]}"
            elif row[3] == "判断题":
                if int(row[2]) < 0 or int(row[2]) > 1:
                    sql = f"DELETE from {tablename} where ID = {row[0]}"

            # 如果SQL语句不为空，则执行删除操作并显示警告
            if sql != "":
                execute_sql_and_commit(conn, cur, sql, (row[0],))
                st.warning(f"试题: [{row[4]}] 题型: [{row[3]}] 选项: [{row[1]}] 答案: [{row[2]}] 因为选项及答案序号不相符, 没有导入")

        # 插入章节信息
        sql = "INSERT INTO questionaff(chapterName, StationCN, chapterRatio, examChapterRatio) SELECT DISTINCT chapterName, StationCN, 5, 5 FROM questions"
        execute_sql_and_commit(conn, cur, sql)

        # 清除临时表
        ClearTables()

        # 显示成功信息
        st.success(f":green[{tmpTable[:-2]}.xlsx] 向 :red[{tarTable}] :gray[导入成功]")

        # 更新操作日志
        updateKeyAction(f"Excel文件导入试题至{tarTable}")


def dbinput():
    # 初始化输入选项列表
    inputOption = []

    # 从Streamlit获取用户选择的目标表
    targetTable = st.radio("导入至:", ("站室题库", "公共题库"), index=0, horizontal=True)

    # 从Streamlit获取用户选择的输入类型
    inputType = st.radio("文件来源:", ("服务器中文件", "上传文件"), index=0, horizontal=True)

    if targetTable:
        # 如果用户选择了“服务器中文件”作为输入类型
        if inputType == "服务器中文件":
            # 遍历f"{INPUT_QUES}"目录下的所有文件和文件夹
            for root, dirs, files in os.walk(f"{INPUT_QUES}"):
                for file in files:
                    # 判断文件是否为.xlsx格式，且文件名中包含目标表名和站点名，且不是临时文件
                    if os.path.splitext(file)[1].lower() == '.xlsx' and f"{st.session_state[K.StationCN]}_{targetTable}" in os.path.splitext(file)[0] and not os.path.splitext(file)[0].startswith("~$"):
                        # 将符合条件的文件名添加到输入选项列表中
                        inputOption.append(os.path.splitext(file)[0])

            if inputOption:
                # 如果存在可导入的文件，则显示文件选择框
                orgTable = st.multiselect("请选择导入文件", inputOption, default=None)
                if orgTable:
                    # 如果用户选择了文件，则显示导入按钮，并绑定点击事件
                    st.button("导入", on_click=dbinputSubmit, args=(targetTable, orgTable))
                else:
                    # 如果用户未选择文件，则显示提示信息
                    st.info("请选择要导入的文件")
            else:
                # 如果没有可导入的文件，则显示提示信息
                st.info("没有可导入的本站文件")

        # 如果用户选择了“上传文件”作为输入类型
        elif inputType == "上传文件":
            # 从Streamlit获取用户上传的文件
            uploaded_file = st.file_uploader("**请选择Excel文件**", type=["xlsx"])
            if uploaded_file is not None:
                # 读取文件内容
                bytes_data = uploaded_file.getvalue()
                # 生成上传文件的保存路径
                ensure_dir(INPUT_QUES)
                outFile = f"{INPUT_QUES}/{st.session_state[K.StationCN]}_{targetTable}_用户上传_{time.strftime('%Y%m%d%H%M%S', time.localtime(int(time.time())))}.xlsx"
                # 如果文件已存在，则删除旧文件
                if os.path.exists(outFile):
                    os.remove(outFile)
                # 将文件内容写入新文件
                with open(outFile, 'wb') as output_file:
                    output_file.write(bytes_data)
                # 如果文件成功保存，则调用dbinputSubmit函数进行导入
                if os.path.exists(outFile):
                    dbinputSubmit(targetTable, [outFile[12:-5]])
    else:
        # 如果用户未选择目标表，则显示提示信息
        st.write("请选择要导入的题库")


def updateCRExam():
    conn, cur = session()

    for key in st.session_state.keys():
        if key.startswith("crsetup_"):
            upID = key[key.find("_") + 1:]
            sql = "UPDATE questionaff SET examChapterRatio = %s WHERE ID = %s"
            execute_sql_and_commit(conn, cur, sql, (st.session_state[key], upID))
    st.success("章节权重更新成功")
    updateKeyAction("考试章节权重更新")


@st.fragment
def addExamIDD():
    conn, cur = session()

    flagSuccess, examDateStr = False, ""
    # 创建一个空的itemArea
    itemArea = st.empty()
    with itemArea.container():
        # 获取考试名称输入
        examName = st.text_input("考试名称", value="", help="名称不能设置为练习题库(此为保留题库)")
        # 清理考试名称字符串
        examName = examName.replace("\n", "").replace("\t", "").strip()
        # 获取考试有效期输入
        examDate = st.date_input("请设置考试有效期", min_value=datetime.date.today() + datetime.timedelta(days=1), max_value=datetime.date.today() + datetime.timedelta(days=180), value=datetime.date.today() + datetime.timedelta(days=3), help="考试有效期最短1天, 最长180天, 默认3天")
        # 检查考试名称和有效期是否有效
        if examName and examDate and examName != "练习题库":
            # 创建添加考试场次的按钮
            buttonSubmit = st.button("添加考试场次")
            if buttonSubmit:
                # 将考试日期转换为字符串
                examDateStr = examDate
                # 将考试日期转换为时间戳
                examDate = int(time.mktime(time.strptime(f"{examDate} 23:59:59", "%Y-%m-%d %H:%M:%S")))
                # 查询数据库中是否已经存在该考试名称和站点
                sql = "SELECT ID from examidd where examName = %s and StationCN = %s"
                # 如果不存在，则插入新的考试场次
                if not execute_sql(cur, sql, (examName, st.session_state[K.StationCN])):
                    sql = "INSERT INTO examidd(examName, validDate, StationCN) VALUES(%s, %s, %s)"
                    execute_sql_and_commit(conn, cur, sql, (examName, examDate, st.session_state[K.StationCN]))
                    # 设置操作成功标志
                    flagSuccess = True
                    # 清空itemArea
                    itemArea.empty()
                else:
                    # 如果考试场次已存在，则显示错误信息
                    st.error(f"[{examName}] 考试场次已存在")
        else:
            # 如果考试名称为空，则显示警告信息
            if not examName:
                st.warning("请输入考试名称")
    # 如果操作成功，则进行后续处理
    if flagSuccess:
        # 查询数据库中是否成功添加了新的考试场次
        sql = "SELECT ID from examidd where examName = %s and StationCN = %s"
        if execute_sql(cur, sql, (examName, st.session_state[K.StationCN])):
            # 显示成功信息
            st.success(f"考试场次: [{examName}] 有效期: [{examDateStr} 23:59:59] 添加成功")
            # 更新关键操作日志
            updateKeyAction(f"新建考试场次{examName}")
            # 清空itemArea
            itemArea.empty()
        else:
            # 如果添加失败，则显示错误信息
            st.error(f"考试场次 [{examName}] 添加失败")


@st.fragment
def addStation():
    conn, cur = session()

    flagSuccess = False
    # 创建一个空的区域用于放置界面元素
    itemArea = st.empty()
    with itemArea.container():
        # 输入站室名称
        sn = st.text_input("站室名称", value="")
        # 清除输入字符串中的多余空格
        sn = sn.replace("\n", "").replace("\t", "").strip()
        stationTable = f"setup_{normalize_identifier_part(sn)}"
        quotedStationTable = quote_identifier(stationTable)
        if sn:
            # 添加按钮
            buttonSubmit = st.button("添加站室名称")
            if buttonSubmit:
                # 查询站室名称是否已存在
                sql = "SELECT ID from stations where Station = %s"
                if not execute_sql(cur, sql, (sn,)):
                    sql = "INSERT INTO stations(Station) VALUES(%s)"
                    execute_sql_and_commit(conn, cur, sql, (sn,))
                    flagSuccess = True
                    # 清空区域
                    itemArea.empty()
                else:
                    # 如果站室名称已存在，显示错误信息
                    st.error(f"[{sn}] 已存在")
        else:
            # 如果站室名称为空，显示警告信息
            if not sn:
                st.warning("请输入站室名称")

    if flagSuccess:
        # 查询新添加的站室记录
        sql = "SELECT ID from stations where Station = %s"
        if execute_sql(cur, sql, (sn,)):
            # 查询是否存在以站室名称命名的临时表
            sql = ("SELECT TABLE_NAME FROM information_schema.TABLES "
                   "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s")
            tempTable = execute_sql(cur, sql, (stationTable,))
            if not tempTable:
                # 如果不存在，则创建临时表
                sql = f"""CREATE TABLE {quotedStationTable} (
                            ID INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
                            paramName text not null,
                            param integer,
                            paramType text not null
                        );"""
                cur.execute(sql)
                conn.commit()
                # 将默认表的数据插入到新创建的临时表中
                sql = f"INSERT INTO {quotedStationTable}(paramName, param, paramType) SELECT paramName, param, paramType from setup_默认"
                execute_sql_and_commit(conn, cur, sql)

            # 复制知识库检索设置模板（默认行）到新站室；本站勾选与优先由管理员在页面设置
            sql = """INSERT INTO rag_config(StationCN, paramName, paramValue, paramType)
                     SELECT %s, paramName, paramValue, paramType FROM rag_config WHERE StationCN = '默认'"""
            execute_sql_and_commit(conn, cur, sql, (sn,))

            # 遍历每个章节名称，并检查是否存在对应的章节记录
            for each in ["公共题库", "错题集", "关注题集"]:
                sql = "SELECT ID from questionaff where chapterName = %s and StationCN = %s"
                if not execute_sql(cur, sql, (each, sn)):
                    # 如果不存在，则插入新的章节记录
                    sql = "INSERT INTO questionaff(chapterName, StationCN, chapterRatio, examChapterRatio) VALUES(%s, %s, 10, 10)"
                    execute_sql_and_commit(conn, cur, sql, (each, sn))

            # 显示添加成功的消息
            st.success(f"[{sn}] 站室添加成功")
            # 更新关键操作记录
            updateKeyAction(f"新建站室{sn}")
            # 清空区域
            itemArea.empty()
        else:
            # 如果添加站室失败，显示错误信息
            st.error(f"[{sn}] 添加站室失败")


@st.fragment
def addUser():
    conn, cur = session()

    flagSuccess = False
    # 获取所有站室的中文名称
    stationCName = getStationCNALL()
    # 创建一个空的容器用于放置元素
    itemArea = st.empty()
    with itemArea.container():
        # 创建两列布局
        col1, col2 = st.columns(2)
        # 在第一列中创建一个数字输入框，用于输入用户编码
        userName = col1.number_input("用户编码", min_value=1, max_value=999999, value=1, help="建议使用员工编码, 姓名和站室可以有重复, 但是编码必须具有唯一性")
        # 在第二列中创建一个文本输入框，用于输入用户姓名
        userCName = col2.text_input("用户姓名", max_chars=10, autocomplete="name", help="请输入用户中文姓名")
        # 创建一个下拉选择器，用于选择站室
        defaultIndex = stationCName.index(st.session_state[K.StationCN]) if st.session_state[K.StationCN] in stationCName else 0
        station = st.selectbox("站室", stationCName, index=defaultIndex)
        # 创建一个密码输入框，用于输入密码
        userPassword1 = st.text_input("设置密码", max_chars=8, type="password", autocomplete="off", help="设置用户密码")
        # 再次创建一个密码输入框，用于确认密码
        userPassword2 = st.text_input("请再次输入密码", max_chars=8, type="password", placeholder="请与上一步输入的密码一致", autocomplete="off")
        # 创建一个开关，用于选择用户类型（管理员/普通用户）
        userType = st.toggle("管理员", value=False)
        # 清除用户姓名中的多余空格
        userCName = userCName.replace("\n", "").replace("\t", "").strip()
        # 检查所有必填项是否都已填写
        if userName and userCName and userPassword1 and userPassword2 and userPassword1 != "" and userPassword2 != "":
            # 创建一个提交按钮
            buttonSubmit = st.button("添加用户")
            if buttonSubmit:
                # 检查两次输入的密码是否一致
                if userPassword1 == userPassword2:
                    # 将用户编码转换为整数
                    un = int(userName)
                    # 根据用户类型设置用户类型字符串
                    if userType:
                        ut = "admin"
                    else:
                        ut = "user"
                    # 输出选择的站室
                    st.write(station)
                    # 检查用户是否已存在
                    sql = "SELECT userCName, StationCN from users where userName = %s"
                    exists = execute_sql(cur, sql, (un,))
                    if not exists:
                        # 加密密码
                        userPassword1 = hash_password(userPassword1)
                        # 插入新用户数据
                        sql = "INSERT INTO users(userName, userCName, userType, StationCN, userPassword) VALUES(%s, %s, %s, %s, %s)"
                        execute_sql_and_commit(conn, cur, sql, (un, userCName, ut, station, userPassword1))
                        # 设置操作成功标志
                        flagSuccess = True
                        # 清空容器
                        itemArea.empty()
                    else:
                        # 回显已存在账号，便于发现工号输错
                        st.error(f"工号 [{un}] 已存在：{exists[0][0]} / {exists[0][1]} —— 请核对是否输错")
                else:
                    # 输出密码不一致的错误信息
                    st.error("两次输入密码不一致")
        else:
            # 检查哪些必填项未填写，并输出相应的警告信息
            if not userCName:
                st.warning("请输入用户姓名")
            elif not userPassword1:
                st.warning("请输入密码")
            elif not userPassword2:
                st.warning("请确认密码")

    # 如果操作成功，则更新用户信息
    if flagSuccess:
        # 查询新用户数据
        sql = ("SELECT ID from users where userName = %s and StationCN = %s "
               "and userCName = %s")
        if execute_sql(cur, sql, (un, station, userCName)):
            # 输出操作成功的提示信息
            st.success(f"ID: [{userName}] 姓名: [{userCName}] 类型: [{ut}] 站室: [{station}] 用户添加成功")
            # 记录操作日志
            updateKeyAction(f"新建用户: {userName} 姓名: {userCName} 类型: {ut} 站室: {station}")
            # 清空容器
            itemArea.empty()
        else:
            # 输出操作失败的错误信息
            st.error(f"ID: [{userName}] 姓名: [{userCName}] 类型: [{ut}] 站室: [{station}] 用户添加失败")


def updateDAParam(updateParamType):
    conn, cur = session()

    for key in st.session_state.keys():
        if key.startswith("dasetup_"):
            upID = key[key.find("_") + 1:]
            sql = f"UPDATE setup_{st.session_state[K.StationCN]} SET param = %s WHERE ID = %s"
            execute_sql_and_commit(conn, cur, sql, (int(st.session_state[key]), upID))
    st.success(f"{updateParamType} 参数更新成功")
    updateKeyAction("考试参数更新")


def updateSwitchOption(quesType):
    conn, cur = session()

    if st.session_state[quesType]:
        sql = f"UPDATE setup_{st.session_state[K.StationCN]} set param = 1 where paramName = %s"
    else:
        sql = f"UPDATE setup_{st.session_state[K.StationCN]} set param = 0 where paramName = %s"
    execute_sql_and_commit(conn, cur, sql, (quesType,))
    if quesType == "时钟样式":
        st.session_state[K.clockType] = bool(st.session_state[quesType])


def setupReset():
    conn, cur = session()

    execute_sql_and_commit(conn, cur, sql=f"DELETE from setup_{st.session_state[K.StationCN]} where ID > 0")
    sql = f"INSERT INTO setup_{st.session_state[K.StationCN]}(paramName, param, paramType) SELECT paramName, param, paramType from setup_默认"
    execute_sql_and_commit(conn, cur, sql)
    sql = ("UPDATE questionaff set chapterRatio = 10, examChapterRatio = 10 "
           "where StationCN = %s and (chapterName = '公共题库' or chapterName = '错题集')")
    execute_sql_and_commit(conn, cur, sql, (st.session_state[K.StationCN],))
    sql = ("UPDATE questionaff set chapterRatio = 5, examChapterRatio = 5 "
           "where StationCN = %s and chapterName <> '公共题库' and chapterName <> '错题集'")
    execute_sql_and_commit(conn, cur, sql, (st.session_state[K.StationCN],))
    st.success("所有设置已重置")
    updateKeyAction("重置所有设置")


def updateAIModel():
    conn, cur = session()

    sql = f"UPDATE setup_{st.session_state[K.StationCN]} set param = 0 where paramType = 'others' and paramName like '%大模型'"
    execute_sql_and_commit(conn, cur, sql)
    sql = f"UPDATE setup_{st.session_state[K.StationCN]} set param = 1 where paramType = 'others' and paramName = %s"
    execute_sql_and_commit(conn, cur, sql, (st.session_state[K.AIModel],))
    st.success(f"LLM大模型已设置为{st.session_state[K.AIModel]}")


@st.fragment
def updateAIModel2(AIOption, AIOptionIndex):
    conn, cur = session()

    sql = f"UPDATE setup_{st.session_state[K.StationCN]} set param = 0 where paramType = 'others' and paramName like '%大模型'"
    execute_sql_and_commit(conn, cur, sql)
    sql = f"UPDATE setup_{st.session_state[K.StationCN]} set param = 1 where paramType = 'others' and paramName = %s"
    execute_sql_and_commit(conn, cur, sql, (AIOption[AIOptionIndex],))
    # 默认模型已变, 让大模型列表缓存失效
    st.session_state.pop(K.aiOptionCache, None)


def ensureAIModelSubParams():
    # 每个会话只需确认一次, 否则每次作答渲染都要多跑两条 SELECT
    conn, cur = session()

    if st.session_state.get(K.aiSubParamsReady):
        return
    tableName = quote_identifier(f"setup_{st.session_state[K.StationCN]}")
    for paramName in ("千问解析模式", "DeepSeek解析模式"):
        if not execute_sql(cur, f"SELECT ID FROM {tableName} WHERE paramName = %s", (paramName,)):
            execute_sql_and_commit(
                conn, cur,
                f"INSERT INTO {tableName}(paramName, param, paramType) VALUES(%s, %s, %s)",
                (paramName, 0, "others"),
            )
    st.session_state[K.aiSubParamsReady] = True


def updateAIModelSetting(providerParamName, subParamName="", subParamValue=0):
    conn, cur = session()

    tableName = quote_identifier(f"setup_{st.session_state[K.StationCN]}")
    execute_sql_and_commit(
        conn, cur,
        f"UPDATE {tableName} SET param = 0 WHERE paramType = 'others' AND paramName LIKE '%大模型'",
    )
    execute_sql_and_commit(
        conn, cur,
        f"UPDATE {tableName} SET param = 1 WHERE paramName = %s",
        (providerParamName,),
    )
    if subParamName:
        execute_sql_and_commit(
            conn, cur,
            f"UPDATE {tableName} SET param = %s WHERE paramName = %s",
            (int(subParamValue), subParamName),
        )
    # 模型/解析模式已变更, 让会话里的参数缓存与大模型列表缓存失效
    st.session_state.pop(K.aiOptionCache, None)
    st.session_state.pop(K.paramCache, None)


def page_settings():
    _, cur = session()

    st.subheader(":green[系统参数设置]")
    updateActionUser(st.session_state[K.userName], "设置系统参数", st.session_state[K.loginTime])
    with st.expander("# :blue[考试参数设置]"):
        col1, col2, col3, col4 = st.columns(4)
        col5, col6, col7 = st.columns(3)
        sql = f"SELECT paramName, param, ID from setup_{st.session_state[K.StationCN]} where paramType = 'exam' order by ID"
        rows = execute_sql(cur, sql)
        for row in rows:
            if row[0] == "单题分值":
                quesScore = row[1]
            if row[0] == "考题总数":
                quesTotal = row[1]
            if row[0] == "单选题数量":
                col1.slider(row[0], min_value=0, max_value=100, value=row[1], key=f"dasetup_{row[2]}")
            elif row[0] == "多选题数量":
                col2.slider(row[0], min_value=0, max_value=100, value=row[1], key=f"dasetup_{row[2]}")
            elif row[0] == "判断题数量":
                col3.slider(row[0], min_value=0, max_value=100, value=row[1], key=f"dasetup_{row[2]}")
            elif row[0] == "填空题数量":
                col4.slider(row[0], min_value=0, max_value=100, value=row[1], key=f"dasetup_{row[2]}")
            elif row[0] == "单题分值":
                col5.number_input(row[0], min_value=1, max_value=5, value=row[1], key=f"dasetup_{row[2]}", help="所有题型统一分值")
            elif row[0] == "考题总数":
                col6.number_input(row[0], min_value=10, max_value=120, value=row[1], key=f"dasetup_{row[2]}", help="仅对考试有效, 练习模式不受限制")
            elif row[0] == "合格分数线":
                st.slider(row[0], min_value=60, max_value=100, value=row[1], step=10, key=f"dasetup_{row[2]}", help=f"建议为{int(quesScore * quesTotal * 0.8)}分")
            elif row[0] == "同场考试次数限制":
                col7.number_input(row[0], min_value=1, max_value=5, value=row[1], key=f"dasetup_{row[2]}", help="最多5次")
            elif row[0] == "考试题库每次随机生成":
                st.toggle(row[0], value=bool(row[1]), key=row[0])
                updateSwitchOption(row[0])
            elif row[0] == "考试时间":
                st.slider(row[0], min_value=30, max_value=150, value=row[1], step=15, key=f"dasetup_{row[2]}", help="建议为60-90分钟")
            else:
                st.slider(row[0], min_value=1, max_value=150, value=row[1], key=f"dasetup_{row[2]}")
        updateDA = st.button("考试参数更新", on_click=updateDAParam, args=("考试",))
    with st.expander("# :red[章节权重设置]"):
        stationCN = st.session_state[K.StationCN]
        sql = ("SELECT chapterName, examChapterRatio, ID from questionaff "
               "where chapterName <> '公共题库' and chapterName <> '错题集' and StationCN = %s")
        rows = execute_sql(cur, sql, (stationCN,))
        if rows:
            sql = ("SELECT chapterName, examChapterRatio, ID from questionaff "
                   "where chapterName = '公共题库' and StationCN = %s")
            row = execute_sql(cur, sql, (stationCN,))[0]
            st.slider(row[0], min_value=0, max_value=10, value=row[1], key=f"crsetup_{row[2]}", help="权重越大的章节占比越高")
            sql = ("SELECT chapterName, examChapterRatio, ID from questionaff "
                   "where chapterName = '错题集' and StationCN = %s")
            row = execute_sql(cur, sql, (stationCN,))[0]
            st.slider(row[0], min_value=0, max_value=10, value=row[1], key=f"crsetup_{row[2]}", help="仅在练习题库中有效")
            for row in rows:
                st.slider(row[0], min_value=0, max_value=10, value=row[1], key=f"crsetup_{row[2]}", help="权重越大的章节占比越高")
            st.button("章节权重更新", on_click=updateCRExam)
        else:
            st.info("该站室没有可设置章节")
    with st.expander("# :green[题型设置]"):
        sql = f"SELECT paramName, param from setup_{st.session_state[K.StationCN]} where paramType = 'questype' order by ID"
        rows = execute_sql(cur, sql)
        for row in rows:
            st.toggle(row[0], value=bool(row[1]), key=row[0])
            updateSwitchOption(row[0])
    with st.expander("# :violet[导出文件字体设置]"):
        col20, col21, col22 = st.columns(3)
        sql = f"SELECT paramName, param, ID from setup_{st.session_state[K.StationCN]} where paramType = 'fontsize' order by ID"
        rows = execute_sql(cur, sql)
        for row in rows:
            if row[0] == "抬头字体大小":
                col20.number_input(row[0], min_value=8, max_value=32, value=row[1], key=f"dasetup_{row[2]}", help="题库导出至Word文件中的字体大小")
            elif row[0] == "题型字体大小":
                col21.number_input(row[0], min_value=8, max_value=32, value=row[1], key=f"dasetup_{row[2]}")
            elif row[0] == "题目字体大小":
                col22.number_input(row[0], min_value=8, max_value=32, value=row[1], key=f"dasetup_{row[2]}")
            elif row[0] == "选项字体大小":
                col20.number_input(row[0], min_value=8, max_value=32, value=row[1], key=f"dasetup_{row[2]}")
            elif row[0] == "复核信息字体大小":
                col21.number_input(row[0], min_value=8, max_value=32, value=row[1], key=f"dasetup_{row[2]}")
        updateDA = st.button("字体设置更新", on_click=updateDAParam, args=("字体设置",))
    with st.expander("# :orange[其他设置]"):
        # A.I. 运行模式（按站室，存本表 others 行）：控制所有 A.I. 解析是否出网
        ensure_ai_mode_param(st.session_state[K.StationCN])
        mode_key = f"setup_ai_mode_{st.session_state[K.StationCN]}"
        if mode_key not in st.session_state:
            st.session_state[mode_key] = get_ai_mode(st.session_state[K.StationCN])

        def _on_ai_mode_change():
            set_ai_mode(st.session_state[mode_key])

        st.segmented_control(
            "A.I. 运行模式",
            options=AI_MODES,
            key=mode_key,
            on_change=_on_ai_mode_change,
            help="在线：解析用云端模型、可 A.I. 出题；本地：解析只用本机模型、数据不出本机，A.I. 出题停用。切换立即生效，按站室独立保存。",
        )
        if st.session_state[mode_key] == LOCAL_MODE and not st.session_state.get(K.local_llm_available, False):
            st.caption(":gray[未检测到本机模型服务，本地模式解析暂不可用；不会改用在线模型]")

        sql = f"SELECT paramName, param, ID from setup_{st.session_state[K.StationCN]} where paramType = 'others' order by ID"
        rows = execute_sql(cur, sql)
        for row in rows:
            if row[0] == "A.I.运行模式":
                continue
            if row[0] == "显示考试时间" or row[0] == "A.I.答案解析更新至题库":
                st.toggle(row[0], value=bool(row[1]), key=row[0])
                updateSwitchOption(row[0])
            elif row[0] == "时钟样式":
                st.toggle(row[0], value=bool(row[1]), key=row[0], help="开启=翻牌，关闭=数字")
                updateSwitchOption(row[0])
        AIModel, AIModelIndex = [], 0
        sql = f"SELECT paramName, param, ID from setup_{st.session_state[K.StationCN]} where paramName like '%大模型' and paramType = 'others' order by ID"
        rows = execute_sql(cur, sql)
        for index, value in enumerate(rows):
            AIModel.append(value[0])
            if value[1] == 1:
                AIModelIndex = index
        st.radio("选择LLM大模型", options=AIModel, index=AIModelIndex, key="AIModel", horizontal=True, on_change=updateAIModel, help="DeepSeek擅长数理逻辑推理拆解；通义千问综合均衡、多模态与业务解析能力突出。")
    st.divider()
    buttonReset = st.button("重置所有设置", type="primary")
    if buttonReset:
        buttonConfirm = st.button("确认重置", type="secondary", on_click=setupReset)
        updateActionUser(st.session_state[K.userName], "重置所有设置", st.session_state[K.loginTime])


def page_data_entry():
    st.subheader(":orange[基础数据录入]", divider="violet")
    st.html("<div style='text-align:center'><small>请选择新增类型</small></div>")
    selectFunc = sac.segmented(
        items=[
            sac.SegmentedItem(label="考试场次", icon="calendar2"),
            sac.SegmentedItem(label="站室", icon="house"),
            sac.SegmentedItem(label="用户", icon="people"),
        ],
        align="center", color="red",
    )
    stationCName = getStationCNALL()
    if selectFunc == "考试场次":
        buttonAdd = st.button("新增")
        if buttonAdd:
            addExamIDD()
    elif selectFunc == "站室":
        buttonAdd = st.button("新增")
        if buttonAdd:
            addStation()
    elif selectFunc == "用户":
        buttonAdd = st.button("新增")
        if buttonAdd:
            addUser()
    if selectFunc is not None:
        updateActionUser(st.session_state[K.userName], f"添加{selectFunc}", st.session_state[K.loginTime])


def dboutput():
    bc = sac.segmented(
        items=[
            sac.SegmentedItem(label="题库导出(Word格式)", icon="database-down"),
            #sac.SegmentedItem(label="试卷导出(DF格式)", icon="journal-arrow-down"),
            sac.SegmentedItem(label="考试成绩导出(Excel格式)", icon="layout-text-sidebar-reverse"),
        ], color="green", align="center"
    )
    if bc == "题库导出(Word格式)":
        questoWord()
    elif bc == "试卷导出(DF格式)":
        resultExcel()
    elif bc == "考试成绩导出(Excel格式)":
        examResulttoExcel()
    if bc is not None:
        updateActionUser(st.session_state[K.userName], bc, st.session_state[K.loginTime])


def _backup_zip_bytes(path):
    """把加密备份与同名 .sha256 校验文件打包成一个 ZIP，避免逐次 rerun 重复生成。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.write(path, arcname=path.name)
        checksum = db_tool._checksum_path(path)
        if checksum.exists():
            zf.write(checksum, arcname=checksum.name)
    return buf.getvalue()


def dbBackup():
    st.subheader(":orange[数据库加密备份]", divider="violet")
    st.caption("备份数据库并加密保存到程序目录，加密密钥来自本机 .fernet.key，请妥善备份该文件")
    updateActionUser(st.session_state[K.userName], "数据库备份", st.session_state[K.loginTime])

    if st.button("立即备份", type="primary", icon=":material/download:"):
        try:
            with st.spinner("正在备份并加密..."):
                enc_path, enc_name = db_tool.do_backup()
            st.session_state[K.db_backup_path] = enc_path
            st.session_state[K.db_backup_name] = enc_name
            st.success(f"备份完成：{enc_name}")
        except Exception as e:
            st.error(f"备份失败：{e}")

    if K.db_backup_path in st.session_state:
        p = st.session_state[K.db_backup_path]
        if p.exists():
            has_checksum = db_tool._checksum_path(p).exists()
            st.download_button(
                "下载最新备份（含校验文件）" if has_checksum else "下载最新备份",
                data=lambda: _backup_zip_bytes(p),
                file_name=p.name + ".zip",
                mime="application/zip",
                icon=":material/download:",
                help="压缩包内含加密备份与 .sha256 校验文件，请一起保存后恢复"
                if has_checksum else "该备份没有校验文件，恢复时将跳过完整性校验",
            )

    st.divider()
    st.markdown("**历史备份**")
    backups = sorted(db_tool.BACKUP_DIR.glob("ETest-MySQL_Backup_*.sql.enc"),
                     key=lambda x: x.stat().st_mtime, reverse=True)
    if backups:
        for b in backups[:10]:
            st.text(f"{b.name}  ({b.stat().st_size / 1024:.0f} KB)")
    else:
        st.info("暂无备份文件")
