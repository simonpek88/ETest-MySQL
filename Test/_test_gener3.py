"""集成测试场景三: 练习模式 + 虚拟章节, 校验"SQL 层取到的池子"与"分配函数结果"端到端一致。

注意: 同一道题可能同时属于站点章节与错题集/关注题集, 入卷时按 Question 去重,
      所以错题集/关注题集的实际可抽题量可能小于表内条数, 断言必须用去重后的 avial。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import commFunc as cf  # noqa: E402

STATION = "总控室"
USER = 11255
EXAM_NAME = "虚拟章节测试"
QUOTA = 20
QUES_TYPE = [["单选题", QUOTA]]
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
userNamePart = cf.normalize_identifier_part(USER)
examNamePart = cf.normalize_identifier_part(EXAM_NAME)
poolTable = cf.quote_identifier(f"exam_{stationPart}_{userNamePart}_{examNamePart}")
finalTable = cf.quote_identifier(f"exam_final_{stationPart}_{userNamePart}_{examNamePart}")

backup = dict(q("SELECT chapterName, chapterRatio FROM questionaff WHERE StationCN = %s", (STATION,)))
print("原始练习权重:", backup)

fail = []
try:
    # 错题集/关注题集提到 10, 其余降到 5 -> 高权重的小题池应优先抽满
    plan = {"错题集": 10, "关注题集": 10, "公共题库": 5, "站内应知应会": 5, "消防应急处置预案": 5}
    for chapter, ratio in plan.items():
        run("UPDATE questionaff SET chapterRatio = %s WHERE StationCN = %s AND chapterName = %s",
            (ratio, STATION, chapter))

    for table in (poolTable, finalTable):
        run(f"DROP TABLE IF EXISTS {table}")
    chapters = ["错题集", "关注题集", "公共题库", "站内应知应会", "消防应急处置预案"]
    result = cf.GenerExam(chapters, STATION, USER, EXAM_NAME, "training", QUES_TYPE, True, False)
    print("GenerExam 返回:", result)

    # 去重后的真实题池
    poolRows = q(f"SELECT {CHAPTER_EXPR} AS chapterName, COUNT(*) FROM {poolTable} e "
                 "LEFT JOIN questions q ON q.ID = e.SourceID AND e.SourceTable = 'questions' "
                 "WHERE e.qType = '单选题' GROUP BY 1")
    avail = {r[0]: int(r[1]) for r in poolRows}
    weights = {c: dict(q("SELECT chapterName, chapterRatio FROM questionaff WHERE StationCN = %s", (STATION,))).get(c, 5)
               for c in avail}
    expect = cf.allocateChapterQuota(QUOTA, avail, weights)
    expect = {k: v for k, v in expect.items() if v > 0}

    gotRows = q(f"SELECT {CHAPTER_EXPR} AS chapterName, COUNT(*) FROM {finalTable} e "
                "LEFT JOIN questions q ON q.ID = e.SourceID AND e.SourceTable = 'questions' "
                "GROUP BY 1")
    got = {r[0]: int(r[1]) for r in gotRows}
    total = sum(got.values())

    print("题池(去重后):", avail)
    print("权重:", {k: weights[k] for k in avail})
    print("期望分配:", expect)
    print("实际卷面:", got, "合计:", total)

    if total != QUOTA:
        fail.append(f"题数 {total} != {QUOTA}")
    if got != expect:
        fail.append(f"卷面与分配函数结果不一致: got={got} expect={expect}")
    if not got.get("错题集"):
        fail.append("错题集未进入卷面")
    if not got.get("公共题库"):
        fail.append("公共题库未进入卷面")
    # 权重 10 的错题集应把去重后的可抽题量抽满
    if avail.get("错题集") and got.get("错题集", 0) != avail["错题集"]:
        fail.append(f"错题集应抽满 {avail['错题集']}, 实际 {got.get('错题集', 0)}")
finally:
    for chapter, ratio in backup.items():
        run("UPDATE questionaff SET chapterRatio = %s WHERE StationCN = %s AND chapterName = %s",
            (ratio, STATION, chapter))
    for table in (poolTable, finalTable):
        try:
            run(f"DROP TABLE IF EXISTS {table}")
        except Exception as exc:  # noqa: BLE001
            print("清理失败:", table, exc)
    print("练习权重已恢复:", dict(q("SELECT chapterName, chapterRatio FROM questionaff WHERE StationCN = %s", (STATION,))))

print()
if fail:
    print("FAILED:")
    for item in fail:
        print(" -", item)
    sys.exit(1)
print("SCENARIO3 PASSED")
