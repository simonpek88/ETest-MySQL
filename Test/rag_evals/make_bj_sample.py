# -*- coding: utf-8 -*-
"""从 questions 指定站室随机抽题，导出 rag_eval 需要的 jsonl 评测集。

用法（项目根目录）：
    python Test/rag_evals/make_bj_sample.py 北京站 30
    python Test/rag_evals/make_bj_sample.py 总控室 30
参数：
    站室名  必填，可选：北京站/天津站/总控室/武清站
    题数    可选，默认 30
输出：Test/rag_evals/data/test_<站室>_<题数>.jsonl（固定文件名，覆盖更新）
末尾同时打印该站室评测应传给 rag_eval 的 weights。
"""
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from app.db import session
from app.services.auto_audit import _build_eval_q
from commFunc import execute_sql

# 站室 -> 本地 RAG 来源代码（评测时 weights 用）
STATION_SOURCES = {
    "北京站": "BJ",
    "天津站": "TJ",
    "武清站": "WQ",
    "总控室": "ZKS",
}


def main():
    if len(sys.argv) < 2:
        print("用法: python Test/rag_evals/make_bj_sample.py <站室名> [题数]")
        print("可选站室:", "/".join(STATION_SOURCES))
        sys.exit(1)
    station = sys.argv[1]
    if station not in STATION_SOURCES:
        print(f"未知站室: {station}，可选: {'/'.join(STATION_SOURCES)}")
        sys.exit(1)
    try:
        n = int(sys.argv[2]) if len(sys.argv) > 2 else 30
    except ValueError:
        print("题数必须是整数")
        sys.exit(1)
    if n < 1:
        print("题数必须 >= 1")
        sys.exit(1)

    conn, cur = session()
    rows = execute_sql(
        cur,
        "SELECT ID, qType, Question, qOption, qAnswer, qAnalysis, chapterName, StationCN "
        "FROM questions WHERE StationCN=%s ORDER BY ID",
        (station,),
    )
    print("TOTAL", station, len(rows))
    if not rows:
        print("该站室无题目，未生成评测集")
        sys.exit(1)
    actual = min(n, len(rows))
    random.seed()
    sample = random.sample(rows, actual)

    out = []
    for rid, qtype, question, qoption, qanswer, qanalysis, chapter, st in sample:
        q = _build_eval_q(rid, question, qoption, qanswer, qtype, qanalysis)
        out.append({
            "ID": rid,
            "qType": qtype,
            "Question": question,
            "options_display": q["options_display"],
            "standardAnswer": q["standardAnswer"],
            "qAnalysis": qanalysis or "",
            "chapterName": chapter or "",
            "station": st or "",
        })

    out_dir = HERE / "data"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"test_{station}_{actual}.jsonl"
    path.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in out), encoding="utf-8")
    print("WROTE", path)
    print("TYPES", {t: sum(1 for x in out if x["qType"] == t) for t in set(x["qType"] for x in out)})
    print("WEIGHTS_FOR_RAG_EVAL", json.dumps({STATION_SOURCES[station]: 1.0}, ensure_ascii=False))


if __name__ == "__main__":
    main()
