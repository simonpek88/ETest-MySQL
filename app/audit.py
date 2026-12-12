# -*- coding: utf-8 -*-
"""关键操作审计日志（keyactionlog 表写入）。"""
import time

import streamlit as st

from app.db import session
from app.state import K
from commFunc import execute_sql, execute_sql_and_commit


@st.fragment
def updateKeyAction(keyAction):
    conn, cur = session()
    now = int(time.time())
    # 构建查询SQL语句
    sql = "SELECT ID from keyactionlog where userName = %s and userCName = %s and userAction = %s and actionDate = %s"
    params = (st.session_state[K.userName], st.session_state[K.userCName], keyAction, now)
    # 执行SQL查询
    if not execute_sql(cur, sql, params):
        # 如果查询结果为空，则执行插入操作
        # 构建插入SQL语句
        sql = "INSERT INTO keyactionlog(userName, userCName, StationCN, userAction, actionDate) VALUES(%s, %s, %s, %s, %s)"
        params = (st.session_state[K.userName], st.session_state[K.userCName], st.session_state[K.StationCN], keyAction, now)
        # 执行SQL插入并提交事务
        execute_sql_and_commit(conn, cur, sql, params)
