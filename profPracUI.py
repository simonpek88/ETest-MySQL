# coding utf-8
"""职鉴实操模拟 UI：扫描 static/prof_PRAC 目录并跳转打开 HTML 模拟。"""
import html
import re
from urllib.parse import quote

import streamlit as st

import profFunc as pf
from app.paths import PRAC_ROOT, ROOT
from app.state import K


def _read_title(path):
    text = path.read_text(encoding="utf-8", errors="ignore")[:8192]
    match = re.search(r"<title[^>]*>(.*?)</title>", text, re.S | re.I)
    if match:
        return html.unescape(match.group(1)).strip()
    return path.stem


def profPracPage(conn, cur):
    st.subheader(":green[职鉴实操模拟]", divider="blue")
    st.caption("实操模拟由页面自行评分；这里只负责打开模拟，不记录成绩。")

    if not PRAC_ROOT.exists():
        st.error(f"实操目录不存在：{PRAC_ROOT}")
        return

    trades = pf.get_trades(conn, cur)
    levels = pf.get_levels(conn, cur)
    trade_by_code = {r[2]: r[1] for r in trades}
    level_by_code = {r[2]: r[1] for r in levels}

    trade_codes = [r[2] for r in trades]
    level_codes = [r[2] for r in levels]

    if K.prof_prac_trade not in st.session_state:
        st.session_state[K.prof_prac_trade] = next(
            (code for code in trade_codes if (PRAC_ROOT / code).exists()),
            trade_codes[0],
        )
    trade_code = st.selectbox(
        "工种", trade_codes,
        format_func=lambda code: trade_by_code.get(code, code),
        key=K.prof_prac_trade,
    )

    if K.prof_prac_level not in st.session_state:
        st.session_state[K.prof_prac_level] = next(
            (code for code in level_codes
             if (PRAC_ROOT / trade_code / f"L{code}").exists()),
            level_codes[0],
        )
    level_code = st.segmented_control(
        "职级", level_codes,
        format_func=lambda code: level_by_code.get(code, f"L{code}"),
        key=K.prof_prac_level,
    )
    level_code = level_code or level_codes[0]

    folder = PRAC_ROOT / trade_code / f"L{level_code}"
    if not folder.exists():
        st.info("当前工种和职级下暂无实操模拟目录")
        return
    files = sorted(folder.glob("*.html"))
    if not files:
        st.info("当前工种和职级下暂无实操模拟文件")
        return

    st.caption(f"共找到 {len(files)} 个实操模拟")
    for path in files:
        with st.container(border=True):
            st.markdown(f"##### {_read_title(path)}")
            st.caption(f"文件：{path.name}")
            rel = path.relative_to(ROOT).as_posix()
            url = "app/" + quote(rel, safe="/")
            st.link_button(
                "打开模拟",
                url,
                type="primary",
                icon=":material/play_arrow:",
                key=f"prof_prac_open_{trade_code}_{level_code}_{path.stem}",
            )
