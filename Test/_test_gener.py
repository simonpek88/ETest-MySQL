"""集成测试: 真实调用 GenerExam 生成卷, 校验章节配额分布; 结束后恢复权重并删除测试表。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import commFunc as cf  # noqa: E402

STATION = "总控室"
USER = 11255
EXAM_NAME = "配额分配测试"
EXAM_TYPE = "exam"
QUES_TYPE = [["单选题", 50], ["多选题", 25], ["判断题", 15], ["填空题", 10]]


def q(sql, params=None):
    return cf.execute_sql(cf.cur2, sql, params)


def run(sql, params=None):
    cf.execute_sql_and_commit(cf.conn2, cf.cur2, sql, params)


# 1. 备份权重
backup = q(f"SELECT chapterName, examChapterRatio FROM questionaff WHERE StationCN = %s", (STATION,))
print("原始权重:", dict(backup))

# 2. 制造差异化权重: 消防(3题)提到 10 验证"小章节抽满", UPS 降到 3
plan = {"消防应急处置预案": 10, "站内应知应会": 5, "生产调控指挥中心UPS、EPS维护管理规定": 3}
try:
    for chapter, ratio in plan.items():
        run("UPDATE questionaff SET examChapterRatio = %s WHERE StationCN = %s AND chapterName = %s",
            (ratio, STATION, chapter))

    # 3. 清理旧测试表
    stationPart = cf.normalize_identifier_part(STATION)
    userNamePart = cf.normalize_identifier_part(USER)
    examNamePart = cf.normalize_identifier_part(EXAM_NAME)
    for table in (f"exam_{stationPart}_{userNamePart}_{examNamePart}",
                  f"exam_final_{stationPart}_{userNamePart}_{examNamePart}"):
        run(f"DROP TABLE IF EXISTS {cf.quote_identifier(table)}")

    # 4. 章节范围与真实出卷一致(排除错题集/关注题集)
    chapters = [row[0] for row in q(
        "SELECT chapterName FROM questionaff WHERE StationCN = %s AND chapterName <> '错题集' AND chapterName <> '关注题集' ORDER BY chapterName",
        (STATION,))]
    print("入卷章节:", chapters)

    # 5. 生成
    result = cf.GenerExam(chapters, STATION, USER, EXAM_NAME, EXAM_TYPE, QUES_TYPE, True, False)
    print("GenerExam 返回:", result)
    flagOk, quesCount = result[0], result[1]
    finalTable = f"exam_final_{stationPart}_{userNamePart}_{examNamePart}"
    quoted = cf.quote_identifier(finalTable)

    chapterExpr = ("CASE e.SourceTable "
                   "WHEN 'commquestions' THEN '公共题库' "
                   "WHEN 'morepractise' THEN '错题集' "
                   "WHEN 'favques' THEN '关注题集' "
                   "ELSE COALESCE(NULLIF(q.chapterName, ''), '未分类') END")
    rows = q(f"SELECT {chapterExpr} AS chapterName, COUNT(*) FROM {quoted} e "
             "LEFT JOIN questions q ON q.ID = e.SourceID AND e.SourceTable = 'questions' "
             f"GROUP BY {chapterExpr} ORDER BY COUNT(*) DESC")
    got = {r[0]: int(r[1]) for r in rows}
    total = sum(got.values())
    print(f"\n生成结果: flagOk={flagOk} quesCount={quesCount} 实际题数={total}")
    print("章节分布(全题型):", got)

    # 6. 断言（按题型校验, 配额是按题型分给的）
    singleRows = q(f"SELECT {chapterExpr} AS chapterName, COUNT(*) FROM {quoted} e "
                   "LEFT JOIN questions q ON q.ID = e.SourceID AND e.SourceTable = 'questions' "
                   f"WHERE e.qType = '单选题' GROUP BY {chapterExpr}")
    singlePack = {r[0]: int(r[1]) for r in singleRows}
    print("单选题章节分布:", singlePack)

    fail = []
    if not flagOk:
        fail.append(f"GenerExam 返回 False, quesCount={quesCount}")
    if total != 100:
        fail.append(f"总题数 {total} != 100")
    single = sum(singlePack.values())
    if single != 50:
        fail.append(f"单选 {single} != 50")
    # 单选题各章可用题量(权重最高或题库量很小的章节应被抽满)
    if singlePack.get("消防应急处置预案", 0) != 3:
        fail.append(f"消防(m10,3题) 应抽满 3, 实际 {singlePack.get('消防应急处置预案', 0)}")
    for chapter, avail in (("岗位的风险点及解决措施", 1), ("一线通讯预案", 2), ("总控室流程规范", 2)):
        if singlePack.get(chapter, 0) != avail:
            fail.append(f"{chapter} 应抽满 {avail}, 实际 {singlePack.get(chapter, 0)}")
    # 权重 5 的站内应知应会应多于权重 3 的 UPS
    if singlePack.get("站内应知应会", 0) <= singlePack.get("生产调控指挥中心UPS、EPS维护管理规定", 0):
        fail.append(f"权重5章节未超过权重3章节: {singlePack}")
    # 公共题库权重 0 + 站点题充足 -> 不参与
    if singlePack.get("公共题库", 0) != 0:
        fail.append(f"公共题库(m0)不应入选, 实际 {singlePack.get('公共题库', 0)}")
    # 泄露(m5) 应多于 UPS(m3)
    if singlePack.get("总控室泄露预案", 0) <= singlePack.get("生产调控指挥中心UPS、EPS维护管理规定", 0):
        fail.append(f"泄露(m5)未多于 UPS(m3): {singlePack}")

    print()
    if fail:
        print("FAILED:")
        for item in fail:
            print(" -", item)
    else:
        print("INTEGRATION PASSED")

finally:
    # 7. 恢复权重 + 清理测试表
    for chapter, ratio in backup:
        run("UPDATE questionaff SET examChapterRatio = %s WHERE StationCN = %s AND chapterName = %s",
            (ratio, STATION, chapter))
    for table in (f"exam_{stationPart}_{userNamePart}_{examNamePart}",
                  f"exam_final_{stationPart}_{userNamePart}_{examNamePart}"):
        try:
            run(f"DROP TABLE IF EXISTS {cf.quote_identifier(table)}")
        except Exception as exc:  # noqa: BLE001
            print("清理失败:", table, exc)
    print("\n权重已恢复:", dict(q(f"SELECT chapterName, examChapterRatio FROM questionaff WHERE StationCN = %s", (STATION,))))

sys.exit(1 if 'fail' in dir() and fail else 0)
