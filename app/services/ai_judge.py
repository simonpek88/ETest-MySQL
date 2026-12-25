# coding utf-8
"""A.I. 判分、解析与模型 JSON 调用。

从 commFunc.py 拆出的内聚簇：对外暴露 JSON 判分入口、解析持久化和
答案一致性判断；内部复用 commFunc 的 SQL helper 与密钥读取。
"""
import json
import logging
import os
import re
import time
from pathlib import Path

from app.db import session
from app.services.ai_http import make_cached_openai_client, make_openai_client
from app.services.ai_local import get_local_config, local_server_available, strip_think
from app.services.rag_client import choice_options, displaySource
from commFunc import (
    _normalizeEnum,
    _toText,
    execute_sql,
    execute_sql_and_commit,
    getEncryptKeys,
)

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
    "- 题干指明具体规程、作业或表格时，只以该规程/作业/表格对应条款为准；其他章节的相似数值或同一表格的其他行/列不构成反例。\n"
    "- 判断题按实质内容核对，不因概括性表述或简称判错；不得把表格某一行或某一列的内容嫁接到另一行/列。\n"
    "- 注意“不应该”“不属于”等否定式问句：先逐项确认符合/不符合，再给出结论，结论与逐项判断必须一致。\n"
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

# 本地 4B 小模型严格 JSON 能力弱、输出长了会截断；用短提示词强制短答案
LOCAL_AI_ANALYSIS_PROMPT = (
    "你是题库解析助手。只输出一个合法 JSON 对象，不要 Markdown，不要解释，不要思考过程。\n"
    "必须严格按这个结构输出：{\"answerCheck\":\"一致\",\"conclusionAnswer\":\"题库标准答案\",\"analysisMarkdown\":\"简短解析\",\"hasEvidence\":false}\n"
    "规则：\n"
    "- answerCheck 只能填“一致”。\n"
    "- conclusionAnswer 必须填题库标准答案，不要改写。\n"
    "- analysisMarkdown 不超过 120 个汉字，先写依据再写结论；禁止逐项展开，禁止复述标准答案作为理由。\n"
    "- 有背景材料时，在依据句末写「依据：文件名 §条款号」；没有材料则 hasEvidence=false。\n"
    "- 只输出 JSON，不要代码块，不要多余文字。"
)

LOCAL_AI_ANALYSIS_BLIND_PROMPT = (
    "你是题库解析助手。只输出一个合法 JSON 对象，不要 Markdown，不要解释，不要思考过程。\n"
    "必须严格按这个结构输出：{\"conclusionAnswer\":\"你判断的答案\",\"analysisMarkdown\":\"简短解析\",\"hasEvidence\":false}\n"
    "规则：\n"
    "- conclusionAnswer 按题型填：单选字母、多选逗号分隔字母、判断题填“正确/错误”、填空题用分号分隔。\n"
    "- analysisMarkdown 不超过 120 个汉字，先写依据再写结论；禁止逐项展开。\n"
    "- 只根据题干和背景材料判断，有材料时在依据句末写「依据：文件名 §条款号」。\n"
    "- 只输出 JSON，不要代码块，不要多余文字。"
)


# 逐项解析 schema（仅在线模型使用；本地 4B 输出复杂 JSON 会失败，保持旧短提示词）
# 新旧字段并存：optionAnalysis / basis / missing_basis / errorSpan 均可选，
# 缺失时前端回退旧 Markdown 渲染，不影响已有流程。
OPTION_ANALYSIS_SCHEMA_NOTE = (
    "【逐项解析（选择题/判断题尽量提供）】\n"
    "- 选择题：用 optionAnalysis 数组覆盖全部选项，每个选项恰好一条、key 用对应大写字母（A/B/C/D…）且不得重复或遗漏；每项 {\"key\":\"A\",\"verdict\":\"correct|wrong\","
    "\"why\":\"依据材料说明为何对/错\",\"flaw\":\"数值偏差|顺序颠倒|概念混淆|条件缺失|张冠李戴（仅错误项填）\","
    "\"basis_idx\":0}；basis_idx 指向 basis 数组下标，不要编造。\n"
    "- 判断题：用 errorSpan 填题干里错误的原文字段、correctForm 填材料里的正确表述；若判断为正确则 errorSpan 留空。\n"
    "- basis 数组：每项 {\"text\":\"逐字来自材料原文的短句\",\"source\":\"文件名 §条款号\"}；"
    "text 必须是材料原文，不能改写。\n"
    "- source 必须写数字式条款号（如 2.4.1.4.1），不得写知识点编号或只写文件名。\n"
    "- 否定式题干（如“不应该”“不属于”）先逐项核对是否符合题干要求再定 verdict，optionAnalysis 中 verdict=correct 的选项必须与 conclusionAnswer 一致。\n"
    "- missing_basis：材料确实没覆盖判断依据时置 true，不要编造 basis 或数值。\n"
    "- 下面的 conclusionAnswer / analysisMarkdown 仍必填，analysisMarkdown 用一句话总结。"
)

QUESTION_SOURCE_TABLES = ("questions", "commquestions", "morepractise", "favques")
DOUBTABLE_SOURCES = ("questions", "commquestions")


AI_ANALYSIS_FORBIDDEN_WORDS = ("完全", "无任何", "严格遵循", "确保")


def extractJsonObject(text):
    content = strip_think("" if text is None else str(text)).strip()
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


# ===== 依据可校验：引用标注的存在性与原文重叠校验 =====
# 解析里的引用标注形如「依据：文件名 §2.4.1（引用号 BJ-0123）」或「引用号 BJ-0123」
_BASIS_EVIDENCE_RE = re.compile(r"(?:引用号|编号)\s*([A-Z]{2,}-\d{3,6})", re.IGNORECASE)
_BASIS_CLAUSE_RE = re.compile(r"§\s*([0-9]+(?:\.[0-9]+){1,5}|[A-Za-z]\.[0-9]+(?:\.[0-9]+)*)")
_BASIS_OVERLAP_MIN = 0.25


def _norm_clause(value):
    return re.sub(r"\s+", "", str(value or "")).strip().replace("．", ".")


def _extract_clause_no(value):
    """提取数字条款号，兼容"预案1-xx §2.4.1"这类带方案前缀的写法。"""
    clause = _norm_clause(value)
    match = re.search(r"§\s*([0-9]+(?:\.[0-9]+){1,5}|[A-Za-z]\.[0-9]+(?:\.[0-9]+)*)", clause)
    if match:
        return match.group(1)
    match = re.match(r"^([0-9]+(?:\.[0-9]+){1,5}|[A-Za-z]\.[0-9]+(?:\.[0-9]+)*)", clause)
    return match.group(1) if match else ""


def _is_evidence_reference(ref):
    """只有带真实条款号的原文块才可作为解析依据。"""
    if not isinstance(ref, dict):
        return False
    if ref.get("layer") == "supplement" or ref.get("doc_type") == "ai_supplement" \
            or ref.get("type") == "md_supplement":
        return False
    clause = _norm_clause(ref.get("clause", ""))
    if not clause or clause.startswith("知识点"):
        return False
    return bool(_extract_clause_no(clause))


is_evidence_reference = _is_evidence_reference


def _norm_basis_text(s):
    """规范化文本用于原文比对：去空白、统一全半角标点。"""
    s = str(s or "").lower()
    s = re.sub(r"\s+", "", s)
    trans = {
        "；": ";", "：": ":", "，": ",", "、": ",", "（": "(", "）": ")",
        "【": "[", "】": "]", "“": "\"", "”": "\"", "‘": "'", "’": "'",
        "％": "%", "．": ".", "。": ".",
    }
    return "".join(trans.get(ch, ch) for ch in s)


def _basis_bigrams(s):
    s = _norm_basis_text(s)
    return {s[i:i + 2] for i in range(len(s) - 1)} if len(s) >= 2 else set()


def verify_basis_quotes(analysis_text, references):
    """校验解析里的引用标注是否指向真实材料、解析句是否与材料有原文重叠。

    references: list[dict]，每项至少含 text，通常含 evidence_id / clause / source。
    返回 dict: ok / checked / bad_quotes / coverage / note。
    - 没有引用标注时 checked=0、ok=True，不误伤无标注解析。
    - 引用号不在材料里、或解析句与材料原文重叠过低 → 记入 bad_quotes。
    - 只做原文子串/重叠校验，不做语义判断；数值溯源由第二步 verify_numbers 负责。
    """
    text = str(analysis_text or "")
    refs = [r for r in (references or []) if isinstance(r, dict)]
    if not text or not refs:
        return {"ok": True, "checked": 0, "bad_quotes": [], "coverage": 1.0,
                "note": "无材料或解析，跳过校验"}

    evidenceRefs = [r for r in refs if _is_evidence_reference(r)]
    by_evidence = {str(r.get("evidence_id", "")): r for r in evidenceRefs if r.get("evidence_id")}
    by_clause = {}
    for r in evidenceRefs:
        clause = _extract_clause_no(r.get("clause", ""))
        if clause:
            by_clause.setdefault(clause, r)
    supplementIds = {
        str(r.get("evidence_id", "")) for r in refs
        if not _is_evidence_reference(r) and r.get("evidence_id")
    }

    checked = 0
    bad = []
    sentences = [s.strip() for s in re.split(r"(?<=[。；;！？!?\n])", text) if s.strip()]
    for sentence in sentences:
        ev_ids = _BASIS_EVIDENCE_RE.findall(sentence)
        clauses = _BASIS_CLAUSE_RE.findall(sentence)
        if not ev_ids and not clauses:
            continue
        if not clauses:
            bad.append({"reason": "依据未标注数字式条款号", "quote": "",
                        "sentence": sentence[:80]})
            continue
        candidates = []
        for eid in ev_ids:
            if eid in supplementIds:
                bad.append({"reason": "引用指向讲解层材料，不能作为条款依据", "quote": eid,
                            "sentence": sentence[:80]})
            elif eid in by_evidence:
                candidates.append(by_evidence[eid])
            else:
                bad.append({"reason": "引用号不在依据层材料中", "quote": eid,
                            "sentence": sentence[:80]})
        for clause in clauses:
            norm_clause = _norm_clause(clause)
            if norm_clause in by_clause:
                candidates.append(by_clause[norm_clause])
            else:
                bad.append({"reason": "条款号不在依据层材料中", "quote": norm_clause,
                            "sentence": sentence[:80]})
        if not candidates:
            continue
        checked += 1
        ref_text = " ".join(str(r.get("text", "")) for r in candidates)
        sent_bg = _basis_bigrams(sentence)
        ref_bg = _basis_bigrams(ref_text)
        overlap = len(sent_bg & ref_bg) / len(sent_bg) if sent_bg else 0.0
        if overlap < _BASIS_OVERLAP_MIN:
            bad.append({"reason": f"与材料原文重叠过低({overlap:.2f})", "quote": "",
                        "sentence": sentence[:80]})

    coverage = 1.0 - (len(bad) / checked) if checked else 1.0
    return {
        "ok": not bad,
        "checked": checked,
        "bad_quotes": bad[:10],
        "coverage": round(max(0.0, coverage), 3),
        "note": "",
    }


# ===== 数值溯源：解析里的参数数值必须在材料/题干/选项里出现过 =====
# 只匹配"数字+单位"这种参数型数值，纯数字（条款号/引用号/序号/章号）不算
_NUMBER_RE = re.compile(
    r"\d+(?:\.\d+)?\s*(?:"
    r"mpa|kpa|pa|m³/h|m3/h|m³|m3|mm|cm|km|米|Ω|欧姆|℃|%|"
    r"v|kv|a|ma|w|kw|r/min|转/分|滴/分|小时|分钟|秒|次|处|人"
    r")",
    re.IGNORECASE,
)


def _extract_number_tokens(text):
    """抽取带单位的数值 token，规范化后便于比对。"""
    return [_norm_basis_text(m.group(0)) for m in _NUMBER_RE.finditer(str(text or ""))]


def verify_numbers(analysis_text, references, question="", options=""):
    """校验解析里的参数数值是否都能在材料/题干/选项里找到来源。

    references: list[dict]，每项至少含 text。
    返回 dict: ok / total / bad_numbers / note。
    - 只校验"数字+单位"型参数，条款号/引用号/序号不参与。
    - 允许集合来自 references[].text + 题干 + 选项，规范化后比对。
    - 数值写法差异（如 0.1MPa vs 0.1 MPa；1MPa vs 1.0MPa）通过去空格和数值归一处理。
    """
    analysis = str(analysis_text or "")
    tokens = _extract_number_tokens(analysis)
    if not tokens:
        return {"ok": True, "total": 0, "bad_numbers": [], "note": "解析无参数数值"}

    allowed_text = " ".join(
        str(r.get("text", "")) for r in (references or [])
        if isinstance(r, dict) and _is_evidence_reference(r)
    )
    allowed_text = " ".join([allowed_text, str(question or ""), str(options or "")])
    allowed = set(_extract_number_tokens(allowed_text))

    # 数值归一：0.1MPa 与 0.10MPa、1MPa 与 1.0MPa 视为同一数值
    def key(token):
        m = re.match(r"(\d+(?:\.\d+)?)(.+)", token)
        if not m:
            return token
        num = m.group(1)
        if "." in num:
            num = num.rstrip("0").rstrip(".")
        return num + m.group(2)

    allowed_keys = {key(t) for t in allowed}
    bad = []
    for token in tokens:
        if token not in allowed and key(token) not in allowed_keys:
            bad.append(token)
    return {
        "ok": not bad,
        "total": len(tokens),
        "bad_numbers": sorted(set(bad))[:10],
        "note": "",
    }


# ===== 逐项解析结构校验：完整性 / basis_idx 越界 / basis 原文子串 =====
_VALID_FLAWS = {"数值偏差", "顺序颠倒", "概念混淆", "条件缺失", "张冠李戴"}


def render_option_analysis_markdown(result, qType, options, use_rag=False):
    """把逐项解析结构渲染成 Markdown；无新字段时返回空串（前端回退旧 analysisMarkdown）。

    只在有 optionAnalysis 或 errorSpan 时渲染，避免影响本地 4B（不提供新字段）。
    use_rag=False 时（未开知识库背景检索）不声称已登记知识缺口——缺口只在开 RAG 时登记。
    """
    option_analysis = result.get("optionAnalysis")
    basis = result.get("basis") if isinstance(result.get("basis"), list) else []
    error_span = str(result.get("errorSpan", "")).strip()
    correct_form = str(result.get("correctForm", "")).strip()
    missing_basis = bool(result.get("missing_basis", False))

    lines = []
    if isinstance(option_analysis, list) and option_analysis:
        lines.append("**逐项解析**")
        for item in option_analysis:
            if not isinstance(item, dict):
                continue
            key = str(item.get("key", "")).strip().upper()
            verdict = str(item.get("verdict", "")).strip().lower()
            why = str(item.get("why", "")).strip()
            flaw = str(item.get("flaw", "")).strip()
            mark = "✓" if verdict == "correct" else "✗"
            label = f"**{key}** {mark}"
            if flaw:
                label += f" · {flaw}"
            # basis_idx 越界只降级标注，不判失败（模型常编造 idx，但 why/basis 本身有效）
            idx = item.get("basis_idx")
            if idx is not None and basis:
                try:
                    iv = int(idx)
                    if iv < 0 or iv >= len(basis):
                        label += " · :orange[依据标注异常]"
                except (TypeError, ValueError):
                    label += " · :orange[依据标注异常]"
            lines.append(f"- {label}：{why}" if why else f"- {label}")
        if basis:
            lines.append("")
            lines.append("**依据**")
            for i, b in enumerate(basis):
                if isinstance(b, dict):
                    lines.append(f"- [{i}] {b.get('text', '')}（{displaySource(b.get('source', ''))}）")
    elif "判断" in str(qType or "") and (error_span or correct_form):
        lines.append("**逐项解析**")
        if error_span:
            lines.append(f"- 题中错误表述：~~{error_span}~~")
        if correct_form:
            lines.append(f"- 正确表述：{correct_form}")
    else:
        return ""

    if missing_basis:
        lines.append("")
        if use_rag:
            lines.append(":orange[知识库材料未覆盖该考点，已登记知识缺口（管理员可在「知识点补充」中补充材料）]")
        else:
            lines.append(":orange[知识库材料未覆盖该考点；如需补充材料，请开启知识库背景检索后重新解析。]")
    return "\n".join(lines)


def verify_option_analysis(raw, qType, options, references):
    """校验逐项解析结构（可选字段，缺失时返回 present=False 不判失败）。

    硬失败项（issues → ok=False）：basis[].text 非材料原文、缺 key、verdict/flaw 非法、
    选择题 optionAnalysis 未覆盖所有选项。
    降级警告（warnings，不影响 ok）：basis_idx 越界/非数字——模型常编造 idx，
    但 why/basis 本身有效，渲染时标注"依据标注异常"即可。
    判断题：不要求 optionAnalysis，跳过完整性检查。
    missing_basis=true 时标记 needs_review（进人工队列）。
    返回 dict: present / ok / needs_review / issues / warnings / option_count。
    """
    opt_analysis = raw.get("optionAnalysis")
    basis = raw.get("basis")
    missing_basis = bool(raw.get("missing_basis", False))
    # 判断题只校验 errorSpan 存在性，不作为逐项结构
    if not opt_analysis and not basis and not missing_basis:
        return {"present": False, "ok": True, "needs_review": False,
                "issues": [], "warnings": [], "option_count": 0}

    issues = []
    warnings = []
    basis_list = basis if isinstance(basis, list) else []
    evidenceRefs = [r for r in (references or []) if _is_evidence_reference(r)]
    refs_text = " ".join(str(r.get("text", "")) for r in evidenceRefs)
    refs_norm = _norm_basis_text(refs_text)
    evidenceClauses = {_extract_clause_no(r.get("clause", "")) for r in evidenceRefs}

    for i, b in enumerate(basis_list):
        if not isinstance(b, dict):
            issues.append(f"basis[{i}] 不是对象")
            continue
        btext = str(b.get("text", "")).strip()
        if not btext:
            issues.append(f"basis[{i}] 缺 text")
        elif _norm_basis_text(btext) not in refs_norm:
            issues.append(f"basis[{i}] 不是材料原文")
        source = str(b.get("source", "")).strip()
        match = re.search(r"§\s*([0-9]+(?:\.[0-9]+){1,5}|[A-Za-z]\.[0-9]+(?:\.[0-9]+)*)", source)
        if not match or _norm_clause(match.group(1)) not in evidenceClauses:
            issues.append(f"basis[{i}] 依据条款号无效")

    opt_count = 0
    if isinstance(opt_analysis, list):
        opt_count = len(opt_analysis)
        opt_keys = set()
        for i, item in enumerate(opt_analysis):
            if not isinstance(item, dict):
                issues.append(f"optionAnalysis[{i}] 不是对象")
                continue
            key = str(item.get("key", "")).strip().upper()
            if not key:
                issues.append(f"optionAnalysis[{i}] 缺 key")
            opt_keys.add(key)
            verdict = str(item.get("verdict", "")).strip().lower()
            if verdict not in ("correct", "wrong"):
                issues.append(f"选项{key} verdict 非法")
            flaw = str(item.get("flaw", "")).strip()
            if flaw and flaw not in _VALID_FLAWS:
                issues.append(f"选项{key} flaw 非法")
            idx = item.get("basis_idx")
            if idx is not None:
                try:
                    iv = int(idx)
                    if iv < 0 or iv >= len(basis_list):
                        warnings.append(f"选项{key} basis_idx 越界")
                except (TypeError, ValueError):
                    warnings.append(f"选项{key} basis_idx 非数字")
        # 覆盖完整性：判断题不检查（无 ABCD 选项）；选择题才要求覆盖
        is_judge = "判断" in str(qType or "")
        expected = len(choice_options(options, "单选题"))
        if not is_judge and expected and len(opt_keys) < expected:
            issues.append(f"逐项不完整（{len(opt_keys)}/{expected}）")
    elif opt_analysis is not None:
        issues.append("optionAnalysis 不是数组")

    return {
        "present": True,
        "ok": not issues,
        "needs_review": missing_basis or bool(issues),
        "issues": issues[:10],
        "warnings": warnings[:10],
        "option_count": opt_count,
    }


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
                      context="", AIModelName="通义千问", useModel="", thinking=False, blind=False,
                      references=None):
    content = build_ai_analysis_content(
        question, options, qType, standardAnswer, qid, chapter, existingAnalysis, context,
        include_answer=not blind, include_existing=not blind,
    )
    isLocal = AIModelName == "本地大模型"
    systemPrompt = (
        (LOCAL_AI_ANALYSIS_BLIND_PROMPT if blind else LOCAL_AI_ANALYSIS_PROMPT)
        if isLocal else
        (AI_ANALYSIS_BLIND_PROMPT if blind else AI_ANALYSIS_PROMPT) + "\n\n" + OPTION_ANALYSIS_SCHEMA_NOTE
    )
    raw = _callAIModelJson(
        AIModelName,
        systemPrompt,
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
    # 逐项解析结构（可选字段，在线模型提供；本地 4B 不提供时保持旧行为）
    for field in ("optionAnalysis", "basis", "missing_basis", "errorSpan", "correctForm"):
        if field in raw:
            result[field] = raw[field]
    if references:
        struct_check = verify_option_analysis(raw, qType, options, references)
        result["_structCheck"] = struct_check
    # 依据可校验：解析里的引用标注必须指向真实检索材料，且解析句与材料有原文重叠
    if references:
        basis_check = verify_basis_quotes(result["analysisMarkdown"], references)
        result["_basisCheck"] = basis_check
        if not basis_check.get("ok"):
            result["hasEvidence"] = False
    # 数值溯源：解析里的参数数值必须在材料/题干/选项里出现过
    if references:
        number_check = verify_numbers(
            result["analysisMarkdown"], references,
            question=question, options=options,
        )
        result["_numberCheck"] = number_check
        if not number_check.get("ok"):
            result["hasEvidence"] = False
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
    opt_list = choice_options(options, "单选题")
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


def wrongBookProfileEvaluateJson_AI(analysisText, AIModelName="通义千问"):
    # 错题集能力画像模块: 接收错题汇总文本, 返回严格 JSON 结构化画像
    # AIModelName 可选: 通义千问(默认) / DeepSeek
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


def _callAIModelJson(AIModelName, systemPrompt, content, errorLabel, useModel="", thinking=False):
    modelConf = {
        "通义千问": {"key": "tyqw", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen3.8-flash"},
        "DeepSeek": {"key": "deepseek", "base_url": "https://api.deepseek.com", "model": "deepseek-flash"},
        "Hy4-Flash": {"key": "tencent_tokenhub", "base_url": "https://tokenhub.tencentmaas.com/v1", "model": "hy4-flash"},
    }
    providerName = AIModelName
    # 本地模式总开关兜底：本地模式下禁止发起任何在线 A.I. 调用
    try:
        from app.services.ai_mode import is_local_mode
        if is_local_mode() and providerName != "本地大模型":
            return {"_error": "【错误】当前为本地模式，在线 A.I. 调用已停用。请在「知识库检索设置」切回在线模式。"}
    except Exception:
        pass
    if providerName == "本地大模型":
        localConf = get_local_config()
        conf = {"key": None, "base_url": localConf["base_url"], "model": localConf["model"]}
        if not local_server_available():
            return {"_error": "【错误】本地模型服务未启动，请先运行本地模型启动脚本"}
    else:
        conf = modelConf.get(providerName)
    if not conf:
        return {"_error": f"不支持的模型: {AIModelName}"}

    client = None
    try:
        aikey = getEncryptKeys(conf["key"]) if conf["key"] else "local"
        if providerName == "本地大模型":
            client = make_cached_openai_client(api_key=aikey, base_url=conf["base_url"])
        else:
            client = make_openai_client(api_key=aikey, base_url=conf["base_url"])
        resolvedModel = _toText(useModel, conf["model"])
        if not resolvedModel:
            raise ValueError("未指定有效模型")
        requestArgs = {
            "model": resolvedModel,
            "messages": [
                {"role": "system", "content": systemPrompt},
                {"role": "user", "content": content},
            ],
            "temperature": 0.1,
            "stream": False,
        }
        if providerName == "本地大模型":
            # Qwen3.5 模板只认 chat_template_kwargs，正文里的 /no_think 无效；
            # 同时限制输出长度，避免 CPU 上生成几千 token 后撞到客户端超时
            requestArgs["max_tokens"] = 1024
            requestArgs["extra_body"] = {"chat_template_kwargs": {"enable_thinking": False}}
        if providerName == "通义千问":
            requestArgs["response_format"] = {"type": "json_object"}
            # qwen3.8-flash 是混合思考模型，官方默认开启思考；no-thinking 必须显式传 False，
            # 否则默认走思考模式变慢变贵
            requestArgs["extra_body"] = {"enable_thinking": bool(thinking)}
        if providerName == "DeepSeek":
            requestArgs["extra_body"] = {
                "thinking": {"type": "enabled" if thinking else "disabled"},
                "reasoning_effort": "high" if thinking else "none",
            }
        if providerName == "Hy4-Flash":
            requestArgs["response_format"] = {"type": "json_object"}
            requestArgs["extra_body"] = {"thinking": {"type": "enabled" if thinking else "disabled"}}

        lastError = None
        for attempt in range(1 if providerName == "本地大模型" else 2):
            try:
                response = client.chat.completions.create(**requestArgs)
                rawText = response.choices[0].message.content or ""
                if providerName == "本地大模型":
                    try:
                        dumpPath = Path(os.environ.get("ETEST_LOCAL_RAW_DUMP", r"D:\Local_LLM\last_raw.txt"))
                        dumpPath.parent.mkdir(parents=True, exist_ok=True)
                        dumpPath.write_text(rawText, encoding="utf-8")
                    except Exception:
                        pass
                data = extractJsonObject(rawText)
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
        return {"_error": f"【错误】{AIModelName} {errorLabel}生成失败: {e}"}
    finally:
        # 本地客户端是复用的，不能关闭；在线客户端仍按原逻辑关闭
        if client is not None and providerName != "本地大模型":
            try:
                client.close()
            except Exception:
                pass
