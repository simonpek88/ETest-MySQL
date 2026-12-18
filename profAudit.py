# coding utf-8
"""职鉴内容预审：规则/AI 给出建议，不自动改变审核状态。"""
import profFunc as pf
from app.services.auto_audit import _build_eval_q, judge_rag_hit


def pre_review_question(question, q_option, q_answer, q_type, q_analysis, source_ref, q_context):
    """返回 (结论, 说明)。只做建议，不写审核状态。"""
    context = (q_context or source_ref or "").strip()
    if not context:
        return pf.PRE_DOUBT, "无依据材料，无法预审"
    try:
        q = _build_eval_q(0, question, q_option, q_answer, q_type, q_analysis)
        hit, rank = judge_rag_hit(q, [{"text": context}])
        if hit:
            return pf.PRE_PASS, f"依据材料支持标准答案（规则命中，排名{rank}）"
        return pf.PRE_DOUBT, "依据材料中未找到支持标准答案的证据"
    except Exception as e:
        return pf.PRE_DOUBT, f"预审失败: {type(e).__name__}: {str(e)[:120]}"


def pre_review_point(point_title, point_content, mastery_level):
    """知识点预审：字段完整性校验。返回 (结论, 说明)。"""
    problems = []
    if not str(point_title or "").strip():
        problems.append("标题为空")
    if not str(point_content or "").strip():
        problems.append("要点说明为空")
    if mastery_level and mastery_level not in pf.MASTERY_LEVELS:
        problems.append(f"掌握要求异常: {mastery_level}")
    if problems:
        return pf.PRE_DOUBT, "；".join(problems)
    return pf.PRE_PASS, "字段完整"


def run_pre_review(conn, cur, trade_id=None, level_id=None):
    """对未审核内容运行预审，只写预审结论，不改 auditStatus。返回统计 dict。"""
    q_pass = q_doubt = p_pass = p_doubt = 0

    questions = pf.get_pre_review_questions(conn, cur, trade_id, level_id)
    for row in questions:
        qid, question, q_option, q_answer, q_type, q_analysis, source_ref, q_context = row[:8]
        result, note = pre_review_question(
            question, q_option, q_answer, q_type, q_analysis, source_ref, q_context
        )
        pf.set_question_pre_review(conn, cur, qid, result, note)
        if result == pf.PRE_PASS:
            q_pass += 1
        else:
            q_doubt += 1

    points = pf.get_pre_review_points(conn, cur, trade_id, level_id)
    for row in points:
        pid, point_title, point_content, mastery_level = row[:4]
        result, note = pre_review_point(point_title, point_content, mastery_level)
        pf.set_point_pre_review(conn, cur, pid, result, note)
        if result == pf.PRE_PASS:
            p_pass += 1
        else:
            p_doubt += 1

    return {
        "qPass": q_pass,
        "qDoubt": q_doubt,
        "pPass": p_pass,
        "pDoubt": p_doubt,
    }
