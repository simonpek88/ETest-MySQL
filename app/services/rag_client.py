# coding utf-8
"""本地 RAG 检索服务客户端。

服务独立部署在项目外，本项目只通过 HTTP 调用检索结果。
服务不可用时返回空结果，由调用方降级为无背景材料的 AI 解析。
"""
import logging

import httpx

RAG_URL = "http://127.0.0.1:8765"
TIMEOUT = 15.0
MAX_CONTEXT_CHARS = 4000

logger = logging.getLogger(__name__)


def _available():
    try:
        resp = httpx.get(f"{RAG_URL}/health", timeout=1.5)
        return resp.status_code == 200 and resp.json().get("index_exists", False)
    except Exception:
        return False


def index_status():
    """返回本地 RAG 服务状态，供界面展示；服务不可用时返回零值。"""
    try:
        resp = httpx.get(f"{RAG_URL}/health", timeout=1.5)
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
                     sources=None, order=None):
    """检索与题干相关的规章条款，返回 (context_text, references)。

    source: 站室名（rank 模式）或来源代码（filter 模式）。
    mode: filter=按来源过滤，rank=按来源加权排序，空=不限制。
    sources: 来源白名单列表，传入时硬过滤，优先于 source。
    order: rank 模式的来源顺序（权重按位置递减），缺省用服务端默认值。
    服务不可用或无结果时返回 ("", [])，不抛异常。
    """
    try:
        resp = httpx.post(
            f"{RAG_URL}/v1/search",
            json={"question": question, "chapter": chapter, "top_k": top_k,
                  "source": source, "mode": mode, "sources": sources, "order": order},
            timeout=TIMEOUT,
        )
        if resp.status_code != 200:
            logger.warning("RAG 检索失败: HTTP %s", resp.status_code)
            return "", []
        results = resp.json().get("results", [])
    except Exception as e:
        logger.warning("RAG 服务不可用: %s", e)
        return "", []

    if not results:
        return "", []

    lines = []
    used = 0
    for i, item in enumerate(results, 1):
        source = item.get("source", "未知来源")
        version = item.get("version", "")
        clause = item.get("clause", "")
        ref_id = item.get("evidence_id", "")
        text = item.get("text", "")
        header = f"[{i}] {source}"
        if version:
            header += f" v{version}"
        if clause:
            header += f" §{clause}"
        block = f"{header}（引用号 {ref_id}）\n{text}"
        if used + len(block) > MAX_CONTEXT_CHARS:
            break
        lines.append(block)
        used += len(block)

    return "\n\n".join(lines), results
