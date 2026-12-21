# coding utf-8
"""用户能力画像：规范化、渲染、持久化与读取。

从 commFunc.py 拆出的内聚簇；复用 commFunc 的共享 helper 与 SQL helper。
"""
import json
import re
import time

from app.db import session
from commFunc import (
    _clamp,
    _normalizeEnum,
    _toNumber,
    _toText,
    execute_sql,
    execute_sql_and_commit,
)

ABILITY_PROFILE_SCHEMA_VERSION = "ability-profile-v1"


def _nameInSource(name, sourceText):
    source = re.sub(r"\s+", "", str(sourceText or ""))
    if not source:
        return True
    item = re.sub(r"\s+", "", str(name or ""))
    return bool(item) and item in source


def _normalizeInsightItems(rawItems, withScore=False, sourceText=""):
    result = []
    if not isinstance(rawItems, list):
        return result
    for raw in rawItems:
        if not isinstance(raw, dict):
            continue
        name = _toText(raw.get("name"))
        if not name or not _nameInSource(name, sourceText):
            continue
        item = {
            "name": name,
            "evidence": _toText(raw.get("evidence")),
            "suggestion": _toText(raw.get("suggestion")),
        }
        if withScore:
            item["level"] = _normalizeEnum(
                raw.get("level"), ("薄弱", "一般", "需加强", "未评估"), "未评估", "能力等级"
            )
            item["score"] = round(_clamp(_toNumber(raw.get("score"), 0), 0, 100), 1)
        result.append(item)
    return result[:10]


def _normalizeScopeItems(rawItems, sourceText=""):
    result = []
    if not isinstance(rawItems, list):
        return result
    for raw in rawItems:
        if isinstance(raw, str):
            raw = {"name": raw}
        if not isinstance(raw, dict):
            continue
        name = _toText(raw.get("name"))
        if not name or not _nameInSource(name, sourceText):
            continue
        result.append({
            "name": name,
            "weight": int(_clamp(_toNumber(raw.get("weight"), 5), 1, 10)),
            "priority": int(_clamp(_toNumber(raw.get("priority"), 3), 1, 10)),
            "reason": _toText(raw.get("reason"), "根据错题频次和错误表现建议重点练习"),
        })
    return result[:10]


def ensureUserAbilityProfileTable():
    # 用户能力画像: 每个 userName 仅保留一条最新画像
    conn2, cur2 = session()
    sql = """CREATE TABLE IF NOT EXISTS user_ability_profile (
                ID INT NOT NULL AUTO_INCREMENT,
                userName INT NOT NULL,
                userCName TINYTEXT,
                StationCN TINYTEXT,
                overallLevel VARCHAR(32),
                overallScore DECIMAL(5,2),
                summary TEXT,
                analysisJson LONGTEXT,
                reportMarkdown LONGTEXT,
                updatedAt DATETIME NOT NULL,
                PRIMARY KEY (ID),
                UNIQUE KEY uk_user_ability_profile_userName (userName)
             ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"""
    execute_sql_and_commit(conn2, cur2, sql)


def renderAbilityProfileMarkdown(profile):
    # 结构化画像 → Markdown 展示文本
    data = profile if isinstance(profile, dict) else {}
    trainingScope = data.get("trainingScope") if isinstance(data.get("trainingScope"), dict) else {}
    sources = trainingScope.get("sources") if isinstance(trainingScope.get("sources"), dict) else {}
    strengths = data.get("strengths") if isinstance(data.get("strengths"), list) else []
    weakPoints = data.get("weakPoints") if isinstance(data.get("weakPoints"), list) else []
    chapters = trainingScope.get("chapters") if isinstance(trainingScope.get("chapters"), list) else []
    questionTypes = trainingScope.get("questionTypes") if isinstance(trainingScope.get("questionTypes"), list) else []

    lines = [
        "### 总体评价",
        "",
        f"**能力等级**：{_toText(data.get('overallLevel'), '未评估')}",
        f"**能力得分**：{_toText(data.get('overallScore'), '0')}",
    ]
    modelName = _toText(data.get("modelName"))
    if modelName:
        lines.append(f"**分析模型**：{modelName}")
    lines.extend([
        f"**更新时间**：{_toText(data.get('generatedAt'), '未知')}",
        "",
        _toText(data.get("summary"), "暂无总体评价。"),
        "",
        "### 优势项",
        "",
    ])
    if strengths:
        for item in strengths:
            if not isinstance(item, dict):
                continue
            lines.append(f"- **{_toText(item.get('name'), '未命名')}**：{_toText(item.get('evidence'), '暂无依据')}")
            suggestion = _toText(item.get("suggestion"))
            if suggestion:
                lines.append(f"  - 建议：{suggestion}")
    else:
        lines.append("- 暂无明确优势项。")

    lines.extend(["", "### 薄弱项", ""])
    if weakPoints:
        for item in weakPoints:
            if not isinstance(item, dict):
                continue
            score = _toText(item.get("score"), "0")
            level = _toText(item.get("level"), "未评估")
            lines.append(f"- **{_toText(item.get('name'), '未命名')}**（{level}，{score}分）")
            evidence = _toText(item.get("evidence"))
            if evidence:
                lines.append(f"  - 依据：{evidence}")
            suggestion = _toText(item.get("suggestion"))
            if suggestion:
                lines.append(f"  - 建议：{suggestion}")
    else:
        lines.append("- 暂无明确薄弱项。")

    lines.extend(["", "### 建议练习范围", ""])
    lines.append(f"- **建议题量**：{_toText(trainingScope.get('suggestedCount'), '20')} 题")
    lines.append("- **重点章节**：")
    if chapters:
        for item in chapters:
            if not isinstance(item, dict):
                continue
            lines.append(
                f"  - {_toText(item.get('name'), '未命名')}：权重 {_toText(item.get('weight'), '5')}/10，"
                f"优先级 {_toText(item.get('priority'), '3')}；{_toText(item.get('reason'), '暂无说明')}"
            )
    else:
        lines.append("  - 暂无明确章节建议。")

    lines.append("- **重点题型**：")
    if questionTypes:
        for item in questionTypes:
            if not isinstance(item, dict):
                continue
            lines.append(
                f"  - {_toText(item.get('name'), '未命名')}：权重 {_toText(item.get('weight'), '5')}/10，"
                f"优先级 {_toText(item.get('priority'), '3')}；{_toText(item.get('reason'), '暂无说明')}"
            )
    else:
        lines.append("  - 暂无明确题型建议。")

    wrongRatio = _toNumber(sources.get("wrong"), 0.4)
    unlearnedRatio = _toNumber(sources.get("unlearned"), 0.2)
    normalRatio = _toNumber(sources.get("normal"), 0.4)
    lines.extend([
        "- **题源比例**："
        f"错题巩固 {wrongRatio:.0%} / 未学习题 {unlearnedRatio:.0%} / 普通题库 {normalRatio:.0%}",
        "",
        "> 结构化结果用于后续练习范围配置；当前报告按 Markdown 展示，便于直接阅读。",
    ])
    return "\n".join(lines)


def saveUserAbilityProfile(profile):
    # 覆盖式保存: 一个 userName 只保留一条最新画像
    conn2, cur2 = session()
    ensureUserAbilityProfileTable()
    data = profile if isinstance(profile, dict) else {}
    data["generatedAt"] = time.strftime("%Y-%m-%d %H:%M:%S")
    data["reportMarkdown"] = renderAbilityProfileMarkdown(data)
    analysisJson = json.dumps(data, ensure_ascii=False)
    sql = """INSERT INTO user_ability_profile
             (userName, userCName, StationCN, overallLevel, overallScore, summary, analysisJson, reportMarkdown, updatedAt)
             VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
             ON DUPLICATE KEY UPDATE
             userCName = VALUES(userCName),
             StationCN = VALUES(StationCN),
             overallLevel = VALUES(overallLevel),
             overallScore = VALUES(overallScore),
             summary = VALUES(summary),
             analysisJson = VALUES(analysisJson),
             reportMarkdown = VALUES(reportMarkdown),
             updatedAt = VALUES(updatedAt)"""
    params = (
        data.get("userName"),
        data.get("userCName"),
        data.get("StationCN"),
        data.get("overallLevel"),
        data.get("overallScore"),
        data.get("summary"),
        analysisJson,
        data.get("reportMarkdown"),
        data.get("generatedAt"),
    )
    execute_sql_and_commit(conn2, cur2, sql, params)
    return data


def getUserAbilityProfile(userName):
    _, cur2 = session()
    ensureUserAbilityProfileTable()
    sql = """SELECT userName, userCName, StationCN, overallLevel, overallScore, summary,
             analysisJson, reportMarkdown, updatedAt
             FROM user_ability_profile WHERE userName = %s LIMIT 1"""
    rows = execute_sql(cur2, sql, (userName,))
    if not rows:
        return None
    row = rows[0]
    profile = {}
    if row[6]:
        try:
            loaded = json.loads(row[6])
            if isinstance(loaded, dict):
                profile = loaded
        except (TypeError, ValueError):
            profile = {}
    profile.update({
        "userName": row[0],
        "userCName": _toText(row[1]),
        "StationCN": _toText(row[2]),
        "overallLevel": _toText(row[3]),
        "overallScore": row[4],
        "summary": _toText(row[5]),
        "generatedAt": str(row[8]),
    })
    reportMarkdown = _toText(row[7])
    # 旧报告由旧模板渲染, 不含"分析模型"行; 有模型名时按当前模板重渲染
    if not reportMarkdown or (profile.get("modelName") and "分析模型" not in reportMarkdown):
        reportMarkdown = renderAbilityProfileMarkdown(profile)
    profile["reportMarkdown"] = reportMarkdown
    return profile


def normalizeAbilityProfile(rawProfile, userName, userCName, stationCN, sourceText=""):
    # 将 A.I. 返回的 JSON 规范化为画像表稳定结构
    raw = rawProfile if isinstance(rawProfile, dict) else {}
    trainingScope = raw.get("trainingScope") if isinstance(raw.get("trainingScope"), dict) else {}
    rawSources = trainingScope.get("sources") if isinstance(trainingScope.get("sources"), dict) else {}

    sources = {}
    for key in ("wrong", "unlearned", "normal"):
        value = _clamp(_toNumber(rawSources.get(key), 0), 0, 1)
        sources[key] = round(value, 2)
    sourceTotal = sum(sources.values())
    if sourceTotal <= 0:
        sources = {"wrong": 0.4, "unlearned": 0.2, "normal": 0.4}
    else:
        sources = {key: round(value / sourceTotal, 2) for key, value in sources.items()}
        sources["normal"] = round(sources["normal"] + round(1 - sum(sources.values()), 2), 2)

    profile = {
        "schemaVersion": ABILITY_PROFILE_SCHEMA_VERSION,
        "userName": userName,
        "userCName": _toText(userCName),
        "StationCN": _toText(stationCN),
        "modelName": _toText(raw.get("_model") or raw.get("modelName")),
        "overallLevel": _normalizeEnum(
            raw.get("overallLevel"), ("优秀", "良好", "合格", "需加强"), "未评估", "综合等级"
        ),
        "overallScore": round(_clamp(_toNumber(raw.get("overallScore"), 0), 0, 100), 1),
        "summary": _toText(raw.get("summary"), "暂无总体评价。"),
        "strengths": _normalizeInsightItems(raw.get("strengths"), sourceText=sourceText),
        "weakPoints": _normalizeInsightItems(raw.get("weakPoints"), withScore=True, sourceText=sourceText),
        "trainingScope": {
            "chapters": _normalizeScopeItems(trainingScope.get("chapters"), sourceText),
            "questionTypes": _normalizeScopeItems(trainingScope.get("questionTypes"), sourceText),
            "sources": sources,
            "suggestedCount": int(_clamp(_toNumber(trainingScope.get("suggestedCount"), 20), 1, 100)),
        },
    }

    if not profile["trainingScope"]["chapters"]:
        for weak in profile["weakPoints"]:
            name = _toText(weak.get("name"))
            if name and _nameInSource(name, sourceText):
                profile["trainingScope"]["chapters"].append({
                    "name": name,
                    "weight": 8,
                    "priority": 1,
                    "reason": "错题频次较高，建议重点巩固",
                })

    if not profile["trainingScope"]["questionTypes"]:
        fallbackTypes = []
        for line in re.findall(r"题型分布[:：]\s*([^\n]+)", sourceText):
            for token in re.split(r"[、,，;；]", line):
                name = re.sub(r"\d+\s*题\s*$", "", token.strip()).strip()
                if name and name not in fallbackTypes:
                    fallbackTypes.append(name)
        for name in fallbackTypes[:10]:
            profile["trainingScope"]["questionTypes"].append({
                "name": name,
                "weight": 6,
                "priority": 2,
                "reason": "来自错题题型分布",
            })

    profile["generatedAt"] = time.strftime("%Y-%m-%d %H:%M:%S")
    profile["reportMarkdown"] = renderAbilityProfileMarkdown(profile)
    return profile
