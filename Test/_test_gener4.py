"""集成测试场景四: examRandom=False(生产配置)下的复用语义。

要验证的四个事实:
1. 权重不变 + exam_ 表已存在 -> 两次生成结果完全一致(同场次同卷, 抽题确定性)
2. exam_ 表在复用时不重新灌题(题池签名不变)
3. 权重改变 + exam_ 表已存在 -> 只需重新生成即可生效, 不必删表
   (因为 exam_final_ 每次都 DROP 重建, 配额按当前权重重新计算)
4. 删掉 exam_ 表后再生成 -> 题池重建
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import commFunc as cf  # noqa: E402

STATION = "总控室"
USER = 11255
EXAM_NAME = "复用测试"
QUES_TYPE = [["单选题", 30]]
CHAPTER_EXPR = ("CASE e.SourceTable "
                "WHEN 'commquestions' THEN '公共题库' "
                "WHEN 'morepractise' THEN '错题集' "
                "WHEN 'favques' THEN '关注题集' "
                "ELSE COALESCE(NULLIF(q.chapterName, ''), '未分类') END")


def q(sql, params=None):
    return cf.execute_sql(cf.cur2, sql, params)


def run(sql, params=None):
    cf.execute_sql_and_commit(cf.conn2, cf.cur2, sql, params)


stationPart = cf.normalize_identifier_part(STATION)
examNamePart = cf.normalize_identifier_part(EXAM_NAME)
poolTable = cf.quote_identifier(f"exam_{stationPart}_{examNamePart}")
finalTable = cf.quote_identifier(f"exam_final_{stationPart}_{examNamePart}")

backup = dict(q("SELECT chapterName, examChapterRatio FROM questionaff WHERE StationCN = %s", (STATION,)))


def distribute():
    rows = q(f"SELECT {CHAPTER_EXPR} AS chapterName, COUNT(*) FROM {finalTable} e "
             "LEFT JOIN questions q ON q.ID = e.SourceID AND e.SourceTable = 'questions' "
             "GROUP BY 1 ORDER BY 1")
    return {r[0]: int(r[1]) for r in rows}


def poolSignature():
    row = q(f"SELECT COUNT(*), COALESCE(SUM(randomID), 0), MAX(ID) FROM {poolTable}")[0]
    return (int(row[0]), int(row[1]), int(row[2] or 0))


def generate():
    chapters = [row[0] for row in q(
        "SELECT chapterName FROM questionaff WHERE StationCN = %s AND chapterName <> '错题集' AND chapterName <> '关注题集' ORDER BY chapterName",
        (STATION,))]
    return cf.GenerExam(chapters, STATION, USER, EXAM_NAME, "exam", QUES_TYPE, False, False)


fail = []
try:
    for chapter in backup:
        run("UPDATE questionaff SET examChapterRatio = 5 WHERE StationCN = %s AND chapterName = %s", (STATION, chapter))
    for table in (poolTable, finalTable):
        run(f"DROP TABLE IF EXISTS {table}")

    generate()
    base, sig1 = distribute(), poolSignature()
    print("基线(全5):", base, "池签名:", sig1)

    # 1+2. 权重不变再生成一次 -> 同卷, 池不变
    generate()
    same, sig2 = distribute(), poolSignature()
    print("权重不变再生成:", same, "池签名:", sig2)
    if same != base:
        fail.append(f"权重不变时两次生成应一致: base={base} same={same}")
    if sig2 != sig1:
        fail.append(f"exam_ 表复用期间不应重新灌题: {sig1} -> {sig2}")

    # 3. 改权重但池表存在 -> 重新生成即生效
    run("UPDATE questionaff SET examChapterRatio = 10 WHERE StationCN = %s AND chapterName IN ('消防应急处置预案','岗位的风险点及解决措施')", (STATION,))
    generate()
    changed, sig3 = distribute(), poolSignature()
    print("改权重后重新生成:", changed, "池签名:", sig3)
    if sig3 != sig1:
        fail.append(f"池表应仍被复用: {sig1} -> {sig3}")
    if changed == base:
        fail.append(f"改权重后重新生成应改变卷面, 实际未变: {changed}")
    if changed.get("消防应急处置预案", 0) <= base.get("消防应急处置预案", 0):
        fail.append(f"消防权重提到 10 后应增加: base={base.get('消防应急处置预案', 0)} now={changed.get('消防应急处置预案', 0)}")

    # 4. 删池表后重建
    for table in (poolTable, finalTable):
        run(f"DROP TABLE IF EXISTS {table}")
    generate()
    sig4 = poolSignature()
    print("删表重建后池签名:", sig4, "分布:", distribute())
    if sig4 == sig1:
        fail.append("删表重建后池签名应变化(重新灌题)")
finally:
    for chapter, ratio in backup.items():
        run("UPDATE questionaff SET examChapterRatio = %s WHERE StationCN = %s AND chapterName = %s",
            (ratio, STATION, chapter))
    for table in (poolTable, finalTable):
        try:
            run(f"DROP TABLE IF EXISTS {table}")
        except Exception as exc:  # noqa: BLE001
            print("清理失败:", table, exc)
    print("考试权重已恢复:", dict(q("SELECT chapterName, examChapterRatio FROM questionaff WHERE StationCN = %s", (STATION,))))

print()
if fail:
    print("FAILED:")
    for item in fail:
        print(" -", item)
    sys.exit(1)
print("SCENARIO4 PASSED")
