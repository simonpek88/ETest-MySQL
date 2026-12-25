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
import streamlit as st
from streamlit.runtime.scriptrunner_utils.script_run_context import get_script_run_ctx

from app.state import K
from mysql_pool import get_connection


def _alive(conn) -> bool:
    """连接可用性检查：已归还连接池或服务端断开时返回 False。

    用一次真实查询（SELECT 1）判断，而不是 pymysql 已废弃的
    ping(reconnect=True)：后者会在原连接对象上就地重连，绕过 dbutils 连接池
    的登记和 init_command，可能出现 ping 通过但随后查询报
    ``'_rfile' is None`` 的情况。失败即判定不可用，由 session() 重新借连接。
    """
    if conn is None:
        return False
    cur = None
    try:
        cur = conn.cursor()
        cur.execute("SELECT 1")
        cur.fetchone()
        return True
    except Exception:
        return False
    finally:
        if cur is not None:
            try:
                cur.close()
            except Exception:
                pass


def session():
    """返回 ``(conn, cur)``：conn 每会话一条并跨 rerun 复用，cur 每次新建。"""
    if get_script_run_ctx(suppress_warning=True) is None:
        conn = get_connection()
        return conn, conn.cursor()
    try:
        cached = st.session_state.get(K.db_conn)
    except Exception:  # 兼容性兜底
        conn = get_connection()
        return conn, conn.cursor()

    if _alive(cached):
        conn = cached
    else:
        if cached is not None:
            try:
                cached.close()  # 归还坏连接，避免继续占用池名额
            except Exception:
                pass
        conn = get_connection()
        st.session_state[K.db_conn] = conn
    return conn, conn.cursor()


def invalidate_session() -> None:
    """丢弃本会话缓存的连接，下次 session() 重新借新连接（不抛异常）。"""
    if get_script_run_ctx(suppress_warning=True) is None:
        return
    try:
        conn = st.session_state.pop(K.db_conn, None)
    except Exception:
        return
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass


def close_session() -> None:
    """登出时归还本会话连接（不抛异常）。"""
    if get_script_run_ctx(suppress_warning=True) is None:
        return
    try:
        conn = st.session_state.pop(K.db_conn, None)
    except Exception:
        return
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass
