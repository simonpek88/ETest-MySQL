# coding: utf-8
"""A.I. 运行模式总开关：在线 / 本地。

模式按站室存在 ``setup_{StationCN}`` 表的「A.I.运行模式」行（paramType=others），
param = 0 表示在线，param = 1 表示本地；由管理员在「参数设置 → A.I.设置」切换。
本地模式下所有在线 A.I. 调用一律不发起，保证题目、答案、解析等数据不出本机。
"""
import time

import streamlit as st

from app.db import session
from app.state import K
from commFunc import execute_sql, execute_sql_and_commit, getParam, quote_identifier

AI_MODE_PARAM = "A.I.运行模式"
KNOWLEDGE_LIVE_PARAM = "知识库实时更新"
LOCAL_MODE = "本地"
ONLINE_MODE = "在线"
AI_MODES = (ONLINE_MODE, LOCAL_MODE)


def ensure_ai_mode_param(station):
    """若该站室 setup 表缺少模式参数行，按「在线」(0) 补一行（幂等）。"""
    conn, cur = session()
    table = quote_identifier(f"setup_{station}")
    if not execute_sql(cur, f"SELECT ID FROM {table} WHERE paramName = %s", (AI_MODE_PARAM,)):
        execute_sql_and_commit(
            conn, cur,
            f"INSERT INTO {table}(paramName, param, paramType) VALUES(%s, %s, %s)",
            (AI_MODE_PARAM, 0, "others"),
        )


def get_ai_mode(station=None):
    """读取站室的 A.I. 运行模式；未配置/异常回退到「在线」。"""
    station = station or st.session_state.get(K.StationCN, "默认")
    value = getParam(AI_MODE_PARAM, station)
    try:
        return LOCAL_MODE if int(value) == 1 else ONLINE_MODE
    except (TypeError, ValueError):
        return ONLINE_MODE


def is_local_mode():
    """是否处于本地模式。按当前站室读取；本地服务探活失败时严格禁用，不回落在线。"""
    return get_ai_mode() == LOCAL_MODE


def can_set_knowledge_live():
    return st.session_state.get(K.userType) in ("admin", "supervisor")


def get_knowledge_live(station=None):
    station = station or st.session_state.get(K.StationCN, "默认")
    _, cur = session()
    table = quote_identifier(f"setup_{station}")
    rows = execute_sql(cur, f"SELECT param FROM {table} WHERE paramName=%s AND paramType='others' "
                       "ORDER BY ID DESC LIMIT 1", (KNOWLEDGE_LIVE_PARAM,))
    return bool(rows and str(rows[0][0]) == "1")


def set_knowledge_live(enabled):
    if not can_set_knowledge_live():
        raise PermissionError("当前账号无权切换知识库实时更新")
    from app.audit import updateKeyAction

    station = st.session_state.get(K.StationCN, "默认")
    table = quote_identifier(f"setup_{station}")
    conn, cur = session()
    cur.execute("SELECT SHA2(CONCAT(DATABASE(), ':knowledge_live:', %s), 256)", (station,))
    lock_name = cur.fetchone()[0]
    cur.execute("SELECT GET_LOCK(%s,3)", (lock_name,))
    if not cur.fetchone()[0]:
        raise RuntimeError("本站室的知识库实时更新设置正在保存")
    try:
        # setup_* 没有参数唯一索引，串行处理两个页面的首次保存。
        cur.execute(f"SELECT ID FROM {table} WHERE paramName=%s AND paramType='others' LIMIT 1",
                    (KNOWLEDGE_LIVE_PARAM,))
        if cur.fetchall():
            cur.execute(f"UPDATE {table} SET param=%s WHERE paramName=%s AND paramType='others'",
                        (int(enabled), KNOWLEDGE_LIVE_PARAM))
        else:
            cur.execute(f"INSERT INTO {table}(paramName,param,paramType) VALUES(%s,%s,'others')",
                        (KNOWLEDGE_LIVE_PARAM, int(enabled)))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.execute("SELECT RELEASE_LOCK(%s)", (lock_name,))
    updateKeyAction(f"{'开启' if enabled else '关闭'}知识库实时更新")


def set_ai_mode(mode, station=None):
    """切换当前站室的运行模式并记审计日志。返回是否成功。"""
    mode = str(mode or "").strip()
    if mode not in AI_MODES:
        return False
    station = station or st.session_state.get(K.StationCN, "默认")
    ensure_ai_mode_param(station)
    conn, cur = session()
    table = quote_identifier(f"setup_{station}")
    execute_sql_and_commit(conn, cur, f"UPDATE {table} SET param = %s WHERE paramName = %s",
                           (1 if mode == LOCAL_MODE else 0, AI_MODE_PARAM))
    audit_sql = ("INSERT INTO keyactionlog(userName, userCName, StationCN, userAction, actionDate) "
                 "VALUES(%s, %s, %s, %s, %s)")
    execute_sql_and_commit(
        conn, cur, audit_sql,
        (st.session_state[K.userName], st.session_state[K.userCName],
         st.session_state[K.StationCN], f"切换A.I.运行模式为{mode}（{station}）", int(time.time())),
    )
    # 模式已变更，让按站室缓存的参数失效
    st.session_state.pop(K.paramCache, None)
    return True
