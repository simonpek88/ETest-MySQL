# -*- coding: utf-8 -*-
"""未审核题高置信自动审核。

判题口径复用项目内规则判题脚本（Test/rag_evals/judge.py），
检索走本地 RAG 服务 HTTP；不在本项目复制判题逻辑。

判据：
- 命中位于 Top2（hit_rank <= 2）
- 判断题额外要求题干实词覆盖率 >= 0.5

通过者：auditStatus='已审核'、qAnalysis=''、manualVerified 保持 0（自动放行标记）。
"""
import importlib.util
import re
import sys
from pathlib import Path

import httpx

PROJECT_ROOT = Path(__file__).resolve().parents[2]
JUDGE_SCRIPT = PROJECT_ROOT / "Test" / "rag_evals" / "judge.py"
RAG_URL = "http://127.0.0.1:8765/v1/search"
TIMEOUT = 30.0
HIT_RANK_MAX = 2
JUDGE_KW_COVER_MIN = 0.50
TOP_K = 8

_judge_mod = None


def _get_judge_module():
    """加载项目内规则判题脚本，单例缓存。"""
    global _judge_mod
    if _judge_mod is None:
        if not JUDGE_SCRIPT.exists():
            raise FileNotFoundError(f"判题脚本不存在: {JUDGE_SCRIPT}")
        spec = importlib.util.spec_from_file_location("_etest_auto_audit_judge", str(JUDGE_SCRIPT))
        if spec is None or spec.loader is None:
            raise ImportError(f"无法加载判题脚本: {JUDGE_SCRIPT}")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        _judge_mod = mod
    return _judge_mod


def judge_rag_hit(q, references):
    """用规则判题判断本次 RAG 引用里是否有支持题目的证据。

    返回 (hit, hit_rank)：没有引用或没有一条判中时 hit=False、rank=0。
    """
    if not references:
        return False, 0
    judge_mod = _get_judge_module()
    for rank, item in enumerate(references, 1):
        hit, _note, _low = judge_mod.judge(q, item.get("text", ""))
        if hit:
            return True, rank
    return False, 0


def _search(question, weights):
    resp = httpx.post(
        RAG_URL,
        json={"question": question, "top_k": TOP_K, "source": "", "mode": "",
              "weights": weights},
        timeout=TIMEOUT, trust_env=False,
    )
    resp.raise_for_status()
    return resp.json().get("results", [])


def _build_eval_q(rid, question, qoption, qanswer, qtype, qanalysis):
    """统一构造判题脚本所需题格式（题库与规章题库共用）。

    qAnswer：单选/多选 0-based 下标（多选分号分隔）、判断 1=正确/0=错误、填空文本。
    """
    ans = str(qanswer)
    if qtype in ("单选题", "多选题"):
        display = "\n".join(
            f"{chr(65 + i)}. {opt.strip()}"
            for i, opt in enumerate((qoption or "").split(";")) if opt.strip()
        )
        parts = [p.strip() for p in ans.split(";") if p.strip() != ""]
        standard = ";".join(chr(65 + int(p)) for p in parts)
    elif qtype == "判断题":
        display = "A. 正确\nB. 错误"
        standard = "正确" if ans == "1" else "错误"
    else:
        display, standard = "", ans
    return {
        "ID": rid, "qType": qtype, "Question": question,
        "options_display": display, "standardAnswer": standard,
        "qAnalysis": qanalysis or "",
    }


def _to_eval_q(row):
    """questions 表行 -> 判题格式。row: (ID, Question, qOption, qAnswer, qType, qAnalysis)。"""
    return _build_eval_q(*row[:6])


def _reg_to_eval_q(row):
    """reg_questions 表行 -> 判题格式。

    row: (ID, regID, pointID, question, qOption, qAnswer, qType, qAnalysis,
          sourceModel, createTime, qContext, chunkNo)
    """
    return _build_eval_q(row[0], row[3], row[4], row[5], row[6], row[7])


def high_confidence(q, results):
    """返回 (是否高置信, 命中排名, 说明)。

    多选题：除规则命中外，还要求 Top 结果里"全部正确选项"都被证据支持，
    避免只命中部分选项就放行（多选答案通常需要多项完整证据）。
    """
    mod = _get_judge_module()
    is_multi = q["qType"] == "多选题"
    for rank, item in enumerate(results, 1):
        if rank > HIT_RANK_MAX:
            break
        text = item.get("text", "")
        hit, note, _ = mod.judge(q, text)
        if not hit:
            continue
        if q["qType"] == "判断题":
            cov = mod.keyword_coverage(q["Question"], text)
            if cov < JUDGE_KW_COVER_MIN:
                continue
            return True, rank, f"{note}; 覆盖率={cov:.3f}"
        if is_multi:
            full, covNote = _multi_option_full(q, mod, results)
            if not full:
                return False, 0, f"多选题选项证据不完整：{covNote}"
            return True, rank, f"{note}; {covNote}"
        return True, rank, note
    return False, 0, "Top2 内无高置信命中"


def _multi_option_full(q, mod, results):
    """多选题全部正确选项是否在 Top 结果中被支持，返回 (full, 覆盖说明)。"""
    ans = str(q.get("standardAnswer", "")).strip()
    letters = sorted(set(re.findall(r"[A-Z]", ans)))
    om = mod.option_map(q)
    terms = [(x, mod.norm(om.get(x, ""))) for x in letters if om.get(x)]
    if not terms:
        return False, "没有可校验的正确选项文本"
    norm_texts = [mod.norm(item.get("text", "")) for item in results]
    covered = set()
    for letter, term in terms:
        for ntext in norm_texts:
            ok, _ = mod.option_supported(term, ntext)
            if ok:
                covered.add(letter)
                break
    covered_letters = sorted(covered)
    if len(covered_letters) < len(terms):
        missing = [x for x, _ in terms if x not in covered]
        return False, f"仅覆盖 {''.join(covered_letters) or '无'}/{''.join(x for x, _ in terms)}，缺 {''.join(missing)}"
    return True, f"正确选项证据完整（{''.join(covered_letters)}）"


def scan_and_approve(rows, weights, approve_fn):
    """逐题扫描并边扫边入库。

    rows: DB 行列表 (ID, Question, qOption, qAnswer, qType, qAnalysis)
    weights: 检索来源权重（当前站室）
    approve_fn(ID): 写库回调（改审核状态、清解析）

    yield dict 进度/结果事件：
      {"type": "progress", "done": i, "total": n, "approved": k, "ID":..., "note":...}
      {"type": "done", "total": n, "approved": k, "details": [...]}
      {"type": "error", "message": ...}
    """
    total = len(rows)
    approved = 0
    details = []
    try:
        _get_judge_module()
    except Exception as e:
        yield {"type": "error", "message": f"判题模块加载失败: {type(e).__name__}: {str(e)[:150]}"}
        return

    for i, row in enumerate(rows, 1):
        q = _to_eval_q(row)
        try:
            results = _search(q["Question"], weights)
            ok, rank, note = high_confidence(q, results)
        except Exception as e:
            details.append({"ID": q["ID"], "passed": False,
                            "note": f"检索失败 {type(e).__name__}: {str(e)[:100]}"})
            yield {"type": "progress", "done": i, "total": total, "approved": approved,
                   "ID": q["ID"], "passed": False, "note": "检索失败"}
            continue
        if ok:
            try:
                approve_fn(q["ID"])
                approved += 1
                details.append({"ID": q["ID"], "passed": True, "rank": rank, "note": note})
            except Exception as e:
                details.append({"ID": q["ID"], "passed": False,
                                "note": f"入库失败 {type(e).__name__}: {str(e)[:100]}"})
        else:
            details.append({"ID": q["ID"], "passed": False, "rank": 0, "note": note})
        yield {"type": "progress", "done": i, "total": total, "approved": approved,
               "ID": q["ID"], "passed": ok, "note": note}

    yield {"type": "done", "total": total, "approved": approved, "details": details}


def reg_high_confidence(q, context):
    """规章题：用出题时的原文切片直接判题。返回 (是否通过, 说明)。

    判题脚本与题库自动审核相同；判断题额外要求题干关键词覆盖 >= 0.5。
    """
    text = (context or "").strip()
    if not text:
        return False, "无出题原文 qContext"
    mod = _get_judge_module()
    hit, note, _ = mod.judge(q, text)
    if not hit:
        return False, note
    if q["qType"] == "判断题":
        cov = mod.keyword_coverage(q["Question"], text)
        if cov < JUDGE_KW_COVER_MIN:
            return False, f"{note}; 覆盖率={cov:.3f} < {JUDGE_KW_COVER_MIN}"
        return True, f"{note}; 覆盖率={cov:.3f}"
    return True, note


def scan_and_approve_reg(rows, approve_fn):
    """逐题用 qContext 判题并边扫边入库。

    rows: reg_questions 行列表（rf.get_review_questions 的 12 列格式）
    approve_fn(ID): 写库回调（改审核状态、清解析）
    yield 事件格式与 scan_and_approve 一致。
    """
    total = len(rows)
    approved = 0
    details = []
    try:
        _get_judge_module()
    except Exception as e:
        yield {"type": "error", "message": f"判题模块加载失败: {type(e).__name__}: {str(e)[:150]}"}
        return

    for i, row in enumerate(rows, 1):
        q = _reg_to_eval_q(row)
        try:
            ok, note = reg_high_confidence(q, row[10])
        except Exception as e:
            ok, note = False, f"判题失败 {type(e).__name__}: {str(e)[:100]}"
        if ok:
            try:
                approve_fn(q["ID"])
                approved += 1
                details.append({"ID": q["ID"], "passed": True, "note": note})
            except Exception as e:
                ok = False
                details.append({"ID": q["ID"], "passed": False,
                                "note": f"入库失败 {type(e).__name__}: {str(e)[:100]}"})
        else:
            details.append({"ID": q["ID"], "passed": False, "note": note})
        yield {"type": "progress", "done": i, "total": total, "approved": approved,
               "ID": q["ID"], "passed": ok, "note": note}

    yield {"type": "done", "total": total, "approved": approved, "details": details}
