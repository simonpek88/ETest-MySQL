# coding: utf-8
"""知识库检索设置页面（按站室独立配置，存 rag_config 表）。

练习 A.I. 解析和知识库+Qwen 自由问答按同一份站室权重检索：
本站 > 调控中心体系 > 公司体系 > 国家标准，其余站室统一由「其他站室」权重控制；
权重 <= 0 的来源不参与检索。问题显式写站名时按该站偏置，否则不偏置。
来源清单从本地知识库服务的 /v1/sources 动态拉取，新增来源无需改本页代码。
"""
import httpx
import streamlit as st

from app.audit import updateKeyAction
from app.db import session
from app.services.rag_client import RAG_URL
from app.state import K
from commFunc import execute_sql, execute_sql_and_commit

# (键, 页面显示名, rag_config 参数名, 默认值)
WEIGHT_ITEMS = [
    ("self", "本站", "权重_本站", 1.0),
    ("DKZX", "调控中心体系（DKZX）", "权重_DKZX", 0.85),
    ("GSTX", "公司体系（GSTX）", "权重_GSTX", 0.75),
    ("GJBZ", "国家标准（GJBZ）", "权重_GJBZ", 0.7),
    ("other", "其他站室", "权重_其他站室", 0.4),
]
# 站室名与来源名不一致时的别名
STATION_CODE_ALIAS = {"调控中心": "DKZX"}
# 服务不可用时的来源清单兜底，避免漏掉来源导致检索异常
FALLBACK_SOURCES = [
    {"code": "BJ", "name": "北京站"},
    {"code": "TJ", "name": "天津站"},
    {"code": "WQ", "name": "武清站"},
    {"code": "ZKS", "name": "总控室"},
    {"code": "DKZX", "name": "调控中心"},
    {"code": "GSTX", "name": "公司体系"},
    {"code": "GJBZ", "name": "国家标准"},
]
FIXED_CODES = ("DKZX", "GSTX", "GJBZ")


def _get_rag_params(station):
    """读取某站室的 rag_config，返回 {paramName: paramValue}。"""
    _, cur = session()
    rows = execute_sql(cur, "SELECT paramName, paramValue FROM rag_config WHERE StationCN = %s", (station,))
    return {row[0]: row[1] for row in rows}


def get_rag_enabled(station):
    """读取站室的知识库检索开关；未配置时回退到「默认」行。"""
    params = _get_rag_params(station)
    defaults = _get_rag_params("默认")
    merged = {**defaults, **params}
    raw = merged.get("启用RAG", "1")
    if raw is None or str(raw).strip() == "":
        return True
    try:
        return bool(int(str(raw).strip()))
    except (TypeError, ValueError):
        return str(raw).strip().lower() not in ("false", "no", "off")


def get_station_weights(station):
    """读取站室 5 项权重原始值：站室行 → 默认行 → 内置默认。"""
    params = _get_rag_params(station)
    defaults = _get_rag_params("默认")
    merged = {**defaults, **params}
    weights = {}
    for key, _label, param_name, default in WEIGHT_ITEMS:
        raw = merged.get(param_name)
        try:
            value = default if raw is None or str(raw).strip() == "" else float(raw)
        except (TypeError, ValueError):
            value = default
        weights[key] = max(0.0, min(1.0, value))
    return weights


def _save_rag_params(station, values):
    """按站室保存 rag_config（存在则更新，不存在则插入）。"""
    conn, cur = session()
    for name, value in values.items():
        sql = """INSERT INTO rag_config (StationCN, paramName, paramValue, paramType)
                 VALUES (%s, %s, %s, '')
                 ON DUPLICATE KEY UPDATE paramValue = VALUES(paramValue)"""
        execute_sql_and_commit(conn, cur, sql, (station, name, value))


@st.cache_data(ttl="5m")
def _fetch_sources_cached():
    """从本地知识库服务拉取来源清单（成功结果缓存 5 分钟，失败不缓存）。"""
    resp = httpx.get(f"{RAG_URL}/v1/sources", timeout=3, trust_env=False)
    resp.raise_for_status()
    return resp.json().get("sources", [])


def _fetch_sources():
    """从本地知识库服务拉取来源清单；失败返回空列表。"""
    try:
        return _fetch_sources_cached()
    except Exception:
        return []


def _station_code(station, sources):
    """站室名 → 本站对应的来源代码；匹配不到返回空字符串。"""
    alias = STATION_CODE_ALIAS.get(station)
    if alias:
        return alias
    for item in sources:
        if item.get("name") == station:
            return item.get("code", "")
    return ""


def expand_weights(station, weights, sources=None):
    """把 5 项原始权重展开成服务端需要的 {来源代码: 权重}。

    本站码取「本站」；DKZX/GSTX/GJBZ 取各自权重；其余所有来源（含以后新增的站室）取「其他站室」。
    """
    if sources is None:
        sources = _fetch_sources() or FALLBACK_SOURCES
    self_code = _station_code(station, sources)
    expanded = {}
    for item in sources:
        code = item.get("code", "")
        if not code:
            continue
        if self_code and code == self_code:
            value = weights.get("self", 1.0)
        elif code in FIXED_CODES:
            value = weights.get(code, 0.0)
        else:
            value = weights.get("other", 0.4)
        expanded[code] = round(float(value), 4)
    return expanded


def get_practice_weights(station):
    """练习 A.I. 解析用：读取站室权重并展开成完整的来源代码 -> 权重。"""
    return expand_weights(station, get_station_weights(station))


def _restore_default_weights(station, is_center):
    """重置按钮回调：把本页显示的权重输入框恢复为默认值（在控件重建前写入）。"""
    for key, _label, _param_name, default in WEIGHT_ITEMS:
        if is_center and key == "DKZX":
            continue
        st.session_state[f"rag_cfg_w_{station}_{key}"] = float(default)


@st.fragment
def page_rag_settings():
    st.subheader(":green[知识库检索设置]")
    st.markdown("配置 A.I. 解析和知识库+Qwen 自由问答时本地知识库各来源的权重。按当前站室独立保存；未保存的项使用默认权重。")

    station = st.session_state[K.StationCN]
    enabled = get_rag_enabled(station)
    weights = get_station_weights(station)
    sources = _fetch_sources()
    if not sources:
        st.warning("无法获取知识库来源清单，暂按内置来源列表显示，请确认本地知识库服务已启动（start.bat）。")
        sources = FALLBACK_SOURCES

    source_name = {s["code"]: s["name"] for s in sources}
    self_code = _station_code(station, sources)
    is_center = station == "调控中心"

    enabled_key = f"rag_cfg_enabled_{station}"
    if enabled_key not in st.session_state:
        st.session_state[enabled_key] = enabled
    st.toggle("启用知识库检索", key=enabled_key,
              help="开启后 A.I. 解析先检索知识库条款作为背景材料；关闭则只用题干和标准答案。")

    st.markdown("#### 来源权重")
    st.markdown("权重范围 0~1：越大引用优先级越高；设为 0 表示该类来源不参与检索。"
                "其他站室统一由一个权重控制。修改数值后点击「保存设置」生效。")

    current = {}
    weight_cols = st.columns(3)
    slot = 0
    for key, label, _param_name, _default in WEIGHT_ITEMS:
        if is_center and key == "DKZX":
            # 调控中心站室：本站即调控中心体系，合并为一项
            continue
        if key == "self":
            if is_center:
                shown = "本站（调控中心体系 DKZX）"
            elif self_code:
                shown = f"本站（{source_name.get(self_code, self_code)} {self_code}）"
            else:
                shown = "本站（未匹配到本站来源，暂按其他站室处理）"
        else:
            shown = label
        widget_key = f"rag_cfg_w_{station}_{key}"
        if widget_key not in st.session_state:
            st.session_state[widget_key] = float(weights[key])
        with weight_cols[slot % 3]:
            # on_change="ignore": 改数值只在浏览器本地更新, 不触发 rerun,
            # 避免每调一次权重整页重跑造成闪烁; 点保存/重置时再统一提交读取
            current[key] = st.number_input(
                shown,
                min_value=0.0,
                max_value=1.0,
                step=0.05,
                format="%.2f",
                key=widget_key,
                on_change="ignore",
            )
        slot += 1

    if is_center:
        # 调控中心站室：本站权重直接作用于 DKZX
        current["DKZX"] = current["self"]

    expanded = expand_weights(station, current, sources)
    preview = "  ".join(
        f"{source_name.get(code, code)}({code})={value:.2f}"
        for code, value in expanded.items()
    )
    st.caption("生效权重预览（保存后生效）：" + preview)

    def _weight_values(weight_map):
        values = {}
        for key, _label, param_name, _default in WEIGHT_ITEMS:
            if is_center and key == "DKZX":
                continue
            values[param_name] = f"{weight_map[key]:.2f}"
        return values

    with st.container(horizontal=True):
        saveClicked = st.button("保存设置", type="primary", key="rag_cfg_save")
        resetClicked = st.button(
            "恢复默认权重",
            key="rag_cfg_reset",
            on_click=_restore_default_weights,
            args=(station, is_center),
            help="把所有来源权重恢复为系统默认值并立即保存。",
        )

    if saveClicked:
        values = {"启用RAG": "1" if st.session_state[enabled_key] else "0"}
        values.update(_weight_values(current))
        _save_rag_params(station, values)
        updateKeyAction("保存知识库检索设置")
        st.success("已保存，下次解析即生效。")

    if resetClicked:
        defaultWeights = {key: default for key, _label, _param_name, default in WEIGHT_ITEMS}
        _save_rag_params(station, _weight_values(defaultWeights))
        updateKeyAction("恢复默认知识库检索权重")
        st.success("已恢复默认权重并保存，下次解析即生效。")
