# coding utf-8
"""本地 RAG 检索服务客户端。

服务以独立进程部署在本地，本项目只通过 HTTP 调用检索结果。
服务不可用时返回空结果，由调用方降级为无背景材料的 AI 解析。
"""
import logging
import re
import time

import httpx

RAG_URL = "http://127.0.0.1:8765"
TIMEOUT = 15.0
OPTION_RECALL_TIMEOUT = 30.0
MAX_CONTEXT_CHARS = 4000

logger = logging.getLogger(__name__)

# 展示层：来源代码 → 中文名。以 /v1/sources 的 name 为准，新增站室自动生效；
# 服务不可用时回退内置表。底层索引 source、权重 key、evidence_id 均不受影响。
_FALLBACK_SOURCE_NAMES = {
    "BJ": "北京站", "TJ": "天津站", "WQ": "武清站", "ZKS": "总控室",
    "DKZX": "调控中心", "GSTX": "公司体系", "GJBZ": "国家标准",
}
_sourceNamesCache = {"names": None, "ts": 0.0, "degraded": False}
_SOURCE_NAME_TTL = 300.0
_SOURCE_NAME_FALLBACK_TTL = 60.0  # 服务不可用时短缓存，避免逐条引用都阻塞 3 秒
_EVIDENCE_CODE_RE = re.compile(r"(?<![A-Za-z0-9])([A-Z]{2,6})-(\d{3,6})(?!\d)")


def getSourceDisplayNames():
    """返回 {来源代码: 中文名}；动态拉取 /v1/sources，失败回退内置表。"""
    now = time.monotonic()
    cached = _sourceNamesCache["names"]
    if cached is not None:
        ttl = _SOURCE_NAME_FALLBACK_TTL if _sourceNamesCache["degraded"] else _SOURCE_NAME_TTL
        if now - _sourceNamesCache["ts"] < ttl:
            return cached
    try:
        resp = httpx.get(f"{RAG_URL}/v1/sources", timeout=3, trust_env=False)
        resp.raise_for_status()
        names = {
            item["code"]: item["name"]
            for item in resp.json().get("sources", [])
            if item.get("code") and item.get("name")
        }
        if names:
            _sourceNamesCache["names"] = names
            _sourceNamesCache["ts"] = now
            _sourceNamesCache["degraded"] = False
            return names
    except Exception:
        logger.debug("拉取来源显示名失败，使用内置表", exc_info=True)
    fallback = dict(_FALLBACK_SOURCE_NAMES)
    _sourceNamesCache["names"] = fallback
    _sourceNamesCache["ts"] = now
    _sourceNamesCache["degraded"] = True
    return fallback


def displaySource(code):
    """来源代码 → 中文显示名；未知代码原样返回。"""
    key = str(code or "")
    return getSourceDisplayNames().get(key, key)


def displayifyText(text):
    """展示层替换：TJ-1235 → 天津站-1235；只作用于显示字符串，不改原文。"""
    names = getSourceDisplayNames()
    return _EVIDENCE_CODE_RE.sub(
        lambda m: f"{names[m.group(1)]}-{m.group(2)}" if m.group(1) in names else m.group(0),
        str(text or ""),
    )


def _is_supplement_result(item):
    """讲解层切片不能作为 A.I. 解析的条款依据。"""
    return (
        item.get("layer") == "supplement"
        or item.get("doc_type") == "ai_supplement"
        or item.get("type") == "md_supplement"
        or str(item.get("clause", "")).startswith("知识点")
    )


is_supplement_result = _is_supplement_result


def choice_options(options, question_type):
    """将题库分号分隔选项或评测集带字母的多行选项统一为文本列表。"""
    if question_type not in ("单选题", "多选题"):
        return []
    if isinstance(options, str):
        parts = re.split(r"(?m)^\s*[A-H][.、:：)）]\s*", options)
        if len(parts) > 1 and not parts[0].strip():
            options = parts[1:]
        else:
            options = re.split(r"[;；]", options)
    return [str(item).strip() for item in (options or []) if str(item or "").strip()]


def format_context(results):
    """把检索结果拼成 A.I. 背景材料文本（练习解析与评测脚本共用，保证证据一致）。"""
    if not results:
        return ""
    lines = []
    used = 0
    for i, item in enumerate(results, 1):
        src = displaySource(item.get("source", "未知来源"))
        version = item.get("version", "")
        clause = item.get("clause", "")
        ref_id = item.get("evidence_id", "")
        text = item.get("text", "")
        header = f"[{i}] {src}"
        if version:
            header += f" v{version}"
        if clause:
            header += f" §{clause}"
        if _is_supplement_result(item):
            header += "【讲解层，仅供理解，不作为条款依据】"
        block = f"{header}（引用号 {ref_id}）\n{text}"
        if used + len(block) > MAX_CONTEXT_CHARS:
            break
        lines.append(block)
        used += len(block)
    return "\n\n".join(lines)


def _available():
    try:
        resp = httpx.get(f"{RAG_URL}/health", timeout=1.5, trust_env=False)
        return resp.status_code == 200 and resp.json().get("index_exists", False)
    except Exception:
        return False


def index_status():
    """返回本地 RAG 服务状态，供界面展示；服务不可用时返回零值。"""
    try:
        resp = httpx.get(f"{RAG_URL}/health", timeout=1.5, trust_env=False)
        if resp.status_code != 200:
            return {"available": False, "chunks": 0, "dimension": 0}
        data = resp.json()
        return {
            "available": bool(data.get("index_exists", False)),
            "chunks": int(data.get("chunks", 0) or 0),
            "dimension": int(data.get("dimension", 0) or 0),
        }
    except Exception:
        return {"available": False, "chunks": 0, "dimension": 0}


def retrieve_context(question, chapter="", top_k=8, source="", mode="filter",
                     sources=None, order=None, weights=None,
                     evidence_only=False, max_supplement=None,
                     chapter_hint="", chapter_weight=None, chapter_bonus=None,
                     expand_table_parents=None, options=None, option_recall=None):
    """检索与题干相关的规章条款，返回 (context_text, references)。

    source: 站室名（rank 模式）或来源代码（filter 模式）。
    mode: filter=按来源过滤，rank=按来源加权排序，空=不限制。
    sources: 来源白名单列表，传入时硬过滤，优先于 source。
    order: rank 模式的来源顺序（权重按位置递减），缺省用服务端默认值。
    weights: 显式来源权重 {来源代码: 权重}，权重 <= 0 的来源不参与、> 0 的加权；
             传 None 或 {} 表示不启用（走原有 mode/order 逻辑）。
    chapter_hint: 章节软提示（匹配章节的候选加权/偏置，不做硬过滤）。
    服务不可用或无结果时返回 ("", [])，不抛异常。
    """
    try:
        payload = {"question": question, "chapter": chapter, "top_k": top_k,
                   "source": source, "mode": mode, "sources": sources, "order": order,
                   "weights": weights, "evidence_only": evidence_only,
                   "max_supplement": max_supplement,
                   "chapter_hint": chapter_hint, "chapter_weight": chapter_weight,
                   "chapter_bonus": chapter_bonus}
        if expand_table_parents is not None:
            payload["expand_table_parents"] = bool(expand_table_parents)
        if options:
            payload["options"] = options
        if option_recall is not None:
            payload["option_recall"] = bool(option_recall)
        resp = httpx.post(
            f"{RAG_URL}/v1/search",
            json=payload,
            timeout=OPTION_RECALL_TIMEOUT if options and option_recall is not False else TIMEOUT,
            trust_env=False,
        )
        if resp.status_code != 200:
            logger.warning("RAG 检索失败: HTTP %s", resp.status_code)
            return "", []
        results = resp.json().get("results", [])
    except Exception as e:
        logger.warning("RAG 服务不可用: %s", e)
        return "", []

    return format_context(results), results


def retrieve_open(question, chapter="", top_k=8, weights=None):
    """自由问答开放检索：不读取 rag_config，与练习 A.I. 解析完全分离。

    weights 为可选轻偏置；不传时所有来源等权。
    """
    # 自由问答不限制讲解层配额：管理员补充的知识点本身就是答案来源，
    # 不能因为"讲解层"标记被挤掉（服务端该配额逻辑会让高分补充材料消失）。
    return retrieve_context(question, chapter=chapter, top_k=top_k,
                            source="", mode="", sources=None, order=None, weights=weights,
                            max_supplement=None)


def retrieve_for_practice(question, station, chapter="", top_k=8, chapter_hint="",
                          chapter_weight=None, chapter_bonus=None,
                          expand_table_parents=None, options=None, question_type="",
                          option_recall=None):
    """练习 A.I. 解析专用检索：按当前站室配置的来源权重检索。

    权重读取该站室在 rag_config 中保存的值（未保存回退默认行/内置默认），
    展开成完整来源权重后只传 weights，不传白名单/来源顺序/来源代码。
    chapter_hint 传题库章节名做软加权（不为空时按服务端检索配置的章节权重生效）。
    expand_table_parents 表格父块上下文补全开关（None 走服务端配置）。
    options / question_type 选择题全部选项及题型，用于选项级补充检索。
    """
    from app.ui.rag_settings import get_practice_weights

    weights = get_practice_weights(station)
    return retrieve_context(question, chapter=chapter, top_k=top_k,
                            source="", mode="", sources=None, order=None,
                            weights=weights, max_supplement=1,
                            chapter_hint=chapter_hint, chapter_weight=chapter_weight,
                            chapter_bonus=chapter_bonus,
                            expand_table_parents=expand_table_parents,
                            options=choice_options(options, question_type), option_recall=option_recall)
