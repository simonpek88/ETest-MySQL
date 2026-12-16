# -*- coding: utf-8 -*-
"""离线评测：与线上共用 Index.retrieve，支持多路消融，无需启动服务。

用法（项目根 或 本 tools/ 目录下均可）：
    python evaluate.py                         # dense / bm25 / rrf / rrf+source
    python evaluate.py --rerank                # 追加 rrf+rerank（加载 active_reranker）
    python evaluate.py --modes rrf+source,rrf+rerank
    python evaluate.py --report reports/baseline_bge

评测集 data/eval_queries.jsonl（证据级标注），每行：
    {"query": "题干", "evidence": [
        {"file": "...", "clause": "...", "row": null, "text": "...", ...}
    ]}
兼容旧格式 {"query": "...", "relevant": ["BJ-0007"]}。
可选字段：source / mode / sources / order，用于按业务场景做来源消融。
"""
import argparse
import json
import os
import re
import sys
import time
import unicodedata
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from local_rag.app.config import DATA_ROOT, SETTINGS, data_path
from local_rag.app.models import get_models
from local_rag.app.search import Index

EVAL_PATH = DATA_ROOT / "eval_queries.jsonl"
METRIC_KEYS = ("r8", "r20", "r30", "hit8", "mrr")


def load_queries(path=EVAL_PATH):
    if not Path(path).exists():
        raise FileNotFoundError(f"评测集不存在: {path}")
    rows = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            rows.append(json.loads(line))
    return rows


def load_manifest_files():
    path = data_path("manifest")
    if not path.exists():
        return {}
    import yaml
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {
        d["sha256"]: d["file"]
        for d in data.get("documents", [])
        if d.get("sha256") and d.get("file")
    }


def normalize_text(text):
    text = unicodedata.normalize("NFKC", text or "")
    return re.sub(r"\s+", "", text)


CHUNK_COVERAGE_RATIO = 0.35


def _row_values(text):
    """提取表格行文本中的单元格值（去掉表头键），用于表头修复后的等价匹配。"""
    values = []
    for part in re.split(r"[；;]", text or ""):
        if not part.strip():
            continue
        if "：" in part:
            part = part.split("：", 1)[1]
        elif ":" in part:
            part = part.split(":", 1)[1]
        value = normalize_text(part)
        if value:
            values.append(value)
    return values


def chunk_matches_evidence(chunk, evidence, file_by_sha):
    """判断返回切片是否覆盖证据。

    优先复用旧 ID 保证旧索引基线可复现；新切片通过
    文件/文档哈希 + 条款号 + 原文包含关系匹配，允许条款拆分或表格行合并。
    """
    legacy_ids = evidence.get("legacy_ids") or []
    if chunk.get("evidence_id") in legacy_ids:
        return True

    ev_file = evidence.get("file", "")
    chunk_file = chunk.get("file") or file_by_sha.get(chunk.get("sha256", ""), "")
    doc_match = bool(ev_file and chunk_file and ev_file == chunk_file)
    if not doc_match and evidence.get("sha256") and chunk.get("sha256"):
        doc_match = evidence["sha256"] == chunk["sha256"]
    if not doc_match:
        return False

    ev_clause = (evidence.get("clause") or "").strip()
    chunk_clause = (chunk.get("clause") or "").strip()
    if ev_clause and chunk_clause and ev_clause != chunk_clause:
        return False

    ev_type = evidence.get("type", "")
    chunk_type = chunk.get("type", "")
    if ev_type and chunk_type and ev_type != chunk_type:
        return False

    ev_text = normalize_text(evidence.get("text", ""))
    chunk_text = normalize_text(chunk.get("original_text") or chunk.get("text", ""))
    if not ev_text or not chunk_text:
        return False
    if ev_text in chunk_text:
        return True
    if chunk_text in ev_text:
        # 长条款拆分子块只有覆盖足够比例时才视为命中，防止过宽匹配
        return len(chunk_text) >= CHUNK_COVERAGE_RATIO * len(ev_text)
    # 表格表头修复、整行标题剥离后行号会变化，原文拼接格式也不同；
    # 改为按单元格值覆盖匹配（同文档 + 同条款 + 同类型已在上方校验）。
    if ev_type == "table" and chunk_type == "table":
        ev_values = _row_values(evidence.get("text", ""))
        chunk_text_raw = chunk.get("original_text") or chunk.get("text", "")
        chunk_values = set(_row_values(chunk_text_raw))
        if ev_values and chunk_values:
            matched = [v for v in ev_values if v in chunk_values]
            if len(matched) / len(ev_values) >= 0.6 and any(len(v) >= 3 for v in matched):
                return True
        # 兼容旧证据中单元格以空格拼接、新切片拆成独立 cell 的情况
        ev_norm = normalize_text(evidence.get("text", ""))
        chunk_norm = normalize_text(chunk_text_raw)
        if ev_values and chunk_norm:
            contained = [v for v in ev_values if v in chunk_norm]
            if (len(contained) / len(ev_values) >= 0.6
                    and any(len(v) >= 3 for v in contained)):
                return True
    return False


def covered_evidence_ids(chunks, evidences, file_by_sha):
    covered = set()
    for ev in evidences:
        ev_id = ev.get("evidence_id")
        if not ev_id:
            continue
        if any(chunk_matches_evidence(chunk, ev, file_by_sha) for chunk in chunks):
            covered.add(ev_id)
    return covered


def metrics_evidence(ranked_chunks, evidences, file_by_sha, k_short=8, k_mid=20, k_long=30):
    total = len({e.get("evidence_id") for e in evidences if e.get("evidence_id")})
    if total == 0:
        return {"r8": 0.0, "r20": 0.0, "r30": 0.0, "hit8": 0.0, "mrr": 0.0}
    covered_at_rank = []
    for chunk in ranked_chunks[:k_long]:
        matched = set()
        for ev in evidences:
            ev_id = ev.get("evidence_id")
            if ev_id and chunk_matches_evidence(chunk, ev, file_by_sha):
                matched.add(ev_id)
        covered_at_rank.append(matched)
    short = set().union(*covered_at_rank[:k_short]) if covered_at_rank[:k_short] else set()
    mid = set().union(*covered_at_rank[:k_mid]) if covered_at_rank[:k_mid] else set()
    long = set().union(*covered_at_rank[:k_long]) if covered_at_rank[:k_long] else set()
    first = next((i + 1 for i, matched in enumerate(covered_at_rank) if matched), 0)
    return {
        "r8": len(short) / total,
        "r20": len(mid) / total,
        "r30": len(long) / total,
        "hit8": 1.0 if short else 0.0,
        "mrr": 1.0 / first if first else 0.0,
    }


def metrics_legacy(ranked_ids, relevant, k_short=8, k_mid=20, k_long=30):
    rel = set(relevant)
    short = [e for e in ranked_ids[:k_short] if e in rel]
    mid = [e for e in ranked_ids[:k_mid] if e in rel]
    long = [e for e in ranked_ids[:k_long] if e in rel]
    rr = next((1.0 / (i + 1) for i, e in enumerate(ranked_ids[:k_long], 1) if e in rel), 0.0)
    return {
        "r8": len(set(short)) / max(len(rel), 1),
        "r20": len(set(mid)) / max(len(rel), 1),
        "r30": len(set(long)) / max(len(rel), 1),
        "hit8": 1.0 if short else 0.0,
        "mrr": rr,
    }


def metrics(ranked_ids, relevant, k_short=8, k_mid=20, k_long=30):
    """保留旧函数签名，供外部脚本兼容调用。"""
    return metrics_legacy(ranked_ids, relevant, k_short, k_mid, k_long)


def build_modes(with_rerank=False, selected=None):
    modes = {
        "dense": dict(use_dense=True, use_bm25=False, use_source_weight=False,
                      use_reranker=False),
        "bm25": dict(use_dense=False, use_bm25=True, use_source_weight=False,
                     use_reranker=False),
        "rrf": dict(use_dense=True, use_bm25=True, use_source_weight=False,
                    use_reranker=False),
        "rrf+source": dict(use_dense=True, use_bm25=True, use_source_weight=True,
                           use_reranker=False),
    }
    rerank_flags = dict(use_dense=True, use_bm25=True, use_source_weight=True,
                        use_reranker=True)
    if with_rerank:
        modes["rrf+rerank"] = rerank_flags
    if selected:
        names = [s.strip() for s in selected.split(",") if s.strip()]
        known = set(modes) | {"rrf+rerank"}
        unknown = [n for n in names if n not in known]
        if unknown:
            raise ValueError(f"未知评测模式: {', '.join(unknown)}")
        if "rrf+rerank" in names and "rrf+rerank" not in modes:
            modes["rrf+rerank"] = rerank_flags
        modes = {n: modes[n] for n in names}
        if not modes:
            raise ValueError("--modes 不能为空")
    return modes


def summarize_times(times):
    if not times:
        return {"mean_s": 0.0, "p95_s": 0.0, "max_s": 0.0, "total_s": 0.0, "samples": 0}
    a = np.asarray(times, dtype=float)
    return {
        "mean_s": round(float(a.mean()), 4),
        "p95_s": round(float(np.percentile(a, 95)), 4),
        "max_s": round(float(a.max()), 4),
        "total_s": round(float(a.sum()), 4),
        "samples": int(a.size),
    }


def process_memory_mb():
    """尽量用标准库读取当前进程 RSS 与峰值 RSS（MB）。"""
    try:
        import psutil
        proc = psutil.Process(os.getpid())
        info = proc.memory_info()
        rss = info.rss / (1024 * 1024)
        peak = getattr(info, "peak_wset", None) or getattr(info, "peak_rss", None)
        result = {"rss_mb": round(rss, 1)}
        if peak:
            result["peak_rss_mb"] = round(peak / (1024 * 1024), 1)
        return result
    except Exception:
        pass
    if os.name == "nt":
        try:
            import ctypes

            class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("cb", ctypes.c_uint32),
                    ("PageFaultCount", ctypes.c_uint32),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            counters = PROCESS_MEMORY_COUNTERS()
            counters.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
            ok = ctypes.windll.psapi.GetProcessMemoryInfo(
                ctypes.windll.kernel32.GetCurrentProcess(),
                ctypes.byref(counters),
                counters.cb,
            )
            if ok:
                return {
                    "rss_mb": round(counters.WorkingSetSize / (1024 * 1024), 1),
                    "peak_rss_mb": round(counters.PeakWorkingSetSize / (1024 * 1024), 1),
                }
        except Exception:
            pass
    try:
        status = Path("/proc/self/status").read_text(encoding="utf-8")
        rss = re.search(r"VmRSS:\s+(\d+)", status)
        hwm = re.search(r"VmHWM:\s+(\d+)", status)
        result = {}
        if rss:
            result["rss_mb"] = round(int(rss.group(1)) / 1024, 1)
        if hwm:
            result["peak_rss_mb"] = round(int(hwm.group(1)) / 1024, 1)
        return result
    except Exception:
        return {}


def gpu_memory_info():
    try:
        import torch
        if not torch.cuda.is_available():
            return {}
        props = torch.cuda.get_device_properties(0)
        return {
            "device": torch.cuda.get_device_name(0),
            "total_mb": round(props.total_memory / (1024 * 1024), 1),
            "allocated_mb": round(torch.cuda.memory_allocated() / (1024 * 1024), 1),
            "peak_allocated_mb": round(torch.cuda.max_memory_allocated() / (1024 * 1024), 1),
            "reserved_mb": round(torch.cuda.memory_reserved() / (1024 * 1024), 1),
            "peak_reserved_mb": round(torch.cuda.max_memory_reserved() / (1024 * 1024), 1),
        }
    except Exception:
        return {}


def reset_gpu_peak():
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.reset_peak_memory_stats()
    except Exception:
        pass


def write_report(prefix, report):
    base = Path(prefix)
    if base.suffix in (".json", ".md"):
        base = base.with_suffix("")
    json_path = Path(str(base) + ".json")
    md_path = Path(str(base) + ".md")
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        "# Local RAG 评测报告",
        "",
        f"- 生成时间：{report.get('generated_at', '')}",
        f"- 评测集：`{report.get('eval_path', '')}`",
        f"- 查询数：{report.get('query_count', 0)}",
        f"- 索引：`{report.get('index', {}).get('index_id', '')}` / "
        f"{report.get('index', {}).get('chunks', 0)} 切片",
        f"- Embedding：`{report.get('config', {}).get('embedding', '')}`",
        f"- Reranker：`{report.get('config', {}).get('reranker_name', '')}` "
        f"({report.get('config', {}).get('reranker_path', '')})",
        f"- reranker max_length：{report.get('config', {}).get('reranker_max_length')} / "
        f"rerank_candidates：{report.get('config', {}).get('rerank_candidates')} / "
        f"final_top_k：{report.get('config', {}).get('final_top_k')}",
        "",
        "## 指标与耗时",
        "",
        "| 模式 | R@8 | R@20 | R@30 | Hit@8 | MRR | 平均耗时(s) | P95耗时(s) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, item in report.get("modes", {}).items():
        m = item["metrics"]
        t = item["timing"]
        lines.append(
            f"| {name} | {m['r8']:.3f} | {m['r20']:.3f} | {m['r30']:.3f} | "
            f"{m['hit8']:.3f} | {m['mrr']:.3f} | {t['mean_s']:.3f} | {t['p95_s']:.3f} |"
        )
    res = report.get("resources", {})
    lines += [
        "",
        "## 资源",
        "",
        f"- 总评测耗时：{res.get('eval_seconds', 0):.2f}s",
        f"- Embedding 加载：{res.get('embedder_load_seconds', 0):.2f}s",
        f"- Reranker 已加载：{res.get('reranker_loaded', False)}，"
        f"加载耗时：{res.get('reranker_load_seconds')}",
        f"- 进程内存：{json.dumps(res.get('process', {}), ensure_ascii=False)}",
        f"- GPU 显存：{json.dumps(res.get('gpu', {}), ensure_ascii=False)}",
        "",
        "## 未命中@8 查询",
        "",
    ]
    modes = list(report.get("modes", {}).keys())
    for name in modes:
        misses = [
            q for q in report.get("per_query", [])
            if q.get("modes", {}).get(name, {}).get("metrics", {}).get("hit8", 1.0) == 0
        ]
        lines.append(f"### {name}（{len(misses)} 条）")
        if not misses:
            lines.append("- 无")
        for q in misses:
            item = q["modes"][name]
            lines.append(f"- `{q['query']}` top3={item.get('top3', [])}")
        lines.append("")
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(json_path), str(md_path)


def main():
    parser = argparse.ArgumentParser(description="本地 RAG 检索消融评测")
    parser.add_argument("--rerank", action="store_true", help="追加 rrf+rerank 模式")
    parser.add_argument("--modes", default="", help="逗号分隔的模式名，如 rrf+source,rrf+rerank")
    parser.add_argument("--eval", default=str(EVAL_PATH), help="评测集路径")
    parser.add_argument("--report", default="", help="报告输出前缀（生成 .json 与 .md）")
    args = parser.parse_args()

    queries = load_queries(args.eval)
    if not queries:
        raise SystemExit("评测集为空")
    file_by_sha = load_manifest_files()
    modes = build_modes(args.rerank, args.modes or None)
    index = Index()
    t0 = time.perf_counter()
    models = get_models()
    conf = SETTINGS["retrieval"]
    top_k = max(conf["final_top_k"], 30)
    print(f"评测 {len(queries)} 条查询 / {len(index.chunks)} 切片 / index_id={index.info()['index_id']}",
          flush=True)
    print(f"modes={','.join(modes)} reranker={models.reranker_name} "
          f"reranker_loaded={models.reranker_loaded}", flush=True)

    # 预热：排除模型首次推理与 reranker 首次加载对查询耗时的影响
    warm_row = queries[0]
    warm_common = {k: warm_row[k] for k in ("source", "mode", "sources", "order") if k in warm_row}
    for flags in modes.values():
        index.retrieve(warm_row["query"], top_k=top_k, include_debug=False,
                       **warm_common, **flags)
    reset_gpu_peak()

    totals = {name: {k: 0.0 for k in METRIC_KEYS} for name in modes}
    times = {name: [] for name in modes}
    per_query = []
    eval_t0 = time.perf_counter()
    for row in queries:
        query = row["query"]
        evidences = row.get("evidence")
        relevant = row.get("relevant")
        common = {k: row[k] for k in ("source", "mode", "sources", "order") if k in row}
        print(f"Q: {query}", flush=True)
        q_record = {"query": query, "modes": {}}
        for name, flags in modes.items():
            tq = time.perf_counter()
            results, _ = index.retrieve(query, top_k=top_k, query_vec=None,
                                        include_debug=False, **common, **flags)
            elapsed = time.perf_counter() - tq
            times[name].append(elapsed)
            if evidences:
                m = metrics_evidence(results, evidences, file_by_sha)
            else:
                ranked = [r["evidence_id"] for r in results]
                m = metrics_legacy(ranked, relevant or [])
            for key in METRIC_KEYS:
                totals[name][key] += m[key]
            ranked = [r["evidence_id"] for r in results]
            q_record["modes"][name] = {
                "metrics": m, "seconds": round(elapsed, 4), "top3": ranked[:3],
            }
            print(f"  {name:10s} R@8={m['r8']:.2f} R@20={m['r20']:.2f} R@30={m['r30']:.2f} "
                  f"Hit@8={m['hit8']:.0f} MRR={m['mrr']:.2f} {elapsed:.2f}s "
                  f"top3={ranked[:3]}", flush=True)
        per_query.append(q_record)
    eval_seconds = time.perf_counter() - eval_t0

    n = max(len(queries), 1)
    mode_report = {}
    print("\n汇总：", flush=True)
    for name, t in totals.items():
        m = {k: round(t[k] / n, 3) for k in METRIC_KEYS}
        timing = summarize_times(times[name])
        mode_report[name] = {"metrics": m, "timing": timing}
        print(f"  {name:10s} R@8={m['r8']:.3f} R@20={m['r20']:.3f} R@30={m['r30']:.3f} "
              f"Hit@8={m['hit8']:.3f} MRR={m['mrr']:.3f} "
              f"mean={timing['mean_s']:.3f}s p95={timing['p95_s']:.3f}s", flush=True)

    models_conf = SETTINGS["models"]
    report = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "eval_path": str(Path(args.eval)),
        "query_count": len(queries),
        "index": index.info(),
        "config": {
            "embedding": models_conf.get("embedding", ""),
            "active_reranker": models_conf.get("active_reranker", ""),
            "reranker_name": models.reranker_name,
            "reranker_path": models.reranker_path,
            "reranker_max_length": models_conf.get("reranker_max_length"),
            "reranker_dtype": models_conf.get("reranker_dtype"),
            "rerank_batch_size": models_conf.get("rerank_batch_size"),
            "rerank_candidates": conf.get("rerank_candidates"),
            "final_top_k": conf.get("final_top_k"),
            "use_reranker": conf.get("use_reranker"),
            "modes": list(modes),
        },
        "modes": mode_report,
        "resources": {
            "eval_seconds": round(eval_seconds, 2),
            "embedder_load_seconds": models.embedder_load_seconds,
            "reranker_loaded": models.reranker_loaded,
            "reranker_load_seconds": models.reranker_load_seconds,
            "process": process_memory_mb(),
            "gpu": gpu_memory_info(),
        },
        "per_query": per_query,
    }
    if args.report:
        json_path, md_path = write_report(args.report, report)
        print(f"\n报告已写入: {json_path} / {md_path}", flush=True)


if __name__ == "__main__":
    main()
