# coding: utf-8
"""本地 RAG 检索测试 MCP Server。

检索走 HTTP（127.0.0.1:8765 独立服务进程，合理边界）；
判题口径复用项目内 Test/rag_evals/judge.py（随 Git），同义词表与索引配置
仍读取本机 d:\\Local_RAG\\config；默认评测题库使用项目内 Test/rag_evals/data。

工具：
- rag_status  服务健康与索引状态
- rag_sources 索引来源列表
- rag_search  检索测试（可带来源权重、阶段调试）
- rag_diagnose 单题检索诊断（dense/BM25/RRF/重排各阶段）
- rag_eval    批量评测（Hit@N / MRR@N，规则判题）+ 未命中题归因
"""
import importlib.util
import json
import re
import sys
import time
from pathlib import Path
from typing import Optional

import httpx
from mcp.server.fastmcp import FastMCP

from app.services.rag_client import choice_options

# 统一 UTF-8 输出，避免 Windows 默认 GBK 导致中文结果打印时 UnicodeEncodeError
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

# 本地 RAG 服务仍读取本机配置/索引；判题脚本与测试题库随项目 Git 管理
PROJECT_ROOT = Path(__file__).resolve().parent
LOCAL_RAG_ROOT = Path(r"d:\Local_RAG")
JUDGE_SCRIPT = PROJECT_ROOT / "Test" / "rag_evals" / "judge.py"
ATTRIBUTE_SCRIPT = PROJECT_ROOT / "rag_attribute.py"
DEFAULT_QUESTIONS = (
    PROJECT_ROOT / "Test" / "rag_evals" / "data" / "test_北京站_30.jsonl"
)
RAG_URL = "http://127.0.0.1:8765"
TIMEOUT = 30.0
# rag_config 不可用时的兜底权重（北京站生产默认配置）
DEFAULT_WEIGHTS = {
    "BJ": 1.0, "TJ": 0.0, "WQ": 0.0, "ZKS": 0.0,
    "DKZX": 0.85, "GSTX": 0.75, "GJBZ": 0.7,
}
STATION_NAMES = ("北京站", "天津站", "武清站", "总控室", "调控中心")

# 所有工具共享一个连接，避免每次请求重建 TCP；本文件不启动服务、不重载索引
_CLIENT = httpx.Client(trust_env=False, timeout=TIMEOUT)

mcp = FastMCP("rag-test")


def _station_from_path(path: Path) -> str:
    """从 test_<站室>_<题数>.jsonl 推断站室，识别不了就按北京站处理。"""
    for station in STATION_NAMES:
        if station in path.stem:
            return station
    return "北京站"


def _default_weights(path: Path) -> dict:
    """默认权重：与练习 A.I. 解析完全一致，直接沿用该站室 rag_config 的用户权重。"""
    station = _station_from_path(path)
    try:
        if str(PROJECT_ROOT) not in sys.path:
            sys.path.insert(0, str(PROJECT_ROOT))
        from app.ui.rag_settings import get_practice_weights
        weights = get_practice_weights(station)
        if not weights:
            return dict(DEFAULT_WEIGHTS)
        return weights
    except Exception:
        return dict(DEFAULT_WEIGHTS)


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载模块 {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _load_judge():
    """加载项目内规则判题脚本，口径与本地评测一致。"""
    return _load_module("_etest_rag_judge", JUDGE_SCRIPT)


def _load_attribute():
    """加载项目内错例归因脚本（只读诊断，不检索、不调模型）。"""
    return _load_module("_etest_rag_attribute", ATTRIBUTE_SCRIPT)


# ---------------------------------------------------------------- HTTP 助手

def _get(path: str) -> dict:
    resp = _CLIENT.get(RAG_URL + path)
    resp.raise_for_status()
    return resp.json()


def _post(path: str, payload: dict) -> dict:
    resp = _CLIENT.post(RAG_URL + path, json=payload)
    resp.raise_for_status()
    return resp.json()


def _search(question: str, top_k: int, weights, debug: bool = False,
            chapter_hint: str = "", chapter_weight: Optional[float] = None,
            chapter_bonus: Optional[float] = None,
            max_supplement: Optional[int] = None,
            expand_table_parents: Optional[bool] = None,
            options: Optional[list[str]] = None, option_recall: Optional[bool] = None) -> dict:
    payload = {
        "question": question, "top_k": top_k, "source": "", "mode": "",
        "weights": weights or None, "debug": debug,
    }
    if chapter_hint:
        payload["chapter_hint"] = chapter_hint
    if chapter_weight is not None:
        payload["chapter_weight"] = chapter_weight
    if chapter_bonus is not None:
        payload["chapter_bonus"] = chapter_bonus
    if max_supplement is not None:
        payload["max_supplement"] = max_supplement
    if expand_table_parents is not None:
        payload["expand_table_parents"] = bool(expand_table_parents)
    if options:
        payload["options"] = options
    if option_recall is not None:
        payload["option_recall"] = bool(option_recall)
    # 评测需确认服务实际加载新检索代码，避免旧服务静默忽略 options 后误报实验结果。
    check_option_recall = bool(options) and option_recall is not False
    if check_option_recall:
        payload["debug"] = True
    data = _post("/v1/search", payload)
    if check_option_recall and "option_recall" not in (data.get("debug") or {}):
        raise RuntimeError("8765 尚未加载选项补充检索代码，请重启服务后再评测")
    if check_option_recall and not debug:
        data.pop("debug", None)
    return data


def _err(e: Exception, need_source: bool = False) -> str:
    hint = (
        f"；也需确认项目内判题脚本/题库与本机配置目录存在：{JUDGE_SCRIPT.parent}、{LOCAL_RAG_ROOT}"
        if need_source else ""
    )
    return f"调用失败：{type(e).__name__}: {str(e)[:200]}（请确认服务已启动：{RAG_URL}/health；本工具不会自动启动服务{hint}）"


# ---------------------------------------------------------------- MCP 工具

@mcp.tool()
def rag_status() -> str:
    """查看本地 RAG 服务健康状态与当前索引信息（条数/维度/模型/分词配置）。

    只读检查，不会重载索引或启动服务；两份索引不一致时给出明确提示。
    """
    try:
        health = _get("/health")
        count = _get("/v1/index_count")
    except Exception as e:
        return _err(e)

    same = (health.get("index_id") or "") == (count.get("index_id") or "")
    payload = {
        "health": health,
        "index": count,
        "index_consistent": same,
        "note": "health=服务已加载的索引（检索/评测实际使用这份）；index=磁盘索引。本工具不会自动重载索引或启动服务。",
    }
    if not same:
        payload["warning"] = (
            "服务已加载的索引与磁盘索引不一致（index_id / chunks / built_at 不同），"
            "评测结果以服务已加载的为准。请自行决定何时重启服务或重建索引。"
        )
    return json.dumps(payload, ensure_ascii=False, indent=2)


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
               debug: bool = False, options: Optional[list[str]] = None,
               option_recall: Optional[bool] = None, chapter_hint: str = "",
               max_supplement: Optional[int] = None) -> str:
    """按题干检索本地知识库，返回 TopN 条款。

    参数：
      question 题干文本
      top_k 返回条数（默认 8）
      weights 来源权重，如 {"BJ":1.0,"TJ":0.4}；不传则不过滤来源
      debug 为 true 时返回 dense/BM25/RRF/重排各阶段候选与分数
      options 选择题的全部选项文本（不提供标准答案），用于补充召回
      option_recall 选项补充检索开关；chapter_hint 题库章节，练习口径 max_supplement=1
    """
    try:
        data = _search(question, top_k, weights, debug, chapter_hint=chapter_hint,
                       max_supplement=max_supplement, options=options, option_recall=option_recall)
        return json.dumps(data, ensure_ascii=False, indent=2)
    except Exception as e:
        return _err(e)


@mcp.tool()
def rag_diagnose(question: str, weights: Optional[dict] = None,
                 options: Optional[list[str]] = None, option_recall: Optional[bool] = None,
                 chapter_hint: str = "", max_supplement: Optional[int] = None) -> str:
    """单题检索诊断：展示各阶段排名，用于排查某条证据为何未进入 TopN。

    返回 dense/BM25/RRF/去重/重排各阶段的 evidence_id 与分数，
    以及最终 Top8 的条款摘要。
    """
    try:
        data = _search(question, 8, weights, True, chapter_hint=chapter_hint,
                       max_supplement=max_supplement, options=options, option_recall=option_recall)
        dbg = data.get("debug") or {}
        slim = {
            "query": data.get("query"),
            "query_tokens": dbg.get("query_tokens"),
            "dense_top": dbg.get("dense", [])[:10],
            "bm25_top": dbg.get("bm25", [])[:10],
            "rrf_top": dbg.get("rrf", [])[:10],
            "option_recall": dbg.get("option_recall"),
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


def _semantic_hint(q, results, judge_mod):
    """对判题未命中的题做只读诊断：TopN 里是否有语义依据但判题口径没认出来。

    不改变命中/排名，只返回线索：题干实词覆盖率、正确选项片段覆盖率的最高值，
    以及达标时的提示文字。阈值刻意放松（宁可多报供人工复核），故只作提示用。
    """
    if not results:
        return None
    question = q.get("Question", "")
    ans = str(q.get("standardAnswer", "")).strip()
    om = judge_mod.option_map(q)
    letters = re.findall(r"[A-Z]", ans)
    opt_terms = [judge_mod.norm(om[x]) for x in letters if x in om and judge_mod.norm(om[x])]

    best_qcov, best_qid = 0.0, ""
    best_optcov, best_oid = 0.0, ""
    for item in results:
        text = item.get("text", "")
        eid = item.get("evidence_id", "")
        cov = judge_mod.keyword_coverage(question, text)
        if cov > best_qcov:
            best_qcov, best_qid = cov, eid
        ntext = judge_mod.norm(text)
        for term in opt_terms:
            _, ocov = judge_mod.option_supported(term, ntext)
            if ocov > best_optcov:
                best_optcov, best_oid = ocov, eid

    reasons = []
    if best_qcov >= 0.40:
        reasons.append("题干实词覆盖")
    if best_optcov >= 0.25:
        reasons.append("正确选项片段覆盖")
    return {
        "max_qcover": round(best_qcov, 3),
        "qcover_evidence_id": best_qid,
        "max_opt_bigram": round(best_optcov, 3),
        "opt_evidence_id": best_oid,
        "hint": "判题未命中但可能有依据：" + "+".join(reasons) if reasons else "",
    }


@mcp.tool()
def rag_eval(questions_path: str = "", top_k: int = 8,
             weights: Optional[dict] = None,
             offset: int = 0, limit: int = 0, option_recall: bool = True) -> str:
    """批量评测，只输出本次 Hit@N / MRR@N 与逐题命中排名，不做历史对比。

    未命中题会附带只读归因（attribution）：复用本次已召回的 TopN 判为知识缺失、
    解析漏抽、证据分散或判题口径问题，输出分布与待复核清单；不额外检索、不调模型。

    参数：
      questions_path 题库 jsonl 路径，默认用 Test/rag_evals/data/test_北京站_30.jsonl
      top_k 召回条数（默认 8）
      weights 来源权重；不传时按题库站室读取 rag_config 用户权重（与练习解析一致，本站权重也取用户设置值），
               读取失败回退内置默认（BJ 1.0 / TJ,WQ,ZKS 0.4 / DKZX 0.85 / GSTX 0.75 / GJBZ 0.7）
      offset 从第几题开始（0-based，默认 0），用于长测试集分批串行评测
      limit  本次最多评测题数（默认 0=全部）
      option_recall 是否启用选择题选项级补充检索（关闭可做 A/B 复测）
    """
    path = Path(questions_path).expanduser() if questions_path else DEFAULT_QUESTIONS
    if not path.is_file():
        return f"找不到题库文件：{path}（请用 questions_path 指定一个 jsonl 文件）"
    if top_k < 1:
        return "top_k 必须 >= 1"
    if offset < 0:
        return "offset 必须 >= 0"
    if limit < 0:
        return "limit 必须 >= 0"
    try:
        questions = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        judge_mod = _load_judge()
        attribute_mod = _load_attribute()
    except Exception as e:
        return _err(e, need_source=True)

    questions = questions[offset:] if not limit else questions[offset:offset + limit]
    w = weights if weights is not None else _default_weights(path)

    missed_cases = []  # 未命中题的 (题目, 已召回 TopN)，复用同一份检索结果做归因

    def evaluate_one(q):
        options = choice_options(q.get("options_display") or q.get("qOption", ""), q.get("qType", ""))
        data = _search(q.get("Question", ""), top_k, w, False,
                       chapter_hint=str(q.get("chapterName") or q.get("chapter") or ""),
                       max_supplement=1, options=options, option_recall=option_recall)
        results = data.get("results", [])
        hit_rank = 0
        note = ""
        low_evidence = False
        for i, item in enumerate(results, 1):
            hit, cur_note, low = judge_mod.judge(q, item.get("text", ""))
            if hit:
                hit_rank = i
                note = cur_note
                low_evidence = low
                break
            if low and not note:
                note = cur_note
                low_evidence = True
        row = {
            "ID": q.get("ID"),
            "qType": q.get("qType"),
            "Question": q.get("Question"),
            "hit_rank": hit_rank,
            "judge_note": note,
            "low_evidence": low_evidence,
            "top1_evidence_id": results[0].get("evidence_id") if results else "",
            "top1_text": (results[0].get("text") or "")[:100] if results else "",
        }
        if hit_rank == 0:
            row["semantic_hint"] = _semantic_hint(q, results, judge_mod)
            missed_cases.append((q, results))
        return row

    started = time.time()
    try:
        details = [evaluate_one(q) for q in questions]
    except Exception as e:
        return _err(e)
    elapsed = time.time() - started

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

    # 未命中题归因：复用 evaluate_one 里已拿到的 TopN，不额外检索、不调用大模型
    try:
        attr_cases = [
            attribute_mod.attribute_one(q, results, judge_mod, hit_rank=0)
            for q, results in missed_cases
        ]
        attribution = attribute_mod.build_attribution(attr_cases)
    except Exception as e:
        attribution = {"error": f"归因失败：{type(e).__name__}: {str(e)[:200]}"}

    payload = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "questions_file": str(path),
        "judge": "evidence_rule",
        "judge_source": str(JUDGE_SCRIPT),
        "top_k": top_k,
        "offset": offset,
        "limit": limit,
        "weights": w,
        "retrieval": {"option_recall": option_recall, "chapter_hint": True, "max_supplement": 1},
        "elapsed_sec": round(elapsed, 1),
        "summary": summary,
        "attribution": attribution,
        "missed_ids": [r["ID"] for r in details if r["hit_rank"] == 0],
        "low_evidence_ids": [r["ID"] for r in details if r["low_evidence"] and r["hit_rank"] == 0],
        "semantic_hint_ids": [
            r["ID"] for r in details
            if r["hit_rank"] == 0 and (r.get("semantic_hint") or {}).get("hint")
        ],
        "details": details,
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    mcp.run()
