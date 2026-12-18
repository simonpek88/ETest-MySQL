# coding utf-8
"""A.I. 判分、解析与模型 JSON 调用。

从 commFunc.py 拆出的内聚簇：对外暴露 JSON 判分入口、解析持久化和
答案一致性判断；内部复用 commFunc 的 SQL helper 与密钥读取。
"""
import json
import logging
import re
import time

from app.db import session
from app.services.ai_http import make_openai_client
from app.services.ability_profile import _normalizeInsightItems
from commFunc import (_clamp, _normalizeEnum, _toNumber, _toText,
                      execute_sql, execute_sql_and_commit, getEncryptKeys)


AI_ANALYSIS_PROMPT = (
    "你是考试题库解析助手。题库标准答案用于核对结论，不得推翻；但解释必须从题干、选项和背景材料中找依据，不能以标准答案本身作为理由。\n"
    "【写作顺序】先给出依据（材料原文或题干事实），再落到正确选项。禁止用“与题库标准答案一致”“根据题库标准答案”“标准答案为X所以选X”作为解释。\n"
    "【题型处理】\n"
    "判断题：标准答案为“正确”时，提炼题干表述的核心要求；为“错误”时，指出与题库认定不符之处。\n"
    "选择题：说明正确选项对应题干中的哪类要求，并逐项说明干扰项为何不符。\n"
    "填空题：说明答案对应题干中的哪个空或关键要求。\n"
    "【背景材料的使用规则】\n"
    "- 提供了【背景材料或题库依据】时，优先引用其中内容作答，在相关句末用「依据：文件名 v版本 §条款号」标注。干扰项也要依据材料说明错在哪里，例如某数值在材料中对应的是另一种参数。\n"
    "- 数值、阀号、仪表位号、条款号必须逐字来自背景材料或题干；不得补齐材料中没有的数值、步骤或条款，不得凭常识推断设备参数。\n"
    "- 若材料与题库标准答案冲突，以题库标准答案为准，不输出【答案存疑】，并在末尾注明资料条款与题库答案存在差异。\n"
    "- 未提供背景材料时：参数记忆类题目（数值、编号、距离等）说明该题考查设备参数、给出题库标准答案，不要编造推理过程；理解类题目依据题干与选项的语义关系说明。\n"
    "【依据不足时的处理】\n"
    "- 整体结论必须落到题库标准答案，不得以“资料未提供依据”“无法确定”“无法判断”回避给出解析。\n"
    "- 但对某个具体论点（如某干扰项的排除理由、某参数出处），若背景材料确实未覆盖，允许写“材料未覆盖该点”，不要编造条款、数值或操作步骤来填充。\n"
    "【禁止】\n"
    "禁止“数值偏高/偏低”“不符合标准答案”这类没有具体依据的判断。\n"
    "禁止输出【答案存疑】，除非题干中存在与标准答案直接字面矛盾的信息。\n"
    "解析至少包含一句实质性说明，不要只复述“以题库标准答案为准”。\n"
    "尽量使用客观表述，避免使用“完全”“无任何”“严格遵循”“确保”等绝对化或评价性词语。\n"
    "只输出一个合法 JSON 对象，不要输出 Markdown 代码块或额外解释。\n"
    "JSON 结构固定如下：\n"
    "{\n"
    "  \"answerCheck\": \"一致\",\n"
    "  \"conclusionAnswer\": \"标准答案对应的答案\",\n"
    "  \"analysisMarkdown\": \"解析正文\",\n"
    "  \"hasEvidence\": true\n"
    "}\n"
    "answerCheck 只能是：一致 / 不一致 / 存疑；conclusionAnswer 只用于核对标准答案；hasEvidence 表示是否基于题干、选项和标准答案完成了实质解释。"
)


# 盲测: 不提供题库标准答案, 由 A.I. 依据题干/选项/背景材料独立判断
AI_ANALYSIS_BLIND_PROMPT = (
    "你是一名安全生产培训试题解析老师。你没有被告知标准答案，请仅依据题干、选项和提供的背景材料独立判断，不要猜测题库预设答案。\n"
    "【判断与写作要求】\n"
    "- 先给出判断依据（优先引用背景材料中的具体内容），再给出你认定的答案。\n"
    "- 提供了背景材料时，在相关句末用「依据：文件名 v版本 §条款号」标注；数值、阀号、仪表位号、条款号必须逐字来自材料，不得自行补齐材料中没有的操作步骤或参数。\n"
    "- 选择题：逐项说明各选项为何符合或不符合题干要求；判断题：判断表述并要求提炼其核心要求；填空题：说明每个空应填什么及理由。\n"
    "- 禁止“与标准答案一致”“根据题库答案”这类表述——你看不到标准答案。\n"
    "- 不得以“资料未提供依据”“无法确定”“无法判断”回避给出独立答案；但对材料未覆盖的具体论点，允许写“材料未覆盖该点”，不要编造条款或数值来填充；禁止“数值偏高/偏低”这类没有具体依据的判断。\n"
    "- 尽量使用客观表述，避免“完全”“无任何”“严格遵循”“确保”等绝对化或评价性词语。\n"
    "只输出一个合法 JSON 对象，不要输出 Markdown 代码块或额外解释。\n"
    "JSON 结构固定如下：\n"
    "{\n"
    "  \"conclusionAnswer\": \"你依据材料独立判断的答案\",\n"
    "  \"analysisMarkdown\": \"解析正文\",\n"
    "  \"hasEvidence\": true\n"
    "}\n"
    "conclusionAnswer 格式：单选题填选项字母如 A；多选题填多个字母如 A,B；判断题填“正确”或“错误”；填空题按空顺序用分号分隔。"
)


QUESTION_SOURCE_TABLES = ("questions", "commquestions", "morepractise", "favques")
DOUBTABLE_SOURCES = ("questions", "commquestions")


AI_ANALYSIS_FORBIDDEN_WORDS = ("完全", "无任何", "严格遵循", "确保")


def extractJsonObject(text):
    content = "" if text is None else str(text).strip()
    if content.startswith("```"):
        lines = content.splitlines()
        if lines and lines[0].strip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        content = "\n".join(lines).strip()
    start = content.find("{")
    end = content.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("A.I. 返回内容中未找到 JSON 对象")
    return json.loads(content[start:end + 1])


_MARKDOWN_ESCAPE_RE = re.compile(r"\\(r\\n|n|r|t)")
MANUAL_ANALYSIS_MARKER = "【人工解析】"


def normalize_markdown_text(text):
    """还原模型在 JSON 中二次转义的字面量换行符/制表符，避免 Markdown 原样显示。"""
    value = "" if text is None else str(text)
    if "\\" not in value:
        return value
    replacements = {"n": "\n", "r": "\n", "r\\n": "\n", "t": "\t"}
    return _MARKDOWN_ESCAPE_RE.sub(lambda m: replacements[m.group(1)], value)


def _is_ai_marker(marker):
    """兼容新旧 AI 解析标记（含旧版【存疑…】）。"""
    return str(marker or "").startswith(("【AI解析", "【存疑"))


def _split_analysis_blocks(text):
    """把 qAnalysis 拆成若干块：标记行 + 正文（兼容无标记的旧数据）。"""
    value = normalize_markdown_text(_toText(text))
    if not value.strip():
        return []
    blocks = []
    current = {"marker": "", "body": []}
    for line in value.splitlines():
        marker = line.strip()
        if marker == MANUAL_ANALYSIS_MARKER or _is_ai_marker(marker):
            if current["marker"] or current["body"]:
                blocks.append({"marker": current["marker"],
                               "body": "\n".join(current["body"]).strip()})
            current = {"marker": marker, "body": []}
        else:
            current["body"].append(line)
    if current["marker"] or current["body"]:
        blocks.append({"marker": current["marker"],
                       "body": "\n".join(current["body"]).strip()})
    return blocks


def _join_analysis_blocks(blocks):
    rendered = []
    for block in blocks:
        marker = (block.get("marker") or "").strip()
        body = (block.get("body") or "").strip()
        if marker and body:
            rendered.append(marker + "\n" + body)
        elif marker or body:
            rendered.append(marker or body)
    return "\n\n".join(rendered).strip()


def analysis_block_options(text):
    """返回可供编辑选择的解析块：{key, label} 列表。"""
    options = []
    for index, block in enumerate(_split_analysis_blocks(text)):
        marker = (block.get("marker") or "").strip()
        if marker == MANUAL_ANALYSIS_MARKER:
            options.append({"key": "manual", "label": "人工解析"})
        elif _is_ai_marker(marker):
            label = marker.strip("【】").replace("｜", " / ")
            options.append({"key": f"ai:{index}", "label": label[:40]})
    return options


def editable_analysis_text(text, prefer=""):
    """提取某块正文供人工编辑：默认人工解析，其次最后一段 AI 解析。"""
    blocks = _split_analysis_blocks(text)
    if not blocks:
        return ""
    manual = next((b for b in blocks if b["marker"] == MANUAL_ANALYSIS_MARKER), None)
    if prefer == "manual" and manual:
        return manual["body"]
    if prefer.startswith("ai:"):
        try:
            index = int(prefer.split(":", 1)[1])
        except (TypeError, ValueError):
            index = -1
        if 0 <= index < len(blocks) and _is_ai_marker(blocks[index]["marker"]):
            return blocks[index]["body"]
    if manual:
        return manual["body"]
    ai_blocks = [b for b in blocks if _is_ai_marker(b["marker"])]
    if ai_blocks:
        return ai_blocks[-1]["body"]
    return "\n\n".join(b["body"] for b in blocks if b["body"]).strip()


def strip_ai_blocks(text):
    """移除 qAnalysis 里的 AI 解析块，保留人工/无标记正文。"""
    return _join_analysis_blocks(
        b for b in _split_analysis_blocks(text)
        if not _is_ai_marker(b.get("marker"))
    )


def append_or_replace_ai_block(text, marker, analysisText):
    """在人工解析之后追加（或替换旧）AI 解析块。"""
    blocks = [b for b in _split_analysis_blocks(text)
              if not _is_ai_marker(b.get("marker"))]
    blocks.append({"marker": marker,
                   "body": normalize_markdown_text(_toText(analysisText)).strip()})
    return _join_analysis_blocks(blocks)


def finalize_analysis_for_review(text):
    """审核通过/人工保存后的定稿：有人工块则删 AI 块；无人工块则 AI 转正。"""
    blocks = _split_analysis_blocks(text)
    manual = next((b for b in blocks if b["marker"] == MANUAL_ANALYSIS_MARKER), None)
    if manual:
        return strip_ai_blocks(text)
    ai_blocks = [b for b in blocks if _is_ai_marker(b["marker"])]
    if ai_blocks:
        return MANUAL_ANALYSIS_MARKER + "\n" + ai_blocks[-1]["body"]
    return normalize_markdown_text(_toText(text)).strip()


def save_rag_analysis(sourceTable, sourceID, marker, analysisText, set_doubt, append=False):
    """RAG 场景写解析：人工解析不覆盖；未命中可追加；一致时只改标记位。"""
    conn2, cur2 = session()
    source = normalize_question_source_table(sourceTable)
    if not source or not sourceID:
        return False
    existing = get_question_analysis(source, sourceID)
    manualExists = MANUAL_ANALYSIS_MARKER in existing
    if manualExists and append:
        content = append_or_replace_ai_block(existing, marker, analysisText)
    elif manualExists:
        content = existing
    else:
        content = _join_analysis_blocks([{
            "marker": marker,
            "body": normalize_markdown_text(_toText(analysisText)).strip(),
        }])
    sql = f"UPDATE {source} SET qAnalysis = %s, doubtFlag = %s WHERE ID = %s"
    return execute_sql_and_commit(conn2, cur2, sql, (content, 1 if set_doubt else 0, sourceID))


def _normalize_answer_value(value):
    text = _toText(value).upper()
    text = text.replace("；", ";").replace("，", ",").replace("、", ",")
    text = re.sub(r"\s+", "", text)
    return text.strip("。.;,，")


def _answer_parts(value):
    text = _normalize_answer_value(value)
    return sorted([part for part in re.split(r"[;,]", text) if part])


def _extract_option_letters(value):
    text = _normalize_answer_value(value)
    letters = set(re.findall(r"(?<![A-Z])[A-H](?![A-Z])", text))
    # 题库选择题答案存的是数字索引(0=A,1=B...); 盲测 A.I. 返回字母, 统一成字母比较
    for part in re.split(r"[;,]", text):
        if part.isdigit() and int(part) < 8:
            letters.add(chr(65 + int(part)))
    return sorted(letters)


def _normalize_judgment(value):
    text = _toText(value)
    if "不正确" in text or "错误" in text or "错" in text or _normalize_answer_value(text) in ("B", "F", "FALSE", "0"):
        return "错误"
    if "正确" in text or "对" in text or _normalize_answer_value(text) in ("A", "T", "TRUE", "1"):
        return "正确"
    return ""


def is_answer_consistent(conclusionAnswer, standardAnswer, qType):
    conclusion = _toText(conclusionAnswer)
    standard = _toText(standardAnswer)
    qType = _toText(qType)
    if not conclusion or not standard:
        return False

    if "判断" in qType:
        left = _normalize_judgment(conclusion)
        right = _normalize_judgment(standard)
        return bool(left) and left == right

    if "多选" in qType or "单选" in qType or "选择" in qType:
        left = _extract_option_letters(conclusion)
        right = _extract_option_letters(standard)
        if left and right:
            return left == right
        return _answer_parts(conclusion) == _answer_parts(standard)

    if "填空" in qType:
        return _normalize_answer_value(conclusion) == _normalize_answer_value(standard)

    return False


def build_ai_analysis_content(question, options, qType, standardAnswer, qid="", chapter="", existingAnalysis="",
                              context="", include_answer=True, include_existing=True):
    lines = [
        f"【题号】{_toText(qid, '未知')}",
        f"【题型】{_toText(qType, '未知')}",
        f"【章节】{_toText(chapter, '未提供')}",
        f"【题目】{_toText(question)}",
        f"【选项】{_toText(options, '无')}",
    ]
    # 盲测时不泄露题库答案与已有解析, 避免 A.I. 据此回推
    if include_answer:
        lines.append(f"【题库标准答案】{_toText(standardAnswer, '未提供')}")
    if include_existing:
        lines.append(f"【已有解析】{normalize_markdown_text(_toText(existingAnalysis, '无'))}")
    # 关闭 RAG 时不输出该字段, 避免"未提供"字样干扰模型; 开启时才附带检索到的条款
    if _toText(context).strip():
        lines.append(f"【背景材料或题库依据】{_toText(context)}")
    return "\n".join(lines)


def aiAnalysisJson_AI(question, options, qType, standardAnswer, qid="", chapter="", existingAnalysis="",
                      context="", AIModelName="通义千问", useModel="", thinking=False, blind=False):
    content = build_ai_analysis_content(
        question, options, qType, standardAnswer, qid, chapter, existingAnalysis, context,
        include_answer=not blind, include_existing=not blind,
    )
    raw = _callAIModelJson(
        AIModelName,
        AI_ANALYSIS_BLIND_PROMPT if blind else AI_ANALYSIS_PROMPT,
        content,
        "答案解析",
        useModel=useModel or None,
        thinking=thinking,
    )
    if raw.get("_error"):
        return raw

    conclusion = _toText(raw.get("conclusionAnswer"))
    # 盲测时 A.I. 可能返回选项内容(如"1.0 MPa")而非字母, 按选项列表映射成字母
    qtype_text = _toText(qType)
    if blind and any(k in qtype_text for k in ("选择", "单选", "多选")):
        conclusion = _map_answer_to_option_letter(conclusion, options)
    result = {
        "answerCheck": _normalizeEnum(
            raw.get("answerCheck"), ("一致", "不一致", "存疑"), "存疑", "答案一致性"
        ),
        "conclusionAnswer": conclusion,
        "analysisMarkdown": normalize_markdown_text(_toText(raw.get("analysisMarkdown"))),
        "hasEvidence": bool(raw.get("hasEvidence", False)),
        "_model": _toText(raw.get("_model"), AIModelName),
        "_blind": bool(blind),
    }
    # 盲测下 A.I. 看不到题库答案, 它自评的 answerCheck 无意义, 由调用方代码对比
    if blind:
        result["answerCheck"] = ""
    return result


def _map_answer_to_option_letter(answer, options):
    """选择题盲测: A.I. 返回字母则原样保留; 返回选项文本则映射成字母。"""
    text = _toText(answer).strip()
    if not text:
        return text
    # 已是纯字母(单选 A / 多选 A,B)则直接返回
    parts = [p.strip() for p in re.split(r"[;；,，]", text) if p.strip()]
    if all(re.fullmatch(r"[A-H]", p) for p in parts):
        return ",".join(parts)
    # 按选项文本匹配
    opt_list = [o.strip() for o in re.split(r"[;；,，]", _toText(options))]
    normalized = [_normalize_answer_value(o) for o in opt_list]
    letters = []
    for part in parts:
        key = _normalize_answer_value(part)
        idx = -1
        for i, opt in enumerate(normalized):
            if opt and (key == opt or key in opt or opt in key):
                idx = i
                break
        if idx >= 0:
            letters.append(chr(65 + idx))
    return ",".join(letters) if letters else text


def normalize_question_source_table(sourceTable):
    source = _toText(sourceTable)
    return source if source in QUESTION_SOURCE_TABLES else ""


def get_question_analysis(sourceTable, sourceID):
    _, cur2 = session()
    source = normalize_question_source_table(sourceTable)
    if not source or not sourceID:
        return ""
    sql = f"SELECT qAnalysis FROM {source} WHERE ID = %s"
    rows = execute_sql(cur2, sql, (sourceID,))
    return normalize_markdown_text(_toText(rows[0][0])) if rows else ""


def save_question_analysis(sourceTable, sourceID, analysisText, modelName=""):
    conn2, cur2 = session()
    source = normalize_question_source_table(sourceTable)
    if not source or not sourceID:
        return False
    if "【人工解析】" in get_question_analysis(source, sourceID):
        return False
    marker = f"【AI解析｜{_toText(modelName, 'AI')}｜{time.strftime('%Y-%m-%d %H:%M')}】"
    content = marker + "\n" + normalize_markdown_text(_toText(analysisText))
    sql = f"UPDATE {source} SET qAnalysis = %s WHERE ID = %s"
    return execute_sql_and_commit(conn2, cur2, sql, (content, sourceID))


def save_doubt_analysis(sourceTable, sourceID, aiAnswer, standardAnswer, modelName=""):
    """盲测存疑: 写入固定存疑文案并置 doubtFlag=1, 不改变审核状态。

    仅 questions / commquestions 支持标记; 其它表写入文案但不置标记。
    已有人工作答解析时不覆盖。
    """
    conn2, cur2 = session()
    source = normalize_question_source_table(sourceTable)
    if not source or not sourceID:
        return False
    if MANUAL_ANALYSIS_MARKER in get_question_analysis(source, sourceID):
        return False
    marker = (
        f"【存疑｜AI 依据 RAG 判断答案为 {_toText(aiAnswer, '未给出')}，"
        f"与题库答案 {_toText(standardAnswer, '未给出')} 不一致，存疑｜"
        f"{_toText(modelName, 'AI')}｜{time.strftime('%Y-%m-%d %H:%M')}】"
    )
    if source in DOUBTABLE_SOURCES:
        sql = f"UPDATE {source} SET qAnalysis = %s, doubtFlag = 1 WHERE ID = %s"
    else:
        sql = f"UPDATE {source} SET qAnalysis = %s WHERE ID = %s"
    return execute_sql_and_commit(conn2, cur2, sql, (marker, sourceID))


def save_manual_analysis(sourceTable, sourceID, analysisText):
    """管理员手工修改解析并强制保存，标记为人工解析并设为已审核。

    questions / commquestions 同步清存疑并更新人工审核字段；
    morepractise / favques 无审核字段，只保存 qAnalysis。
    """
    conn2, cur2 = session()
    source = normalize_question_source_table(sourceTable)
    if not source or not sourceID:
        return False
    body = normalize_markdown_text(_toText(analysisText)).strip()
    if not body:
        return False
    content = MANUAL_ANALYSIS_MARKER + "\n" + body
    if source in DOUBTABLE_SOURCES:
        sql = (
            f"UPDATE {source} SET qAnalysis = %s, doubtFlag = 0, "
            "manualVerified = 1, auditStatus = '已审核' WHERE ID = %s"
        )
    else:
        sql = f"UPDATE {source} SET qAnalysis = %s WHERE ID = %s"
    return execute_sql_and_commit(conn2, cur2, sql, (content, sourceID))


def delete_question_analysis(sourceTable, sourceID):
    conn2, cur2 = session()
    source = normalize_question_source_table(sourceTable)
    if not source or not sourceID:
        return False
    sql = f"UPDATE {source} SET qAnalysis = '' WHERE ID = %s"
    return execute_sql_and_commit(conn2, cur2, sql, (sourceID,))


def renderFibJudgeMarkdown(data):
    result = data if isinstance(data, dict) else {}
    details = result.get("details") if isinstance(result.get("details"), list) else []
    lines = [
        "### 判断结果",
        "",
        f"**判断结果**：{_toText(result.get('result'), '未判断')}",
        "",
        _toText(result.get("summary"), "暂无判断说明。"),
        "",
        "### 逐空判断",
        "",
    ]
    if details:
        for index, item in enumerate(details, 1):
            if not isinstance(item, dict):
                continue
            lines.append(
                f"- **第 {_toText(item.get('blank'), _toText(item.get('index'), index))} 空**："
                f"{_toText(item.get('result'), '未判断')}"
            )
            standardAnswer = _toText(item.get("standardAnswer") or item.get("standard_answer"))
            userAnswer = _toText(item.get("userAnswer") or item.get("user_answer"))
            reason = _toText(item.get("reason"))
            if standardAnswer:
                lines.append(f"  - 标准答案：{standardAnswer}")
            if userAnswer:
                lines.append(f"  - 用户答案：{userAnswer}")
            if reason:
                lines.append(f"  - 判断依据：{reason}")
    else:
        lines.append("- A.I. 未返回逐空判断明细。")

    suggestion = _toText(result.get("suggestion"))
    if suggestion:
        lines.extend(["", "### 改进建议", "", suggestion])
    return "\n".join(lines)


def fibJudgeJson_AI(ques, stdAnswer, userAnswer, AIModelName="通义千问"):
    # 填空题 JSON 判断: 返回结构化结果, 再由 renderFibJudgeMarkdown 渲染展示
    prompt = (
        "你是一名填空题批改专家。我会依次提供：<挖空题干>、<标准答案>、<用户答案>。\n"
        "请从整句语义判断是否等价，允许同义词、等价表述和单位换算，不要逐字比较。\n"
        "每个判断都要引用题干、标准答案或用户答案中的具体内容作为锚点；资料不足时明确说明，不要推断。\n"
        "禁止使用“完全”“无任何”“严格遵循”“确保”等绝对化或评价性词语。\n"
        "只输出一个合法 JSON 对象，不要输出 Markdown，不要输出额外解释。\n"
        "JSON 结构固定如下：\n"
        "{\n"
        "  \"result\": \"正确\",\n"
        "  \"summary\": \"整体判断说明\",\n"
        "  \"details\": [\n"
        "    {\"blank\": 1, \"standardAnswer\": \"标准答案\", \"userAnswer\": \"用户答案\", \"result\": \"正确\", \"reason\": \"判断依据\"}\n"
        "  ],\n"
        "  \"suggestion\": \"改进建议\"\n"
        "}\n"
        "result 只能是：正确 / 错误；details 必须逐个空给出。"
    )
    content = f"<挖空题干>:\n{ques}\n\n<标准答案>:\n{stdAnswer}\n\n<用户答案>:\n{userAnswer}"
    raw = _callAIModelJson(AIModelName, prompt, content, "填空题判断")
    if raw.get("_error"):
        return raw
    result = {
        "schemaVersion": "fib-judge-v1",
        "result": _normalizeEnum(raw.get("result"), ("正确", "错误"), "未判断", "填空判断结果"),
        "summary": _toText(raw.get("summary"), "暂无判断说明。"),
        "details": [],
        "suggestion": _toText(raw.get("suggestion")),
        "modelName": _toText(raw.get("_model")),
    }
    details = raw.get("details") if isinstance(raw.get("details"), list) else []
    for item in details:
        if not isinstance(item, dict):
            continue
        result["details"].append({
            "blank": _toText(item.get("blank") or item.get("index"), len(result["details"]) + 1),
            "standardAnswer": _toText(item.get("standardAnswer") or item.get("standard_answer")),
            "userAnswer": _toText(item.get("userAnswer") or item.get("user_answer")),
            "result": _normalizeEnum(item.get("result"), ("正确", "错误"), "未判断", "填空逐空结果"),
            "reason": _toText(item.get("reason")),
        })
    result["reportMarkdown"] = renderFibJudgeMarkdown(result)
    return result


def renderShortAnswerJudgeMarkdown(data):
    result = data if isinstance(data, dict) else {}
    keyPoints = result.get("keyPoints") if isinstance(result.get("keyPoints"), list) else []
    lines = [
        "### 判断结果",
        "",
        f"**判断结果**：{_toText(result.get('result'), '未判断')}",
        "",
        _toText(result.get("summary"), "暂无判断说明。"),
        "",
        "### 关键点覆盖情况",
        "",
    ]
    if keyPoints:
        for item in keyPoints:
            if not isinstance(item, dict):
                continue
            lines.append(
                f"- **{_toText(item.get('point') or item.get('name'), '关键点')}**："
                f"{_toText(item.get('coverage') or item.get('result'), '未判断')}"
            )
            reason = _toText(item.get("reason"))
            if reason:
                lines.append(f"  - 依据：{reason}")
    else:
        lines.append("- A.I. 未返回关键点覆盖明细。")

    process = _toText(result.get("process"))
    if process:
        lines.extend(["", "### 判断过程", "", process])
    suggestion = _toText(result.get("suggestion"))
    if suggestion:
        lines.extend(["", "### 改进建议", "", suggestion])
    return "\n".join(lines)


def shortAnswerJudgeJson_AI(ques, refAnswer, userAnswer, AIModelName="通义千问"):
    # 简答题 JSON 判断: 返回结构化关键点覆盖情况, 再由 renderShortAnswerJudgeMarkdown 渲染展示
    prompt = (
        "你是一名简答题批改专家。我会依次提供：<题目>、<参考答案>、<用户回答>。\n"
        "请从整体语义判断，允许等价表述和同义替换，逐条核对参考答案中的关键要点。\n"
        "每个覆盖判断都要引用题干、参考答案或用户回答中的具体内容作为锚点；资料不足时明确说明，不要推断。\n"
        "禁止使用“完全”“无任何”“严格遵循”“确保”等绝对化或评价性词语。\n"
        "只输出一个合法 JSON 对象，不要输出 Markdown，不要输出额外解释。\n"
        "JSON 结构固定如下：\n"
        "{\n"
        "  \"result\": \"部分正确\",\n"
        "  \"summary\": \"整体判断说明\",\n"
        "  \"keyPoints\": [\n"
        "    {\"point\": \"关键要点\", \"coverage\": \"已覆盖\", \"reason\": \"覆盖情况说明\"}\n"
        "  ],\n"
        "  \"process\": \"整体判断过程\",\n"
        "  \"suggestion\": \"改进建议\"\n"
        "}\n"
        "result 只能是：正确 / 部分正确 / 错误；coverage 只能是：已覆盖 / 部分覆盖 / 未覆盖。"
    )
    content = f"<题目>:\n{ques}\n\n<参考答案>:\n{refAnswer}\n\n<用户回答>:\n{userAnswer}"
    raw = _callAIModelJson(AIModelName, prompt, content, "简答题判断")
    if raw.get("_error"):
        return raw
    result = {
        "schemaVersion": "short-answer-judge-v1",
        "result": _normalizeEnum(
            raw.get("result"), ("正确", "部分正确", "错误"), "未判断", "简答判断结果"
        ),
        "summary": _toText(raw.get("summary"), "暂无判断说明。"),
        "keyPoints": [],
        "process": _toText(raw.get("process")),
        "suggestion": _toText(raw.get("suggestion")),
        "modelName": _toText(raw.get("_model")),
    }
    keyPoints = raw.get("keyPoints") if isinstance(raw.get("keyPoints"), list) else []
    for item in keyPoints:
        if not isinstance(item, dict):
            continue
        result["keyPoints"].append({
            "point": _toText(item.get("point") or item.get("name"), "关键点"),
            "coverage": _normalizeEnum(
                item.get("coverage") or item.get("result"),
                ("已覆盖", "部分覆盖", "未覆盖"),
                "未判断",
                "关键点覆盖情况",
            ),
            "reason": _toText(item.get("reason")),
        })
    result["reportMarkdown"] = renderShortAnswerJudgeMarkdown(result)
    return result


def renderExamEvaluateMarkdown(data):
    result = data if isinstance(data, dict) else {}
    strengths = result.get("strengths") if isinstance(result.get("strengths"), list) else []
    weakPoints = result.get("weakPoints") if isinstance(result.get("weakPoints"), list) else []
    advices = result.get("advices") if isinstance(result.get("advices"), list) else []
    lines = [
        "### 总体评价",
        "",
        f"**综合等级**：{_toText(result.get('overallLevel'), '未评估')}",
        f"**综合得分**：{_toText(result.get('overallScore'), '0')}",
        "",
        _toText(result.get("summary"), "暂无总体评价。"),
        "",
        "### 强项",
        "",
    ]
    if strengths:
        for item in strengths:
            if not isinstance(item, dict):
                continue
            lines.append(f"- **{_toText(item.get('name'), '未命名')}**：{_toText(item.get('evidence'), '暂无依据')}")
            suggestion = _toText(item.get("suggestion"))
            if suggestion:
                lines.append(f"  - 建议：{suggestion}")
    else:
        lines.append("- 暂无明确强项。")

    lines.extend(["", "### 弱项", ""])
    if weakPoints:
        for item in weakPoints:
            if not isinstance(item, dict):
                continue
            score = _toText(item.get("score"), "0")
            level = _toText(item.get("level"), "未评估")
            lines.append(f"- **{_toText(item.get('name'), '未命名')}**（{level}，{score}分）")
            evidence = _toText(item.get("evidence"))
            if evidence:
                lines.append(f"  - 依据：{evidence}")
            suggestion = _toText(item.get("suggestion"))
            if suggestion:
                lines.append(f"  - 建议：{suggestion}")
    else:
        lines.append("- 暂无明确弱项。")

    lines.extend(["", "### 加强建议", ""])
    if advices:
        for item in advices:
            if not isinstance(item, dict):
                continue
            lines.append(f"- **{_toText(item.get('name'), '建议')}**：{_toText(item.get('detail'), '暂无说明')}")
    else:
        lines.append("- 暂无明确加强建议。")
    return "\n".join(lines)


def examEvaluateJson_AI(examText, AIModelName="通义千问"):
    # 练习评测 JSON 模块: 返回结构化强项/弱项/建议, 再由 renderExamEvaluateMarkdown 渲染展示
    prompt = (
        "你是一名有经验的培训辅导老师。我会提供一份完整练习卷：题型、题干、选项、标准答案、用户答案、系统判定结果和已有解析。\n"
        "系统判定已经按 qAnswer 得出，请以此为准；每个判断都要能在给定数据里找到依据，不臆造题目中未出现的知识点。\n"
        "每个强项、弱项和建议都要引用具体题号或题干关键词作为锚点；资料不足时明确说明，不要推断。\n"
        "禁止使用“完全”“无任何”“严格遵循”“确保”等绝对化或评价性词语。\n"
        "只输出一个合法 JSON 对象，不要输出 Markdown，不要输出额外解释。\n"
        "JSON 结构固定如下：\n"
        "{\n"
        "  \"overallLevel\": \"合格\",\n"
        "  \"overallScore\": 70,\n"
        "  \"summary\": \"总体评价\",\n"
        "  \"strengths\": [{\"name\": \"题型或知识点\", \"evidence\": \"依据\", \"suggestion\": \"建议\"}],\n"
        "  \"weakPoints\": [{\"name\": \"题型或知识点\", \"level\": \"薄弱\", \"score\": 50, \"evidence\": \"依据\", \"suggestion\": \"建议\"}],\n"
        "  \"advices\": [{\"name\": \"建议主题\", \"detail\": \"具体建议\"}]\n"
        "}\n"
        "overallLevel 只能是：优秀 / 良好 / 合格 / 需加强；overallScore 为 0-100 的数字。"
    )
    raw = _callAIModelJson(AIModelName, prompt, examText, "练习评测")
    if raw.get("_error"):
        return raw
    result = {
        "schemaVersion": "exam-evaluate-v1",
        "overallLevel": _normalizeEnum(
            raw.get("overallLevel"), ("优秀", "良好", "合格", "需加强"), "未评估", "练习综合等级"
        ),
        "overallScore": round(_clamp(_toNumber(raw.get("overallScore"), 0), 0, 100), 1),
        "summary": _toText(raw.get("summary"), "暂无总体评价。"),
        "strengths": _normalizeInsightItems(raw.get("strengths")),
        "weakPoints": _normalizeInsightItems(raw.get("weakPoints"), withScore=True),
        "advices": [],
        "modelName": _toText(raw.get("_model")),
    }
    advices = raw.get("advices") if isinstance(raw.get("advices"), list) else []
    for item in advices:
        if not isinstance(item, dict):
            continue
        result["advices"].append({
            "name": _toText(item.get("name"), "建议"),
            "detail": _toText(item.get("detail") or item.get("suggestion")),
        })
    result["reportMarkdown"] = renderExamEvaluateMarkdown(result)
    return result


def wrongBookProfileEvaluateJson_AI(analysisText, AIModelName="通义千问"):
    # 错题集能力画像模块: 接收错题汇总文本, 返回严格 JSON 结构化画像
    # AIModelName 可选: 通义千问(默认) / Kimi / DeepSeek / OpenRouter / <model-id>
    try:
        prompt = (
            "你是一名有经验的培训辅导老师。我会提供某位学员的多源学习数据，可能包括：错题汇总、学习记录、个人题型设置、积分和考试辅助数据。\n"
            "请以错题和学习行为为主，考试数据仅作辅助参考；基于给定数据生成个人能力画像，用于后续设置练习范围。\n\n"
            "输出要求：\n"
            "- 只输出一个合法 JSON 对象，不要输出 Markdown，不要输出额外解释\n"
            "- 所有字符串使用中文，判断必须能在给定数据中找到依据，不臆造未出现的内容\n"
            "- 禁止使用“完全”“无任何”“严格遵循”“确保”等绝对化或评价性词语\n"
            "- overallLevel 只能是：优秀 / 良好 / 合格 / 需加强\n"
            "- overallScore 为 0-100 的数字\n"
            "- chapters 和 questionTypes 必须是对象数组，每个对象都要包含 name/weight/priority/reason，不能只输出字符串数组\n"
            "- chapters 的 name 从输入数据中出现过的章节里选择，questionTypes 的 name 从输入数据的题型分布里选择，不要创造新名称\n"
            "- weight 为 1-10 的数字，priority 为 1-10 的数字，数值越大越优先\n"
            "- sources 中 wrong/unlearned/normal 为 0-1 的小数，分别代表错题巩固、未学习题、普通题库比例\n"
            "- suggestedCount 为 1-100 的整数\n\n"
            "JSON 结构固定如下：\n"
            "{\n"
            "  \"overallLevel\": \"合格\",\n"
            "  \"overallScore\": 70,\n"
            "  \"summary\": \"总体评价\",\n"
            "  \"strengths\": [{\"name\": \"题型或章节\", \"evidence\": \"依据\", \"suggestion\": \"建议\"}],\n"
            "  \"weakPoints\": [{\"name\": \"题型或章节\", \"level\": \"薄弱\", \"score\": 50, \"evidence\": \"依据\", \"suggestion\": \"建议\"}],\n"
            "  \"trainingScope\": {\n"
            "    \"chapters\": [{\"name\": \"章节\", \"weight\": 8, \"priority\": 1, \"reason\": \"原因\"}],\n"
            "    \"questionTypes\": [{\"name\": \"题型\", \"weight\": 8, \"priority\": 1, \"reason\": \"原因\"}],\n"
            "    \"sources\": {\"wrong\": 0.4, \"unlearned\": 0.2, \"normal\": 0.4},\n"
            "    \"suggestedCount\": 20\n"
            "  }\n"
            "}"
        )
        profile = _callAIModelJson(AIModelName, prompt, analysisText, "能力画像")
        if profile.get("_error"):
            return profile
        profile["_model"] = AIModelName
        return profile
    except Exception as e:
        logging.error(f"An error occurred while generating ability profile JSON with {AIModelName}: {e}")
        return {"_error": f"【错误】{AIModelName} 能力画像生成失败: {e}"}


def _openRouterErrorHint(error):
    """按 OpenRouter 返回的错误类型给出针对性提示，避免误导用户检查配额。"""
    message = str(error).lower()
    if "404" in message or "no longer available" in message or "no provider" in message:
        return "；该模型已下线或无可用供应商，请在模型列表中选择其他模型"
    if "401" in message or "invalid api key" in message or "authentication" in message:
        return "；请检查 OpenRouter API Key 配置"
    if "402" in message or "429" in message or "insufficient" in message or "quota" in message or "credit" in message:
        return "；OpenRouter 账户余额或配额不足，请充值后重试"
    return "；请检查 OpenRouter 配置和配额"


def _callAIModelJson(AIModelName, systemPrompt, content, errorLabel, useModel="", thinking=False):
    modelConf = {
        "通义千问": {"key": "tyqw", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen-max"},
        "Kimi": {"key": "kimi", "base_url": "https://api.moonshot.cn/v1", "model": "kimi-k3.1-pro"},
        "DeepSeek": {"key": "deepseek", "base_url": "https://api.deepseek.com", "model": "deepseek-flash"},
        "OpenRouter": {"key": "openrouter", "base_url": "https://openrouter.ai/api/v1", "model": ""},
    }
    # AIModelName 形如 "OpenRouter / qwen/qwen4-max" 时, 拆出厂商与具体 model id
    providerName = AIModelName
    if AIModelName.startswith("OpenRouter / "):
        providerName = "OpenRouter"
        useModel = AIModelName.split(" / ", 1)[1]
    conf = modelConf.get(providerName)
    if not conf:
        return {"_error": f"不支持的模型: {AIModelName}"}

    client = None
    try:
        aikey = getEncryptKeys(conf["key"])
        client = make_openai_client(api_key=aikey, base_url=conf["base_url"])
        resolvedModel = _toText(useModel, conf["model"])
        if not resolvedModel:
            raise ValueError("OpenRouter 未指定有效模型")
        requestArgs = {
            "model": resolvedModel,
            "messages": [
                {"role": "system", "content": systemPrompt},
                {"role": "user", "content": content},
            ],
            "temperature": 1 if providerName == "Kimi" else 0.1,
            "stream": False,
        }
        if providerName == "通义千问":
            requestArgs["response_format"] = {"type": "json_object"}
            if thinking:
                requestArgs["extra_body"] = {"enable_thinking": True}
        if providerName == "DeepSeek":
            requestArgs["extra_body"] = {
                "thinking": {"type": "enabled" if thinking else "disabled"},
                "reasoning_effort": "high" if thinking else "none",
            }

        lastError = None
        for attempt in range(2):
            try:
                response = client.chat.completions.create(**requestArgs)
                data = extractJsonObject(response.choices[0].message.content)
                if not isinstance(data, dict):
                    raise ValueError("A.I. 返回的 JSON 顶层不是对象")
                data["_model"] = AIModelName
                return data
            except Exception as e:
                lastError = e
                logging.warning("第 %d 次生成 %s JSON 失败: %s", attempt + 1, errorLabel, e)
                if attempt == 0:
                    time.sleep(0.5)
        raise lastError
    except Exception as e:
        logging.error(f"An error occurred while generating {errorLabel} JSON with {AIModelName}: {e}")
        hint = _openRouterErrorHint(e) if providerName == "OpenRouter" else ""
        return {"_error": f"【错误】{AIModelName} {errorLabel}生成失败: {e}{hint}"}
    finally:
        if client is not None:
            try:
                client.close()
            except Exception:
                pass
