# -*- coding: utf-8 -*-
"""数据库连接的统一获取入口。

改造前的问题（S4-a 之前）：
- ``etest.py`` 每次脚本重跑都 ``get_connection()`` 从池里借一条连接，只有登出才归还，
  其余路径全靠 GC，实测单个进程可常驻 10 条连接，池上限 30，多会话下会阻塞卡死。
- ``commFunc.cur2`` / ``commModules.cur3`` 是模块级单例游标，所有会话共用，
  并发时游标状态互相干扰（结果串包 / Commands out of sync）。

现在的规则：
- 连接挂在 ``st.session_state`` 上，每个 Streamlit 会话一条，跨 rerun 复用；
- 游标每次调用新建，随函数返回后被回收，不再共享；
- 连接不可用（关闭 / MySQL 重启）时自动重建；
- 非 Streamlit 环境（命令行脚本）退化为每次新建连接，不写 session_state。
"""
import time

import streamlit as st

from app.state import K
from mysql_pool import get_connection

# 活性检查的最小间隔（秒）：ping 会多一次往返，按时间节流，
# 避免 getParam 这类高频调用每次都 ping
_CHECK_SECONDS = 5.0
_last_check = 0.0


def _alive(conn) -> bool:
    """连接可用性检查：空闲超时或 MySQL 重启后由 ping 自动重连。"""
    if conn is None:
        return False
    global _last_check
    now = time.time()
    if now - _last_check < _CHECK_SECONDS:
        return True
    _last_check = now
    try:
        conn.ping(reconnect=True)
        return True
    except Exception:
        return False


def session():
    """返回 ``(conn, cur)``：conn 每会话一条并跨 rerun 复用，cur 每次新建。"""
    try:
        cached = st.session_state.get(K.db_conn)
    except Exception:  # 非 Streamlit 运行时（命令行脚本）
        conn = get_connection()
        return conn, conn.cursor()

    conn = cached
    if not _alive(conn):
        conn = get_connection()
        st.session_state[K.db_conn] = conn
    return conn, conn.cursor()


def close_session() -> None:
    """登出时归还本会话连接（不抛异常）。"""
    try:
        conn = st.session_state.pop(K.db_conn, None)
    except Exception:
        return
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass
