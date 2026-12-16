# -*- coding: utf-8 -*-
"""随机 50 道未审核题的 RAG 评测（规则判题，同 MCP rag_eval），只输出本次 Hit/MRR。

复用项目内 judge.py 的判题逻辑，检索 Top8 / BJ=1.0 / 当前生产服务。
"""
import json
import os
import sys
import time
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
REPORTS = HERE / "results"
REPORTS.mkdir(parents=True, exist_ok=True)
TAG = sys.argv[1] if len(sys.argv) > 1 else "unapproved_50"
QUESTIONS = Path(sys.argv[2]) if len(sys.argv) > 2 else (HERE / "data"
    / "test_bj_sop_30_20261216_203716.jsonl")
URL = "http://127.0.0.1:8765/v1/search"
WEIGHTS = {"BJ": 1.0}
TOP_K = 8

import judge as judge_mod

questions = [json.loads(line) for line in open(QUESTIONS, encoding="utf-8") if line.strip()]
print(f"questions={len(questions)}", flush=True)

started = time.time()
details = []
with httpx.Client(trust_env=False, timeout=30) as client:
    for idx, q in enumerate(questions, 1):
        r = client.post(URL, json={
            "question": q["Question"], "top_k": TOP_K,
            "source": "", "mode": "", "weights": WEIGHTS,
        })
        r.raise_for_status()
        results = r.json().get("results", [])
        texts = [it.get("text", "") for it in results]
        best = (False, "", False)
        hit_rank = 0
        for i, text in enumerate(texts, 1):
            h, note, low = judge_mod.judge(q, text)
            if h:
                best = (h, note, low)
                hit_rank = i
                break
            if low and not best[1]:
                best = (False, note, True)
        details.append({
            "ID": q["ID"], "qType": q["qType"], "Question": q["Question"],
            "standardAnswer": q["standardAnswer"], "hit_rank": hit_rank,
            "judge_note": best[1], "low_evidence": best[2],
        })
        if idx % 10 == 0:
            print(f"  {idx}/{len(questions)} elapsed={time.time()-started:.0f}s", flush=True)

elapsed = time.time() - started


def summarize(rows):
    if not rows:
        return {"total": 0, "hit": 0, "hit_rate": 0.0, "mrr": 0.0}
    hits = sum(1 for r in rows if r["hit_rank"] > 0)
    mrr = sum(1.0 / r["hit_rank"] for r in rows if r["hit_rank"] > 0) / len(rows)
    return {"total": len(rows), "hit": hits, "hit_rate": hits / len(rows), "mrr": mrr}


summary = {"all": summarize(details)}
for qtype in ["单选题", "多选题", "判断题", "填空题"]:
    rows = [r for r in details if r["qType"] == qtype]
    if rows:
        summary[qtype] = summarize(rows)

payload = {
    "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    "questions": str(QUESTIONS),
    "judge": "evidence_rule",
    "top_k": TOP_K, "weights": WEIGHTS,
    "elapsed_sec": round(elapsed, 1),
    "summary": summary,
    "low_evidence_ids": [r["ID"] for r in details if r["low_evidence"] and r["hit_rank"] == 0],
    "details": details,
}
ts = time.strftime("%Y%m%d_%H%M%S")
jpath = REPORTS / f"eval_{TAG}_{ts}.json"
mpath = REPORTS / f"eval_{TAG}_{ts}.md"
jpath.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

lines = [
    f"# RAG 评测（TAG={TAG}，规则判题）",
    "",
    f"- 生成时间：{payload['generated_at']}",
    f"- 题库：`{QUESTIONS.name}`（{len(questions)} 题）",
    "- 检索：当前生产服务，Top8，BJ=1.0",
    "- 判题：证据匹配规则（同义词归一化 / 否定式选项证据 / 判断题实词覆盖）",
    "- 只报本次最新结果，不做对比",
    "",
    "## Hit / MRR",
    "",
    "| 范围 | 题数 | Hit@8 | MRR@8 |",
    "|---|---:|---:|---:|",
]
for key, s in summary.items():
    label = "全部" if key == "all" else key
    lines.append(f"| {label} | {s['total']} | {s['hit']}（{s['hit_rate']*100:.1f}%） | {s['mrr']:.3f} |")
lines += ["", f"- 低证据（需人工复核）：{payload['low_evidence_ids']}", f"- 耗时：{elapsed:.1f}s"]
mpath.write_text("\n".join(lines) + "\n", encoding="utf-8")

print("DONE", json.dumps(summary, ensure_ascii=False), flush=True)
print("saved", mpath.name, flush=True)
