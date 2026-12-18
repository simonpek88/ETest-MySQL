# -*- coding: utf-8 -*-
"""st.session_state 键名定义（唯一来源）。

访问写法统一为 ``st.session_state[K.userName]``，避免散落的字符串字面量：
键名拼错只需对照本文件即可发现，改名也不会漏改（引用不存在的 K 属性会被 IDE 标红）。

新增会话状态时：先在这里登记属性，再到使用处用 ``K.<name>`` 引用。
本模块同时提供少量与会话强相关的共享定义（OpenRouter 测试白名单与模型清单）。
"""

import streamlit as st


class K:
    """会话状态键名，属性名与键值保持一致，便于全文检索。"""

    AIModel = "AIModel"
    GenerNewOnly = "GenerNewOnly"
    StationCN = "StationCN"
    # 规章学习（regUI）
    _reg_last_file = "_reg_last_file"
    reg_name = "reg_name"
    reg_practice = "reg_practice"
    reg_review = "reg_review"
    # 职鉴学习（profUI）与职鉴管理（profAdminUI）
    prof_practice = "prof_practice"
    prof_ready = "prof_ready"
    prof_review = "prof_review"
    prof_import_summary = "prof_import_summary"
    prof_import_signature = "prof_import_signature"
    prof_prac_trade = "prof_prac_trade"
    prof_prac_level = "prof_prac_level"
    # A.I. 与缓存
    aiOptionCache = "aiOptionCache"
    aiProviderChoice = "aiProviderChoice"
    aiSubParamsReady = "aiSubParamsReady"
    ai_applied_provider_index = "ai_applied_provider_index"
    ai_applied_sub_index = "ai_applied_sub_index"
    ai_word_chunks = "ai_word_chunks"
    ai_word_path = "ai_word_path"
    ai_word_signature = "ai_word_signature"
    ai_word_text = "ai_word_text"
    # 作答
    answer = "answer"
    calcScore = "calcScore"
    chosenID = "chosenID"
    curQues = "curQues"
    dirtyAnswerQid = "dirtyAnswerQid"
    examAnswers = "examAnswers"
    examRowsCache = "examRowsCache"
    # 考试/练习
    clockType = "clockType"
    confirmSubmit = "confirmSubmit"
    delExam = "delExam"
    examChosen = "examChosen"
    examFinalTable = "examFinalTable"
    examLimit = "examLimit"
    examName = "examName"
    examRandom = "examRandom"
    examStartTime = "examStartTime"
    examTable = "examTable"
    examType = "examType"
    flagCompleted = "flagCompleted"
    forceSubmit = "forceSubmit"
    goto = "goto"
    pendingSubmit = "pendingSubmit"
    radioCompleted = "radioCompleted"
    trainingID = "trainingID"
    # 登录鉴权
    logged_in = "logged_in"
    loginTime = "loginTime"
    pending_login_token = "pending_login_token"
    skip_login_restore = "skip_login_restore"
    userCName = "userCName"
    userName = "userName"
    userPwRecheck = "userPwRecheck"
    userType = "userType"
    # 人脸识别
    face_cam_key = "face_cam_key"
    face_exam_type = "face_exam_type"
    face_login_message = "face_login_message"
    face_login_pending = "face_login_pending"
    face_station = "face_station"
    face_user_name = "face_user_name"
    local_cap = "local_cap"
    portrait_current_frame = "portrait_current_frame"
    portrait_pic_file = "portrait_pic_file"
    portrait_user = "portrait_user"
    # 学习记录/收藏
    favCache = "favCache"
    lastStudyQid = "lastStudyQid"
    last_ai_analysis = "last_ai_analysis"
    analysis_editor = "analysis_editor"
    sac_Analysis = "sac_Analysis"
    sac_recheck = "sac_recheck"
    tooltipColor = "tooltipColor"
    debug = "debug"
    # 试题审核
    deleted_analysis_keys = "deleted_analysis_keys"
    qModifyQues_Answer = "qModifyQues_Answer"
    qModifyQues_Answer_Analysis = "qModifyQues_Answer_Analysis"
    qModifyQues_Question = "qModifyQues_Question"
    qModifyQues_optionCount = "qModifyQues_optionCount"
    qModifyQues_qType = "qModifyQues_qType"
    qrev_chapter = "qrev_chapter"
    ques_review = "ques_review"
    # 数据库备份
    db_backup_name = "db_backup_name"
    db_backup_path = "db_backup_path"
    # 数据库连接（会话级复用，见 app/db.py）
    db_conn = "db_conn"
    # 知识库 Q&A
    project_qa_messages = "project_qa_messages"
    project_qa_mode = "project_qa_mode"
    project_rag_messages = "project_rag_messages"
    project_local_messages = "project_local_messages"
    # 练习解析 RAG 开关（会话级，便于即时对比）
    analysis_rag = "analysis_rag"
    # 参数缓存
    paramCache = "paramCache"


# OpenRouter 属于外网访问，仅对测试账号开放（姓名 + 站室双条件）
OPENROUTER_TEST_USER = "刘斌"
OPENROUTER_TEST_STATION = "北京站"

# OpenRouter 可选模型：显示名 -> model ID
OPENROUTER_MODELS = {
    "Qwen4 Max": "qwen/qwen4-max",
    "GLM 5.4": "z-ai/glm-5.4",
    "MiniMax M4": "minimax/minimax-m4",
    "腾讯 Hy4": "tencent/hy4",
    "小米 MiMo V2.6 Flash": "xiaomi/mimo-v2.6-flash",
    "NVIDIA Nemotron 3.5 Super VL (free)": "nvidia/nemotron-3.5-super-vl:free",
    "Meta Muse Ember 1.1 (free)": "meta/muse-ember-1.1:free",
}


def canUseOpenRouter():
    """是否允许当前用户使用 OpenRouter（测试白名单：刘斌 / 北京站）。"""
    return (
        st.session_state.get(K.userCName) == OPENROUTER_TEST_USER
        and st.session_state.get(K.StationCN) == OPENROUTER_TEST_STATION
    )
