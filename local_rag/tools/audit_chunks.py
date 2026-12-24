# -*- coding: utf-8 -*-
"""切片审计脚本：统计长度/类型/重复，并输出可复现的异常清单。

用法（项目根目录）：
    python -m local_rag.tools.audit_chunks --source BJ --tag baseline
    python -m local_rag.tools.audit_chunks --all

报告默认写入本机 data.root 同级的 reports/ 目录（不进项目 Git）。
脚本只读 chunks.json、manifest.yaml，不修改索引。
"""
import argparse
import collections
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from local_rag.app.config import DATA_ROOT, SETTINGS, data_path
from local_rag.app.ingest import is_template_noise
from local_rag.app.search import _text_fingerprint, chunk_dedup_key

CLAUSE_RE = re.compile(r"^\s*(\d+(?:\.\d+){1,5})\s*(.*)$")
HEADER_FALLBACK_RE = re.compile(r"(?:^|；)列\d+\s*[：:]")


def load_manifest_files():
    path = data_path("manifest", published=True)
    if not path.exists():
        return {}
    import yaml
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    result = {}
    for doc in data.get("documents", []):
        sha = doc.get("sha256")
        if sha:
            result[sha] = doc.get("file", "")
    return result


def load_token_counter():
    """优先使用实际 Qwen tokenizer；不可用时退回 BM25 分词数并在报告中标注。"""
    model_path = SETTINGS.get("models", {}).get("embedding", "")
    if model_path and Path(model_path).exists():
        try:
            from transformers import AutoTokenizer
            tokenizer = AutoTokenizer.from_pretrained(str(model_path), local_files_only=True)
            return (
                lambda text: len(tokenizer.encode(text, add_special_tokens=False)),
                f"qwen_tokenizer:{model_path}",
            )
        except Exception as exc:  # pragma: no cover - 环境降级路径
            print(f"[warn] 无法加载 Qwen tokenizer，回退 BM25 分词计数: {exc}", file=sys.stderr)
    from local_rag.app.search import TokenizerSnapshot
    snapshot = TokenizerSnapshot()
    return (lambda text: len(snapshot.tokenize(text)), "bm25_jieba_tokens_fallback")


def percentile(sorted_values, p):
    if not sorted_values:
        return 0
    return sorted_values[int((len(sorted_values) - 1) * p)]


def length_stats(values):
    values = sorted(values)
    return {
        "min": values[0] if values else 0,
        "p50": percentile(values, 0.50),
        "p90": percentile(values, 0.90),
        "p95": percentile(values, 0.95),
        "max": values[-1] if values else 0,
        "avg": round(sum(values) / len(values), 2) if values else 0.0,
    }


def dedup_key(chunk):
    """复用检索阶段的去重键，保证审计与线上口径一致。"""
    return chunk_dedup_key(chunk)


def compact_chunk(chunk, file_name, reason):
    return {
        "id": chunk.get("id", ""),
        "file": file_name,
        "source": chunk.get("source", ""),
        "type": chunk.get("type", ""),
        "clause": chunk.get("clause", ""),
        "section": chunk.get("section", ""),
        "row": chunk.get("row"),
        "reason": reason,
        "text": chunk.get("text", ""),
    }


def summarize(chunks, token_count):
    chars = [len(c.get("text", "")) for c in chunks]
    tokens = [token_count(c.get("text", "")) for c in chunks]
    types = collections.Counter(c.get("type", "") for c in chunks)
    fp = collections.Counter(_text_fingerprint(c.get("text", "")) for c in chunks)
    dk = collections.Counter(dedup_key(c) for c in chunks)
    return {
        "chunks": len(chunks),
        "types": dict(types),
        "chars": length_stats(chars),
        "qwen_tokens": length_stats(tokens),
        "thresholds": {
            "chars_lt_20": sum(v < 20 for v in chars),
            "chars_lt_40": sum(v < 40 for v in chars),
            "tokens_gt_256": sum(v > 256 for v in tokens),
            "tokens_gt_384": sum(v > 384 for v in tokens),
            "tokens_gt_512": sum(v > 512 for v in tokens),
        },
        "duplicate_text_extra": sum(v - 1 for v in fp.values() if v > 1),
        "duplicate_text_groups": sum(1 for v in fp.values() if v > 1),
        "same_doc_clause_duplicate_extra": sum(v - 1 for v in dk.values() if v > 1),
        "same_doc_clause_duplicate_groups": sum(1 for v in dk.values() if v > 1),
    }


def collect_anomalies(chunks, file_by_sha, token_count):
    anomalies = collections.defaultdict(list)
    for c in chunks:
        text = c.get("text", "")
        body = CLAUSE_RE.sub("", text, count=1).strip() if c.get("type") == "clause" else ""
        file_name = c.get("file") or file_by_sha.get(c.get("sha256", ""), "")
        tokens = token_count(text)

        if not text.strip():
            anomalies["empty_text"].append(compact_chunk(c, file_name, "空文本"))
        if not c.get("clause"):
            anomalies["missing_clause"].append(compact_chunk(c, file_name, "缺少条款号"))
            if is_template_noise(c):
                anomalies["template_footer"].append(compact_chunk(c, file_name, "模板页脚/表头噪声"))
        if not c.get("section"):
            anomalies["missing_section"].append(compact_chunk(c, file_name, "缺少 section"))
        if c.get("type") == "table":
            if not c.get("row"):
                anomalies["table_missing_row"].append(compact_chunk(c, file_name, "表格切片缺少 row"))
            if len(text) <= 25:
                anomalies["short_table_row_le25"].append(compact_chunk(c, file_name, "短表格行<=25字"))
            if HEADER_FALLBACK_RE.search(text):
                anomalies["header_fallback_col1"].append(compact_chunk(c, file_name, "列1 表头回退"))
        if c.get("type") == "clause":
            if len(text) < 30:
                anomalies["short_clause_lt30"].append(compact_chunk(c, file_name, "短条款<30字"))
            if body and len(body) < 12:
                anomalies["shell_clause_lt12_body"].append(compact_chunk(c, file_name, "条款正文<12字"))
        if tokens > 256:
            anomalies["tokens_gt_256"].append(compact_chunk(c, file_name, f"Qwen tokens={tokens}"))
        if tokens > 384:
            anomalies["tokens_gt_384"].append(compact_chunk(c, file_name, f"Qwen tokens={tokens}"))
        if tokens > 512:
            anomalies["tokens_gt_512"].append(compact_chunk(c, file_name, f"Qwen tokens={tokens}"))

    # 同一逻辑文档 + 同一条款内重复：检索时应合并
    by_dedup = collections.defaultdict(list)
    for c in chunks:
        by_dedup[dedup_key(c)].append(c)
    for key, group in by_dedup.items():
        if len(group) > 1:
            anomalies["duplicate_same_doc_clause"].append({
                "source": key[0],
                "doc_id": key[1],
                "file": file_by_sha.get(key[1], group[0].get("file", "")),
                "clause": key[2],
                "text_sha256": key[3],
                "count": len(group),
                "ids": [g.get("id", "") for g in group],
                "text": group[0].get("text", ""),
            })

    # 同来源同正文但跨条款/跨 SOP：旧去重键会误合并，保留用于回归核对
    by_text = collections.defaultdict(list)
    for c in chunks:
        by_text[(c.get("source", ""), _text_fingerprint(c.get("text", "")))].append(c)
    for (source, _fp), group in by_text.items():
        contexts = {dedup_key(c) for c in group}
        if len(group) > 1 and len(contexts) > 1:
            anomalies["duplicate_cross_context"].append({
                "source": source,
                "count": len(group),
                "unique_contexts": len(contexts),
                "ids": [g.get("id", "") for g in group],
                "locations": [{
                    "id": g.get("id", ""),
                    "file": g.get("file") or file_by_sha.get(g.get("sha256", ""), ""),
                    "clause": g.get("clause", ""),
                    "row": g.get("row"),
                } for g in group],
                "text": group[0].get("text", ""),
            })

    return anomalies


def build_document_summary(chunks, file_by_sha, token_count):
    groups = collections.defaultdict(list)
    for c in chunks:
        file_name = c.get("file") or file_by_sha.get(c.get("sha256", ""), "")
        key = (c.get("source", ""), file_name or c.get("sha256", "?"))
        groups[key].append(c)
    docs = []
    for (source, file_name), items in sorted(groups.items()):
        tokens = [token_count(c.get("text", "")) for c in items]
        docs.append({
            "source": source,
            "file": file_name,
            "chunks": len(items),
            "types": dict(collections.Counter(c.get("type", "") for c in items)),
            "qwen_tokens": length_stats(tokens),
            "chars": length_stats([len(c.get("text", "")) for c in items]),
        })
    return docs


def write_markdown(report, output_path):
    lines = []
    scope = report["scope"]
    lines.append(f"# 切片审计报告（{scope}）")
    lines.append("")
    lines.append(f"- 生成时间：{report['generated_at']}")
    lines.append(f"- 数据文件：`{report['chunks_path']}`")
    lines.append(f"- 索引：index_id=`{report.get('index_id', '')}`，built_at=`{report.get('built_at', '')}`")
    lines.append(f"- Token 计数：`{report['tokenizer']}`")
    lines.append(f"- 审计切片数：{report['summary']['chunks']}")
    lines.append("")

    lines.append("## 1. 总览")
    lines.append("")
    lines.append("| 来源 | 切片 | 条款 | 表格 | 字符 P50/P90/max | Token P50/P90/max | <20字 | <40字 | >256tok | >384tok | >512tok | 同文档同条款重复 |")
    lines.append("|---|---:|---:|---:|---|---|---:|---:|---:|---:|---:|---:|")
    for source, s in report["by_source"].items():
        t = s["thresholds"]
        lines.append(
            f"| {source} | {s['chunks']} | {s['types'].get('clause', 0)} | {s['types'].get('table', 0)} | "
            f"{s['chars']['p50']}/{s['chars']['p90']}/{s['chars']['max']} | "
            f"{s['qwen_tokens']['p50']}/{s['qwen_tokens']['p90']}/{s['qwen_tokens']['max']} | "
            f"{t['chars_lt_20']} | {t['chars_lt_40']} | {t['tokens_gt_256']} | "
            f"{t['tokens_gt_384']} | {t['tokens_gt_512']} | "
            f"{s['same_doc_clause_duplicate_extra']} |"
        )
    lines.append("")

    lines.append("## 2. 异常清单（数量）")
    lines.append("")
    lines.append("| 类别 | 数量 | 说明 |")
    lines.append("|---|---:|---|")
    desc = {
        "template_footer": "模板页脚/表头噪声，应过滤",
        "missing_clause": "缺少条款号",
        "missing_section": "缺少 section",
        "header_fallback_col1": "表头回退为 列1：，表格解析异常",
        "short_table_row_le25": "单行表格切片 <=25 字",
        "short_clause_lt30": "条款切片 <30 字",
        "shell_clause_lt12_body": "条款正文 <12 字的空壳标题",
        "table_missing_row": "表格切片缺少 row",
        "tokens_gt_256": "超过 256 Qwen token",
        "tokens_gt_384": "超过 384 Qwen token",
        "tokens_gt_512": "超过 512 Qwen token",
        "empty_text": "空文本",
        "duplicate_same_doc_clause": "同一逻辑文档+同一条款内重复，检索可合并",
        "duplicate_cross_context": "同来源同正文但跨条款/跨 SOP，不可按旧键合并",
    }
    for name, items in report["anomalies"].items():
        lines.append(f"| {name} | {len(items)} | {desc.get(name, '')} |")
    lines.append("")

    lines.append("## 3. 文档分布")
    lines.append("")
    lines.append("| 来源 | 文件 | 切片 | 条款 | 表格 | Token P50/P90/max | 字符 P50/P90/max |")
    lines.append("|---|---|---:|---:|---:|---|---|")
    for d in report["documents"]:
        lines.append(
            f"| {d['source']} | {d['file']} | {d['chunks']} | "
            f"{d['types'].get('clause', 0)} | {d['types'].get('table', 0)} | "
            f"{d['qwen_tokens']['p50']}/{d['qwen_tokens']['p90']}/{d['qwen_tokens']['max']} | "
            f"{d['chars']['p50']}/{d['chars']['p90']}/{d['chars']['max']} |"
        )
    lines.append("")

    lines.append("## 4. 异常样本")
    lines.append("")
    sample_limit = 6
    detail_names = [
        "template_footer", "header_fallback_col1", "short_table_row_le25",
        "short_clause_lt30", "shell_clause_lt12_body", "missing_clause",
        "tokens_gt_384", "tokens_gt_512", "duplicate_same_doc_clause",
        "duplicate_cross_context",
    ]
    for name in detail_names:
        items = report["anomalies"].get(name, [])
        if not items:
            continue
        lines.append(f"### {name}（{len(items)}）")
        lines.append("")
        for item in items[:sample_limit]:
            if "ids" in item:
                desc_text = f"{item.get('file', '')} {item.get('clause', '')} ids={item['ids']}"
                snippet = item.get("text", "")
            else:
                desc_text = f"{item.get('id', '')} {item.get('file', '')} {item.get('clause', '')} row={item.get('row')}"
                snippet = item.get("text", "")
            snippet = snippet.replace("\n", " ")
            if len(snippet) > 180:
                snippet = snippet[:180] + "…"
            lines.append(f"- {desc_text}：{snippet}")
        if len(items) > sample_limit:
            lines.append(f"- …完整清单见 JSON 报告（共 {len(items)} 条）")
        lines.append("")

    output_path.write_text("\n".join(lines), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description="本地 RAG 切片审计")
    parser.add_argument("--source", default="BJ", help="审计来源代码，默认 BJ；配合 --all 审计全部")
    parser.add_argument("--all", action="store_true", help="审计全部来源")
    parser.add_argument("--out-dir", default=str(DATA_ROOT.parent / "reports"),
                        help="报告输出目录，默认本机 data.root 同级 reports/")
    parser.add_argument("--tag", default="", help="报告文件名标签，如 baseline")
    args = parser.parse_args()

    chunks_path = data_path("chunks", published=True)
    chunks = json.loads(chunks_path.read_text(encoding="utf-8"))
    meta = {}
    meta_path = data_path("index_meta", published=True)
    if meta_path.exists():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))

    all_chunks = chunks
    if args.all:
        selected = all_chunks
        scope = "ALL"
    else:
        selected = [c for c in all_chunks if c.get("source") == args.source]
        scope = args.source
    if not selected:
        raise SystemExit(f"没有找到来源 {scope} 的切片")

    file_by_sha = load_manifest_files()
    token_count, tokenizer_name = load_token_counter()

    by_source = {}
    for source in sorted({c.get("source", "") for c in selected}):
        subset = [c for c in selected if c.get("source") == source]
        by_source[source] = summarize(subset, token_count)

    report = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "scope": scope,
        "chunks_path": str(chunks_path),
        "index_id": meta.get("index_id", ""),
        "built_at": meta.get("built_at", ""),
        "tokenizer": tokenizer_name,
        "summary": summarize(selected, token_count),
        "by_source": by_source,
        "documents": build_document_summary(selected, file_by_sha, token_count),
        "anomalies": dict(collect_anomalies(selected, file_by_sha, token_count)),
    }

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    stem = "chunk_audit_" + (args.tag + "_" if args.tag else "") + stamp
    json_path = out_dir / f"{stem}.json"
    md_path = out_dir / f"{stem}.md"

    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    write_markdown(report, md_path)

    print(f"scope={scope} chunks={len(selected)} tokenizer={tokenizer_name}")
    for source, s in by_source.items():
        print(f"  {source}: chunks={s['chunks']} types={s['types']} "
              f"chars P50/P90/max={s['chars']['p50']}/{s['chars']['p90']}/{s['chars']['max']} "
              f"tokens P50/P90/max={s['qwen_tokens']['p50']}/{s['qwen_tokens']['p90']}/{s['qwen_tokens']['max']}")
        print(f"    <20chars={s['thresholds']['chars_lt_20']} <40chars={s['thresholds']['chars_lt_40']} "
              f">256tok={s['thresholds']['tokens_gt_256']} >384tok={s['thresholds']['tokens_gt_384']} "
              f">512tok={s['thresholds']['tokens_gt_512']} "
              f"same_doc_clause_dup_extra={s['same_doc_clause_duplicate_extra']}")
    print("anomalies:", {k: len(v) for k, v in report["anomalies"].items()})
    print("report_json:", json_path)
    print("report_md:", md_path)


if __name__ == "__main__":
    main()
