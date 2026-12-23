# -*- coding: utf-8 -*-
"""题库录入、AI 出题与试题审核。"""
import os
import re
import tempfile

import streamlit as st
import streamlit_antd_components as sac
from docx import Document

import regFunc
from app.audit import updateKeyAction
from app.db import session
from app.paths import QUES_REFER
from app.services.ai_judge import (
    editable_analysis_text,
    finalize_analysis_for_review,
    get_question_analysis,
    save_manual_analysis,
)
from app.services.ai_mode import is_local_mode
from app.services.auto_audit import scan_and_approve
from app.services.qwen_bailian import (
    ask_qwen_rag,
    build_prompt,
    station_has_qwen_rag,
)
from app.state import K
from app.ui.rag_settings import get_practice_weights
from app.ui.settings import (
    dbinput,
    delExamTable,
    delStaticExamTable,
    delUserUploadFiles,
)
from commFunc import (
    deepseek_AI_GenerQues,
    execute_sql,
    execute_sql_and_commit,
    hy4_AI_GenerQues,
    quote_identifier,
    tongyi_AI_GenerQues,
    updateActionUser,
)
from commModules import (
    ClearTables,
    answer_to_letters,
    clearModifyQues,
    fib_blank_count,
    letters_to_answer,
    normalize_fib_question,
    validate_edited_question,
)


def dbfunc():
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
    conn, cur = session()
    doc = Document(f"{QUES_REFER}/2023年特种设备作业安全管理人员证考试题库(通用版).docx")
    chapter = "特种设备安全管理员"
    option_rule = re.compile("\\w+、")
    ques, qAnswer, temp2, generQuesCount, qType = "", "", "", 0, ""
    st.spinner("正在导入Word文件...")
    for paragraph in doc.paragraphs[:]:
        line = paragraph.text.replace('\n', '').replace('\r', '').replace("（", "(").replace("）", ")").strip()
        if line:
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
                temp2 = temp2 + line[2:] + ";"
            elif line.find("正确答案：") != -1:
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


def _norm_chapter_label(text):
    """章节/文件名规范化：去扩展名、版本号、修订字样与标点空格。"""
    s = str(text or "").strip()
    s = re.sub(r"\.docx?$", "", s, flags=re.I)
    s = re.sub(r"[（(]\s*\d+\s*[）)]", "", s)
    s = re.sub(r"v\d+(?:\.\d+)*", "", s, flags=re.I)
    s = re.sub(r"修订版|最终版|定稿|第\d+版", "", s)
    s = re.sub(r"[\s_\-—·、,，。:：]+", "", s)
    return s.lower()


def _rough_chapter_match(name, chapter):
    """Word 文件名与目标章节的大致匹配（非逐字）：包含 / 短串覆盖率 / bigram Jaccard。"""
    a, b = _norm_chapter_label(name), _norm_chapter_label(chapter)
    if not a or not b:
        return True
    if a in b or b in a:
        return True
    ba = {a[i:i + 2] for i in range(len(a) - 1)} or {a}
    bb = {b[i:i + 2] for i in range(len(b) - 1)} or {b}
    # 短串（如"倒油规程"）的 bigram 大部分落在长串里即视为大致一致
    short, long = (ba, bb) if len(a) <= len(b) else (bb, ba)
    if len(short & long) / len(short) >= 0.65:
        return True
    return len(ba & bb) / len(ba | bb) >= 0.45


def AIGenerQues():
    if is_local_mode():
        st.info("当前为本地模式，A.I. 出题已停用（本地模型不适合生成考题）。请到「知识库检索设置」切换回在线模式后再出题。")
        return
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
        defaultStationCN = st.session_state[K.StationCN]
        defaultIndex = StationCNPack.index(defaultStationCN) if defaultStationCN in StationCNPack else 0
        chosenStationCN = st.selectbox("请选择要导入的站室", options=StationCNPack, index=defaultIndex)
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
                # 上传到系统临时目录，解析后即删，不落项目目录
                suffix = os.path.splitext(uploaded.name)[1] or ".docx"
                fd, wordPath = tempfile.mkstemp(prefix="ai_ques_", suffix=suffix)
                with os.fdopen(fd, "wb") as f:
                    f.write(uploaded.getvalue())
                try:
                    wordText = regFunc.extract_docx_text(wordPath)
                except Exception as e:
                    st.error(f"Word解析失败: {e}")
                    wordText = ""
                finally:
                    if os.path.exists(wordPath):
                        os.remove(wordPath)
                st.session_state[K.ai_word_text] = wordText
                st.session_state[K.ai_word_chunks] = regFunc.split_text(wordText)
                st.session_state[K.ai_word_signature] = signature
            wordText = st.session_state[K.ai_word_text]
            chunks = st.session_state[K.ai_word_chunks]
            st.caption(f"提取正文 {len(wordText)} 字")
            st.caption(f"分为 {len(chunks)} 片处理")
    # 模型选项从当前站室 setup_* 表读取，显示名 = paramName 去掉"大模型"
    setupTable = quote_identifier(f"setup_{st.session_state[K.StationCN]}")
    modelRows = execute_sql(cur,
        f"SELECT paramName FROM {setupTable} WHERE paramType='others' AND paramName LIKE '%大模型' ORDER BY ID") or []
    aiModelLabels = [str(r[0]).replace("大模型", "") for r in modelRows]
    if not aiModelLabels:
        aiModelLabels = ["Qwen", "DeepSeek", "Hy4-Flash"]
    if st.session_state.get("ai_gener_model") == "通义千问":
        st.session_state["ai_gener_model"] = "Qwen" if "Qwen" in aiModelLabels else aiModelLabels[0]
    AIModelNamePack = [st.selectbox(
        "AI模型",
        aiModelLabels,
        key="ai_gener_model",
    )]
    quesTypePack = st.multiselect(
        "请选择要生成的题型",
        dynaQuesType,
        ["单选题", "多选题", "判断题"],
    )
    if refSource == "上传Word文档":
        quesCount = st.number_input("请输入要生成的题目数量", min_value=1, max_value=100, value=20, step=1, key="ai_ques_count_word")
    else:
        quesCount = st.number_input("请输入要生成的题目数量", min_value=1, max_value=20, value=10, step=1, key="ai_ques_count_text")
    if table is not None and chunks and AIModelNamePack != [] and quesTypePack != []:
        # 二次确认状态机：Word 文件名与目标章节不一致时先确认，避免传错文件
        confirm = st.session_state.get(K.ai_gener_confirm)
        skipMatch = bool(confirm and confirm.get("approved"))
        if skipMatch:
            st.session_state.pop(K.ai_gener_confirm, None)
            buttonGener = True
        else:
            buttonGener = st.button("生成试题")

        if confirm and not confirm.get("approved"):
            with st.container(border=True):
                st.warning(
                    f"上传的 Word 文件「{confirm.get('word', '')}」与目标章节"
                    f"「{confirm.get('chapter', '')}」差异较大，可能上传错了文件。是否仍要生成试题？"
                )
                cYes, cNo = st.columns(2)
                if cYes.button("确认继续生成", type="primary", key="ai_gener_confirm_yes"):
                    st.session_state[K.ai_gener_confirm] = {"approved": True}
                    st.rerun()
                if cNo.button("取消", key="ai_gener_confirm_no"):
                    st.session_state.pop(K.ai_gener_confirm, None)
                    st.rerun()
            return

        if buttonGener:
            # 上传 Word 时，用文件名与目标章节（新章节或已选章节）做大致匹配
            targetChapter = textChapter or chapter or ""
            wordName = uploaded.name if (refSource == "上传Word文档" and uploaded is not None) else ""
            if not skipMatch and wordName and targetChapter and not _rough_chapter_match(wordName, targetChapter):
                st.session_state[K.ai_gener_confirm] = {"word": wordName, "chapter": targetChapter}
                st.rerun()
            if chapter is None and textChapter != "":
                sql = "SELECT ID from questionaff where chapterName = %s and StationCN = %s"
                if not execute_sql(cur, sql, (textChapter, chosenStationCN)):
                    sql = ("INSERT INTO questionaff(chapterName, StationCN, chapterRatio, examChapterRatio) "
                           "VALUES (%s, %s, 5, 5)")
                    execute_sql_and_commit(conn, cur, sql, (textChapter, chosenStationCN))
                    st.toast(f"新的章节: :red[{textChapter}]添加完毕")
                chapter = textChapter
            if chapter is not None and table == "站室题库" or table == "公共题库":
                generQuesCount, generQuesCountPack = 0, []
                infoArea = st.empty()
                for quesType in quesTypePack:
                    gqc = 0
                    for AIModelName in AIModelNamePack:
                        with infoArea.container(border=True):
                            st.info(f"正在使用 :red[{AIModelName}] 进行:blue[{quesType}] 试题生成, 请稍等...")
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
                                if AIModelName == "DeepSeek":
                                    raw = deepseek_AI_GenerQues(chunk, quesType, batch)
                                elif AIModelName == "Qwen":
                                    raw = tongyi_AI_GenerQues(chunk, quesType, batch)
                                elif AIModelName == "Hy4-Flash":
                                    raw = hy4_AI_GenerQues(chunk, quesType, batch)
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
                                                if AIModelName == "Qwen" and len(Option) == 1:
                                                    qOption = qOption[:-1]
                                                    qOption = qOption.replace("  ", ";")
                                                    revDisplayOption = str(displayOption)
                                                    revDisplayOption = revDisplayOption.replace("A. ", "\n\nA. ").replace("B. ", "\nB. ").replace("C. ", "\nC. ").replace("D. ", "\nD. ").replace("E. ", "\nE. ").replace("F. ", "\nF. ").replace("G. ", "\nG. ").replace("H. ", "\nH. ")
                                                    displayOption = revDisplayOption
                                                qOption = qOption.replace("；", ";")
                                                if qOption.endswith(";"):
                                                    qOption = qOption[:-1]
                                                b4 = each.find("试题解析")
                                                if b4 != -1:
                                                    qAnswer = each[b3 + 5:b4].replace("\n", "").replace("*", "").strip()
                                                    qAnalysis = each[b4 + 5:].replace("\n", "").replace("*", "").strip()
                                                    if quesType == "单选题":
                                                        m = re.search(r"[A-Ha-h]", qAnswer)
                                                        qAnswer = ord(m.group(0).upper()) - 65 if m else -1
                                                        if qAnswer < 0 or qAnswer > 7:
                                                            flagSuccess = False
                                                    elif quesType == "多选题":
                                                        letters = sorted(set(c.upper() for c in re.findall(r"[A-Ha-h]", qAnswer)))
                                                        if not letters:
                                                            flagSuccess = False
                                                        else:
                                                            qAnswer = ";".join(str(ord(c) - 65) for c in letters)
                                        elif quesType == "判断题":
                                            if each[c1 + 5:c2].find("正确") != -1 or each[c1 + 5:c2].find("A") != -1:
                                                qAnswer = "1"
                                            else:
                                                qAnswer = "0"
                                            displayOption = "A. 正确\nB. 错误\n"
                                            qAnalysis = each[c2 + 5:].replace("\n", "").replace("*", "").strip()
                                        elif quesType == "填空题":
                                            displayOption = ""
                                            qAnswer = each[c1 + 5:c2].replace("\n", "").replace("*", "").replace("无选项", "").replace("；", ";").replace("，", ";").replace("。", "").replace("、", ";").strip()
                                            if qAnswer.startswith(":"):
                                                qAnswer = qAnswer[1:]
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
                                    if quesType == "填空题":
                                        quesHeader = quesHeader.replace("选项未给出，需要学生在横线上填写正确答案。", "").replace("选项:", "")
                                        quesHeader = normalize_fib_question(quesHeader)
                                if qAnswer != "" and quesHeader != "" and len(str(qAnswer)) < 200 and len(quesHeader) < 200 and flagSuccess:
                                    if table == "公共题库":
                                        sql = "SELECT ID from commquestions where Question = %s and qType = %s"
                                        if not execute_sql(cur, sql, (quesHeader, quesType)):
                                            sql = "INSERT INTO commquestions(Question, qOption, qAnswer, qType, qAnalysis, SourceType) VALUES(%s, %s, %s, %s, %s, %s)"
                                            params = (quesHeader, qOption, qAnswer, quesType, qAnalysis, f"AI-LLM-{AIModelName}")
                                            execute_sql_and_commit(conn, cur, sql, params)
                                            generQuesCount += 1
                                            gqc += 1
                                    elif table == "站室题库":
                                        sql = "SELECT ID from questions where Question = %s and qType = %s and StationCN = %s and chapterName = %s"
                                        if not execute_sql(cur, sql, (quesHeader, quesType, chosenStationCN, chapter)):
                                            sql = "INSERT INTO questions(Question, qOption, qAnswer, qType, qAnalysis, StationCN, chapterName, SourceType) VALUES(%s, %s, %s, %s, %s, %s, %s, %s)"
                                            params = (quesHeader, qOption, qAnswer, quesType, qAnalysis, chosenStationCN, chapter, f"AI-LLM-{AIModelName}")
                                            execute_sql_and_commit(conn, cur, sql, params)
                                            generQuesCount += 1
                                            gqc += 1
                    generQuesCountPack.append(gqc)
                infoArea.empty()
                if generQuesCount > 0:
                    tempInfo = f"试题生成完毕, 总计生成试题{generQuesCount}道, 其中"
                    for index, value in enumerate(quesTypePack):
                        tempInfo = tempInfo + f"{value}: {generQuesCountPack[index]}道, "
                    st.success(tempInfo[:-2])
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


def _ensure_question_manual_verified_column(conn, cur):
    """题库表幂等升级：questions / commquestions 增加人工审核确认标记列。"""
    for table in ("questions", "commquestions"):
        row = execute_sql(cur,
            "SELECT COUNT(*) FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s AND COLUMN_NAME='manualVerified'",
            (table,))
        if not row or not row[0][0]:
            execute_sql_and_commit(conn, cur,
                f"ALTER TABLE {table} ADD COLUMN manualVerified TINYINT(1) NOT NULL "
                "DEFAULT 0 COMMENT '是否人工审核: 0=自动审核放行, 1=人工审核确认'")
            execute_sql_and_commit(conn, cur,
                f"UPDATE {table} SET manualVerified=1 WHERE auditStatus='已审核'")


def _ensure_question_doubt_column(conn, cur):
    """题库表幂等升级：questions / commquestions 增加 AI 盲测存疑标记列。"""
    for table in ("questions", "commquestions"):
        row = execute_sql(cur,
            "SELECT COUNT(*) FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s AND COLUMN_NAME='doubtFlag'",
            (table,))
        if not row or not row[0][0]:
            execute_sql_and_commit(conn, cur,
                f"ALTER TABLE {table} ADD COLUMN doubtFlag TINYINT(1) NOT NULL "
                "DEFAULT 0 COMMENT 'AI盲测存疑标记'")
        idx = execute_sql(cur,
            "SELECT COUNT(*) FROM information_schema.STATISTICS "
            "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s AND INDEX_NAME='idx_doubtFlag'",
            (table,))
        if not idx or not idx[0][0]:
            execute_sql_and_commit(conn, cur,
                f"ALTER TABLE {table} ADD KEY idx_doubtFlag (doubtFlag)")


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
        st.session_state[key] = {"table": "questions", "chapter": "", "index": 0}


def _advance_ques_review(remaining):
    state = st.session_state[K.ques_review]
    if state["index"] >= remaining:
        state["index"] = max(0, remaining - 1)


def _auto_audit_panel(conn, cur, station):
    """自动审核工具区：扫描当前站室 AI 出题的未审核题，高置信者直接入库。"""
    with st.container(border=True):
        st.markdown("###### :material/smart_toy: 自动审核（高置信题目直接放行）")
        st.caption(
            "扫描当前站室所有 A.I. 出题的未审核题，命中 Top2（判断题另需题干关键词覆盖≥0.5）"
            "即自动设为已审核，并清空 A.I. 解析；这些题标记为 manualVerified=0，便于今后人工复核。"
        )
        rows = execute_sql(cur,
            "SELECT ID, Question, qOption, qAnswer, qType, qAnalysis FROM questions "
            "WHERE auditStatus='未审核' AND StationCN=%s AND SourceType LIKE 'AI-LLM-%%' ORDER BY ID",
            (station,))
        if not rows:
            st.info(f"当前站室 [{station}] 没有待自动审核的 A.I. 出题")
            return
        st.caption(f"待扫描：{len(rows)} 道 A.I. 出题（预计约 {len(rows)*4//60} 分钟）")
        if st.button("开始自动审核", type="primary", key="auto_audit_start"):
            weights = get_practice_weights(station)
            def approve(qid):
                execute_sql_and_commit(conn, cur,
                    "UPDATE questions SET auditStatus='已审核', qAnalysis='' WHERE ID=%s", (qid,))
            progress = st.progress(0.0, text="准备扫描...")
            status = st.status("自动审核进行中", expanded=True)
            approved = 0
            failed = []
            for ev in scan_and_approve(rows, weights, approve):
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
                    details = ev["details"]
                    failed = [d for d in details if not d["passed"]]
            progress.progress(1.0, text=f"扫描完成：{ev['total']} 题")
            status.update(label=f"自动审核完成：入库 {approved} 道，未通过 {len(failed)} 道",
                          state="complete")
            st.success(f"自动审核完成：扫描 {ev['total']} 道，入库 {approved} 道（manualVerified=0），未通过 {len(failed)} 道")
            if failed:
                with st.expander("查看未通过题目"):
                    for d in failed[:100]:
                        st.caption(f"ID {d['ID']}：{d.get('note', '')}")


def quesModify():
    """站室/公共题库审核：载入未审核题目及 AI 盲测存疑题目。"""
    conn, cur = session()
    _ensure_question_doubt_column(conn, cur)
    st.subheader(":green[试题审核]", divider="blue")
    st.markdown(
        "<style>"
        "div[data-testid='stMarkdownContainer'] p,"
        "div[data-testid='stMarkdownContainer'] li,"
        "div[data-testid='stCaptionContainer'] p,"
        "div[data-testid='stCaptionContainer'] span,"
        "label, input, textarea, button{font-size:18px!important;line-height:1.6!important}"
        "</style>", unsafe_allow_html=True)
    _auto_audit_panel(conn, cur, st.session_state.get(K.StationCN, ""))
    _init_ques_review_state()
    state = st.session_state[K.ques_review]

    review_where = "(auditStatus='未审核' OR doubtFlag=1)"
    station = str(st.session_state.get(K.StationCN, "") or "")
    stat_rows = execute_sql(cur,
        f"SELECT 'questions', COUNT(*) FROM questions WHERE {review_where} AND StationCN=%s "
        f"UNION ALL SELECT 'commquestions', COUNT(*) FROM commquestions WHERE {review_where}",
        (station,))
    stat = {r[0]: r[1] for r in stat_rows}
    st.caption(f"待复核（未审核+存疑）：本站室题库 {stat.get('questions', 0)} 道 / 公共题库 {stat.get('commquestions', 0)} 道")

    table_choice = st.selectbox("选择题库", ["站室题库", "公共题库"],
                                index=0 if state["table"] == "questions" else 1,
                                key="qrev_table")
    tablename = "questions" if table_choice == "站室题库" else "commquestions"
    if state["table"] != tablename:
        state["table"] = tablename
        state["chapter"] = ""
        state["index"] = 0
        if K.qrev_chapter in st.session_state:
            del st.session_state[K.qrev_chapter]

    chapter = ""
    if tablename == "questions":
        chapter_sql = (f"SELECT DISTINCT chapterName FROM questions "
                       f"WHERE {review_where} AND chapterName IS NOT NULL AND StationCN=%s "
                       f"ORDER BY chapterName")
        chapters = [r[0] for r in execute_sql(cur, chapter_sql, (station,))]
        chapter = st.selectbox("章节", [""] + chapters, key="qrev_chapter")
    if state["chapter"] != chapter:
        state["chapter"] = chapter
        state["index"] = 0

    list_params = []
    if tablename == "questions":
        sql = ("SELECT ID, Question, qOption, qAnswer, qType, qAnalysis, StationCN, chapterName, SourceType, doubtFlag "
               f"FROM questions WHERE {review_where}")
        if station:
            sql += " AND StationCN=%s"
            list_params.append(station)
        if chapter:
            sql += " AND chapterName=%s"
            list_params.append(chapter)
    else:
        sql = ("SELECT ID, Question, qOption, qAnswer, qType, qAnalysis, SourceType, doubtFlag "
               f"FROM commquestions WHERE {review_where}")
    sql += (" ORDER BY chapterName, doubtFlag DESC, ID" if tablename == "questions"
            else " ORDER BY doubtFlag DESC, ID")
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
    doubt_index = 9 if tablename == "questions" else 7
    is_doubt = bool(row[doubt_index])
    status_label = "已审核 · 【存疑待复核】" if is_doubt else "未审核"
    st.caption(f"第 {idx + 1} / {len(rows)} 条　ID={qid}　状态={status_label}")
    st.caption(f"站室: {row[6]}　章节: {row[7]}　来源: {row[8]}" if tablename == "questions"
               else f"公共题库　来源: {row[6]}")
    st.caption("通过：改审核状态并清除存疑标记；保存并审核：保存修改、清空解析、改为已审核并清除存疑标记")

    q_type = row[4] or "-"
    st.text_input("ID", value=str(qid), disabled=True, key=f"{key}_id")
    st.text_input("题型", value=q_type, disabled=True, key=f"{key}_t")
    question = st.text_area("题目", value=row[1] or "", key=f"{key}_q")

    opt_texts = [o for o in (row[2] or "").split(";")]
    option_count = len(opt_texts)
    letter_options = [chr(65 + i) for i in range(option_count)]
    if q_type in ("单选题", "多选题"):
        edited_options = []
        for i, opt_text in enumerate(opt_texts):
            with st.container(horizontal=True, vertical_alignment="center", gap="xsmall"):
                st.html(f'<b style="font-size:18px">{chr(65 + i)}.</b>', width=24)
                edited_options.append(st.text_input(
                    "选项", value=opt_text, label_visibility="collapsed",
                    width=680, key=f"{key}_o{i}"))
        q_option_new = ";".join(edited_options)
        default_answer = answer_to_letters(row[3], q_type, option_count)
        if q_type == "单选题":
            if letter_options:
                chosen = st.segmented_control("答案", letter_options,
                                              default=default_answer, key=f"{key}_ans")
            else:
                chosen = None
            q_answer_new = letters_to_answer(chosen, q_type)
        else:
            chosen = st.pills("答案", letter_options, selection_mode="multi",
                              default=default_answer, key=f"{key}_ans", wrap=True)
            q_answer_new = letters_to_answer(chosen, q_type)
    elif q_type == "判断题":
        q_option_new = ""
        chosen = st.segmented_control("答案", ["正确", "错误"],
                                      default=answer_to_letters(row[3], q_type, 0), key=f"{key}_ans")
        q_answer_new = letters_to_answer(chosen, q_type)
    elif q_type == "填空题":
        q_option_new = ""
        normalized_q = normalize_fib_question(question)
        n_blanks = fib_blank_count(question)
        defaults = answer_to_letters(row[3], q_type, 0)
        blank_values = []
        for i in range(max(1, n_blanks)):
            blank_values.append(st.text_input(
                f"空 {i + 1}", value=(defaults[i] if i < len(defaults) else ""),
                key=f"{key}_fib{i}"))
        q_answer_new = letters_to_answer(blank_values, q_type)
        question = normalized_q
    else:
        q_option_new = row[2] or ""
        q_answer_new = str(row[3] or "")

    analysis_key = f"{key}_an"
    qwen_pending_key = f"{key}_qwen_pending"
    # Qwen 结果先存 pending，在 text_area 实例化前写入 analysis_key（widget 已创建后不能再改它的 session_state）
    if qwen_pending_key in st.session_state:
        st.session_state[analysis_key] = st.session_state.pop(qwen_pending_key)
    if analysis_key not in st.session_state:
        st.session_state[analysis_key] = editable_analysis_text(row[5])
    st.text_area("答案解析(可编辑，保存后标记为人工解析)", key=analysis_key, height=300)
    st.caption("若填写了解析，请点「保存并审核」写入；点「通过」仅改审核状态并清理 AI 解析块（无人工解析时 AI 转正），会放弃本次解析编辑、不改动原人工解析。")

    # 仅站室题库、且该站室已配置百炼问答服务时显示「Qwen 加强解析」；公共题库不显示
    qwen_enabled = tablename == "questions" and station_has_qwen_rag(station)
    if qwen_enabled and st.button("Qwen 加强解析", key=f"{key}_qwen", width="content"):
        with st.spinner("Qwen 正在检索知识库生成解析..."):
            qwen_text, qwen_err = ask_qwen_rag(
                build_prompt(row[7] or "", row[1] or "", q_type), station
            )
        if qwen_err:
            st.error(f"Qwen 加强解析失败：{qwen_err}（解析内容未改动）")
        else:
            st.session_state[qwen_pending_key] = qwen_text
            st.rerun()

    c1, c2, c3 = st.columns(3)
    if c1.button("通过", key=f"{key}_pass"):
        finalAnalysis = finalize_analysis_for_review(get_question_analysis(tablename, qid))
        execute_sql_and_commit(conn, cur,
            f"UPDATE {tablename} SET qAnalysis=%s, auditStatus='已审核', doubtFlag=0, manualVerified=1 WHERE ID=%s",
            (finalAnalysis, qid))
        _advance_ques_review(len(rows) - 1)
        st.rerun()
    if c2.button("保存并审核", type="primary", key=f"{key}_save"):
        ok, err = validate_edited_question(question, q_option_new, q_answer_new, q_type)
        if not ok:
            st.error(f"保存失败：{err}，请修改后再保存")
            st.stop()
        edited_analysis = str(st.session_state.get(analysis_key, "") or "").strip()
        if edited_analysis:
            execute_sql_and_commit(conn, cur,
                f"UPDATE {tablename} SET Question=%s, qOption=%s, qAnswer=%s, auditStatus='已审核', doubtFlag=0, manualVerified=1 WHERE ID=%s",
                (question, q_option_new, q_answer_new, qid))
            save_manual_analysis(tablename, qid, edited_analysis)
        else:
            execute_sql_and_commit(conn, cur,
                f"UPDATE {tablename} SET Question=%s, qOption=%s, qAnswer=%s, qAnalysis='', auditStatus='已审核', doubtFlag=0, manualVerified=1 WHERE ID=%s",
                (question, q_option_new, q_answer_new, qid))
        clearModifyQues(qid, tablename, row[1:5])
        _advance_ques_review(len(rows) - 1)
        st.rerun()
    if c3.button("删除试题", key=f"{key}_del"):
        execute_sql_and_commit(conn, cur, f"DELETE FROM {tablename} WHERE ID=%s", (qid,))
        updateKeyAction(f"删除试题(ID={qid}, 题库={tablename})")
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
    sql = ("INSERT INTO commquestions(Question, qOption, qAnswer, qType, qAnalysis, SourceType, "
           "auditStatus, manualVerified) VALUES(%s, %s, %s, %s, %s, %s, '未审核', 0)")
    execute_sql_and_commit(conn, cur, sql,
                           (mRow[0], mRow[1], mRow[2], mRow[3], mRow[4], mRow[7]))
    updateKeyAction(f"试题移至公共题库(ID={quesID}, 原题库={tablename})")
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
    updateKeyAction(f"修改试题(ID={quesID}, 题库={tablename})")
    clearModifyQues(quesID, tablename, mRow)
    for key in st.session_state.keys():
        if key.startswith("qModifyQues_"):
            del st.session_state[key]
    st.toast("试题修改成功")


def actionDelQM(quesID, tablename, mRow):
    conn, cur = session()
    sql = f"DELETE from {tablename} where ID = %s"
    execute_sql_and_commit(conn, cur, sql, (quesID,))
    updateKeyAction(f"删除试题(ID={quesID}, 题库={tablename})")
    clearModifyQues(quesID, tablename, mRow)
    for key in st.session_state.keys():
        if key.startswith("qModifyQues_"):
            del st.session_state[key]
    st.toast("试题删除成功")
