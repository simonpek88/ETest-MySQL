# coding: utf-8
"""本地 RAG 检索测试 MCP Server。

检索走 HTTP（127.0.0.1:8765 独立服务进程，合理边界）；
判题口径、同义词表、题库全部复用 d:\\Local_RAG 源码，不在本项目复制副本，
保证评测口径与本地脚本始终一致。

工具：
- rag_status  服务健康与索引状态
- rag_sources 索引来源列表
- rag_search  检索测试（可带来源权重、阶段调试）
- rag_diagnose 单题检索诊断（dense/BM25/RRF/重排各阶段）
- rag_eval    批量评测（Hit@N / MRR@N，判题口径 v1/v2）
"""
import importlib.util
import json
import sys
from pathlib import Path
from typing import Optional

import httpx
from mcp.server.fastmcp import FastMCP

# 本地 RAG 服务与源码绑定（二者强关联，作为单一事实来源）
LOCAL_RAG_ROOT = Path(r"d:\Local_RAG")
RAG_URL = "http://127.0.0.1:8765"
TIMEOUT = 30.0

mcp = FastMCP("rag-test")


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载模块 {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _judge_modules():
    """复用 Local_RAG 的判题脚本，口径与本地评测完全一致。"""
    ev1 = _load_module("_etest_rag_eval_v1", LOCAL_RAG_ROOT / "reports" / "_eval_gte_latest.py")
    ev2 = _load_module("_etest_rag_eval_v2", LOCAL_RAG_ROOT / "reports" / "_eval_gte_latest_v2.py")
    return ev1, ev2


# ---------------------------------------------------------------- HTTP 助手

def _get(path: str) -> dict:
    with httpx.Client(trust_env=False, timeout=TIMEOUT) as client:
        resp = client.get(RAG_URL + path)
        resp.raise_for_status()
        return resp.json()


def _post(path: str, payload: dict) -> dict:
    with httpx.Client(trust_env=False, timeout=TIMEOUT) as client:
        resp = client.post(RAG_URL + path, json=payload)
        resp.raise_for_status()
        return resp.json()


def _search(question: str, top_k: int, weights, debug: bool = False) -> dict:
    payload = {
        "question": question, "top_k": top_k, "source": "", "mode": "",
        "weights": weights or None, "debug": debug,
    }
    return _post("/v1/search", payload)


def _err(e: Exception, need_source: bool = False) -> str:
    hint = f"；也需确认 Local_RAG 源码目录存在：{LOCAL_RAG_ROOT}" if need_source else ""
    return f"调用失败：{type(e).__name__}: {str(e)[:200]}（确认服务已启动：{RAG_URL}/health{hint}）"


# ---------------------------------------------------------------- MCP 工具

@mcp.tool()
def rag_status() -> str:
    """查看本地 RAG 服务健康状态与当前索引信息（条数/维度/模型/分词配置）。"""
    try:
        health = _get("/health")
        count = _get("/v1/index_count")
        return json.dumps({"health": health, "index": count}, ensure_ascii=False, indent=2)
    except Exception as e:
        return _err(e)


@mcp.tool()
def rag_sources() -> str:
    """列出当前索引包含的来源（站室/体系）及其切片数量。"""
    try:
        data = _get("/v1/sources")
        return json.dumps(data, ensure_ascii=False, indent=2)
    except Exception as e:
        return _err(e)


@mcp.tool()
def rag_search(question: str, top_k: int = 8, weights: Optional[dict] = None,
               debug: bool = False) -> str:
    """按题干检索本地知识库，返回 TopN 条款。

    参数：
      question 题干文本
      top_k 返回条数（默认 8）
      weights 来源权重，如 {"BJ":1.0,"TJ":0.4}；不传则不过滤来源
      debug 为 true 时返回 dense/BM25/RRF/重排各阶段候选与分数
    """
    try:
        data = _search(question, top_k, weights, debug)
        return json.dumps(data, ensure_ascii=False, indent=2)
    except Exception as e:
        return _err(e)


@mcp.tool()
def rag_diagnose(question: str, weights: Optional[dict] = None) -> str:
    """单题检索诊断：展示各阶段排名，用于排查某条证据为何未进入 TopN。

    返回 dense/BM25/RRF/去重/重排各阶段的 evidence_id 与分数，
    以及最终 Top8 的条款摘要。
    """
    try:
        data = _search(question, 8, weights, True)
        dbg = data.get("debug") or {}
        slim = {
            "query": data.get("query"),
            "query_tokens": dbg.get("query_tokens"),
            "dense_top": dbg.get("dense", [])[:10],
            "bm25_top": dbg.get("bm25", [])[:10],
            "rrf_top": dbg.get("rrf", [])[:10],
            "dedup_removed": dbg.get("dedup_removed", [])[:10],
            "source_weights": dbg.get("source_weights"),
            "final": [
                {
                    "rank": i,
                    "evidence_id": r.get("evidence_id"),
                    "score": round(float(r.get("score") or 0), 4),
                    "text": (r.get("text") or "")[:120],
                }
                for i, r in enumerate(data.get("results", []), 1)
            ],
        }
        return json.dumps(slim, ensure_ascii=False, indent=2)
    except Exception as e:
        return _err(e)


@mcp.tool()
def rag_eval(questions_path: str = "", judge: str = "v2", top_k: int = 8,
             weights: Optional[dict] = None) -> str:
    """批量评测，只输出本次 Hit@N / MRR@N 与逐题命中排名，不做历史对比。

    参数：
      questions_path 题库 jsonl 路径，默认用 Local_RAG 的北京站 30 题测试集
      judge 判题口径：v2(默认，同义词归一+否定式+判断题实词覆盖) / v1(旧严格口径)
      top_k 召回条数（默认 8）
      weights 来源权重，默认 {"BJ":1.0}
    """
    path = Path(questions_path or (LOCAL_RAG_ROOT / "data" / "test_base_bj_30.jsonl"))
    judge_file = LOCAL_RAG_ROOT / "reports" / (
        "_eval_gte_latest_v2.py" if judge == "v2" else "_eval_gte_latest.py"
    ) if judge in ("v1", "v2") else None
    try:
        questions = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        ev1, ev2 = _judge_modules()
    except Exception as e:
        return _err(e, need_source=True)

    if judge not in ("v1", "v2"):
        return "judge 只能是 v1 或 v2"

    w = weights if weights is not None else {"BJ": 1.0}
    details = []
    try:
        for q in questions:
            data = _search(q.get("Question", ""), top_k, w, False)
            results = data.get("results", [])
            hit_rank = 0
            note = ""
            for i, item in enumerate(results, 1):
                if judge == "v2":
                    hit, note, _ = ev2.judge(q, item.get("text", ""))
                else:
                    hit = ev1.is_hit(q, item.get("text", ""))
                    note = "v1 口径" if hit else ""
                if hit:
                    hit_rank = i
                    break
            details.append({
                "ID": q.get("ID"),
                "qType": q.get("qType"),
                "Question": q.get("Question"),
                "hit_rank": hit_rank,
                "judge_note": note,
                "top1_evidence_id": results[0].get("evidence_id") if results else "",
                "top1_text": (results[0].get("text") or "")[:100] if results else "",
            })
    except Exception as e:
        return _err(e)

    def summarize(rows):
        if not rows:
            return {"total": 0, "hit": 0, "hit_rate": 0.0, "mrr": 0.0}
        hits = sum(1 for r in rows if r["hit_rank"] > 0)
        mrr = sum(1.0 / r["hit_rank"] for r in rows if r["hit_rank"] > 0) / len(rows)
        return {"total": len(rows), "hit": hits,
                "hit_rate": round(hits / len(rows), 4), "mrr": round(mrr, 4)}

    summary = {"all": summarize(details)}
    for qtype in ("单选题", "多选题", "判断题", "填空题"):
        rows = [r for r in details if r["qType"] == qtype]
        if rows:
            summary[qtype] = summarize(rows)

    payload = {
        "questions_file": str(path),
        "judge": judge,
        "judge_source": str(judge_file) if judge_file else "",
        "top_k": top_k,
        "weights": w,
        "summary": summary,
        "missed_ids": [r["ID"] for r in details if r["hit_rank"] == 0],
        "details": details,
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    mcp.run()
