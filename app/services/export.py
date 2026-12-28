# -*- coding: utf-8 -*-
"""Word / Excel 导出（考试成绩、题库、考试场次试卷、答题记录）。"""
import os
import re
import time

import streamlit as st
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor
from xlsxwriter.workbook import Workbook

from app.audit import updateKeyAction
from app.db import session
from app.paths import EXAM_RESULT, QUES_DOC, ensure_dir
from app.services.exam_paper import examPaperTableName, formatExamDate, tableExists
from app.state import K
from commFunc import execute_sql, getParam, quote_identifier
from commModules import getStationCNALL


def examResulttoExcel():
    conn, cur = session()
    # 显示子标题
    st.subheader("考试成绩导出", divider="blue")

    # 初始化搜索选项列表
    searchOption = []

    # 构造SQL查询语句
    sql = "SELECT ID, examName from examidd where StationCN = %s order by ID"

    # 执行SQL查询并获取结果
    rows = execute_sql(cur, sql, (st.session_state[K.StationCN],))

    # 遍历查询结果，将考试名称添加到搜索选项列表中
    for row in rows:
        searchOption.append(row[1])

    # 显示考试名称选择框
    searchExamName = st.selectbox("请选择考试场次", searchOption, index=None)

    # 显示查询类型选择框
    options = st.multiselect("查询类型", ["通过", "未通过"], default=["通过", "未通过"])

    # 如果选择了考试场次
    if searchExamName:
        # 显示导出按钮
        searchButton = st.button("导出为Excel文件", type="primary")

        # 如果点击了导出按钮且选择了考试场次
        if searchButton and searchExamName:
            updateKeyAction(f"导出考试成绩({searchExamName})")
            # 如果选择了查询类型
            if options:
                # 构造SQL查询语句
                sql = "SELECT ID, userName, userCName, examScore, examDate, examPass from examresult where examName = %s and ("

                # 遍历查询类型，构造SQL查询条件
                for each in options:
                    if each == "通过":
                        sql = sql + " examPass = 1 or "
                    elif each == "未通过":
                        sql = sql + " examPass = 0 or "

                # 去除SQL语句末尾的“ or ”
                if sql.endswith(" or "):
                    sql = sql[:-4] + ") order by ID"

                # 执行SQL查询并获取结果
                rows = execute_sql(cur, sql, (searchExamName,))

                # 构造输出文件名
                ensure_dir(EXAM_RESULT)
                outputFile = f"{EXAM_RESULT}/{searchExamName}_{time.strftime('%Y%m%d%H%M%S', time.localtime(int(time.time())))}.xlsx"

                # 如果文件已存在，则删除
                if os.path.exists(outputFile):
                    os.remove(outputFile)

                # 创建Excel工作簿和工作表
                workbook = Workbook(outputFile)
                worksheet = workbook.add_worksheet(f"{searchExamName}考试成绩")

                # 设置表头
                title = ["ID", "编码", "姓名", "成绩", "考试时间", "考试结果"]
                for index, value in enumerate(title):
                    worksheet.write(0, index, value)

                # 设置行计数器
                k = 1

                # 遍历查询结果，写入Excel表格
                for i, row in enumerate(rows):
                    for j, value in enumerate(row):
                        if j == 0:
                            value = k
                        elif j == 4:
                            value = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(int(value)))
                        elif j == 5:
                            value = "通过" if value == 1 else "未通过"
                        worksheet.write(i + 1, j, value)
                    k = k + 1

                # 关闭工作簿
                workbook.close()

                # 如果文件存在
                if os.path.exists(outputFile):
                    # 读取文件内容
                    with open(outputFile, "rb") as file:
                        content = file.read()
                    file.close()

                    # 显示下载按钮
                    buttonDL = st.download_button("点击下载", content, file_name=f"考试成绩_{outputFile[outputFile.rfind('/') + 1:]}", icon=":material/download:", type="secondary")

                    # 显示成功消息
                    st.success(f":green[[{searchExamName}]] :gray[考试成绩成功导出至程序目录下] :orange[{outputFile[2:]}]")

                    # 如果点击了下载按钮
                    if buttonDL:
                        st.toast("文件已下载至你的默认目录")
                        updateKeyAction("导出考试成绩")
                else:
                    # 显示错误消息
                    st.error(f":red[[{searchExamName}]] 考试成绩导出失败")


def add_page_number(paragraph):
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER

    run = paragraph.add_run()

    # 插入 "第 "
    run.add_text("第 ")
    # 插入 PAGE 字段
    _new_page_field(run, "PAGE")
    run.add_text(" 页 / 共 ")
    # 插入 NUMPAGES 字段
    _new_page_field(run, "NUMPAGES")
    run.add_text(" 页")


def _new_page_field(run, field_code):
    """
    插入 PAGE 或 NUMPAGES 字段到指定 run 中
    :param run: 要插入的 run 对象
    :param field_code: 'PAGE' 或 'NUMPAGES'
    """
    # 创建 fldSimple 元素
    fld_elm = OxmlElement('w:fldSimple')
    # 设置属性
    fld_elm.set(qn('w:instr'), f'{field_code} \\* MERGEFORMAT')
    # 添加到 run
    run._r.append(fld_elm)


def questoWord():
    conn, cur = session()
    allType, stationCName, chapterNamePack, outChapterName = [], [], [], []
    st.subheader("题库导出", divider="blue")
    sql = f"SELECT paramName, param from setup_{st.session_state[K.StationCN]} where paramType = 'questype'"
    rows = execute_sql(cur, sql)
    for row in rows:
        allType.append(row[0])
    quesTable = st.selectbox("请选择功能类型", ("站室题库", "公共题库", "试卷", "错题集", "关注题集"), index=None)
    quesType = st.multiselect("题型", allType, default=allType)
    stationCN, headerExamName = "全站", ""
    if quesTable == "站室题库" or quesTable == "错题集" or quesTable == "关注题集":
        stationCName = getStationCNALL(flagALL=True)
        currentStation = st.session_state[K.StationCN]
        defaultIndex = stationCName.index(currentStation) if currentStation in stationCName else 0
        stationCN = st.selectbox("站室", stationCName, index=defaultIndex)
    elif quesTable == "试卷":
        headerExamName = st.text_input("请设置试卷名称", max_chars=20, help="文件抬头显示的试卷名称, 不填则使用默认名称")
        if K.examFinalTable in st.session_state:
            stationCN = st.session_state[K.StationCN]
        else:
            st.info("请先生成题库")
            quesTable = ""
    if stationCN != "全站" and quesTable == "站室题库":
        sql = ("SELECT chapterName from questionaff where StationCN = %s and chapterName <> '公共题库' "
               "and chapterName <> '错题集' and chapterName <> '关注题集' order by ID")
        rows = execute_sql(cur, sql, (stationCN,))
        for row in rows:
            chapterNamePack.append(row[0])
        outChapterName = st.multiselect("章节", chapterNamePack, default=chapterNamePack)
    st.toggle("复核模式", value=False, key="sac_recheck")
    if st.session_state[K.sac_recheck]:
        st.toggle("附加答题解析", value=False, key="sac_Analysis")
    else:
        if K.sac_Analysis not in st.session_state:
            st.session_state[K.sac_Analysis] = False
    if quesTable and quesType:
        buttonSubmit = st.button("导出为Word文件", type="primary")
        if buttonSubmit:
            updateKeyAction(f"导出题库/试卷为Word({quesTable})")
            if quesTable == "站室题库":
                tablename = "questions"
            elif quesTable == "公共题库":
                tablename = "commquestions"
            elif quesTable == "试卷":
                tablename = st.session_state[K.examFinalTable]
            elif quesTable == "错题集":
                tablename = "morepractise"
            elif quesTable == "关注题集":
                tablename = "favques"
            else:
                tablename = ""
            headerFS = getParam("抬头字体大小", st.session_state[K.StationCN])
            titleFS = getParam("题型字体大小", st.session_state[K.StationCN])
            quesFS = getParam("题目字体大小", st.session_state[K.StationCN])
            optionFS = getParam("选项字体大小", st.session_state[K.StationCN])
            answerFS = getParam("复核信息字体大小", st.session_state[K.StationCN])
            quesDOC = Document()
            quesDOC.styles["Normal"].font.name = "Microsoft YaHei"
            quesDOC.styles["Normal"]._element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
            option, radioOption = ["A", "B", "C", "D", "E", "F", "G", "H"], ["正确", "错误"]
            blank = f"({' ' * 20})"
            pHeader = quesDOC.add_paragraph()
            pHeader.alignment = WD_ALIGN_PARAGRAPH.CENTER
            textHeader = pHeader.add_run(f"{st.session_state[K.StationCN]} {headerExamName} {quesTable}", 0)
            textHeader.font.size = Pt(headerFS)
            textHeader.font.bold = True
            textHeader.font.color.rgb = RGBColor(40, 106, 205)
            if quesTable == "试卷" and not st.session_state[K.sac_recheck] and not st.session_state[K.sac_Analysis]:
                pScore = quesDOC.add_paragraph()
                pScore.alignment = WD_ALIGN_PARAGRAPH.CENTER
                textScore = pScore.add_run("姓名:  _________                       分数:  _________", 0)
                textScore.font.size = Pt(optionFS)
                textScore.font.bold = True
            for each in quesType:
                params = [each]
                if stationCN == "全站" or quesTable == "试卷":
                    sql = f"SELECT Question, qOption, qAnswer, qType, ID, SourceType, qAnalysis from {tablename} where qType = %s order by ID"
                else:
                    if quesTable != "站室题库" and quesTable != "公共题库":
                        sql = f"SELECT Question, qOption, qAnswer, qType, ID, SourceType, qAnalysis from {tablename} where qType = %s and StationCN = %s order by ID"
                        params.append(stationCN)
                    elif quesTable == "站室题库":
                        if outChapterName:
                            placeholders = " or ".join(["chapterName = %s"] * len(outChapterName))
                            sql = (f"SELECT Question, qOption, qAnswer, qType, ID, SourceType, qAnalysis from {tablename} "
                                   f"where qType = %s and StationCN = %s and ({placeholders}) order by chapterName, ID")
                            params.extend([stationCN, *outChapterName])
                        else:
                            sql = f"SELECT Question, qOption, qAnswer, qType, ID, SourceType, qAnalysis from {tablename} where qType = %s and StationCN = %s order by chapterName, ID"
                            params.append(stationCN)
                rows = execute_sql(cur, sql, tuple(params))
                i = 1
                if rows:
                    pTitle = quesDOC.add_paragraph()
                    textTitle = pTitle.add_run(f"{each}", 0)
                    textTitle.font.size = Pt(titleFS)
                    textTitle.bold = True
                    for row in rows:
                        tmp, answer, qa, aa = "", "", [], []
                        pQues = quesDOC.add_paragraph()
                        if each == "填空题":
                            textQues = pQues.add_run(f"第{i}题   {row[0].replace('()', blank).replace('（）', blank)}", 0)
                        else:
                            textQues = pQues.add_run(f"第{i}题   {row[0]}   ({' ' * 8})", 0)
                        textQues.font.size = Pt(quesFS)
                        aa = row[2].replace("；", ";").split(";")
                        pOption = None
                        if each != "填空题" and each != "判断题":
                            pOption = quesDOC.add_paragraph()
                        if each == "单选题" or each == "多选题":
                            qa = row[1].replace("；", ";").split(";")
                            for each2 in qa:
                                tmp = tmp + f"{option[qa.index(each2)]}. {each2}{' ' * 8}"
                            textOption = pOption.add_run(tmp)
                            textOption.font.size = Pt(optionFS)
                        if st.session_state[K.sac_recheck]:
                            if each == "单选题" or each == "多选题":
                                for each3 in aa:
                                    answer = answer + f"{option[int(each3)]}" + ", "
                            elif each == "判断题":
                                answer = radioOption[int(aa[0]) ^ 1]
                            elif each == "填空题":
                                for index, value in enumerate(aa):
                                    answer = answer + f"{chr(49 + index)}.  [{value}]" + " "
                            if answer.endswith(", "):
                                answer = answer[:-2]
                            elif answer.endswith(" "):
                                answer = answer[:-1]
                            pAnswer = quesDOC.add_paragraph()
                            textAnswer = pAnswer.add_run(f"复核模式 ID: {row[4]} 正确答案: {answer}")
                            textAnswer.font.size = Pt(answerFS)
                            textAnswer.font.bold = True
                            textAnswer.font.color.rgb = RGBColor(155, 17, 30)
                            if stationCN != "全站":
                                sql = "SELECT chapterName from questions where Question = %s"
                                chapterParams = (row[0],)
                            else:
                                sql = "SELECT chapterName from questions where Question = %s and StationCN = %s"
                                chapterParams = (row[0], stationCN)
                            tempTable = execute_sql(cur, sql, chapterParams)
                            if tempTable:
                                fhQT = tempTable[0][0]
                            else:
                                sql = "SELECT ID from commquestions where Question = %s"
                                if execute_sql(cur, sql, (row[0],)):
                                    fhQT = "公共题库"
                                else:
                                    fhQT = "未知"
                            pSource = quesDOC.add_paragraph()
                            if not row[5].startswith("AI-LLM"):
                                textSource = pSource.add_run(f"试题来源: [{stationCN}] 章节名称: [{fhQT}] 试题生成类别: [{row[5]}]")
                            else:
                                textSource = pSource.add_run(f"请特别注意 试题来源: [{stationCN}] 章节名称: [{fhQT}] 试题生成类别: [{row[5]}]")
                            textSource.font.bold = True
                            textSource.font.size = Pt(answerFS)
                            if row[5].startswith("AI-LLM"):
                                textSource.font.color.rgb = RGBColor(155, 17, 30)
                                textSource.font.underline = True
                            if st.session_state[K.sac_Analysis] and row[6] != "":
                                pAnalysis = quesDOC.add_paragraph()
                                if not row[5].startswith("AI-LLM"):
                                    textAnalysis = pAnalysis.add_run(f"人工解析: [{row[6].replace(':red', '').replace('[', '').replace(']', '').replace('**', '')}]")
                                else:
                                    textAnalysis = pAnalysis.add_run(f"请特别注意 A.I.解析: [{row[6].replace('**', '')}]")
                                textAnalysis.font.bold = True
                                textAnalysis.font.size = Pt(answerFS)
                                textAnalysis.font.color.rgb = RGBColor(79, 66, 181)
                        i += 1
            # 加入页码
            footer = quesDOC.sections[0].footer
            paragraph = footer.paragraphs[0] if footer.paragraphs else footer.add_paragraph()
            add_page_number(paragraph)
            header = quesDOC.sections[0].header.paragraphs[0]
            header.text = f"{stationCN}\t\t{quesTable}"
            header.style = quesDOC.styles["Header"]
            if headerExamName != "":
                if st.session_state[K.sac_recheck]:
                    outputFile = f"{QUES_DOC}/{stationCN}-{headerExamName}-{quesTable}-带审核信息_{time.strftime('%Y%m%d%H%M%S', time.localtime(int(time.time())))}.docx"
                else:
                    outputFile = f"{QUES_DOC}/{stationCN}-{headerExamName}-{quesTable}_{time.strftime('%Y%m%d%H%M%S', time.localtime(int(time.time())))}.docx"
            else:
                if st.session_state[K.sac_recheck]:
                    outputFile = f"{QUES_DOC}/{stationCN}-{quesTable}-带审核信息_{time.strftime('%Y%m%d%H%M%S', time.localtime(int(time.time())))}.docx"
                else:
                    outputFile = f"{QUES_DOC}/{stationCN}-{quesTable}_{time.strftime('%Y%m%d%H%M%S', time.localtime(int(time.time())))}.docx"
            ensure_dir(QUES_DOC)
            if os.path.exists(outputFile):
                os.remove(outputFile)
            quesDOC.save(outputFile)
            if os.path.exists(outputFile):
                if os.path.exists(outputFile):
                    with open(outputFile, "rb") as file:
                        content = file.read()
                    file.close()
                    buttonDL = st.download_button("点击下载", content, file_name=outputFile[outputFile.rfind("/") + 1:], icon=":material/download:", type="secondary")
                    st.success(f":green[[{quesTable}]] :gray[题库成功导出至程序目录下] :orange[{outputFile[2:]}]")
                    if buttonDL:
                        st.toast("文件已下载至你的默认目录")
            else:
                st.error(f":red[[{quesTable}]] 题库导出失败")


def _safeDocName(name):
    return re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", str(name or "")).strip() or "未命名"


def examPaperToWord():
    """导出考试场次共享试卷（exam_paper_{场次ID}），与题库导出相互独立。"""
    _, cur = session()
    st.subheader("考试场次试卷导出", divider="blue")
    stationCN = st.session_state[K.StationCN]
    sessions = execute_sql(
        cur,
        "SELECT ID, examName, startDate, validDate from examidd where StationCN = %s order by validDate, ID",
        (stationCN,),
    )
    if not sessions:
        st.info("当前站室暂无考试场次，请先在「管理 → 生成试卷」中新建考试场次")
        return
    sessionMap = {row[0]: row for row in sessions}
    examID = st.selectbox(
        "请选择考试场次",
        options=list(sessionMap.keys()),
        index=None,
        format_func=lambda eid: (
            f"{sessionMap[eid][1]}（开始：{formatExamDate(sessionMap[eid][2])}，截止：{formatExamDate(sessionMap[eid][3])}）"
        ),
        key="exam_paper_export_session",
    )
    if not examID:
        return
    examName = sessionMap[examID][1]
    templateTable = examPaperTableName(examID)
    if not tableExists(templateTable):
        st.info(f"场次「{examName}」尚未生成共享试卷，请先在「管理 → 生成试卷」中生成")
        return
    sql = f"SELECT paramName from setup_{stationCN} where paramType = 'questype' order by ID"
    allType = [row[0] for row in execute_sql(cur, sql)]
    quesType = st.multiselect("题型", allType, default=allType, key="exam_paper_export_types")
    showAnswer = st.toggle("附加答案与解析", value=False, key="exam_paper_export_answer")
    if not quesType:
        return
    if not st.button("导出为Word文件", type="primary", key="exam_paper_export_btn"):
        return
    updateKeyAction(f"导出考试场次试卷({examName})")
    headerFS = getParam("抬头字体大小", stationCN)
    titleFS = getParam("题型字体大小", stationCN)
    quesFS = getParam("题目字体大小", stationCN)
    optionFS = getParam("选项字体大小", stationCN)
    answerFS = getParam("复核信息字体大小", stationCN)
    quesDOC = Document()
    quesDOC.styles["Normal"].font.name = "Microsoft YaHei"
    quesDOC.styles["Normal"]._element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
    option, radioOption = ["A", "B", "C", "D", "E", "F", "G", "H"], ["正确", "错误"]
    blank = f"({' ' * 20})"
    pHeader = quesDOC.add_paragraph()
    pHeader.alignment = WD_ALIGN_PARAGRAPH.CENTER
    textHeader = pHeader.add_run(f"{stationCN} {examName} 试卷", 0)
    textHeader.font.size = Pt(headerFS)
    textHeader.font.bold = True
    textHeader.font.color.rgb = RGBColor(40, 106, 205)
    pScore = quesDOC.add_paragraph()
    pScore.alignment = WD_ALIGN_PARAGRAPH.CENTER
    textScore = pScore.add_run("姓名:  _________                       分数:  _________", 0)
    textScore.font.size = Pt(optionFS)
    textScore.font.bold = True
    quotedTemplate = quote_identifier(templateTable)
    for each in quesType:
        rows = execute_sql(
            cur,
            f"SELECT Question, qOption, qAnswer, qType, ID, SourceType, qAnalysis from {quotedTemplate} "
            "where qType = %s order by ID",
            (each,),
        )
        if not rows:
            continue
        pTitle = quesDOC.add_paragraph()
        textTitle = pTitle.add_run(f"{each}", 0)
        textTitle.font.size = Pt(titleFS)
        textTitle.bold = True
        i = 1
        for row in rows:
            question = row[0] or ""
            qOption = row[1] or ""
            qAnswer = row[2] or ""
            qAnalysis = row[6] or ""
            pQues = quesDOC.add_paragraph()
            if each == "填空题":
                textQues = pQues.add_run(f"第{i}题   {question.replace('()', blank).replace('（）', blank)}", 0)
            else:
                textQues = pQues.add_run(f"第{i}题   {question}   ({' ' * 8})", 0)
            textQues.font.size = Pt(quesFS)
            aa = qAnswer.replace("；", ";").split(";")
            if each == "单选题" or each == "多选题":
                pOption = quesDOC.add_paragraph()
                qa = qOption.replace("；", ";").split(";")
                tmp = ""
                for each2 in qa:
                    tmp = tmp + f"{option[qa.index(each2)]}. {each2}{' ' * 8}"
                textOption = pOption.add_run(tmp)
                textOption.font.size = Pt(optionFS)
            if showAnswer:
                answer = ""
                try:
                    if each == "单选题" or each == "多选题":
                        for each3 in aa:
                            answer = answer + f"{option[int(each3)]}" + ", "
                    elif each == "判断题":
                        answer = radioOption[int(aa[0]) ^ 1]
                    elif each == "填空题":
                        for index, value in enumerate(aa):
                            answer = answer + f"{chr(49 + index)}.  [{value}]" + " "
                except (ValueError, IndexError):
                    answer = qAnswer
                if answer.endswith(", "):
                    answer = answer[:-2]
                elif answer.endswith(" "):
                    answer = answer[:-1]
                pAnswer = quesDOC.add_paragraph()
                textAnswer = pAnswer.add_run(f"正确答案: {answer}")
                textAnswer.font.size = Pt(answerFS)
                textAnswer.font.bold = True
                textAnswer.font.color.rgb = RGBColor(155, 17, 30)
                if qAnalysis:
                    pAnalysis = quesDOC.add_paragraph()
                    textAnalysis = pAnalysis.add_run(f"解析: [{qAnalysis.replace('**', '')}]")
                    textAnalysis.font.bold = True
                    textAnalysis.font.size = Pt(answerFS)
                    textAnalysis.font.color.rgb = RGBColor(79, 66, 181)
            i += 1
    footer = quesDOC.sections[0].footer
    paragraph = footer.paragraphs[0] if footer.paragraphs else footer.add_paragraph()
    add_page_number(paragraph)
    header = quesDOC.sections[0].header.paragraphs[0]
    header.text = f"{stationCN}\t\t{examName}"
    header.style = quesDOC.styles["Header"]
    ensure_dir(QUES_DOC)
    stamp = time.strftime("%Y%m%d%H%M%S", time.localtime(int(time.time())))
    suffix = "-带答案" if showAnswer else ""
    outputFile = (
        f"{QUES_DOC}/{_safeDocName(stationCN)}-{_safeDocName(examName)}-考试试卷{suffix}_{stamp}.docx"
    )
    if os.path.exists(outputFile):
        os.remove(outputFile)
    quesDOC.save(outputFile)
    if os.path.exists(outputFile):
        with open(outputFile, "rb") as file:
            content = file.read()
        buttonDL = st.download_button(
            "点击下载", content, file_name=outputFile[outputFile.rfind("/") + 1:],
            icon=":material/download:", type="secondary", key="exam_paper_export_download",
        )
        st.success(f":green[[{examName}]] :gray[考试试卷成功导出至程序目录下] :orange[{outputFile[2:]}]")
        if buttonDL:
            st.toast("文件已下载至你的默认目录")
    else:
        st.error(f":red[[{examName}]] 考试试卷导出失败")
