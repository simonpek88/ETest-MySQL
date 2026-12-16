# -*- coding: utf-8 -*-
"""判题口径 v2：更贴近"证据是否进入召回"，只输出本次 Hit/MRR，不覆盖 v1 脚本。

相对 v1 的改动（均为通用规则，不针对单题打补丁）：
1. 同义词归一化：读取 config/synonyms.txt，判定前把同组词归一到组内主词，
   使"防护镜"与原文"防护眼镜"视为同一证据。
2. 否定式选择题（不属于/不包含/错误的是/不正确的是...）：不再要求"正确选项文本"
   出现在召回里（正确项恰恰是不属于原文的那项），改为判断"相关选项证据是否进入
   召回"——任一选项文本出现即视为相关依据可达。
3. 判断题：改用题干实词覆盖率为主（≥0.40）、qAnalysis 结论句 bigram 兜底，
   避免长解析稀释与公共单字造成的假阳性；题干与解析都不通时再判未命中。
4. 低证据题单列：Top8 与题干/解析重叠极低的题标记 low_evidence，供人工复核，
   不强行计入命中。
5. 选项文本包含增加"片段覆盖"兜底：选项与原文仅虚词/语序/表格字段（项目：…；
   控制要求：…）不同时，整串包含会误判；对归一化后长度≥8 的选项，若其二字片段
   在证据块中的覆盖率≥0.80 视为该选项有依据（对所有题统一生效，不针对单题）。

检索条件与 v1 完全一致：同一题库、Top8、同一 BJ 权重、同一线上服务。
"""
import json
import os
import re
import time
from pathlib import Path

import httpx
import jieba

HERE = Path(__file__).resolve().parent
REPORT_DIR = HERE / "results"
DEFAULT_CONFIG = Path(r"D:\Local_RAG\config\settings.yaml")
_config = os.environ.get("LOCAL_RAG_CONFIG", "").strip()
CONFIG_DIR = (Path(_config).expanduser() if _config else DEFAULT_CONFIG).resolve().parent
QUESTIONS = HERE / "data" / "test_bj_sop_30_20261216_203716.jsonl"
SYNONYMS_FILE = CONFIG_DIR / "synonyms.txt"
OUT_JSON = REPORT_DIR / "gte_latest_v2_eval.json"
OUT_MD = REPORT_DIR / "gte_latest_v2_eval.md"
URL = "http://127.0.0.1:8765/v1/search"
WEIGHTS = {"BJ": 1.0}
TOP_K = 8
KEYWORD_COVERAGE_THRESHOLD = 0.40
ANALYSIS_BIGRAM_THRESHOLD = 0.34
LOW_EVIDENCE_BIGRAM = 0.08
OPTION_BIGRAM_THRESHOLD = 0.80
OPTION_FUZZY_MIN_LEN = 8

JUDGE_STOPWORDS = {
    "以下", "关于", "属于", "的是", "是否", "正确", "错误", "说法", "表述", "判断",
    "可以", "能够", "必须", "要求", "规定", "问题", "措施", "情况", "进行", "存在",
    "没有", "安全", "相关", "一项", "这个", "一个", "以及", "或者", "并且",
}

NEGATIVE_RE = re.compile(
    r"不属于|不包含|不包括|不含|不是|错误的是|错误的|不正确的|不正确的是|"
    r"以下哪项.*(错误|不正确)|不能|不得|无需|不需要"
)


def load_synonym_map():
    """返回 {任一同义词: 组内主词}。"""
    mapping = {}
    if not SYNONYMS_FILE.exists():
        return mapping
    for line in SYNONYMS_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        words = [w.strip() for w in line.split(",") if w.strip()]
        if len(words) < 2:
            continue
        canonical = words[0]
        for w in words:
            mapping[w] = canonical
    return mapping


SYNONYM_MAP = load_synonym_map()


def norm(s):
    s = str(s or "").lower()
    s = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", s)
    for word, canonical in SYNONYM_MAP.items():
        if word in s:
            s = s.replace(word, canonical)
    return s


def bigrams(s):
    s = norm(s)
    return {s[i:i + 2] for i in range(len(s) - 1)} if len(s) >= 2 else {s} if s else set()


def option_map(q):
    result = {}
    for line in (q.get("options_display") or "").splitlines():
        m = re.match(r"^\s*([A-Z])\.\s*(.+)$", line.strip())
        if m:
            result[m.group(1)] = m.group(2).strip()
    return result


def conclusion_sentence(analysis):
    """取解析中的结论句，避免整段长文本稀释 bigram 重叠率。"""
    text = re.sub(r":[a-z]+\[|\]", "", str(analysis or ""))
    parts = re.split(r"[。！？；\n]", text)
    core = [p for p in parts if len(p.strip()) >= 6]
    return max(core, key=len) if core else text[:60]


def content_keywords(text):
    """抽取题干中的实词（长度≥2），去停用词，用于判断题证据覆盖判定。"""
    words = jieba.cut(str(text or ""))
    result = []
    for w in words:
        w = norm(w)
        if len(w) >= 2 and w not in JUDGE_STOPWORDS and w not in result:
            result.append(w)
    return result


def keyword_coverage(question, text):
    keys = content_keywords(question)
    if not keys:
        return 0.0
    ntext = norm(text)
    hit = sum(1 for k in keys if k in ntext)
    return hit / len(keys)


def is_negative(q):
    return bool(NEGATIVE_RE.search(q.get("Question", "")))


def overlap(a, b):
    ga, gb = bigrams(a), bigrams(b)
    if not ga or not gb:
        return 0.0
    return len(ga & gb) / len(ga)


def option_supported(term, ntext):
    """选项文本是否被证据块支持：先整串包含，再用二字片段覆盖率兜底。"""
    if not term:
        return False, 0.0
    if term in ntext:
        return True, 1.0
    if len(term) < OPTION_FUZZY_MIN_LEN:
        return False, 0.0
    cov = overlap(term, ntext)
    return cov >= OPTION_BIGRAM_THRESHOLD, cov


def judge(q, text):
    """返回 (hit: bool, note: str, low_evidence: bool)。"""
    qtype = q.get("qType", "")
    question = q.get("Question", "")
    analysis = q.get("qAnalysis", "")
    ans = str(q.get("standardAnswer", "")).strip()
    om = option_map(q)
    ntext = norm(text)

    if qtype == "填空题":
        terms = [norm(x) for x in re.split(r"[;；,，、]", ans) if norm(x)]
        hit = any(t and t in ntext for t in terms)
        return hit, "填空答案文本包含", overlap(question, text) < LOW_EVIDENCE_BIGRAM

    if qtype in ("单选题", "多选题"):
        if is_negative(q):
            # 否定式：正确项本就不属于原文；判断相关选项证据是否进入召回
            matched = [k for k, v in om.items() if norm(v) and norm(v) in ntext]
            hit = bool(matched)
            note = "否定式:相关选项命中=" + (",".join(matched) or "无")
            return hit, note, not matched
        letters = re.findall(r"[A-Z]", ans)
        terms = [norm(om[x]) for x in letters if x in om and norm(om[x])]
        best_cov = 0.0
        for t in terms:
            ok, cov = option_supported(t, ntext)
            best_cov = max(best_cov, cov)
            if ok:
                note = "正确选项文本包含" if cov >= 1.0 else f"正确选项片段覆盖={cov:.3f}"
                return True, note, overlap(question, text) < LOW_EVIDENCE_BIGRAM
        return False, f"正确选项文本包含(最高片段覆盖={best_cov:.3f})", \
            overlap(question, text) < LOW_EVIDENCE_BIGRAM

    if qtype == "判断题":
        coverage = keyword_coverage(question, text)
        a_overlap = overlap(conclusion_sentence(analysis), text)
        hit = coverage >= KEYWORD_COVERAGE_THRESHOLD or a_overlap >= ANALYSIS_BIGRAM_THRESHOLD
        note = f"题干关键词覆盖={coverage:.3f},解析结论bigram={a_overlap:.3f}"
        low = max(coverage, a_overlap) < LOW_EVIDENCE_BIGRAM
        return hit, note, low

    return False, "未知题型", False


def main():
    questions = [json.loads(line) for line in open(QUESTIONS, encoding="utf-8") if line.strip()]
    started = time.time()
    details = []
    with httpx.Client(trust_env=False, timeout=30) as client:
        for q in questions:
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
                h, note, low = judge(q, text)
                if h:
                    best = (h, note, low)
                    hit_rank = i
                    break
                if low and not best[1]:
                    best = (False, note, True)
            details.append({
                "ID": q["ID"], "qType": q["qType"],
                "Question": q["Question"], "standardAnswer": q["standardAnswer"],
                "negative": is_negative(q) if q["qType"] in ("单选题", "多选题") else False,
                "hit_rank": hit_rank, "judge_note": best[1], "low_evidence": best[2],
                "top1_evidence_id": results[0].get("evidence_id") if results else "",
                "top1_text_head": texts[0][:120] if texts else "",
            })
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
        "judge_version": "v2",
        "judge": ("synonym-normalized containment; negative-choice uses related-option evidence; "
                  "judgment uses keyword coverage>=0.40 or analysis-conclusion bigram>=0.34"),
        "synonyms_loaded": len(SYNONYM_MAP),
        "top_k": TOP_K,
        "weights": WEIGHTS,
        "elapsed_sec": round(elapsed, 1),
        "summary": summary,
        "low_evidence_ids": [r["ID"] for r in details if r["low_evidence"] and r["hit_rank"] == 0],
        "details": details,
    }
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    lines = [
        "# GTE 最新评测结果（判题口径 v2）",
        "",
        f"- 生成时间：{payload['generated_at']}",
        f"- 题库：`{QUESTIONS}`（30 题）",
        "- 检索：当前生产服务 GTE-Multilingual-Reranker-Base，Top8，BJ=1.0",
        f"- 判题：v2（同义词归一化 / 否定式选项证据 / 判断题题干 bigram）",
        f"- 同义词条目：{len(SYNONYM_MAP)}",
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
    lines += [
        "",
        f"- 低证据（需人工复核）：{payload['low_evidence_ids']}",
        f"- 评测耗时：{elapsed:.1f}s",
    ]
    with open(OUT_MD, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print("saved", OUT_MD)


if __name__ == "__main__":
    main()
