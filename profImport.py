# coding utf-8
"""职鉴题库 Excel 解析：按 sheet 名识别级别和内容类型，转换为内部存储格式。"""
import io
import re

import pandas as pd

from profFunc import LEVELS, MASTERY_LEVELS

LEVEL_SHEET_MAP = {"五": 5, "四": 4, "三": 3, "二": 2, "一": 1}
SHEET_RE = re.compile(r"^([一二三四五])级(题库|知识点)$")
LEVEL_NAME_BY_CODE = {code: name for name, code in LEVELS}
QTYPE_MAP = {"单选": "单选题", "多选": "多选题", "判断": "判断题"}
TRADE_HINTS = {
    "飞机加油": ("飞机加油", "航空加油", "加油员", "加油"),
    "储运": ("储运员", "油料储运", "储运"),
    "特种设备修理": ("特种设备修理", "特种设备维修", "特种设备"),
    "化验": ("化验员", "化验"),
    "计量统计": ("计量统计", "统计"),
    "电气仪表": ("电气仪表", "仪表"),
}


def guess_trade(file_name, titles):
    """根据文件名和 sheet 标题猜测工种，猜不出返回 None。"""
    text = " ".join([str(file_name or "")] + [str(t or "") for t in titles])
    for trade, hints in TRADE_HINTS.items():
        if any(hint in text for hint in hints):
            return trade
    return None


def parse_sheet_name(name):
    """返回 (内容类型, 级别编码)；不匹配的 sheet 返回 (None, None)。"""
    m = SHEET_RE.match(str(name or "").strip())
    if not m:
        return None, None
    return m.group(2), LEVEL_SHEET_MAP[m.group(1)]


def _clean(value):
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    return str(value).replace("\u3000", " ").strip()


def _find_header(df):
    for i in range(min(5, len(df))):
        values = [_clean(v) for v in df.iloc[i].tolist()]
        if "题型" in values and "题干" in values:
            return i
        if "知识点" in values and "要点说明" in values:
            return i
    return None


def _column_map(df, header_row):
    return {
        _clean(v): idx
        for idx, v in enumerate(df.iloc[header_row].tolist())
        if _clean(v)
    }


def _cell(row, cols, name):
    idx = cols.get(name)
    if idx is None or idx >= len(row):
        return ""
    return _clean(row.iloc[idx])


def _answer_to_internal(raw_answer, qtype, options):
    """Excel 答案 -> 内部答案。返回 (answer, error)。"""
    raw = _clean(raw_answer).upper()
    if not raw:
        return "", "答案为空"

    if qtype == "判断题":
        if raw in ("正确", "TRUE", "T", "Y", "YES"):
            return "1", ""
        if raw in ("错误", "FALSE", "F", "N", "NO"):
            return "0", ""
        return "", f"判断题答案无法识别: {raw}"

    letters = [ch for ch in raw if "A" <= ch <= "Z"]
    if not letters:
        return "", f"答案不是字母: {raw}"
    if len(set(letters)) != len(letters):
        return "", f"答案含重复选项: {raw}"
    for ch in letters:
        if ord(ch) - 65 >= len(options):
            return "", f"答案 {ch} 超出选项范围"
    indices = [str(ord(ch) - 65) for ch in letters]

    if qtype == "单选题" and len(indices) != 1:
        return "", f"单选题答案必须是一个选项: {raw}"
    if qtype == "多选题" and len(indices) < 2:
        return "", f"多选题答案至少两个选项: {raw}"
    return ";".join(indices), ""


def parse_questions(df, level_code, source_name=""):
    """解析题库 sheet。返回 (rows, errors)。"""
    header = _find_header(df)
    if header is None:
        return [], [{"row": 1, "message": "未找到题库表头（需含题型/题干）"}]
    cols = _column_map(df, header)
    required = ("题型", "题干", "答案", "解析")
    missing = [c for c in required if c not in cols]
    if missing:
        return [], [{"row": header + 1, "message": "缺少列: " + "、".join(missing)}]

    rows, errors = [], []
    for i in range(header + 1, len(df)):
        row = df.iloc[i]
        question = _cell(row, cols, "题干")
        if not question:
            continue
        excel_line = i + 1
        raw_type = _cell(row, cols, "题型")
        qtype = QTYPE_MAP.get(_clean(raw_type).replace("题", ""), "")
        if not qtype:
            qtype = QTYPE_MAP.get(raw_type, "")
        if not qtype:
            errors.append({"row": excel_line, "message": f"未知题型: {raw_type}"})
            continue

        options = [_cell(row, cols, letter) for letter in ("A", "B", "C", "D")]
        options = [o for o in options if o]
        if qtype == "判断题" and not options:
            options = ["正确", "错误"]
        if len(options) < 2:
            errors.append({"row": excel_line, "message": "有效选项少于2个"})
            continue

        answer, err = _answer_to_internal(_cell(row, cols, "答案"), qtype, options)
        if err:
            errors.append({"row": excel_line, "message": err})
            continue

        analysis = _cell(row, cols, "解析")
        source_ref = _cell(row, cols, "依据")
        if analysis and source_ref:
            q_analysis = f"解析：{analysis}\n依据：{source_ref}"
        elif source_ref:
            q_analysis = f"依据：{source_ref}"
        else:
            q_analysis = analysis
        context = "\n".join(part for part in (source_ref, analysis) if part)

        rows.append({
            "moduleName": _cell(row, cols, "模块"),
            "question": question,
            "qOption": ";".join(options),
            "qAnswer": answer,
            "qType": qtype,
            "qAnalysis": q_analysis,
            "sourceRef": source_ref,
            "qContext": context,
            "sourceType": "file_import",
            "sourceModel": source_name,
            "levelCode": level_code,
        })
    return rows, errors


def parse_points(df, level_code, source_name=""):
    """解析知识点 sheet。返回 (rows, errors)。"""
    header = _find_header(df)
    if header is None:
        return [], [{"row": 1, "message": "未找到知识点表头（需含知识点/要点说明）"}]
    cols = _column_map(df, header)
    required = ("知识点", "要点说明")
    missing = [c for c in required if c not in cols]
    if missing:
        return [], [{"row": header + 1, "message": "缺少列: " + "、".join(missing)}]

    rows, errors = [], []
    for i in range(header + 1, len(df)):
        row = df.iloc[i]
        title = _cell(row, cols, "知识点")
        if not title:
            continue
        excel_line = i + 1
        mastery = _cell(row, cols, "掌握要求")
        if mastery and mastery not in MASTERY_LEVELS:
            errors.append({"row": excel_line, "message": f"掌握要求无法识别: {mastery}"})
            continue
        rows.append({
            "moduleName": _cell(row, cols, "模块"),
            "pointTitle": title,
            "pointContent": _cell(row, cols, "要点说明"),
            "masteryLevel": mastery,
            "sourceType": "file_import",
            "sourceModel": source_name,
            "levelCode": level_code,
        })
    return rows, errors


def parse_workbook(file_bytes, source_name=""):
    """解析上传的 xlsx。返回按 sheet 分组的解析结果。"""
    book = pd.ExcelFile(io.BytesIO(file_bytes))
    results, unknown = [], []
    for sheet in book.sheet_names:
        content_type, level_code = parse_sheet_name(sheet)
        if not content_type:
            unknown.append(sheet)
            continue
        df = pd.read_excel(book, sheet_name=sheet, header=None)
        title = _clean(df.iloc[0].iloc[0]) if len(df) and len(df.columns) else ""
        if content_type == "题库":
            rows, errors = parse_questions(df, level_code, source_name)
        else:
            rows, errors = parse_points(df, level_code, source_name)
        results.append({
            "sheet": sheet,
            "title": title,
            "contentType": content_type,
            "levelCode": level_code,
            "levelName": LEVEL_NAME_BY_CODE.get(level_code, str(level_code)),
            "total": len(rows) + len(errors),
            "valid": len(rows),
            "errors": errors,
            "rows": rows,
        })
    return {"sheets": results, "unknown": unknown}
