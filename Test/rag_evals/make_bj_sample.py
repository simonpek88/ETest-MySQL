# -*- coding: utf-8 -*-
"""从 questions 北京站全部题随机抽 30 道，导出 rag_eval 需要的 jsonl 评测集。

用法（项目根目录）：python Test/rag_evals/make_bj_sample.py
输出：Test/rag_evals/data/test_bj_sop_30_<时间戳>.jsonl
"""
import json
import random
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from app.db import session
from app.services.auto_audit import _build_eval_q
from commFunc import execute_sql

N = 30
conn, cur = session()
rows = execute_sql(
    cur,
    "SELECT ID, qType, Question, qOption, qAnswer, qAnalysis, chapterName, StationCN "
    "FROM questions WHERE StationCN=%s ORDER BY ID",
    ("北京站",),
)
print("TOTAL_BJ", len(rows))
random.seed()
sample = random.sample(rows, min(N, len(rows)))

out = []
for rid, qtype, question, qoption, qanswer, qanalysis, chapter, station in sample:
    q = _build_eval_q(rid, question, qoption, qanswer, qtype, qanalysis)
    out.append({
        "ID": rid,
        "qType": qtype,
        "Question": question,
        "options_display": q["options_display"],
        "standardAnswer": q["standardAnswer"],
        "qAnalysis": qanalysis or "",
        "chapterName": chapter or "",
        "station": station or "",
    })

out_dir = HERE / "data"
out_dir.mkdir(parents=True, exist_ok=True)
path = out_dir / ("test_bj_sop_30_" + time.strftime("%Y%m%d_%H%M%S") + ".jsonl")
path.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in out), encoding="utf-8")
print("WROTE", path)
print("TYPES", {t: sum(1 for x in out if x["qType"] == t) for t in set(x["qType"] for x in out)})
