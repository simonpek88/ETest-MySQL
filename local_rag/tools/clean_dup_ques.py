# -*- coding: utf-8 -*-
"""疑似重复题清理（交互式，按 ID 确认删除）。

先用题干相似度 + 答案比对列出高置信重复，人工核对后输入要删的题目 ID，
脚本再次展示待删题目详情并确认，才执行删除。删除流程与题库管理页一致：
删 questions 行 + clearModifyQues 清理错题集/关注题集/学习记录。

用法（项目根）：
  python -m local_rag.tools.clean_dup_ques 北京站 --dry-run   # 只列出，不删除
  python -m local_rag.tools.clean_dup_ques 北京站              # 交互式确认删除

注意：删除不可逆，脚本不做自动备份；执行前请自行备份数据库。
"""
import argparse
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# CLI 下 clearModifyQues 走 app.db.session()，会打 Streamlit 无上下文警告；屏蔽掉
import logging

import numpy as np

logging.getLogger("streamlit.runtime.scriptrunner_utils.script_run_context").setLevel(logging.ERROR)
logging.getLogger("streamlit.runtime.state.session_state_proxy").setLevel(logging.ERROR)

from commModules import clearModifyQues
from local_rag.app.models import get_models
from mysql_pool import get_connection


def load_questions(station):
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT ID, Question, qType, qOption, qAnswer, chapterName FROM questions "
            "WHERE StationCN = %s ORDER BY chapterName, ID",
            (station,),
        )
        return cur.fetchall()
    finally:
        conn.close()


def normalize_text(text):
    value = re.sub(r"\s+", "", str(text or ""))
    return re.sub(r"[，。、；：？！,.;:?!（）()\[\]【】「」]", "", value).lower()


def answer_text(qtype, qoption, qanswer):
    """把答案映射成可比对文本：选项下标 -> 选项内容；判断题 -> 正确/错误。"""
    qtype = str(qtype or "")
    ans = str(qanswer if qanswer is not None else "").strip()
    if qtype == "判断题":
        return "正确" if ans == "1" else ("错误" if ans == "0" else ans)
    if qtype in ("单选题", "多选题"):
        options = [o.strip() for o in str(qoption or "").split(";")]
        parts = []
        for index in ans.split(";"):
            index = index.strip()
            if not index:
                continue
            if index.isdigit() and int(index) < len(options):
                parts.append(normalize_text(options[int(index)]))
            else:
                parts.append(normalize_text(index))
        return "|".join(sorted(parts))
    return normalize_text(ans)


def find_pairs(station, threshold, judge_threshold):
    rows = load_questions(station)
    print(f"{station}: {len(rows)} 题", flush=True)
    groups = {}
    for qid, question, qtype, qoption, qanswer, chapter in rows:
        key = (chapter or "(无章节)", qtype)
        groups.setdefault(key, []).append({
            "id": qid, "q": question, "type": qtype,
            "option": qoption, "answer": qanswer,
            "ans": answer_text(qtype, qoption, qanswer),
        })

    models = get_models()
    t0 = time.perf_counter()
    pairs = []
    for (chapter, qtype), items in groups.items():
        if len(items) < 2:
            continue
        vecs = np.asarray(models.encode_documents([q["q"] for q in items], batch_size=32),
                          dtype=np.float32)
        sim = vecs @ vecs.T
        limit = judge_threshold if qtype == "判断题" else threshold
        for i in range(len(items)):
            for j in range(i + 1, len(items)):
                score = float(sim[i, j])
                if score < limit:
                    continue
                a, b = items[i], items[j]
                if a["ans"] and a["ans"] == b["ans"]:
                    pairs.append({"score": score, "chapter": chapter, "a": a, "b": b})
    print(f"高置信重复 {len(pairs)} 对，检测耗时 {time.perf_counter() - t0:.1f}s\n", flush=True)
    pairs.sort(key=lambda p: (-p["score"], p["chapter"]))
    return pairs


def show_pair(idx, total, p):
    a, b = p["a"], p["b"]
    print(f"\n[{idx}/{total}] 相似度 {p['score']:.3f} | {p['chapter']} | {a['type']}")
    print(f"    A #{a['id']}: {a['q']}")
    print(f"       答案={a['ans']}")
    print(f"    B #{b['id']}: {b['q']}")
    print(f"       答案={b['ans']}")


def delete_ids(ids, items):
    conn = get_connection()
    try:
        cur = conn.cursor()
        for qid in ids:
            item = items[qid]
            cur.execute("DELETE FROM questions WHERE ID = %s", (qid,))
            conn.commit()
            clearModifyQues(qid, "questions",
                            (item["q"], item["option"], item["answer"], item["type"]))
            print(f"已删除 #{qid}: {item['q']}", flush=True)
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("station", help="站室中文名，如 北京站")
    parser.add_argument("--threshold", type=float, default=0.85,
                        help="非判断题题干相似度阈值（默认 0.85）")
    parser.add_argument("--judge-threshold", type=float, default=0.95,
                        help="判断题阈值（默认 0.95）")
    parser.add_argument("--dry-run", action="store_true", help="只列出，不删除")
    args = parser.parse_args()

    pairs = find_pairs(args.station, args.threshold, args.judge_threshold)
    if not pairs:
        print("没有疑似重复题。")
        return
    if args.dry_run:
        for idx, p in enumerate(pairs, 1):
            show_pair(idx, len(pairs), p)
        print("\n--dry-run：不执行删除。")
        return

    print("每对输入要删除的一方：A / B / 回车跳过 / q 提前结束。")
    items, ids = {}, []
    for idx, p in enumerate(pairs, 1):
        show_pair(idx, len(pairs), p)
        choice = input("删除 A 还是 B？[A/B/回车跳过/q]: ").strip().lower()
        if choice == "q":
            print("提前结束。")
            break
        if choice not in ("a", "b"):
            continue
        item = p[choice]
        ids.append(item["id"])
        items[item["id"]] = item
        print(f"  标记删除 #{item['id']}")

    if not ids:
        print("未标记任何题目，不删除。")
        return

    print("\n即将删除以下题目：")
    for qid in ids:
        print(f"  #{qid}: {items[qid]['q']}")
    confirm = input(f"确认删除这 {len(ids)} 条？输入 yes 执行: ").strip().lower()
    if confirm != "yes":
        print("已取消，未删除。")
        return
    delete_ids(ids, items)
    print(f"完成，删除 {len(ids)} 条。")


if __name__ == "__main__":
    main()
