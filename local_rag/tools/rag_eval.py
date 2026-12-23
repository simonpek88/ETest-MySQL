# -*- coding: utf-8 -*-
"""RAG 命中率批量评测 CLI（站室通用）。

用法（项目根目录执行）：
    python local_rag/tools/rag_eval.py --test 北京站SOP 50
    python local_rag/tools/rag_eval.py --test 天津站 30 --seed 42 --top-k 8

`--test` 第一个参数是站室名，`SOP` 后缀可省略；第二个参数是随机抽题数。
脚本复用 rag_test_mcp.rag_eval（与 MCP 工具同一套检索/判题/权重逻辑），
避免 IDE 的 MCP 工具长任务超时，结果输出到 stdout 并落盘到 Test/rag_evals/results/。
"""
import argparse
import json
import logging
import random
import re
import sys
import time
from pathlib import Path

# 屏蔽 HTTP 请求明细、jieba 分词日志和 Streamlit 无运行时告警；ERROR 仍会显示
logging.disable(logging.WARNING)

def find_project_root(start):
    """从脚本所在目录向上找项目根，避免脚本移动后 parents 层级写死。"""
    for parent in (start, *start.parents):
        if (parent / "rag_test_mcp.py").is_file() and (parent / "etest.py").is_file():
            return parent
    raise SystemExit(f"找不到项目根目录（从 {start} 向上查找）")


PROJECT_ROOT = find_project_root(Path(__file__).resolve().parent)
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import rag_test_mcp
from app.db import session
from app.services.auto_audit import _build_eval_q
from app.ui.rag_settings import get_practice_weights
from commFunc import execute_sql

DATA_DIR = PROJECT_ROOT / "Test" / "rag_evals" / "data"
RESULTS_DIR = PROJECT_ROOT / "Test" / "rag_evals" / "results"
QUESTION_TYPES = ("单选题", "多选题", "判断题", "填空题")


def parse_station(raw):
    """去掉可选的 SOP 后缀，返回站室名。"""
    return re.sub(r"[\s_\-]*sop$", "", raw.strip(), flags=re.I).strip()


def list_stations():
    _, cur = session()
    rows = execute_sql(
        cur,
        "SELECT DISTINCT StationCN FROM questions "
        "WHERE StationCN IS NOT NULL AND StationCN <> '' ORDER BY StationCN",
    )
    return [str(row[0]) for row in rows or []]


def sample_questions(station, count, seed):
    """从指定站室题库随机抽题，生成 rag_eval 用的 jsonl。"""
    _, cur = session()
    rows = execute_sql(
        cur,
        "SELECT ID, qType, Question, qOption, qAnswer, qAnalysis, chapterName, StationCN "
        "FROM questions WHERE StationCN = %s ORDER BY ID",
        (station,),
    )
    if not rows:
        raise SystemExit(f"题库中没有站室 [{station}] 的题目。可选站室：{'、'.join(list_stations())}")
    actual = min(count, len(rows))
    if actual < count:
        print(f"提示：{station} 只有 {len(rows)} 道题，本次抽取 {actual} 道。")

    rng = random.Random(seed)
    sample = rng.sample(rows, actual)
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

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    path = DATA_DIR / f"test_{station}_{actual}.jsonl"
    path.write_text("\n".join(json.dumps(item, ensure_ascii=False) for item in out), encoding="utf-8")
    return path, actual


def check_rag_service():
    try:
        status = json.loads(rag_test_mcp.rag_status())
    except Exception as exc:
        raise SystemExit(f"检查本地知识库服务失败：{exc}") from exc
    if status.get("health", {}).get("status") != "ok":
        raise SystemExit("本地知识库服务不可用，请先启动服务后再评测。")


def main():
    parser = argparse.ArgumentParser(description="RAG 命中率批量评测（站室通用）")
    parser.add_argument("--test", nargs=2, metavar=("站室", "题数"), required=True,
                        help='例如：--test 北京站SOP 50（SOP 后缀可省略）')
    parser.add_argument("--seed", type=int, default=None, help="随机种子，便于复现同一批题")
    parser.add_argument("--questions-file", default="",
                        help="已有评测集 jsonl 路径；指定后不重新抽题，用于同批次复测")
    parser.add_argument("--top-k", type=int, default=8, help="召回条数，默认 8")
    parser.add_argument("--no-option-recall", action="store_true", help="关闭选择题选项级补充检索")
    args = parser.parse_args()

    station = parse_station(args.test[0])
    try:
        count = int(args.test[1])
    except ValueError:
        raise SystemExit("题数必须是整数") from None
    if count < 1 or args.top_k < 1:
        raise SystemExit("题数和 --top-k 都必须 >= 1")

    stations = list_stations()
    if station not in stations:
        raise SystemExit(f"未知站室 [{station}]。可选站室：{'、'.join(stations)}")

    if args.questions_file:
        path = Path(args.questions_file)
        if not path.is_absolute():
            path = (PROJECT_ROOT / path).resolve()
        if not path.is_file():
            raise SystemExit(f"评测集文件不存在：{path}")
        actual = sum(1 for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip())
        if actual < 1:
            raise SystemExit(f"评测集文件为空：{path}")
        print(f"站室：{station}  复用评测集：{path.name}（{actual} 题，不重新抽题）")
    else:
        path, actual = sample_questions(station, count, args.seed)
        print(f"站室：{station}  抽题：{actual}  样本：{path.name}  seed：{args.seed}")
    check_rag_service()

    weights = get_practice_weights(station)
    print(f"开始评测（top_k={args.top_k}，权重与练习解析一致），预计需要数分钟……", flush=True)
    raw = rag_test_mcp.rag_eval(
        questions_path=str(path), top_k=args.top_k, weights=weights, offset=0, limit=0,
        option_recall=not args.no_option_recall,
    )
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError):
        raise SystemExit(f"评测失败：{raw}") from None
    if not isinstance(payload, dict) or "summary" not in payload:
        raise SystemExit(f"评测失败：{raw}")

    summary = payload["summary"]
    all_sum = summary["all"]
    total, hit = all_sum["total"], all_sum["hit"]
    print(f"\nHit@{args.top_k}：{hit}/{total}（{all_sum['hit_rate'] * 100:.1f}%）"
          f"   MRR@{args.top_k}：{all_sum['mrr']:.3f}")
    for qtype in QUESTION_TYPES:
        item = summary.get(qtype)
        if item:
            print(f"  {qtype}：{item['hit']}/{item['total']}（{item['hit_rate'] * 100:.1f}%）"
                  f"  MRR={item['mrr']:.3f}")
    print(f"未命中题 ID：{payload['missed_ids']}")

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    tag = f"eval_{station}_sop{actual}_{stamp}"
    out_path = RESULTS_DIR / f"{tag}.json"
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"逐题明细：{out_path}")


if __name__ == "__main__":
    main()
