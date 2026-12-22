# -*- coding: utf-8 -*-
"""关键操作审计日志（keyactionlog 表写入）。"""
import time

import streamlit as st

from app.db import session
from app.state import K
from commFunc import execute_sql, execute_sql_and_commit


def logKeyAction(userName, userCName, stationCN, keyAction):
    """写入关键操作审计日志（不依赖 session_state，登录失败等未登录场景也可用）。"""
    conn, cur = session()
    now = int(time.time())
    sql = "SELECT ID from keyactionlog where userName = %s and userCName = %s and userAction = %s and actionDate = %s"
    params = (userName, userCName, keyAction, now)
    if not execute_sql(cur, sql, params):
        sql = "INSERT INTO keyactionlog(userName, userCName, StationCN, userAction, actionDate) VALUES(%s, %s, %s, %s, %s)"
        execute_sql_and_commit(conn, cur, sql, (userName, userCName, stationCN, keyAction, now))


def updateKeyAction(keyAction):
    """已登录场景：从 session_state 取用户信息写审计日志。"""
    logKeyAction(
        st.session_state[K.userName], st.session_state[K.userCName],
        st.session_state[K.StationCN], keyAction,
    )
