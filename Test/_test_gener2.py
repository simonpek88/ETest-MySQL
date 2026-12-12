"""集成测试场景二: 权重全相同时应按题量比例随机, 小章节不再被强行抽满。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import commFunc as cf  # noqa: E402

STATION = "总控室"
USER = 11255
EXAM_NAME = "等权测试"
EXAM_TYPE = "exam"
QUES_TYPE = [["单选题", 50]]


def q(sql, params=None):
    return cf.execute_sql(cf.cur2, sql, params)


def run(sql, params=None):
    cf.execute_sql_and_commit(cf.conn2, cf.cur2, sql, params)


stationPart = cf.normalize_identifier_part(STATION)
userNamePart = cf.normalize_identifier_part(USER)
examNamePart = cf.normalize_identifier_part(EXAM_NAME)
tables = (f"exam_{stationPart}_{userNamePart}_{examNamePart}",
          f"exam_final_{stationPart}_{userNamePart}_{examNamePart}")

# 单选题各章节可用题量
availRows = q("SELECT chapterName, COUNT(*) FROM questions WHERE StationCN = %s AND qType = '单选题' "
              "AND auditStatus = '已审核' GROUP BY chapterName ORDER BY COUNT(*) DESC", (STATION,))
avail = {r[0]: int(r[1]) for r in availRows}
print("单选各章可用:", avail)

weights = dict(q("SELECT chapterName, examChapterRatio FROM questionaff WHERE StationCN = %s", (STATION,)))
print("当前权重(应全为 5):", {k: v for k, v in weights.items() if k in avail})

fail = []
try:
    for table in tables:
        run(f"DROP TABLE IF EXISTS {cf.quote_identifier(table)}")
    chapters = [k for k in avail if k not in ("错题集", "关注题集")]
    result = cf.GenerExam(chapters, STATION, USER, EXAM_NAME, EXAM_TYPE, QUES_TYPE, True, False)
    print("GenerExam 返回:", result)

    quoted = cf.quote_identifier(tables[1])
    chapterExpr = ("COALESCE(NULLIF(q.chapterName, ''), '未分类')")
    rows = q(f"SELECT {chapterExpr} AS chapterName, COUNT(*) FROM {quoted} e "
             "LEFT JOIN questions q ON q.ID = e.SourceID AND e.SourceTable = 'questions' "
             f"GROUP BY {chapterExpr} ORDER BY COUNT(*) DESC")
    got = {r[0]: int(r[1]) for r in rows}
    total = sum(got.values())
    print("等权单选分布:", got, "合计:", total)

    totalAvail = sum(avail.values())
    if total != 50:
        fail.append(f"题数 {total} != 50")
    # 消防(3 题)在全等权下应接近 50*3/94≈1.6, 而不是抽满 3
    firePart = 50 * avail.get("消防应急处置预案", 0) / totalAvail
    if got.get("消防应急处置预案", 0) >= 3:
        fail.append(f"等权下消防不应被抽满(期望≈{firePart:.1f}), 实际 {got.get('消防应急处置预案', 0)}")
    # 占比整体应接近题量占比（允许 ±5 题误差）
    for chapter, count in avail.items():
        expect = 50 * count / totalAvail
        actual = got.get(chapter, 0)
        if abs(actual - expect) > 5:
            fail.append(f"{chapter}: 实际 {actual} 偏离按题量比例期望 {expect:.1f}")
finally:
    for table in tables:
        try:
            run(f"DROP TABLE IF EXISTS {cf.quote_identifier(table)}")
        except Exception as exc:  # noqa: BLE001
            print("清理失败:", table, exc)

print()
if fail:
    print("FAILED:")
    for item in fail:
        print(" -", item)
    sys.exit(1)
print("SCENARIO2 PASSED")
