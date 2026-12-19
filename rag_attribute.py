# -*- coding: utf-8 -*-
"""检索评测的错例归因：把"未命中"拆成几类，指出该修哪一环。

与生成式问答的归因不同，本项目评测的是**检索**（规则判题，不调用大模型），
所以没有 model_answer，也不判定 generation_error。这里只回答一个问题：
"这条题没命中，是知识库没覆盖、解析没抽出来、证据不集中，还是判题口径对不上？"

输入就是 rag_eval 的 details 行 + 该题召回的 TopN（只读，不额外检索）。
六类（生成层那一类不适用，故不用）：
  no_answer_in_kb      TopN 与题干/答案都几乎不沾边 → 补资料或剔除该题
  answer_not_extracted 题干相关但正确选项文本不在召回里 → 查切片是否漏了那段
  context_incomplete   正确选项只在低名次/片段覆盖不足 → 证据分散，考虑相邻块合并
  low_score_only       有相关词但整体分数低 → 阈值/排序问题，不是知识缺失
  wording_variant      判题没认出口径差异（否定式/同义/片段）→ 判题规则问题
  q_a_mismatch         答案文本在召回里却和题干对不上 → 疑似题库答案挂错题

刻意保守：wording_variant / q_a_mismatch 只作提示，必须人工复核。
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import Any, Dict, List, Sequence, Tuple

# 归因阈值（按本项目 Top8 分数分布定，可按需调）
LOW_SCORE = 0.30          # 最高分低于此值，认为召回整体很弱
TOPIC_COV_LOW = 0.15      # 题干实词覆盖率低于此值，认为题干没被召回支持
ANSWER_COV_PARTIAL = 0.30  # 正确选项片段覆盖低于此值，认为答案内容没进来
ANSWER_COV_FULL = 0.80

ADVICE = {
    "no_answer_in_kb": "知识库覆盖不到：补资料，或把这批题从 KB 问答里剔除。继续提 MRR 没有意义。",
    "answer_not_extracted": "题干相关但答案不在召回里：查该段是否被切片漏掉或没解析进文本层。",
    "context_incomplete": "答案可能跨块或被截断：考虑相邻块合并、放大上下文预算。",
    "low_score_only": "有相关线索但排名/分数偏低：查排序与阈值，不是知识缺失。",
    "wording_variant": "判题口径问题（同义/否定式/片段）：改评判规则，别直接当检索失败。",
    "q_a_mismatch": "答案文本在库里却与题干对不上：先查题库导入错行、答案挂错题目。",
}


def _answer_terms(q: Dict[str, Any], judge) -> Tuple[List[str], bool]:
    """返回 (考点文本列表, 是否否定式选择题)。

    选择题取正确选项文本（否定式取全部选项，因为正确项是"不属于原文"的那个）；
    填空题取答案文本；判断题取解析结论句。归一化用判题脚本的口径（含同义词）。
    """
    qtype = q.get("qType", "")
    ans = str(q.get("standardAnswer", "")).strip()
    om = judge.option_map(q)

    if qtype in ("单选题", "多选题"):
        negative = judge.is_negative(q)
        if negative:
            terms = [judge.norm(v) for v in om.values() if judge.norm(v)]
        else:
            letters = re.findall(r"[A-Z]", ans)
            terms = [judge.norm(om[x]) for x in letters if x in om and judge.norm(om[x])]
        return terms, negative

    if qtype == "填空题":
        return [judge.norm(x) for x in re.split(r"[;；,，、]", ans) if judge.norm(x)], False

    if qtype == "判断题":
        concl = judge.norm(judge.conclusion_sentence(q.get("qAnalysis", "")))
        return ([concl] if concl else []), False

    return [], False


def attribute_one(q: Dict[str, Any], results: Sequence[Dict[str, Any]], judge,
                  hit_rank: int = 0) -> Dict[str, Any]:
    """对单题做只读归因。results 为已召回的 TopN，不触发任何检索或模型调用。"""
    question = q.get("Question", "")
    terms, negative = _answer_terms(q, judge)

    topic_cov, ans_cov, max_score = 0.0, 0.0, 0.0
    ans_evidence_id = ""
    for item in results:
        text = item.get("text", "")
        ntext = judge.norm(text)
        try:
            max_score = max(max_score, float(item.get("score") or 0))
        except (TypeError, ValueError):
            pass
        topic_cov = max(topic_cov, judge.keyword_coverage(question, text))
        for term in terms:
            if not term:
                continue
            if term in ntext:
                cov = 1.0
            elif len(term) >= getattr(judge, "OPTION_FUZZY_MIN_LEN", 8):
                cov = judge.overlap(term, ntext)
            else:
                cov = 0.0
            if cov > ans_cov:
                ans_cov, ans_evidence_id = cov, item.get("evidence_id", "")

    metrics = {
        "max_score": round(max_score, 3),
        "topic_cov": round(topic_cov, 3),
        "answer_cov": round(ans_cov, 3),
        "answer_evidence_id": ans_evidence_id if ans_cov > 0 else "",
    }

    if not terms and not negative:
        label = "no_answer_in_kb" if topic_cov < TOPIC_COV_LOW else "wording_variant"
    elif ans_cov >= ANSWER_COV_FULL:
        # 答案文本已在召回里：未命中多半是判题口径或题库错位
        label = "wording_variant" if topic_cov >= TOPIC_COV_LOW else "q_a_mismatch"
    elif ans_cov >= ANSWER_COV_PARTIAL:
        label = "context_incomplete"
    elif topic_cov < TOPIC_COV_LOW:
        label = "no_answer_in_kb"
    elif max_score < LOW_SCORE:
        label = "low_score_only"
    else:
        label = "answer_not_extracted"

    return {
        "ID": q.get("ID"),
        "label": label,
        "qType": q.get("qType", ""),
        "Question": question,
        "standardAnswer": str(q.get("standardAnswer", "")).strip(),
        "hit_rank": hit_rank,
        **metrics,
    }


def build_attribution(cases: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """汇总归因结果：分布 + 待人工复核清单。只输出本次，不做历史对比。"""
    cnt = Counter(r["label"] for r in cases)
    total = len(cases)

    by_label: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in cases:
        by_label[r["label"]].append(r)

    distribution = [
        {
            "label": label,
            "count": n,
            "pct": f"{n / total:.1%}" if total else "0.0%",
            "advice": ADVICE.get(label, ""),
        }
        for label, n in cnt.most_common()
    ]

    review: Dict[str, List[Dict[str, Any]]] = {}
    for label in ("wording_variant", "q_a_mismatch", "context_incomplete"):
        if not by_label.get(label):
            continue
        review[label] = [
            {
                "ID": r["ID"],
                "Question": r["Question"][:40],
                "standardAnswer": r["standardAnswer"][:40],
                "answer_cov": r["answer_cov"],
                "answer_evidence_id": r["answer_evidence_id"],
            }
            for r in by_label[label][:20]
        ]

    top_label, top_n = (cnt.most_common(1)[0] if cnt else ("", 0))
    conclusion = ""
    if top_label:
        conclusion = (
            f"未命中题里占比最高的是 {top_label}（{top_n}/{total}，{top_n / total:.0%}）。"
            f"→ {ADVICE.get(top_label, '')}"
        )

    return {
        "total": total,
        "distribution": distribution,
        "review": review,
        "conclusion": conclusion,
        "note": "只读归因，不额外检索、不调用大模型；wording_variant / q_a_mismatch 需人工复核。",
    }
