# -*- coding: utf-8 -*-
"""本地知识库文档解析与切片（多来源）。

按各来源目录扫描 docx，按条款编号切分正文；表格采用“父块元数据 +
自包含行子块”的结构化切片，生成带来源、版本和出处的 chunk。不改变源文件，只读。
"""
import hashlib
import json
import logging
import os
import re
import tempfile
import zipfile
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn

from .config import SETTINGS, data_path
from .config import docs_root as resolve_docs_root

logger = logging.getLogger(__name__)

# 数值条款：支持 GB/PDF 转换后常见的 “4 . 1 . 1” 带空格格式
CLAUSE_RE = re.compile(r"^\s*(\d+(?:\s*[.．]\s*\d+){1,5})\s*(.*)$")
TOP_CLAUSE_RE = re.compile(r"^\s*(\d{1,2})\s*(?:[.、．]\s*|\s+)(\S.*)$")
# 无空格的顶级编号标题，如 “1范围”
ATTACHED_TOP_CLAUSE_RE = re.compile(r"^\s*(\d{1,2})([\u4e00-\u9fff].*)$")
# 附录条款号，如 A.1、B.2.3
APPENDIX_CLAUSE_RE = re.compile(r"^\s*([A-Z])\s*\.\s*(\d+(?:\s*[.．]\s*\d+)*)\s*(.*)$")
# 中文条款：第一章 / 第一节 / 第一条
CN_CLAUSE_RE = re.compile(
    r"^\s*第\s*([一二三四五六七八九十百千零〇两\d]+)\s*(章|节|条)\s*(.*)$"
)
# 附录/附件标题：附 录 A、附件一、《...》
APPENDIX_HEAD_RE = re.compile(
    r"^\s*附\s*([录件])\s*([A-Za-z一二三四五六七八九十\d]*)\s*[：:]?\s*(.*)$"
)
# 页眉页脚等版式噪声行
PAGE_NOISE_RE = re.compile(
    r"^(?:GB/?T?\s*\d+(?:\.\d+)*\s*[—\-–]\s*\d{4}"
    r"|第?\s*\d+\s*页(?:\s*共\s*\d+\s*页)?"
    r"|\d+\s*/\s*\d+"
    r"|[—\-–]\s*\d+\s*[—\-–])$"
)
FRONT_MATTER_RE = re.compile(r"^(?:前\s*言|目\s*次|目\s*录|修订说明|修订记录)$")
TOC_LINE_RE = re.compile(
    r"(?:[.．·…]\s*){3,}\s*\d+\s*$|(?:…\s*){2,}\s*\d+\s*$"
)
# 同一段落中合并的多条法条：仅在句末标点后、且“第X条”后跟空格的条首处切分
INLINE_ARTICLE_SPLIT_RE = re.compile(
    r"(?<=[。；;）)])\s*(?=第[一二三四五六七八九十百千零〇两\d]+条\s)"
)
TEMPLATE_NOISE_RE = re.compile(
    r"规程编号|版本号\s*[：:]|生效日期\s*[：:]|修订记录\s*[：:]|分发号\s*[：:]"
    r"|文件编号\s*[：:]|制订部门\s*[：:]|施行日期\s*[：:]"
)
# 程序/制度类文档常见的无编号一级标题
PROGRAM_HEADING_RE = re.compile(
    r"^(?:目的|适用范围|职责|工作程序|管理要求|基本管理要求|管理内容|相关文件|"
    r"相关记录|术语和定义|引用文件|编制依据|检查与考核|附则|总则)$"
)
# 应急预案一类文档：方案名本身是一级标题，且内部编号会在不同方案间重复
PLAN_HEADING_RE = re.compile(
    r"^(?:北京站|天津站|武清站|总控室|调控中心|京站|本站).{0,35}(?:处置方案|应急预案)$"
)
# 无空格编号后紧跟的量词/单位，避免把 “3个…”“2倍…” 当成条款标题
QUANTITY_WORD_RE = re.compile(
    r"^(?:个|次|台|套|条|项|种|年|月|日|号|倍|人|米|千米|公里|小时|分钟|秒|%|‰|℃)"
)
# Markdown 补充材料：按三级标题切独立知识点/流程卡，二级标题作为主题路径
MD_HEADING_RE = re.compile(r"^\s*(#{1,6})\s+(.*?)\s*$")
MD_EXCLUDED_SECTION_RE = re.compile(r"审核记录|排除在可入库正文之外")
MD_EVIDENCE_LABEL = "原文证据与来源"
MD_SOURCE_RE = re.compile(r"(《.+?》.*)$")
MD_QUOTE_RE = re.compile(r"「(.+?)」")

# 长条款拆分预算：超过阈值才拆分，子块目标长度，均为当前 embedding tokenizer 计数
CLAUSE_SPLIT_THRESHOLD_TOKENS = 420
CLAUSE_TARGET_TOKENS = 320
CLAUSE_SPLITTER_SEPARATORS = ("。", "；", ";", "！", "？", "!", "?")
# 默认按 512 token 上限切分；可由 models.embedding_max_tokens 覆盖。
# 给标题/表头/表格行预留安全边界，避免 index_text 被 embedding 截断。
DEFAULT_EMBED_TOKEN_LIMIT = 512
EMBED_SAFE_MARGIN = 24
INDEX_PREFIX_TOKEN_BUDGET = 96
TABLE_PREFIX_TOKEN_BUDGET = 160
TABLE_HEADING_TOKEN_BUDGET = 64
TABLE_HEADER_TOKEN_BUDGET = 64
TABLE_TITLE_TOKEN_BUDGET = 48

_TOKENIZER = None
_TOKENIZER_FAILED = False


def get_embed_token_limit():
    """读取当前 embedding 的输入 token 上限；配置缺失或异常时回退 512。"""
    value = (SETTINGS.get("models", {}) or {}).get(
        "embedding_max_tokens", DEFAULT_EMBED_TOKEN_LIMIT
    )
    try:
        limit = int(value)
    except (TypeError, ValueError):
        return DEFAULT_EMBED_TOKEN_LIMIT
    return limit if 64 <= limit <= 32768 else DEFAULT_EMBED_TOKEN_LIMIT


def is_template_noise(chunk):
    """无条款号且包含模板页脚/表头字段的切片，不进入索引。"""
    clause = (chunk.get("clause") or "").strip()
    text = chunk.get("text") or ""
    return not clause and bool(TEMPLATE_NOISE_RE.search(text))


# 两行拆分的附件/附录标题：首行“附件N/附录X”，次行无编号的方案名。
# 这类块没有正文，检索侧的标题判定会因方案名不在 heading_path 而漏过滤。
_APPENDIX_TITLE_LINE_RE = re.compile(
    r"^附\s*[录件]\s*[A-Za-z一二三四五六七八九十\d]*\s*[：:]?\s*.{1,60}$"
)
# 正文语句的句读与表格符号；冒号在“附件6：标题”中是标题的一部分，不作正文标志
_BARE_HEADING_PUNCT_RE = re.compile(r"[。；;，,！？!?√○×]")


def _is_bare_heading_chunk(chunk):
    """识别只有附件/附录标题、没有正文的空壳块（窄规则，避免误伤短条款）。

    条件：整块无句读/表格符号，首行是“附件N/附录X：标题”（含手动换行拼出的
    多个标题），其余行是无自身编号的短标题。带句读或编号的行视为正文，保留。
    """
    raw = (chunk.get("text") or "").strip()
    if not raw or len(raw) > 100:
        return False
    if _BARE_HEADING_PUNCT_RE.search(raw):
        return False
    lines = [x.strip() for x in raw.splitlines() if x.strip()]
    if not lines:
        return False
    if not _APPENDIX_TITLE_LINE_RE.match(lines[0]):
        return False
    for ln in lines[1:]:
        if len(ln) > 45 or re.match(r"^\d+(?:\.\d+)*", ln):
            return False
    return True


_SUBHEADING_LINE_RE = re.compile(
    r"^\s*(?:[（(]?\d+[）).、]|[一二三四五六七八九十]+[、）)]|[a-zA-Z][.、)])\s*\S.*$"
)


def _is_subheading_only_line(line):
    """识别无正文的编号小标题行（如「2） 2号罐高液位报警作业流程」）。

    这类行紧邻表格时原本会因 flush() 单独成片，稀释 Top8；应与下一段正文或表格绑定。
    """
    s = (line or "").strip()
    if not s or len(s) > 60:
        return False
    if _BARE_HEADING_PUNCT_RE.search(s) or "：" in s or ":" in s:
        return False
    if _match_clause(s) or _table_caption(s, []):
        return False
    return bool(_SUBHEADING_LINE_RE.match(s))


def _text_of_paragraph(p):
    return re.sub(r"\s+", " ", p.text).strip()


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(65536), b""):
            h.update(block)
    return h.hexdigest()


def _sanitize_docx(path):
    """复制 docx 到临时文件，修复损坏的媒体条目（CRC 错误），只保留可读内容。"""
    fd, tmp_name = tempfile.mkstemp(suffix=".docx")
    os.close(fd)
    try:
        with zipfile.ZipFile(str(path), "r") as zin, \
                zipfile.ZipFile(tmp_name, "w", zipfile.ZIP_DEFLATED) as zout:
            for info in zin.infolist():
                try:
                    data = zin.read(info.filename)
                except Exception:
                    # 损坏的图片等非正文条目用最小合法 JPEG 占位，避免解析中断
                    data = b"\xff\xd8\xff\xd9" if info.filename.lower().endswith(
                        (".jpg", ".jpeg")
                    ) else b""
                zout.writestr(info, data)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return tmp_name


def _open_docx_tolerant(path):
    """打开 docx；失败时短暂重试，仍失败则复制并修复损坏条目后再打开。"""
    try:
        return Document(str(path))
    except Exception:
        import time
        time.sleep(0.1)
    try:
        return Document(str(path))
    except Exception:
        tmp_name = _sanitize_docx(path)
        try:
            return Document(tmp_name)
        finally:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def _iter_block_items(parent):
    """按文档顺序遍历段落和表格。"""
    body = parent.element.body
    for child in body.iterchildren():
        if child.tag == qn("w:p"):
            from docx.text.paragraph import Paragraph
            yield Paragraph(child, parent)
        elif child.tag == qn("w:tbl"):
            from docx.table import Table
            yield Table(child, parent)


def _heading_level(style_name):
    """从 Word 样式名解析标题层级（如 “2级标题”/“Heading 2”）。"""
    name = style_name or ""
    m = re.search(r"(\d+)\s*级标题", name)
    if m:
        return int(m.group(1))
    m = re.search(r"heading\s*(\d+)", name, re.I)
    if m:
        return int(m.group(1))
    return None


def _is_toc_line(line):
    if TOC_LINE_RE.search(line):
        return True
    return len(re.findall(
        r"第[一二三四五六七八九十百千零〇两\d]+[章节]", line
    )) >= 2


def _split_inline_clauses(line):
    parts = INLINE_ARTICLE_SPLIT_RE.split(line)
    return [p.strip() for p in parts if p.strip()]


def _iter_events(doc):
    """按文档顺序产出 ("table", table) 或 ("paragraph", line, style)。"""
    for block in _iter_block_items(doc):
        if hasattr(block, "rows"):
            yield ("table", block)
            continue
        line = _text_of_paragraph(block)
        if not line:
            continue
        style_name = block.style.name if block.style is not None else ""
        for piece in _split_inline_clauses(line):
            yield ("paragraph", piece, style_name)


def _token_count(text):
    """默认 token 计数：优先使用当前 embedding tokenizer，不可用时退回字符数。"""
    global _TOKENIZER, _TOKENIZER_FAILED
    if _TOKENIZER is None and not _TOKENIZER_FAILED:
        try:
            from transformers import AutoTokenizer
            _TOKENIZER = AutoTokenizer.from_pretrained(
                SETTINGS["models"]["embedding"], local_files_only=True
            )
        except Exception:
            _TOKENIZER_FAILED = True
    if _TOKENIZER is not None:
        # 这里要拿到超长文本的真实 token 数用于硬切片，不能启用 truncation；
        # verbose=False 仅关闭 transformers 的 512 token 超长提示。
        return len(_TOKENIZER(text, add_special_tokens=False, verbose=False)["input_ids"])
    return len(text)


def _clip_by_tokens(text, max_tokens, keep_tail=False):
    """按 token 预算裁剪文本，尽量保留条件句尾部的关键信息。"""
    text = (text or "").strip()
    if not text or max_tokens <= 0:
        return ""
    if _token_count(text) <= max_tokens:
        return text
    if _TOKENIZER is None:
        return text[-max_tokens:] if keep_tail else text[:max_tokens]

    encoded = _TOKENIZER(text, add_special_tokens=False, return_offsets_mapping=True,
                         verbose=False)
    offsets = encoded.get("offset_mapping") or []
    if not offsets:
        return text[-max_tokens:] if keep_tail else text[:max_tokens]
    if keep_tail:
        return text[offsets[-max_tokens][0]:].strip()
    return text[:offsets[max_tokens - 1][1]].strip()


def _clip_index_text_by_tokens(text, limit, head_budget):
    """异常超长 index_text 的最后防线：保留头部来源信息和尾部条件句。"""
    text = (text or "").strip()
    if not text or _token_count(text) <= limit:
        return text
    reserve = 4
    head_budget = max(1, min(int(head_budget), max(1, limit - reserve - 1)))
    head = _clip_by_tokens(text, head_budget, keep_tail=False).strip()
    head_tokens = _token_count(head)
    tail_budget = max(1, limit - head_tokens - reserve)
    tail = _clip_by_tokens(text, tail_budget, keep_tail=True).strip()
    parts = [p for p in (head, tail) if p]
    return "\n…\n".join(parts).strip()


def enforce_embed_token_limit(chunks):
    """确保所有待编码 index_text 不超过当前 embedding 输入上限。"""
    limit = get_embed_token_limit()
    fixed = 0
    max_before = 0
    max_after = 0
    for chunk in chunks:
        text = (chunk.get("index_text") or chunk.get("text") or "").strip()
        before = _token_count(text)
        max_before = max(max_before, before)
        if before <= limit:
            max_after = max(max_after, before)
            continue
        head_budget = TABLE_PREFIX_TOKEN_BUDGET if chunk.get("type") == "table" \
            else INDEX_PREFIX_TOKEN_BUDGET
        new_text = _clip_index_text_by_tokens(text, limit, head_budget)
        chunk["index_text"] = new_text
        after = _token_count(new_text)
        max_after = max(max_after, after)
        fixed += 1
    if fixed:
        logger.warning(
            "已裁切 %d 个超长 index_text（上限=%d token，裁切前最大=%d，裁切后最大=%d）",
            fixed, limit, max_before, max_after
        )
    return chunks


def _hard_split_text(text, target_tokens, count):
    """按 token 预算二分定位切点，避免逐字符重复编码导致 O(n²) 开销。"""
    text = text or ""
    parts = []
    start = 0
    while start < len(text):
        if count(text[start:]) <= target_tokens:
            parts.append(text[start:])
            break
        low, high, best = start + 1, len(text) - 1, start + 1
        while low <= high:
            mid = (low + high) // 2
            if count(text[start:mid + 1]) <= target_tokens:
                best = mid + 1
                low = mid + 1
            else:
                high = mid - 1
        cut = max(best, start + 1)
        parts.append(text[start:cut])
        start = cut
    return [p for p in parts if p]


def _split_oversized_part(text, target, count):
    """对超长单句做二次拆分；LangChain 不可用时退回按字符硬切。"""
    try:
        from langchain_text_splitters import RecursiveCharacterTextSplitter
        splitter = RecursiveCharacterTextSplitter(
            chunk_size=target,
            chunk_overlap=0,
            length_function=count,
            keep_separator=True,
            strip_whitespace=False,
            separators=["\n\n", "\n", "。", "；", ";", "！", "？", "!", "?", "，", ",", " "],
        )
        pieces = [p for p in splitter.split_text(text) if p.strip()]
        if pieces:
            return pieces
    except Exception:
        pass
    return _hard_split_text(text, target, count)


def split_long_text(text, threshold_tokens=None, target_tokens=None, token_count=None):
    """仅对超长条款按自然行/句边界拆分，保留原文连续片段。"""
    threshold = (CLAUSE_SPLIT_THRESHOLD_TOKENS if threshold_tokens is None
                 else threshold_tokens)
    target = CLAUSE_TARGET_TOKENS if target_tokens is None else target_tokens
    count = token_count or _token_count
    text = text.strip()
    if not text or count(text) <= threshold:
        return [text] if text else []

    raw_units = [line for line in text.splitlines() if line.strip()]
    # 先按行聚合，尽量不切断一条操作步骤/条件句
    line_groups, current = [], []
    for line in raw_units:
        candidate = "\n".join(current + [line])
        if current and count(candidate) > target:
            line_groups.append("\n".join(current))
            current = [line]
        else:
            current.append(line)
    if current:
        line_groups.append("\n".join(current))

    parts = []
    for group in line_groups:
        if count(group) <= target:
            parts.append(group)
            continue
        sentences = re.split(r"(?<=[。；;！？!?])", group)
        sentences = [s for s in sentences if s.strip()]
        cur = ""
        for sentence in sentences:
            candidate = cur + sentence
            if cur and count(candidate) > target:
                parts.append(cur)
                cur = sentence
            else:
                cur = candidate
        if cur:
            parts.append(cur)

    # 极端长单句：优先用 LangChain 递归拆分器按标点切，依赖缺失则按字符硬切
    final = []
    for part in parts:
        if count(part) <= target:
            final.append(part)
        else:
            final.extend(_split_oversized_part(part, target, count))

    # 合并末尾过短片段，避免产生无意义碎块
    if len(final) > 1:
        merged = [final[0]]
        for part in final[1:]:
            if count(part) < 40 and count(merged[-1] + part) <= threshold:
                merged[-1] = merged[-1] + part
            else:
                merged.append(part)
        final = merged
    return [p.strip() for p in final if p.strip()]


def _match_clause(line, style_name=""):
    """识别条款行，返回 (归一化条款号, 条款后文本)。"""
    line = (line or "").strip()
    if not line:
        return None
    if re.match(r"^参考文献$", line):
        return "参考文献", ""

    # 附录条款号 A.1 / B.2.3
    m = APPENDIX_CLAUSE_RE.match(line)
    if m:
        suffix = re.sub(r"\s*[.．]\s*", ".", m.group(2))
        return f"{m.group(1)}.{suffix}", m.group(3).strip()

    # 中文章/节/条
    m = CN_CLAUSE_RE.match(line)
    if m:
        return f"第{m.group(1)}{m.group(2)}", m.group(3).strip()

    # 附录/附件标题（仅短行，避免把正文中的“附件…”引用误判为标题）
    m = APPENDIX_HEAD_RE.match(line)
    if m:
        rest = m.group(3).strip()
        if len(rest) <= 40 and not re.search(r"[。；;]", rest):
            kind = "附录" if m.group(1) == "录" else "附件"
            label = f"{kind}{m.group(2).upper()}"
            return label, rest

    # 数值条款（含 4 . 1 带空格形式）
    m = CLAUSE_RE.match(line)
    if m:
        raw = m.group(1)
        rest = m.group(2).strip()
        first = int(re.split(r"[.．\s]+", raw.strip())[0] or 0)
        if first < 1 or first > 30:
            return None
        gap = line[m.end(1):m.start(2)] if m.start(2) >= 0 else ""
        if rest:
            # “0.95MPa”“1.5倍”“1.5～2.0” 等数值不是条款号
            if not gap and not re.match(r"^[\u4e00-\u9fff]", rest):
                return None
            if len(rest) < 2:
                return None
        clause = re.sub(r"\s*[.．]\s*", ".", raw.strip())
        return clause, rest

    style_lower = (style_name or "").lower()
    is_heading_style = "heading" in style_lower or "标题" in style_lower

    m = TOP_CLAUSE_RE.match(line) or ATTACHED_TOP_CLAUSE_RE.match(line)
    if not m:
        return None
    clause, rest = m.group(1), m.group(2).strip()
    if rest.startswith((")", "）")):
        return None
    if is_heading_style:
        return clause, rest
    if not rest or len(rest) > 40 or re.search(r"[。；;，,]", rest):
        return None
    # 排除封面日期/版本号/无意义数字串（如 “2 0 1 8 - 0 5 - 1 4 发 布”）
    if re.match(r"^[\d\s\-—–./:：年月日]+", rest) or len(re.findall(r"\d", rest)) >= 3:
        return None
    if QUANTITY_WORD_RE.match(rest):
        return None
    if int(clause) < 1 or int(clause) > 30:
        return None
    return clause, rest


def _clause_title(clause, rest):
    """提取简短标题，避免把整条正文塞进 heading_path。"""
    rest = (rest or "").strip().lstrip(" .、．").strip()
    if not rest:
        return ""
    # 第X条通常是完整条文，不是短标题
    if clause.startswith("第") and clause.endswith(("条", "节", "章")):
        if clause.endswith("条"):
            return ""
        rest = re.split(r"[。；;，,：:]", rest, maxsplit=1)[0].strip()
        return rest[:30].strip()
    # 附录标题可保留，但同样限长
    if clause.startswith(("附录", "附件")):
        return re.split(r"[。；;，,]", rest, maxsplit=1)[0].strip()[:30]
    rest = re.split(r"[。；;，,：:]", rest, maxsplit=1)[0].strip()
    return rest[:30].strip()


def _is_clause_descendant(parent_clause, clause):
    """判断 clause 是否应把 parent_clause 保留为祖先节点。"""
    if not parent_clause or parent_clause == clause:
        return False
    # 附录/附件标题作为根作用域
    if parent_clause.startswith(("附录", "附件")):
        letter = re.search(r"([A-Z])$", parent_clause)
        return bool(letter and clause.startswith(letter.group(1) + "."))
    if parent_clause.startswith("第") and parent_clause.endswith("章"):
        return clause.startswith("第") and clause.endswith(("节", "条"))
    if parent_clause.startswith("第") and parent_clause.endswith("节"):
        return clause.startswith("第") and clause.endswith("条")
    if parent_clause.startswith("第") and parent_clause.endswith("条"):
        return False
    # 数值与附录子条款按前缀判断层级
    if parent_clause[0].isalpha() and parent_clause[1:2] == ".":
        return clause[:1].isalpha() and clause.startswith(parent_clause + ".")
    if parent_clause[0].isdigit():
        return clause[:1].isdigit() and clause.startswith(parent_clause + ".")
    return False


def _heading_label(entry):
    clause = entry.get("clause", "")
    title = entry.get("title", "")
    return f"{clause} {title}".strip()


def _heading_path(stack):
    return [_heading_label(entry) for entry in stack]


def _ancestor_prefix(stack):
    if len(stack) <= 1:
        return ""
    return " | ".join(_heading_label(entry) for entry in stack[:-1])


def _clause_index_text(original, heading_path, is_split_part=False):
    if is_split_part:
        prefix = " | ".join(heading_path)
    elif len(heading_path) > 1:
        prefix = " | ".join(heading_path[:-1])
    else:
        prefix = ""
    prefix = _clip_by_tokens(prefix, INDEX_PREFIX_TOKEN_BUDGET, keep_tail=True)
    return f"{prefix}\n{original}".strip() if prefix else original


def _make_clause_chunks(text, clause, section, heading_path):
    count = _token_count
    text = (text or "").strip()
    if not text:
        return []
    if clause:
        first_line, _, remainder = text.partition("\n")
        matched = _match_clause(first_line, "Heading 1")
        rest = matched[1] if matched else first_line
        body = (rest + ("\n" + remainder if remainder else "")).strip()
        # 仅有条款号、没有标题也没有正文时才跳过；短标题和附录/章节标题保留
        if not body and not clause.startswith(("附录", "附件")) \
                and not clause.endswith(("章", "节")):
            return []
    body_budget = max(CLAUSE_TARGET_TOKENS,
                      get_embed_token_limit() - EMBED_SAFE_MARGIN - INDEX_PREFIX_TOKEN_BUDGET)
    parts = split_long_text(text, threshold_tokens=body_budget,
                            target_tokens=CLAUSE_TARGET_TOKENS, token_count=count)
    chunks = []
    multiple = len(parts) > 1
    for part in parts:
        chunks.append({
            "text": part,
            "original_text": part,
            "index_text": _clause_index_text(part, heading_path, is_split_part=multiple),
            "clause": clause,
            "section": section,
            "heading_path": list(heading_path),
            "type": "clause",
        })
    return chunks


def _sheet_matrix(table):
    rows = []
    for row in table.rows:
        cells = []
        for cell in row.cells:
            text = re.sub(r"\s+", " ", cell.text).strip()
            cells.append({"text": text, "tc": cell._tc, "tc_id": id(cell._tc)})
        rows.append(cells)
    return rows


def _is_spanning_title_row(cells):
    texts = [c["text"] for c in cells if c["text"]]
    return len(cells) >= 2 and bool(texts) and len(set(texts)) == 1


def _dedupe_headers(headers):
    """重复表头加序号，避免合并单元格导致列名歧义。"""
    seen = {}
    result = []
    for header in headers:
        base = (header or "").strip() or "项目"
        count = seen.get(base, 0) + 1
        seen[base] = count
        result.append(base if count == 1 else f"{base}（{count}）")
    return result


def _flatten_table_rows(table):
    """返回 (表标题行列表, 表头, 数据行列表, 全部行文本列表)。

    合并单元格按 XML 单元格身份去重，而不是按文本去重，
    避免把不同列中重复出现的 “√” 等值误删；同时识别并剥离整行合并的表格标题行。
    """
    matrix = _sheet_matrix(table)
    if not matrix:
        return [], [], [], []

    spanning_titles = []
    while len(matrix) > 2 and _is_spanning_title_row(matrix[0]):
        spanning_titles.append(matrix[0][0]["text"])
        matrix = matrix[1:]

    if len(matrix) < 2:
        return spanning_titles, [], [], []

    header_cells = matrix[0]
    raw_header_texts = [cell["text"] for cell in header_cells]
    headers = []
    for i, cell in enumerate(header_cells):
        text = cell["text"]
        if not text:
            text = "项目" if i == 0 else f"列{i + 1}"
        headers.append(text)
    headers = _dedupe_headers(headers)

    data_rows = []
    for row_cells in matrix[1:]:
        row_texts = [cell["text"] for cell in row_cells]
        # 跨页重复表头
        if raw_header_texts and row_texts == raw_header_texts:
            continue
        # 跨页重复的整行合并表题（如表B.1（续）），保留普通分节行
        if _is_spanning_title_row(row_cells):
            title_text = next((t for t in row_texts if t), "")
            if title_text.startswith("表") and (
                "续" in title_text or len(set(t for t in row_texts if t)) == 1
            ):
                continue
        seen_tc = set()
        parts = []
        for i, cell in enumerate(row_cells):
            text = cell["text"]
            if not text or cell["tc_id"] in seen_tc:
                continue
            seen_tc.add(cell["tc_id"])
            key = headers[i] if i < len(headers) else f"列{i + 1}"
            parts.append(f"{key}：{text}")
        if parts:
            data_rows.append("；".join(parts))
    return spanning_titles, headers, data_rows, data_rows


def _flatten_table(table, header_rows=1):
    """兼容旧接口：把表格转成行列表。"""
    _, _, data_rows, _ = _flatten_table_rows(table)
    return data_rows


_FIELD_LABEL_RE = re.compile(
    r"^(?:编号|序号|日期|时间|地点|版本|版本号|页码|文件编号|姓名|部门|单位|"
    r"审核|审批|批准|备注|填表人|记录人)\s*[：:]$"
)


def _table_caption(prev_line, spanning_titles):
    if spanning_titles:
        return " ".join(spanning_titles)
    line = (prev_line or "").strip()
    if not line or len(line) > 80:
        return ""
    if _FIELD_LABEL_RE.match(line):
        return ""
    if re.match(r"^表\s*[A-Za-z0-9]", line):
        return line
    if re.search(r"(表|清单|记录|一览|附件|卡)\s*[：:]?$", line) and len(line) <= 40:
        return line
    return ""


def _table_prefix_text(heading_path, table_title, headers):
    """表格编码前缀：控制总预算，避免长标题/表头挤掉数据行。"""
    heading = _clip_by_tokens(" | ".join(heading_path or []),
                              TABLE_HEADING_TOKEN_BUDGET, keep_tail=True)
    title = _clip_by_tokens(f"表名：{table_title}" if table_title else "",
                            TABLE_TITLE_TOKEN_BUDGET, keep_tail=True)
    header_text = "、".join(str(h) for h in (headers or []) if h)
    header = _clip_by_tokens(f"表头：{header_text}" if header_text else "",
                             TABLE_HEADER_TOKEN_BUDGET, keep_tail=True)
    lines = [x for x in (heading, title, header) if x]
    return "\n".join(lines).strip()


def _table_index_text(prefix, row_text):
    return f"{prefix}\n{row_text}".strip() if prefix else row_text


_TABLE_NOTE_RE = re.compile(r"(?:^|[：:；;])\s*注\s*\d+\s*[：:]")
_TABLE_NOTE_SPLIT_RE = re.compile(r"注\s*(\d+)\s*[：:]")


def _split_table_footnotes(data_rows):
    """把整行合并的表注从数据行剥离，返回 (数据行, 表注行列表)。

    表注行形如「项目：注 1：现场噪声超过 85dB 时应配。注 2：雨天应配」，
    原本会单独成片，导致「耳塞○注1」与「注1=85dB」分属两个切片。
    """
    rows, notes = [], []
    for row in data_rows:
        (notes if _TABLE_NOTE_RE.search(row) else rows).append(row)
    return rows, notes


def _table_notes_for_row(row_text, notes):
    """仅把行内引用的注号对应表注附到该行，避免给无关行增加噪声。"""
    if not notes:
        return ""
    refs = re.findall(r"注\s*(\d+)", row_text)
    if not refs:
        return ""
    note_map = {}
    for note in notes:
        parts = _TABLE_NOTE_SPLIT_RE.split(note)
        for i in range(1, len(parts) - 1, 2):
            key, value = parts[i], parts[i + 1].strip().rstrip("。；;")
            if value:
                note_map[key] = f"注{key}：{value}"
    matched = []
    for ref in dict.fromkeys(refs):
        if ref in note_map and note_map[ref] not in matched:
            matched.append(note_map[ref])
    return "；".join(matched)


def _parse_table(table, prev_line, clause, section, heading_path, parent_id,
                 subheadings=None):
    spanning_titles, headers, data_rows, _ = _flatten_table_rows(table)
    data_rows, table_notes = _split_table_footnotes(data_rows)
    table_title = _table_caption(prev_line, spanning_titles)
    prefix = _table_prefix_text(heading_path, table_title, headers)
    subheadings = [x.strip() for x in (subheadings or []) if x.strip()]
    if subheadings:
        sub_prefix = _clip_by_tokens("\n".join(subheadings), 80, keep_tail=True)
        prefix = f"{sub_prefix}\n{prefix}".strip()
    sub_body = "\n".join(subheadings)
    body_budget = max(64, get_embed_token_limit() - EMBED_SAFE_MARGIN - _token_count(prefix))
    chunks = []
    for row_index, row_text in enumerate(data_rows, 1):
        note_suffix = _table_notes_for_row(row_text, table_notes)
        display_row = f"{row_text}；{note_suffix}" if note_suffix else row_text
        # 超长数据行按实际剩余 token 预算拆分，保证正文条件不被 embedding 窗口截断
        parts = (split_long_text(display_row, threshold_tokens=body_budget,
                                 target_tokens=min(CLAUSE_TARGET_TOKENS, body_budget),
                                 token_count=_token_count)
                 if _token_count(display_row) > body_budget else [display_row])
        multiple = len(parts) > 1
        for part_index, part in enumerate(parts, 1):
            body_text = f"{sub_body}\n{part}" if sub_body else part
            index_text = _table_index_text(prefix, part)
            chunk = {
                "text": body_text,
                "original_text": body_text,
                "index_text": index_text,
                "clause": clause,
                "section": section,
                "heading_path": list(heading_path),
                "type": "table",
                "row": row_index,
                "parent_id": parent_id,
                "table_title": table_title,
                "table_headers": list(headers),
            }
            if multiple:
                chunk["row_part"] = part_index
                chunk["row_parts"] = len(parts)
            chunks.append(chunk)
    parent = {
        "parent_id": parent_id,
        "file": "",
        "source": "",
        "sha256": "",
        "clause": clause,
        "section": section,
        "heading_path": list(heading_path),
        "table_title": table_title,
        "headers": list(headers),
        "row_count": len(data_rows),
        "text": "\n".join(data_rows + table_notes),
    }
    return chunks, parent


def _md_table_cells(line):
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _is_md_table_separator(line):
    cells = _md_table_cells(line)
    return bool(cells) and all(re.fullmatch(r":?-{2,}:?", cell) for cell in cells if cell)


def _md_table_to_text(lines):
    headers = None
    result = []
    for line in lines:
        cells = _md_table_cells(line)
        if _is_md_table_separator(line):
            continue
        if headers is None:
            headers = cells
            if headers:
                result.append("表头：" + "、".join(headers))
            continue
        parts = []
        for index, cell in enumerate(cells):
            if not cell:
                continue
            label = headers[index] if index < len(headers) else f"列{index + 1}"
            parts.append(f"{label}：{cell}")
        if parts:
            result.append("；".join(parts))
    return result


def _normalize_md_evidence_line(line):
    """把“原文证据与来源”压成“证据：...。来源：...”，保留有效证据句。"""
    line = re.sub(r"\*\*(.+?)\*\*", r"\1", line).strip()
    if not line.startswith(MD_EVIDENCE_LABEL):
        return line

    rest = line[len(MD_EVIDENCE_LABEL):].strip()
    source_match = MD_SOURCE_RE.search(rest)
    evidence_part = rest[:source_match.start()] if source_match else rest
    source_part = source_match.group(1).strip() if source_match else ""

    quotes = MD_QUOTE_RE.findall(evidence_part)
    if quotes:
        evidence = "；".join(q.strip() for q in quotes if q.strip())
    else:
        evidence = evidence_part.strip().strip("。；; ")

    normalized = f"证据：{evidence}" if evidence else "证据"
    if source_part:
        normalized += f"。来源：{source_part.rstrip('。')}"
    return normalized + "。"


def _md_body_to_text(lines):
    result = []
    index = 0
    while index < len(lines):
        line = lines[index].strip()
        if not line:
            index += 1
            continue
        if line.startswith("|"):
            table_lines = []
            while index < len(lines) and lines[index].strip().startswith("|"):
                table_lines.append(lines[index].strip())
                index += 1
            result.extend(_md_table_to_text(table_lines))
            continue
        result.append(_normalize_md_evidence_line(line))
        index += 1
    return "\n".join(result)


def parse_md_with_parents(path):
    """解析 Markdown 补充材料，按三级标题切知识点/流程卡。"""
    path = Path(path)
    digest = _sha256(path)
    filename = path.name
    text = path.read_text(encoding="utf-8", errors="ignore")
    lines = text.splitlines()

    chunks = []
    h1 = ""
    current_h2 = ""
    h2_excluded = False
    current_h3 = ""
    section_lines = []
    in_section = False

    def flush():
        nonlocal section_lines
        if not in_section or not current_h3 or h2_excluded \
                or MD_EXCLUDED_SECTION_RE.search(current_h3):
            section_lines = []
            return
        body = _md_body_to_text(section_lines)
        section_lines = []
        if not body:
            return

        body_lines = body.splitlines()
        evidence_lines = [
            line.strip() for line in body_lines
            if line.strip().startswith("证据：")
        ]
        main_body_lines = [
            line for line in body_lines
            if not line.strip().startswith("证据：")
        ]
        main_body = "\n".join(main_body_lines).strip()
        evidence_text = "\n".join(evidence_lines).strip()

        heading_path = [p for p in (h1, current_h2, current_h3) if p]
        prefix = " | ".join(heading_path)
        prefix = _clip_by_tokens(prefix, INDEX_PREFIX_TOKEN_BUDGET, keep_tail=True)
        evidence_budget = _token_count(evidence_text) + 1 if evidence_text else 0
        body_budget = max(
            96,
            get_embed_token_limit() - EMBED_SAFE_MARGIN - _token_count(prefix) - evidence_budget
        )
        target_tokens = max(96, min(CLAUSE_TARGET_TOKENS, body_budget))
        parts = split_long_text(
            main_body, threshold_tokens=body_budget,
            target_tokens=target_tokens, token_count=_token_count
        ) if main_body else [""]
        multiple = len(parts) > 1
        for part_index, part in enumerate(parts, 1):
            part_text = "\n".join(p for p in (part, evidence_text) if p).strip()
            index_text = f"{prefix}\n{part_text}".strip() if prefix else part_text
            chunks.append({
                "text": part_text,
                "original_text": part_text,
                "index_text": index_text,
                "clause": current_h3 or current_h2,
                "section": current_h2,
                "heading_path": list(heading_path),
                "type": "md_supplement",
                "format": "md",
                "doc_type": "ai_supplement",
                "source": "",
                "sha256": digest,
                "file": filename,
            })
            if multiple:
                chunks[-1]["part_total"] = len(parts)
                chunks[-1]["part_no"] = part_index

    for raw in lines:
        match = MD_HEADING_RE.match(raw)
        if match:
            level = len(match.group(1))
            title = match.group(2).strip()
            if level == 1:
                flush()
                h1 = title
                current_h2 = ""
                h2_excluded = False
                current_h3 = ""
                in_section = False
                continue
            if level == 2:
                flush()
                current_h2 = title
                h2_excluded = bool(MD_EXCLUDED_SECTION_RE.search(title))
                current_h3 = ""
                in_section = False
                continue
            if level == 3:
                flush()
                current_h3 = title
                in_section = True
                continue
        if in_section:
            section_lines.append(raw)

    flush()
    return chunks, []


def parse_docx_with_parents(path):
    """解析单个 docx，返回 (chunks, table_parents)。"""
    path = Path(path)
    filename = path.name
    digest = _sha256(path)
    doc = _open_docx_tolerant(path)

    chunks = []
    parents = []
    section = ""
    buffer_lines = []
    pending_headings = []
    current_clause = ""
    heading_stack = []
    current_heading_path = []
    last_paragraph = ""
    skip_front_matter = False
    table_counter = 0
    plan_label = ""
    plan_counter = 0
    plan_labels = {}

    def apply_plan(chunk_list):
        if not plan_label:
            return chunk_list
        for chunk in chunk_list:
            chunk["plan"] = plan_label
            if chunk.get("clause"):
                chunk["clause"] = f"{plan_label} §{chunk['clause']}"
            chunk["heading_path"] = [plan_label] + list(chunk.get("heading_path") or [])
        return chunk_list

    def flush():
        nonlocal buffer_lines, pending_headings
        lines = [line for line in buffer_lines if line.strip()]
        if lines and all(_is_subheading_only_line(ln) for ln in lines):
            # 纯小标题行不单独成片，暂存并随下一段正文或表格一起出现
            pending_headings.extend(lines)
            buffer_lines = []
            return
        text = "\n".join(lines).strip()
        if text:
            if pending_headings:
                text = "\n".join(pending_headings) + "\n" + text
                pending_headings = []
            new_chunks = _make_clause_chunks(
                text, current_clause, section, current_heading_path
            )
            # 只有附件/附录标题、没有正文的块不进入索引；标题已通过
            # heading_path 携带在后续正文块上，出处信息不会丢失。
            chunks.extend(apply_plan([c for c in new_chunks if not _is_bare_heading_chunk(c)]))
        buffer_lines = []

    pending_front = None
    for event in _iter_events(doc):
        if event[0] == "table":
            block = event[1]
            # 表格标题行本身已作为 table_title 存入表格切片，不再重复生成正文切片
            if (last_paragraph and _table_caption(last_paragraph, [])
                    and buffer_lines and buffer_lines[-1] == last_paragraph):
                caption_match = _match_clause(last_paragraph, "")
                if not (caption_match and caption_match[0] == current_clause):
                    buffer_lines.pop()
            # 表格前先冲刷正文缓冲，保证切片顺序与文档一致，
            # 也避免表格前后的标题/步骤被合并到同一长条款后被拆散。
            flush()
            table_counter += 1
            parent_id = f"{digest[:12]}::{(current_clause or '_')}::T{table_counter}"
            try:
                table_chunks, parent = _parse_table(
                    block, last_paragraph, current_clause, section,
                    current_heading_path, parent_id,
                    subheadings=pending_headings,
                )
            except Exception as exc:
                logger.warning("表格解析失败，跳过 %s 第 %d 个表格: %s",
                               filename, table_counter, exc)
                last_paragraph = ""
                pending_headings = []
                continue
            pending_headings = []
            chunks.extend(apply_plan(table_chunks))
            if parent["row_count"] or parent["headers"]:
                parents.append(parent)
            last_paragraph = ""
            continue

        _, line, style_name = event
        if PAGE_NOISE_RE.match(line):
            continue

        if skip_front_matter:
            if FRONT_MATTER_RE.match(line) or _is_toc_line(line):
                continue
            probe = _match_clause(line, style_name)
            if not probe:
                continue
            if probe[0].startswith("第") and probe[0].endswith(("章", "节")):
                pending_front = (line, style_name)
                continue
            skip_front_matter = False
            items = []
            if pending_front:
                items.append(pending_front)
                pending_front = None
            items.append((line, style_name))
        else:
            if not current_clause and FRONT_MATTER_RE.match(line):
                skip_front_matter = True
                pending_front = None
                buffer_lines.clear()
                last_paragraph = ""
                continue
            items = [(line, style_name)]

        for item_line, item_style in items:
            matched = _match_clause(item_line, item_style)
            if matched:
                flush()
                pending_headings = []
                clause, rest = matched
                # 操作规程一级章节（如 2.4.1 北京站中心控制输油操作规程）是文档主分界，
                # 意味着内嵌应急预案块结束：清除 plan_label，避免后续规程继承错误预案前缀。
                if re.match(r"^\d+\.\d+(?:\.\d+)*$", clause) and "操作规程" in rest:
                    plan_label = ""
                title = _clause_title(clause, rest)
                # 维护条款标题路径：仅保留当前条款的有效祖先
                while heading_stack:
                    top = heading_stack[-1]
                    if _is_clause_descendant(top["clause"], clause):
                        break
                    heading_stack.pop()
                heading_stack.append({
                    "clause": clause,
                    "title": title,
                    "depth": len(clause.split(".")),
                })
                current_clause = clause
                current_heading_path = _heading_path(heading_stack)
                section = title or clause
                buffer_lines.append(item_line)
                last_paragraph = item_line
                continue

            # 无编号但带标题样式的短标题：作为分节边界，改善无条款号文档
            style_lower = (item_style or "").lower()
            is_heading_style = "heading" in style_lower or "标题" in style_lower
            is_program_heading = bool(
                PROGRAM_HEADING_RE.match(item_line.strip().rstrip("：:"))
            )
            is_plan_heading = bool(
                PLAN_HEADING_RE.match(item_line.strip().rstrip("：:"))
            )
            if (is_plan_heading or is_program_heading or (
                is_heading_style and len(item_line) <= 30
                and not re.search(r"[。；;，,：:]", item_line)
                and "/" not in item_line and "《" not in item_line
                and not _table_caption(item_line, [])
            )):
                flush()
                pending_headings = []
                if is_program_heading:
                    plan_label = ""
                if is_plan_heading:
                    plan_name = item_line.strip().rstrip("：:")
                    # 同一方案在操作规程各章节末尾反复附带，按方案名复用同一预案编号，
                    # 避免同一份方案被编号成预案3/5/6/8/10/13。
                    if plan_name not in plan_labels:
                        plan_counter += 1
                        plan_labels[plan_name] = plan_counter
                    plan_label = f"预案{plan_labels[plan_name]}-{plan_name}"
                    heading_stack.clear()
                    current_clause = ""
                level = 1 if (is_plan_heading or is_program_heading) else (
                    _heading_level(item_style) or 2
                )
                while heading_stack and not heading_stack[-1].get("clause"):
                    if heading_stack[-1].get("level", 2) < level:
                        break
                    heading_stack.pop()
                heading_stack.append({
                    "clause": "", "title": item_line, "depth": -1, "level": level,
                })
                current_heading_path = _heading_path(heading_stack)
                section = item_line
                # 纯标题行不单独成块，由后续正文块通过 heading_path 携带
                last_paragraph = ""
                continue

            if not buffer_lines and not current_clause:
                if len(item_line) < 40:
                    section = item_line
            buffer_lines.append(item_line)
            last_paragraph = item_line

    flush()

    kept = []
    for chunk in chunks:
        if is_template_noise(chunk):
            continue
        kept.append(chunk)

    for chunk in kept:
        chunk.update({"source": filename, "sha256": digest, "file": filename})
    for parent in parents:
        parent.update({
            "source": filename,
            "sha256": digest,
            "file": filename,
            "parent_id": parent["parent_id"],
        })
    return kept, parents


def parse_docx(path):
    """解析单个 docx，返回 chunk 列表。"""
    chunks, _ = parse_docx_with_parents(path)
    return chunks


def load_table_parents(*, published=False):
    path = data_path("table_parents", published=published)
    if not path.exists():
        return []
    try:
        return json.loads(path.read_text(encoding="utf-8")) or []
    except Exception:
        return []


def save_table_parents(parents):
    path = data_path("table_parents")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(str(path) + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(parents, f, ensure_ascii=False, indent=2)
    tmp.replace(path)


def load_manifest():
    path = data_path("manifest")
    if not path.exists():
        return {"kb_id": "local_kb", "documents": []}
    import yaml
    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    data.setdefault("kb_id", "local_kb")
    # 剔除旧版无 source 字段的记录，避免重建索引时残留
    data["documents"] = [d for d in data.get("documents", []) if d.get("source")]
    return data


def save_manifest(manifest):
    import yaml
    path = data_path("manifest")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        yaml.safe_dump(manifest, f, allow_unicode=True, sort_keys=False)


def refresh_manifest():
    """扫描 source_catalog 登记的目录，登记新文档；内容变更就地更新 sha256。

    取消版本号与 supersede：更新流程改为清除该来源索引后重建。
    """
    docs_root = resolve_docs_root()
    dir_sources = SETTINGS["data"]["docs_dirs"]
    if not docs_root.is_dir():
        raise FileNotFoundError(f"文档根目录不存在或不是目录: {docs_root}")

    manifest = load_manifest()
    known = {(d["source"], d["file"]): d for d in manifest["documents"]}
    scanned_dirs = []

    for dir_name, source in dir_sources.items():
        docs_dir = docs_root / dir_name
        if not docs_dir.is_dir():
            raise FileNotFoundError(f"文档目录不存在或不是目录: {docs_dir}")
        present = set()
        paths = sorted(
            path for path in docs_dir.iterdir()
            if path.is_file() and path.suffix.lower() in (".docx", ".md")
        )
        for path in paths:
            if path.name.startswith("~$"):
                continue
            present.add(path.name)
            digest = _sha256(path)
            file_format = "md" if path.suffix.lower() == ".md" else "docx"
            key = (source, path.name)
            old = known.get(key)
            if old is None:
                entry = {
                    "file": path.name,
                    "source": source,
                    "dir": dir_name,
                    "sha256": digest,
                    "format": file_format,
                    "status": "active",
                }
                manifest["documents"].append(entry)
                known[key] = entry
            else:
                old.update({
                    "file": path.name,
                    "source": source,
                    "dir": dir_name,
                    "sha256": digest,
                    "format": file_format,
                    "status": "active",
                })
        scanned_dirs.append((source, dir_name, present))

    # 清理已从扫描目录删除的文档记录；统一扫描后再清理，避免文件在同来源
    # 不同目录间移动时，因目录遍历顺序不同导致记录被误删或保留错误路径。
    for source, dir_name, present in scanned_dirs:
        manifest["documents"] = [
            d for d in manifest["documents"]
            if not (d.get("source") == source and d.get("dir") == dir_name
                    and d.get("file") not in present)
        ]

    # 清理 source_catalog 中已移除目录的过期记录，避免 manifest 指向不存在的目录
    catalog = SETTINGS.get("source_catalog", [])
    if catalog:
        catalog_dirs = {item.get("dir") for item in catalog if item.get("dir")}
        manifest["documents"] = [
            d for d in manifest["documents"]
            if d.get("dir") in catalog_dirs
        ]

    save_manifest(manifest)
    return manifest


def _chapter_from_chunk(chunk):
    """从切片元数据提取章节名：讲解层用 section，原文层用一级标题路径。"""
    heading_path = chunk.get("heading_path") or []
    if chunk.get("type") == "md_supplement":
        chapter = str(chunk.get("section") or "").strip()
    else:
        chapter = ""
        if heading_path:
            chapter = re.sub(
                r"^\s*(?:\d+(?:\.\d+)*|[A-Za-z]\.\d+)\s*", "",
                str(heading_path[0]),
            ).strip()
        if not chapter:
            chapter = str(chunk.get("section") or "").strip()
    if not chapter or chapter.startswith("知识点"):
        chapter = Path(str(chunk.get("file") or "")).stem
    return chapter


def build_chunks_with_parents(source_codes=None):
    """按 manifest 中 active 文档重建 chunk 与表格父块；source_codes 可限定来源。"""
    manifest = refresh_manifest()
    docs_root = resolve_docs_root()
    active = [d for d in manifest["documents"] if d.get("status") == "active"]
    if source_codes:
        active = [d for d in active if d.get("source") in source_codes]

    chunks = []
    parents = []
    for doc in active:
        source = doc.get("source", "")
        dir_name = doc.get("dir", "")
        file_name = doc.get("file", "")
        if not dir_name or not file_name:
            logger.warning("manifest 记录缺少路径字段，跳过: %s", doc)
            continue
        path = docs_root / dir_name / file_name
        if not path.is_file():
            logger.warning("文档文件不存在，跳过: %s", path)
            continue
        try:
            file_format = (doc.get("format") or path.suffix.lower().lstrip(".")).lower()
            if file_format == "md" or path.suffix.lower() == ".md":
                doc_chunks, doc_parents = parse_md_with_parents(path)
            else:
                doc_chunks, doc_parents = parse_docx_with_parents(path)
        except Exception as exc:
            logger.warning("解析失败，跳过 %s: %s", path, exc)
            continue
        for c in doc_chunks:
            c["source"] = source
            c["chapter"] = _chapter_from_chunk(c)
        for p in doc_parents:
            p["source"] = source
        chunks.extend(doc_chunks)
        parents.extend(doc_parents)

    chunks = enforce_embed_token_limit(chunks)

    counters = {}
    for chunk in chunks:
        source = chunk.get("source", "UNK")
        counters[source] = counters.get(source, 0) + 1
        chunk["id"] = f"{source}-{counters[source]:04d}"
    return chunks, parents


def build_chunks(source_codes=None):
    """按 manifest 中 active 文档重建 chunk；source_codes 用于只构建指定来源。"""
    chunks, _ = build_chunks_with_parents(source_codes)
    return chunks
