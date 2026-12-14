# coding: utf-8
"""知识库检索设置页面（按站室独立配置，存 rag_config 表）。

与考试练习的 setup_* 参数体系分离：开关、来源白名单、来源顺序都在这里维护。
来源清单从本地知识库服务的 /v1/sources 动态拉取，新增分类无需改本页代码。
"""
import httpx
import streamlit as st

from app.audit import updateKeyAction
from app.db import session
from app.services.rag_client import RAG_URL
from app.state import K
from commFunc import execute_sql, execute_sql_and_commit


def _get_rag_params(station):
    """读取某站室的 rag_config，返回 {paramName: paramValue}。"""
    _, cur = session()
    rows = execute_sql(cur, "SELECT paramName, paramValue FROM rag_config WHERE StationCN = %s", (station,))
    return {row[0]: row[1] for row in rows}


def get_rag_config(station):
    """供调用方读取：(是否启用, 来源白名单, 来源顺序)。

    站室未配置时回退到"默认"行；全部缺省时启用=True、白名单/顺序=None（服务端用默认）。
    """
    params = _get_rag_params(station)
    defaults = _get_rag_params("默认")
    merged = {**defaults, **params}
    enabled = bool(int(merged.get("启用RAG", "1") or 1))
    sources = [c for c in merged.get("检索来源", "").split(",") if c] or None
    order = [c for c in merged.get("来源顺序", "").split(",") if c] or None
    return enabled, sources, order


def _save_rag_params(station, values):
    """按站室保存 rag_config（存在则更新，不存在则插入）。"""
    conn, cur = session()
    for name, value in values.items():
        sql = """INSERT INTO rag_config (StationCN, paramName, paramValue, paramType)
                 VALUES (%s, %s, %s, '')
                 ON DUPLICATE KEY UPDATE paramValue = VALUES(paramValue)"""
        execute_sql_and_commit(conn, cur, sql, (station, name, value))


def _fetch_sources():
    """从本地知识库服务拉取来源清单；失败返回空列表并提示。"""
    try:
        resp = httpx.get(f"{RAG_URL}/v1/sources", timeout=5)
        if resp.status_code == 200:
            return resp.json().get("sources", [])
    except Exception:
        pass
    return []


def _move(items, index, delta):
    """把 items 中 index 位置的元素移动 delta（上下按钮）。"""
    target = index + delta
    if 0 <= target < len(items):
        items[index], items[target] = items[target], items[index]
    return items


def page_rag_settings():
    st.subheader(":green[知识库检索设置]")
    st.markdown("配置 A.I. 解析时是否检索本地知识库、检索哪些来源及其优先顺序。按当前站室独立保存。")

    station = st.session_state[K.StationCN]
    params = _get_rag_params(station)
    sources = _fetch_sources()
    if not sources:
        st.warning("无法获取知识库来源清单，请确认本地知识库服务已启动（start.bat）。")
        return

    source_map = {s["code"]: s["name"] for s in sources}
    all_codes = [s["code"] for s in sources]
    default_order = [s["code"] for s in sorted(sources, key=lambda x: x.get("rank", 99))]

    enabled = bool(int(params.get("启用RAG", "1") or 0))
    selected = [c for c in params.get("检索来源", "").split(",") if c] or list(all_codes)
    order_codes = [c for c in params.get("来源顺序", "").split(",") if c]
    # 兼容已存顺序里含已删除来源：只保留仍存在的，新来源按默认 rank 追加到末尾
    order_codes = [c for c in order_codes if c in source_map]
    for c in default_order:
        if c not in order_codes:
            order_codes.append(c)

    st.toggle("启用知识库检索", value=enabled, key="rag_cfg_enabled",
              help="开启后 A.I. 解析先检索知识库条款作为背景材料；关闭则只用题干和标准答案。")

    st.markdown("#### 检索来源（白名单）")
    st.markdown("只从勾选的来源检索；未勾选的来源不参与。")
    picked = []
    cols = st.columns(3)
    for idx, code in enumerate(all_codes):
        with cols[idx % 3]:
            if st.checkbox(f"{source_map[code]}（{code}）", value=code in selected, key=f"rag_cfg_src_{code}"):
                picked.append(code)

    st.markdown("#### 来源优先顺序")
    st.markdown("排在前面的来源引用优先级更高（权重按位置递减）。用箭头调整顺序。")
    for pos, code in enumerate(list(order_codes)):
        c1, c2, c3, c4 = st.columns([3, 1, 1, 1])
        c1.markdown(f"**{pos + 1}.** {source_map.get(code, code)}（`{code}`）")
        if c2.button("↑", key=f"rag_up_{code}", disabled=pos == 0):
            order_codes = _move(order_codes, pos, -1)
            st.rerun()
        if c3.button("↓", key=f"rag_down_{code}", disabled=pos == len(order_codes) - 1):
            order_codes = _move(order_codes, pos, 1)
            st.rerun()
        c4.markdown(f"`{1.0 / (1.0 + pos * 0.5):.2f}`")

    if st.button("保存设置", type="primary", key="rag_cfg_save"):
        values = {
            "启用RAG": "1" if st.session_state["rag_cfg_enabled"] else "0",
            "检索来源": ",".join(picked),
            "来源顺序": ",".join(order_codes),
        }
        _save_rag_params(station, values)
        updateKeyAction("保存知识库检索设置")
        st.success("已保存，下次解析即生效。")
