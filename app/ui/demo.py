# -*- coding: utf-8 -*-
"""A.I. 判题演示页：填空题、简答题 Demo。

企业知识库问答已迁至 app/ui/knowledge_qa.py。
"""
import streamlit as st

from app.services.ai_judge import fibJudgeJson_AI, shortAnswerJudgeJson_AI


def demo1():
    st.subheader(":orange[A.I. 填空题答案判断]", divider="rainbow")
    st.caption("整体语义判断, 而非逐字比较。A.I. 返回结构化 JSON, 页面以 Markdown 展示 (Demo)")
    AIModelName = st.radio("选择判断模型", ("通义千问", "DeepSeek"), horizontal=False, key="demo1_model")
    text1 = st.text_area("挖空题干(空格用 () 表示)", value="发送清管器时，手动开启电动阀()，开度在10%左右，向发球筒内充油。当发球筒内充满油以后，打开发球筒上端()进行放气，注意控制开度，使其缓慢充油。开启电动阀3209、3211，关闭电动阀()，使清管器发送出站。")
    text2 = st.text_area("标准答案(多空用 ; 分隔)", value="3209;排气阀;3210")
    text3 = st.text_area("用户填空(多空用 ; 分隔)", placeholder="例如：3209;排气阀;3210")
    buttonJudge = st.button("开始判断", type="primary")
    if buttonJudge:
        if text1 == "" or text2 == "" or text3 == "":
            st.warning("请完整填写挖空题干、标准答案和用户填空")
        else:
            with st.spinner(f"正在使用 :red[{AIModelName}] 进行整体判断..."):
                result = fibJudgeJson_AI(text1, text2, text3, AIModelName)
            if not result:
                st.error("判断失败, 请检查对应模型的 API 密钥配置或稍后重试")
            elif result.get("_error"):
                st.error(result.get("_error"))
            elif result.get("reportMarkdown"):
                st.markdown(result.get("reportMarkdown"))
            else:
                st.error("判断结果格式异常, 请稍后重试")


def demo2():
    st.subheader(":orange[A.I. 简答题答案判断]", divider="rainbow")
    st.caption("整体语义判断并核对关键点覆盖情况。A.I. 返回结构化 JSON, 页面以 Markdown 展示 (Demo)")
    AIModelName = st.radio("选择判断模型", ("通义千问", "DeepSeek"), horizontal=False, key="demo2_model")
    text1 = st.text_area("简答题题干", value="请简述发送清管器出站的操作流程。")
    text2 = st.text_area("参考答案(含关键要点)", value="1. 手动开启电动阀3209，开度约10%，向发球筒内充油。\n2. 发球筒充满油后，打开发球筒上端排气阀放气，注意控制开度，使其缓慢充油。\n3. 开启电动阀3209、3211，关闭电动阀3210，使清管器发送出站。")
    text3 = st.text_area("用户回答", placeholder="请输入你的回答，例如：先开电动阀3209充油，充满后打开排气阀放气，最后开启3209、3211并关闭3210发球。")
    buttonJudge = st.button("开始判断", type="primary")
    if buttonJudge:
        if text1 == "" or text2 == "" or text3 == "":
            st.warning("请完整填写题干、参考答案和用户回答")
        else:
            with st.spinner(f"正在使用 :red[{AIModelName}] 进行判断..."):
                result = shortAnswerJudgeJson_AI(text1, text2, text3, AIModelName)
            if not result:
                st.error("判断失败, 请检查对应模型的 API 密钥配置或稍后重试")
            elif result.get("_error"):
                st.error(result.get("_error"))
            elif result.get("reportMarkdown"):
                st.markdown(result.get("reportMarkdown"))
            else:
                st.error("判断结果格式异常, 请稍后重试")


def demo3_split_answer(value):
    text = "" if value is None else str(value)
    return [x.strip() for x in text.replace("；", ";").split(";") if x.strip()]


def demo3_format_answer(qType, qOption, answer):
    parts = demo3_split_answer(answer)
    if qType == "判断题":
        labels = ("正确", "错误")
        return "、".join(labels[int(p)] if p.isdigit() and int(p) < len(labels) else p for p in parts)
    if qType in ("单选题", "多选题", "选择题"):
        options = [o.strip() for o in str(qOption or "").replace("；", ";").split(";")]
        texts = []
        for p in parts:
            if p.isdigit() and 0 <= int(p) < len(options):
                idx = int(p)
                letter = chr(65 + idx) if idx < 26 else str(idx + 1)
                texts.append(f"{letter}. {options[idx]}")
            else:
                texts.append(p)
        return "、".join(texts)
    return "；".join(parts)
