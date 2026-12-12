# -*- coding: utf-8 -*-
"""跨页面通用的 UI 组件与工具（不含业务逻辑）。

包含：浏览器 localStorage 读写、登录令牌编解码、表名校验、
关于/更新日志/使用手册、天气与访问计数、时钟与表格高亮样式、
答题控件状态清理与卷面缓存失效。
"""
import base64
import hashlib
import hmac
import json
import os
import re
import time

import streamlit as st
from pybadges import badge
from streamlit_extras.metric_cards import style_metric_cards
from streamlit_javascript import st_javascript

from app.config import LOGIN_TOKEN_TTL
from app.db import session
from app.paths import CHANGELOG_FILE, COMPONENTS, DEMO, LICENSE_FILE
from app.state import K
from commFunc import _read_master_key, execute_sql, updateActionUser
from gd_weather import get_city_weather


def ls_get(key):
    return st_javascript(f"localStorage.getItem('{key}');", key=f"ls_get_{key}")


def ls_set(key, value):
    value = json.dumps(str(value), ensure_ascii=False)
    return st_javascript(f"localStorage.setItem('{key}', {value});", key=f"ls_set_{key}")


def ls_remove(key):
    return st_javascript(f"localStorage.removeItem('{key}');", key=f"ls_remove_{key}")


def _make_login_token(userName, loginTime, examType):
    payload = f"{userName}|{loginTime}|{loginTime + LOGIN_TOKEN_TTL}|{examType}"
    signature = hmac.new(_read_master_key().encode('utf-8'),
                         payload.encode('utf-8'), hashlib.sha256).hexdigest()
    raw = f"{payload}|{signature}".encode('utf-8')
    return base64.urlsafe_b64encode(raw).decode('ascii')


def _parse_login_token(token):
    try:
        raw = base64.urlsafe_b64decode(token.encode('ascii')).decode('utf-8')
        userName, loginTime, expiry, examType, signature = raw.split('|')
        payload = f"{userName}|{loginTime}|{expiry}|{examType}"
        expected = hmac.new(_read_master_key().encode('utf-8'),
                            payload.encode('utf-8'), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            return None
        if int(expiry) < int(time.time()):
            return None
        return int(userName), int(loginTime), examType
    except Exception:
        return None


def is_valid_table_name(table_name):
    """简单校验表名是否为合法的数据库标识符"""
    return bool(re.match(r'^[\w\d_]+$', table_name))


def aboutLicense():
    st.subheader("License", divider="green")
    st.markdown(open(f"{LICENSE_FILE}", "r", encoding="utf-8").read())
    updateActionUser(st.session_state[K.userName], "浏览License信息", st.session_state[K.loginTime])


def displaySmallTime():
    st.iframe(open(f"{COMPONENTS}/Clock-Small.txt", "r", encoding="utf-8").read(), height=34)


def displaySmallClock():
    st.iframe(open(f"{COMPONENTS}/Clock-Number.txt", "r", encoding="utf-8").read(), height=30)


@st.fragment
def displayVisitCounter():
    _, cur = session()
    sql = "SELECT pyLM from verinfo where pyFile = 'visitcounter'"
    visitcount = execute_sql(cur, sql)[0][0]
    countScript = (open(f"{COMPONENTS}/FlipNumber.txt", "r", encoding="utf-8").read()).replace("visitcount", str(visitcount))
    st.iframe(countScript, height=40)


@st.fragment
def displayVisitCounter_static():
    _, cur = session()
    sql = "SELECT pyLM from verinfo where pyFile = 'visitcounter'"
    visitcount = execute_sql(cur, sql)[0][0]
    sql = "SELECT COUNT(*) FROM users WHERE activeUser = 1"
    onlinecount = execute_sql(cur, sql)[0][0]

    # 生成徽章样式的访问计数器与在线人数
    visitBadge = badge(left_text='访  问  次  数', right_text=f'{visitcount}', right_color='brightgreen')
    onlineBadge = badge(left_text='在  线  人  数', right_text=f'{onlinecount}', right_color='blue')
    # 两个徽章横向居中并排, 在线人数在访问次数右边
    centered_and_scaled_badges = (
        "<div style='display: flex; justify-content: center; align-items: center; gap: 18px; transform: scale(1.3);'>"
        f"{visitBadge}{onlineBadge}</div>"
    )
    st.markdown(centered_and_scaled_badges, unsafe_allow_html=True)


@st.fragment
def changelog():
    changelogInfo = open(f"{CHANGELOG_FILE}", "r", encoding="utf-8").read()
    st.markdown(changelogInfo)


def highlight_max(x, forecolor='black', backcolor='yellow'):
    is_max = x == x.max()

    return [f'color: {forecolor}; background-color: {backcolor}' if v else '' for v in is_max]


def displayUserManual():
    pdfFile = f"{DEMO}/ETest使用手册.pdf"
    with open(pdfFile, "rb") as f:
        pdf_bytes = f.read()
    st.download_button("下载使用手册", data=pdf_bytes, file_name=os.path.basename(pdfFile), mime="application/pdf")
    st.pdf(pdf_bytes, height=1000)


def get_station_ad_code(station):
    _, cur = session()
    sql = """
        SELECT c.AD_code
        FROM stations s
        JOIN hf_cn_city c ON s.location_id = c.Location_ID
        WHERE s.Station = %s
    """
    row = execute_sql(cur, sql, (station,))
    return str(row[0][0]) if row and row[0][0] else None


def display_weather(city_code):
    if not city_code:
        st.warning("当前站室未配置天气城市编码")
        return
    weather_info = get_city_weather(city_code)
    if weather_info:
        st.markdown(f"#### {weather_info['city']} - 实时天气")
        #st.markdown(f"<div style='text-align:center; font-family:微软雅黑; color:#008080; font-size:18px;'>地区: {weather_info['city']} 天气: {weather_info['weather_icon']} 温度: {weather_info['temperature']} ℃ {weather_info['temp_icon']}</div>", unsafe_allow_html=True)
        #st.markdown(f"<div style='text-align:center; font-family:微软雅黑; color:#008080; font-size:18px;'>风向: {weather_info['winddirection']} 风力: {weather_info['windpower']} km/h {weather_info['wind_icon']} 湿度: {weather_info['humidity']}% {weather_info['humidity_icon']}</div>", unsafe_allow_html=True)
        wcol = st.columns(3)
        #wcol[0].metric('地区', weather_info['city'])
        wcol[0].metric(label='天气',value=f"{weather_info['weather']} {weather_info['weather_icon']}")
        wcol[1].metric(label='温度', value=f"{weather_info['temperature']} ℃ {weather_info['temp_icon']}")
        wcol[2].metric(label='湿度', value=f"{weather_info['humidity']}% {weather_info['humidity_icon']}")
        wcol[0].metric(label='风向', value=f"{weather_info['winddirection']}风")
        wcol[1].metric(label='风力', value=f"{weather_info['windpower']} km/s {weather_info['wind_icon']}")
        wcol[2].metric(label='数据更新时间', value=f"{weather_info['reporttime'][5:]}")
        # 设置度量卡片的样式
        style_metric_cards(border_left_color="#8581d9")


ANSWER_WIDGET_PREFIXES = ("moption_", "textAnswer_", "singleChosen_", "fibValue_", "radioChosen_")


def invalidateExamPaper():
    """换卷/重新生成题库时清空答卷缓存与待下库队列"""
    st.session_state.pop(K.examRowsCache, None)
    st.session_state.pop(K.paramCache, None)
    st.session_state.pop(K.aiOptionCache, None)
    st.session_state.pop(K.favCache, None)
    st.session_state[K.examAnswers] = {}
    st.session_state[K.dirtyAnswerQid] = None
    st.session_state[K.lastStudyQid] = None


def clearAnswerWidgetState():
    """重新生成题库时清理全部答题控件状态, 防止跨卷残留"""
    for key in list(st.session_state.keys()):
        if key.startswith(ANSWER_WIDGET_PREFIXES):
            del st.session_state[key]
    invalidateExamPaper()
