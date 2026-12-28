# -*- coding: utf-8 -*-
"""考试试卷生成、场次关联与作答进度管理（共享卷 / 随机卷）。"""
import datetime
import random
import re
import time

from app.db import session
from commFunc import (
    CreateExamTable,
    GenerExam,
    _populateExamCandidatePool,
    _selectExamFinalRows,
    execute_sql,
    execute_sql_and_commit,
    getParam,
    normalize_identifier_part,
    quote_identifier,
)
from commModules import reviseQues

_SAFE_TABLE_RE = re.compile(r"^[0-9A-Za-z_\u4e00-\u9fff]+$")


def _isSafeTableName(tableName):
    return isinstance(tableName, str) and bool(tableName) and bool(_SAFE_TABLE_RE.match(tableName))


def ensureExamPaperSchema():
    """幂等补齐 examidd.startDate 列并创建考试进度表 examattempt。"""
    conn, cur = session()
    tables = execute_sql(
        cur,
        "SELECT TABLE_NAME FROM information_schema.TABLES "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'examidd'",
    )
    if tables:
        cols = execute_sql(
            cur,
            "SELECT COLUMN_NAME FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'examidd' AND COLUMN_NAME = 'startDate'",
        )
        if not cols:
            execute_sql_and_commit(conn, cur, "ALTER TABLE examidd ADD COLUMN startDate BIGINT NOT NULL DEFAULT 0")
    execute_sql_and_commit(
        conn, cur,
        """CREATE TABLE IF NOT EXISTS examattempt (
                ID INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
                examID INT NOT NULL,
                stationCN VARCHAR(100) NOT NULL,
                userName INT NOT NULL,
                tableName VARCHAR(255) NOT NULL,
                poolTable VARCHAR(255) DEFAULT '',
                startTime BIGINT NOT NULL DEFAULT 0,
                status VARCHAR(16) NOT NULL DEFAULT 'in_progress',
                submitTime BIGINT NOT NULL DEFAULT 0,
                UNIQUE KEY uk_examattempt (examID, userName)
             ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    )


def examPaperTableName(examID):
    return f"exam_paper_{int(examID)}"


def examPersonalTableName(StationCN, userName, examID):
    return f"exam_final_{normalize_identifier_part(StationCN)}_{normalize_identifier_part(userName)}_{int(examID)}"


def examPoolTableName(StationCN, userName, examID):
    return f"exam_{normalize_identifier_part(StationCN)}_{normalize_identifier_part(userName)}_{int(examID)}"


def formatExamDate(ts):
    try:
        ts = int(ts or 0)
    except (TypeError, ValueError):
        ts = 0
    if ts <= 0:
        return "立即生效"
    return time.strftime("%Y-%m-%d", time.localtime(ts))


def timestampToDate(ts):
    """时间戳转日期；0 或非法值返回 None。"""
    try:
        ts = int(ts or 0)
    except (TypeError, ValueError):
        ts = 0
    if ts <= 0:
        return None
    return datetime.date.fromtimestamp(ts)


def _startTimestamp(dateValue):
    return int(time.mktime(time.strptime(f"{dateValue} 00:00:00", "%Y-%m-%d %H:%M:%S")))


def _validTimestamp(dateValue):
    return int(time.mktime(time.strptime(f"{dateValue} 23:59:59", "%Y-%m-%d %H:%M:%S")))


def tableExists(tableName):
    if not _isSafeTableName(tableName):
        return False
    _, cur = session()
    rows = execute_sql(
        cur,
        "SELECT TABLE_NAME FROM information_schema.TABLES "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s",
        (tableName,),
    )
    return bool(rows)


def dropTableIfExists(tableName):
    if not _isSafeTableName(tableName):
        return
    conn, cur = session()
    execute_sql_and_commit(conn, cur, f"DROP TABLE IF EXISTS {quote_identifier(tableName)}")


def getExamQuesType(StationCN):
    _, cur = session()
    quotedSetup = quote_identifier(f"setup_{StationCN}")
    rows = execute_sql(
        cur,
        f"SELECT paramName from {quotedSetup} where paramType = 'questype' and param = 1 order by ID",
    )
    return [[row[0], getParam(f"{row[0]}数量", StationCN)] for row in rows]


def buildExamChapterPack(StationCN):
    _, cur = session()
    sql = ("SELECT chapterName from questionaff where chapterName <> '错题集' "
           "and chapterName <> '关注题集' and StationCN = %s")
    return [row[0] for row in execute_sql(cur, sql, (StationCN,)) if row and row[0]]


def getExamSession(examID):
    _, cur = session()
    rows = execute_sql(
        cur,
        "SELECT ID, examName, startDate, validDate, StationCN from examidd where ID = %s",
        (examID,),
    )
    return rows[0] if rows else None


def listExamSessionsForCandidate(StationCN):
    now = int(time.time())
    _, cur = session()
    return execute_sql(
        cur,
        "SELECT ID, examName, startDate, validDate from examidd "
        "where StationCN = %s and startDate <= %s and validDate >= %s order by validDate, ID",
        (StationCN, now, now),
    )


def listExamSessionsForGeneration(StationCN):
    _, cur = session()
    return execute_sql(
        cur,
        "SELECT ID, examName, startDate, validDate from examidd where StationCN = %s order by validDate, ID",
        (StationCN,),
    )


def _cleanExamName(examName):
    return (examName or "").replace("\n", "").replace("\t", "").strip()


def findDuplicateExamSession(examName, stationCN, excludeExamID=None):
    """本站室查重（忽略大小写与空白差异）：返回 (ID, examName, StationCN) 或 None。"""
    key = re.sub(r"\s+", "", _cleanExamName(examName)).lower()
    if not key:
        return None
    _, cur = session()
    rows = execute_sql(
        cur,
        "SELECT ID, examName, StationCN from examidd where StationCN = %s order by ID",
        (stationCN,),
    )
    for row in rows:
        if excludeExamID is not None and int(row[0]) == int(excludeExamID):
            continue
        if re.sub(r"\s+", "", _cleanExamName(row[1])).lower() == key:
            return row
    return None


def _duplicateMessage(dup):
    return f"查重未通过：本站室已存在同名考试场次「{dup[1]}」（场次ID：{dup[0]}）"


def createExamSession(examName, stationCN, startDate, validDate):
    examName = _cleanExamName(examName)
    if not examName:
        return False, "请输入考试名称", None
    if examName == "练习题库":
        return False, "考试名称不能设置为练习题库(此为保留题库)", None
    if startDate > validDate:
        return False, "开始日期不能晚于有效期截止日期", None
    dup = findDuplicateExamSession(examName, stationCN)
    if dup:
        return False, _duplicateMessage(dup), None
    conn, cur = session()
    execute_sql_and_commit(
        conn, cur,
        "INSERT INTO examidd(examName, validDate, StationCN, startDate) VALUES(%s, %s, %s, %s)",
        (examName, _validTimestamp(validDate), stationCN, _startTimestamp(startDate)),
    )
    rows = execute_sql(cur, "SELECT ID from examidd where examName = %s and StationCN = %s", (examName, stationCN))
    if not rows:
        return False, f"考试场次 [{examName}] 添加失败", None
    return True, f"考试场次: [{examName}] 开始日期: [{startDate} 00:00:00] 有效期: [{validDate} 23:59:59] 添加成功", rows[0][0]


def updateExamSession(examID, stationCN, examName, startDate, validDate):
    """调整场次：已生效场次锁定开始日期且只能延长有效期截止日期。"""
    examName = _cleanExamName(examName)
    if not examName:
        return False, "请输入考试名称"
    if examName == "练习题库":
        return False, "考试名称不能设置为练习题库(此为保留题库)"
    if validDate is None:
        return False, "请设置有效期截止日期"
    conn, cur = session()
    rows = execute_sql(
        cur,
        "SELECT examName, startDate, validDate from examidd where ID = %s and StationCN = %s",
        (examID, stationCN),
    )
    if not rows:
        return False, "考试场次不存在或不属于当前站室"
    oldName, oldStart, oldValid = rows[0]
    now = int(time.time())
    oldStartTs, oldValidTs = int(oldStart or 0), int(oldValid or 0)
    started = oldStartTs <= now
    validTimestamp = _validTimestamp(validDate)
    if started:
        startTimestamp = oldStartTs
        if validTimestamp < oldValidTs:
            return False, "考试已开始，只能延长有效期截止日期"
    else:
        if startDate is None:
            return False, "请设置考试开始日期"
        if startDate > validDate:
            return False, "开始日期不能晚于有效期截止日期"
        startTimestamp = _startTimestamp(startDate)
    dup = findDuplicateExamSession(examName, stationCN, excludeExamID=examID)
    if dup:
        return False, _duplicateMessage(dup)
    execute_sql_and_commit(
        conn, cur,
        "UPDATE examidd SET examName = %s, startDate = %s, validDate = %s where ID = %s and StationCN = %s",
        (examName, startTimestamp, validTimestamp, examID, stationCN),
    )
    return True, f"考试场次 [{oldName}] 调整成功"


def canDeleteExamSession(examID, stationCN):
    """仅允许删除未生成试卷且无人参加/无成绩记录的场次。"""
    _, cur = session()
    rows = execute_sql(cur, "SELECT examName from examidd where ID = %s and StationCN = %s", (examID, stationCN))
    if not rows:
        return False, "考试场次不存在"
    examName = rows[0][0]
    if tableExists(examPaperTableName(examID)):
        return False, "该场次已生成共享试卷"
    attemptRows = execute_sql(cur, "SELECT Count(ID) from examattempt where examID = %s", (examID,))
    if attemptRows and int(attemptRows[0][0] or 0) > 0:
        return False, "已有考生进入过该场次"
    stationPart = normalize_identifier_part(stationCN)
    personalTables = execute_sql(
        cur,
        "SELECT TABLE_NAME FROM information_schema.TABLES "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME LIKE %s",
        (f"exam_final_{stationPart}_%_{int(examID)}",),
    )
    if personalTables:
        return False, "该场次存在考生个人试卷"
    resultRows = execute_sql(
        cur,
        "SELECT Count(ID) from examresult where examName = %s and userName in "
        "(SELECT userName from users where StationCN = %s)",
        (examName, stationCN),
    )
    if resultRows and int(resultRows[0][0] or 0) > 0:
        return False, "该场次已有考试成绩记录"
    return True, ""


def deleteExamSession(examID, stationCN):
    deletable, reason = canDeleteExamSession(examID, stationCN)
    if not deletable:
        return False, f"无法删除：{reason}"
    conn, cur = session()
    execute_sql_and_commit(conn, cur, "DELETE FROM examidd where ID = %s and StationCN = %s", (examID, stationCN))
    return True, "考试场次删除成功"


def getExamAttempt(examID, userName):
    _, cur = session()
    rows = execute_sql(
        cur,
        "SELECT ID, tableName, poolTable, startTime, status from examattempt "
        "where examID = %s and userName = %s",
        (examID, userName),
    )
    return rows[0] if rows else None


def getInProgressAttempt(examID, userName):
    row = getExamAttempt(examID, userName)
    if row and row[4] == "in_progress" and row[1] and tableExists(row[1]):
        return row
    return None


def getInProgressAttemptForUser(userName, excludeExamID=None):
    _, cur = session()
    sql = ("SELECT a.examID, a.tableName, a.startTime, e.examName from examattempt a "
           "JOIN examidd e ON e.ID = a.examID "
           "where a.userName = %s and a.status = 'in_progress'")
    params = [userName]
    if excludeExamID is not None:
        sql += " and a.examID <> %s"
        params.append(excludeExamID)
    for row in execute_sql(cur, sql, tuple(params)):
        if row[1] and tableExists(row[1]):
            return row
    return None


def saveExamAttempt(examID, stationCN, userName, tableName, poolTable, startTime):
    conn, cur = session()
    sql = ("INSERT INTO examattempt(examID, stationCN, userName, tableName, poolTable, startTime, status, submitTime) "
           "VALUES(%s, %s, %s, %s, %s, %s, 'in_progress', 0) "
           "ON DUPLICATE KEY UPDATE stationCN = VALUES(stationCN), tableName = VALUES(tableName), "
           "poolTable = VALUES(poolTable), startTime = VALUES(startTime), status = 'in_progress', submitTime = 0")
    execute_sql_and_commit(conn, cur, sql, (examID, stationCN, userName, tableName, poolTable, startTime))


def markExamAttemptSubmitted(examID, userName, tableName="", poolTable=""):
    conn, cur = session()
    execute_sql_and_commit(
        conn, cur,
        "UPDATE examattempt SET status = 'submitted', submitTime = %s where examID = %s and userName = %s",
        (int(time.time()), examID, userName),
    )
    dropTableIfExists(tableName)
    dropTableIfExists(poolTable)


def copyTemplateToPersonal(templateTable, personalTable):
    if not tableExists(templateTable):
        return False
    conn, cur = session()
    CreateExamTable(personalTable, True)
    quotedPersonal = quote_identifier(personalTable)
    quotedTemplate = quote_identifier(templateTable)
    sql = (f"INSERT INTO {quotedPersonal}(Question, qOption, qAnswer, qType, qAnalysis, SourceType, SourceTable, SourceID) "
           f"SELECT Question, qOption, qAnswer, qType, qAnalysis, SourceType, SourceTable, SourceID "
           f"FROM {quotedTemplate} ORDER BY ID")
    execute_sql_and_commit(conn, cur, sql)
    execute_sql_and_commit(conn, cur, f"UPDATE {quotedPersonal} SET userAnswer = ''")
    return True


def GenerSharedExamPaper(qAffPack, StationCN, examID, quesType):
    """按站室章节权重生成共享试卷模板（exam_paper_{examID}），成功后原子替换旧模板。"""
    conn, cur = session()
    templateTable = examPaperTableName(examID)
    suffix = f"{int(time.time())}_{random.randint(1000, 9999)}"
    poolTable = f"exam_pool_tmp_{int(examID)}_{suffix}"
    tempTable = f"exam_paper_tmp_{int(examID)}_{suffix}"
    quotedPool = quote_identifier(poolTable)
    quotedTemp = quote_identifier(tempTable)
    quotedTemplate = quote_identifier(templateTable)
    try:
        CreateExamTable(poolTable, True)
        _populateExamCandidatePool(conn, cur, quotedPool, qAffPack, StationCN, "", "exam", quesType, False, None)
        execute_sql_and_commit(
            conn, cur,
            f"""CREATE TABLE {quotedTemp} (
                    ID INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
                    Question TEXT NOT NULL,
                    qOption TEXT,
                    qAnswer TEXT NOT NULL,
                    qType TINYTEXT NOT NULL,
                    qAnalysis TEXT,
                    SourceType TINYTEXT,
                    SourceTable TINYTEXT,
                    SourceID INT
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
        )
        _selectExamFinalRows(conn, cur, quotedPool, quotedTemp, StationCN, "exam", quesType, None)
        quesCS = int(getParam("考题总数", StationCN) or 0)
        quesCount = int(execute_sql(cur, f"SELECT Count(ID) from {quotedTemp}")[0][0] or 0)
        if quesCount != quesCS:
            return False, quesCount, ""
        execute_sql_and_commit(conn, cur, f"DROP TABLE IF EXISTS {quotedTemplate}")
        execute_sql_and_commit(conn, cur, f"RENAME TABLE {quotedTemp} TO {quotedTemplate}")
        return True, quesCount, templateTable
    finally:
        execute_sql_and_commit(conn, cur, f"DROP TABLE IF EXISTS {quotedPool}")
        execute_sql_and_commit(conn, cur, f"DROP TABLE IF EXISTS {quotedTemp}")


def generateSharedPaperForSession(examID, examName, startDate, validDate, stationCN, quesType):
    now = int(time.time())
    templateTable = examPaperTableName(examID)
    exists = tableExists(templateTable)
    if int(validDate or 0) < now:
        return False, "考试场次已过期，无法生成试卷"
    if exists and now >= int(startDate or 0):
        return False, "考试已生效，不能重新生成试卷"
    totalCount = sum(int(item[1] or 0) for item in quesType)
    quesTotal = int(getParam("考题总数", stationCN) or 0)
    if totalCount <= 0:
        return False, "考试参数中未设置任何题型题量"
    if totalCount != quesTotal:
        return False, f"各题型数量之和({totalCount})与考题总数({quesTotal})不一致，请先检查考试参数设置"
    chapterPack = buildExamChapterPack(stationCN)
    if not chapterPack:
        return False, "该站室尚未配置考试章节，请先检查章节权重设置"
    reviseQues()
    try:
        ok, count, _ = GenerSharedExamPaper(chapterPack, stationCN, examID, quesType)
    except Exception as e:
        return False, f"试卷生成失败：{e}"
    if ok:
        return True, f"试卷生成成功，共{count}道试题，已关联场次「{examName}」"
    return False, f"试卷生成失败：生成{count}题，要求{quesTotal}题，请检查题库候选题数量或考试参数设置"


def prepareExamEntry(examID, examName, startDate, validDate, stationCN, userName, examRandom, quesType):
    """考生进入场次：未交卷则复用个人副本，否则共享卷复制/随机卷新生成。"""
    now = int(time.time())
    if int(startDate or 0) > now:
        return False, "该场次尚未到开始日期", {}
    if int(validDate or 0) < now:
        return False, "该场次已过期", {}
    attempt = getInProgressAttempt(examID, userName)
    if attempt:
        _, tableName, poolTable, startTime, _ = attempt
        return True, f"已恢复场次「{examName}」的未完成考试，请点击左侧「开始考试」继续作答", {
            "resumed": True,
            "examFinalTable": tableName,
            "examTable": poolTable or "",
            "examStartTime": int(startTime or now),
            "quesCount": 0,
        }
    other = getInProgressAttemptForUser(userName, excludeExamID=examID)
    if other:
        return False, f"你在场次「{other[3]}」还有未完成的考试，请先进入该场次继续作答或完成交卷", {}
    _, cur = session()
    rows = execute_sql(
        cur, "SELECT Count(ID) from examresult where userName = %s and examName = %s",
        (userName, examName),
    )
    submittedCount = int(rows[0][0] or 0) if rows else 0
    examLimit = int(getParam("同场考试次数限制", stationCN) or 0)
    if examLimit > 0 and submittedCount >= examLimit:
        return False, "你本场考试已达到次数限制, 无法再次进行, 如有疑问请联系管理员", {}
    personalTable = examPersonalTableName(stationCN, userName, examID)
    if not examRandom:
        templateTable = examPaperTableName(examID)
        if not tableExists(templateTable):
            return False, "该场次试卷尚未生成，请联系管理员先生成试卷", {}
        if not copyTemplateToPersonal(templateTable, personalTable):
            return False, "该场次试卷尚未生成，请联系管理员先生成试卷", {}
        poolTable = ""
        quesCount = int(execute_sql(cur, f"SELECT Count(ID) from {quote_identifier(personalTable)}")[0][0] or 0)
    else:
        totalCount = sum(int(item[1] or 0) for item in quesType)
        quesTotal = int(getParam("考题总数", stationCN) or 0)
        if totalCount <= 0 or totalCount != quesTotal:
            return False, f"各题型数量之和({totalCount})与考题总数({quesTotal})不一致，请先检查考试参数设置", {}
        chapterPack = buildExamChapterPack(stationCN)
        if not chapterPack:
            return False, "该站室尚未配置考试章节，请联系管理员", {}
        reviseQues()
        genResult = GenerExam(chapterPack, stationCN, userName, examName, "exam", quesType, True, False, examID=examID)
        if not genResult or not genResult[0]:
            return False, "试卷生成不满足要求, 请检查考试参数设置, 或个别题型试题候选数量不够, 或请联系管理员", {}
        poolTable = genResult[2]
        personalTable = genResult[3]
        quesCount = int(genResult[1] or 0)
    startTime = now
    saveExamAttempt(examID, stationCN, userName, personalTable, poolTable, startTime)
    return True, f"试卷准备完毕，共{quesCount}道试题，请点击左侧「开始考试」", {
        "resumed": False,
        "examFinalTable": personalTable,
        "examTable": poolTable,
        "examStartTime": startTime,
        "quesCount": quesCount,
    }
