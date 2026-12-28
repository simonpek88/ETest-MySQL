# coding utf-8
"""本地 RAG 检索服务客户端。

服务以独立进程部署在本地，本项目只通过 HTTP 调用检索结果。
服务不可用时返回空结果，由调用方降级为无背景材料的 AI 解析。
"""
import logging
import re
import time
from collections import OrderedDict
from copy import deepcopy
from threading import Lock

import httpx

from app.services.qa_timing import log_qa_phase

RAG_URL = "http://127.0.0.1:8765"
TIMEOUT = 15.0
OPTION_RECALL_TIMEOUT = 30.0
MAX_CONTEXT_CHARS = 4000
_QA_CACHE_MAX_ENTRIES = 128
_qa_cache = OrderedDict()
_qa_cache_lock = Lock()
_qa_http_client = None
_qa_http_client_lock = Lock()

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


_HTML_BR_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)


def displayifyText(text, source_names=None):
    """展示层替换：<br> → Markdown 硬换行；TJ-1235 → 天津站-1235；只作用于显示字符串，不改原文。"""
    value = _HTML_BR_RE.sub("  \n", str(text or ""))
    if not _EVIDENCE_CODE_RE.search(value):
        return value
    names = getSourceDisplayNames() if source_names is None else source_names
    return _EVIDENCE_CODE_RE.sub(
        lambda m: f"{names[m.group(1)]}-{m.group(2)}" if m.group(1) in names else m.group(0),
        value,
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
        if len(options.splitlines()) > 1:
            parts = re.split(r"(?m)^\s*[A-H][.、:：)）]\s*", options)
            if len(parts) > 1 and not parts[0].strip():
                options = parts[1:]
            else:
                options = re.split(r"[;；]", options)
        else:
            options = re.split(r"[;；]", options)
    return [str(item).strip() for item in (options or []) if str(item or "").strip()]


def _context_scope_label(item):
    """提取条款所属规程/表格名，帮助 A.I. 区分不同章节的相似数值与表格。"""
    chapter = str(item.get("chapter") or "").strip()
    table_title = str(item.get("table_title") or "").strip()
    if chapter and table_title and table_title not in chapter:
        return f"{chapter} · {table_title}"
    if chapter or table_title:
        return chapter or table_title
    heading = item.get("heading_path")
    if isinstance(heading, list) and heading:
        return str(heading[0]).strip()
    return ""


def _build_context_block(rank, item, text=None):
    """拼装单条背景材料块：[序号] 来源 版本 §条款（所属规程/表格）（引用号 ID）\\n正文。"""
    src = displaySource(item.get("source", "未知来源"))
    version = item.get("version", "")
    clause = item.get("clause", "")
    ref_id = item.get("evidence_id", "")
    header = f"[{rank}] {src}"
    if version:
        header += f" v{version}"
    if clause:
        header += f" §{clause}"
    scope = _context_scope_label(item)
    if scope:
        header += f"（{scope}）"
    if _is_supplement_result(item):
        header += "【讲解层，仅供理解，不作为条款依据】"
    body = item.get("text", "") if text is None else text
    return f"{header}（引用号 {ref_id}）\n{body}"


def build_context(results, max_chars=None):
    """按预算拼装背景材料，返回 (context_text, used_results)。

    预算管理（MAX_CONTEXT_CHARS）：按排名优先保留完整证据；单条超预算时不再
    `break` 丢弃其后全部条款，而是用剩余预算截短该条正文保留开头（含关键结论/
    表头），保证至少能把已检索到的证据放进上下文；所有条款都完整放入时不截断。
    used_results 为实际进入上下文的条款（与 context 中的引用号一一对应），供
    引用校验/展示使用，避免校验依据与实际引用不一致。
    """
    limit = MAX_CONTEXT_CHARS if max_chars is None else max_chars
    if not results:
        return "", []
    lines, used_results = [], []
    used = 0
    separator = 2  # "\n\n" 每个块之间的分隔符长度
    for rank, item in enumerate(results, 1):
        header = _build_context_block(rank, item, text="").split("\n", 1)[0]
        text = item.get("text", "")
        block = f"{header}\n{text}"
        cost = len(block) + (separator if lines else 0)
        if used + cost <= limit:
            lines.append(block)
            used_results.append(item)
            used += cost
            continue
        remaining = limit - used - (separator if lines else 0) - len(header) - 2
        if remaining > 20:
            # 用剩余预算截短正文保留开头，避免整条丢弃导致证据缺失
            truncated = text[:remaining].rstrip()
            lines.append(f"{header}\n{truncated}…")
            used_results.append(item)
            used = limit
            break
        # 剩余预算不足以容纳本轮内容，后续条款也无法完整放入，结束
        break
    return "\n\n".join(lines), used_results


def format_context(results):
    """把检索结果拼成 A.I. 背景材料文本（练习解析与评测脚本共用，保证证据一致）。"""
    return build_context(results)[0]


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


def _get_qa_http_client():
    global _qa_http_client
    with _qa_http_client_lock:
        if _qa_http_client is None:
            _qa_http_client = httpx.Client(trust_env=False)
        return _qa_http_client


def _loaded_index_info():
    try:
        resp = _get_qa_http_client().get(f"{RAG_URL}/v1/index_count", timeout=0.8)
        resp.raise_for_status()
        info = resp.json()
        return info if isinstance(info, dict) else {}
    except (httpx.HTTPError, ValueError):
        return {}


def loaded_index_id():
    """服务内存里的索引版本，用于确认实时回答实际使用的版本。"""
    return str(_loaded_index_info().get("index_id") or "")


def _request_search(payload, timeout=TIMEOUT, *, qa=False):
    try:
        url = f"{RAG_URL}/v1/search"
        if qa:
            resp = _get_qa_http_client().post(url, json=payload, timeout=timeout)
        else:
            resp = httpx.post(url, json=payload, timeout=timeout, trust_env=False)
        if resp.status_code == 200:
            result = resp.json()
            return result if isinstance(result, dict) else {}
        if qa:
            resp.raise_for_status()
        logger.warning("RAG 检索失败: HTTP %s", resp.status_code)
    except Exception as e:
        if qa:
            raise
        logger.warning("RAG 服务不可用: %s", e)
    return {}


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
    timeout = OPTION_RECALL_TIMEOUT if options and option_recall is not False else TIMEOUT
    return build_context(_request_search(payload, timeout).get("results", []))


def retrieve_open(question, chapter="", top_k=8, weights=None):
    """自由问答开放检索：不读取 rag_config，与练习 A.I. 解析完全分离。

    weights 为可选轻偏置；不传时所有来源等权。
    """
    # 自由问答不限制讲解层配额：管理员补充的知识点本身就是答案来源，
    # 不能因为"讲解层"标记被挤掉（服务端该配额逻辑会让高分补充材料消失）。
    return retrieve_context(question, chapter=chapter, top_k=top_k,
                            source="", mode="", sources=None, order=None, weights=weights,
                            max_supplement=None)


def search_qa_evidence(question, top_k, weights, checklist_source="", *, phase="retrieval"):
    """取自由问答的原始召回。None 表示服务失败，空列表表示正常无召回。"""
    started_at = time.monotonic()
    status = "error"
    payload = {
        "question": question, "mode": "", "top_k": top_k,
        "weights": weights, "qa_diagnostics": True,
    }
    if checklist_source:
        payload["checklist_source"] = checklist_source
    try:
        # 重排指令可能按传入顺序取站室提示，权重项也按原顺序区分。
        key = (RAG_URL, question, top_k, tuple((weights or {}).items()), checklist_source)
        with _qa_cache_lock:
            cached = _qa_cache.get(key)
        # 每个检索请求只保留一个版本，通过当前运行版本校验命中。
        if cached is not None and cached[0] == _loaded_index_info().get("qa_retrieval_version"):
            with _qa_cache_lock:
                if _qa_cache.get(key) is cached:
                    _qa_cache.move_to_end(key)
            status = "cache_hit"
            return deepcopy(cached[1])

        response = _request_search(payload, qa=True)
        refs = response.get("results")
        checklist = response.get("checklist_context") or []
        if not isinstance(refs, list) or not isinstance(checklist, list):
            return None
        result = refs, checklist
        # 以服务端实际执行本轮检索的版本存储，冷请求无需先探测版本。
        version = response.get("qa_retrieval_version")
        if version:
            with _qa_cache_lock:
                _qa_cache[key] = (version, deepcopy(result))
                _qa_cache.move_to_end(key)
                if len(_qa_cache) > _QA_CACHE_MAX_ENTRIES:
                    _qa_cache.popitem(last=False)
        status = "ok" if refs or checklist else "empty"
        return result
    except httpx.TimeoutException:
        status = "timeout"
        return None
    except (httpx.HTTPError, ValueError):
        return None
    finally:
        log_qa_phase(phase, started_at, status)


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


def missing_targets_from_result(analysis_result, options_text="", question_type=""):
    """从首次 A.I. 解析结果提取证据不足的针对性检索目标（选项文本）。

    触发条件：missing_basis=true 或 hasEvidence=False 或选择题 optionAnalysis
    里有选项缺 why/缺 basis_idx（模型没给出该选项依据，或整体称材料未覆盖）。
    返回 targets 列表（选项文本；无选项文本时退回题干关键词），可能为空。
    """
    if not isinstance(analysis_result, dict):
        return []
    opt_list = choice_options(options_text, question_type)
    targets, seen = [], set()

    def add(text):
        t = str(text or "").strip()
        if t and t not in seen:
            seen.add(t)
            targets.append(t)

    # 收集缺依据的选项字母（optionAnalysis 里 why 为空或 basis_idx 缺失）
    missing_letters = []
    for item in analysis_result.get("optionAnalysis") or []:
        if not isinstance(item, dict):
            continue
        key = str(item.get("key", "")).strip().upper()
        if not key:
            continue
        if not str(item.get("why", "")).strip() or item.get("basis_idx") is None:
            missing_letters.append(key)

    whole_missing = bool(analysis_result.get("missing_basis")) or (
        analysis_result.get("hasEvidence") is False)
    if whole_missing:
        for opt in opt_list:
            add(opt)
    elif missing_letters:
        # 按字母映射到选项文本（A->opt_list[0]）
        for key in missing_letters:
            idx = ord(key) - ord("A") if len(key) == 1 else -1
            if 0 <= idx < len(opt_list):
                add(opt_list[idx])
    return targets


def retrieve_supplement(question, station, targets=None,
                        exclude_ids=None, top_k=4, chapter_hint=""):
    """证据不足二次检索：用「题干 + 缺失选项文本」做定向检索，补充首轮未见证据。

    返回 (context_text, references)：仅包含首轮未出现的新条款（按 top_k 截取）。
    """
    if not targets:
        return "", []
    exclude_ids = set(str(x) for x in (exclude_ids or []))
    query = " ".join([p for p in (question, " ".join(targets)) if p])
    try:
        from app.ui.rag_settings import get_practice_weights
        weights = get_practice_weights(station)
    except Exception:
        weights = None
    try:
        resp = httpx.post(
            f"{RAG_URL}/v1/search",
            json={"question": query, "top_k": top_k, "source": "", "mode": "",
                  "weights": weights, "max_supplement": 1,
                  "chapter_hint": chapter_hint},
            timeout=TIMEOUT, trust_env=False,
        )
        if resp.status_code != 200:
            return "", []
        results = resp.json().get("results", [])
    except Exception as e:
        logger.warning("RAG 二次检索失败: %s", e)
        return "", []
    fresh = [r for r in results if str(r.get("evidence_id", "")) not in exclude_ids]
    return format_context(fresh), fresh
