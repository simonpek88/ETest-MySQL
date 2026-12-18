# coding utf-8
"""职鉴实操模拟 UI：扫描 static/prof_PRAC 目录并跳转打开 HTML 模拟。"""
import html
import re
from urllib.parse import quote

import streamlit as st

import profFunc as pf
from app.paths import PRAC_ROOT, ROOT
from app.state import K

ALL_LEVELS = "全部职级"


def _read_head(path):
    return path.read_text(encoding="utf-8", errors="ignore")[:8192]


def _read_title(path, head=None):
    text = head if head is not None else _read_head(path)
    match = re.search(r"<title[^>]*>(.*?)</title>", text, re.S | re.I)
    title = html.unescape(match.group(1)).strip() if match else path.stem
    return re.sub(r"\s*_L[1-5]{1,5}\s*$", "", title)


def _parse_levels(path, head=None):
    """职级来源：优先 HTML meta，其次文件名 _Lxx；不再使用目录推断。"""
    text = head if head is not None else _read_head(path)

    meta = re.search(
        r"<meta\s+name=[\"']etest-levels[\"']\s+content=[\"']([^\"']+)[\"']",
        text, re.I,
    )
    if meta:
        levels = [int(ch) for ch in meta.group(1) if ch in "12345"]
        if levels:
            return list(dict.fromkeys(levels))

    suffix = re.search(r"_L([1-5]{1,5})$", path.stem)
    if suffix:
        return list(dict.fromkeys(int(ch) for ch in suffix.group(1)))
    return []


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
            (code for code in trade_codes if any((PRAC_ROOT / code).glob("*.html"))),
            trade_codes[0],
        )
    trade_code = st.selectbox(
        "工种", trade_codes,
        format_func=lambda code: trade_by_code.get(code, code),
        key=K.prof_prac_trade,
    )

    level_options = [ALL_LEVELS] + [f"L{code}" for code in level_codes]
    if (K.prof_prac_level not in st.session_state
            or st.session_state[K.prof_prac_level] not in level_options):
        st.session_state[K.prof_prac_level] = ALL_LEVELS
    level_filter = st.selectbox(
        "职级", level_options,
        format_func=lambda value: (
            value if value == ALL_LEVELS
            else level_by_code.get(int(value[1:]), value)
        ),
        key=K.prof_prac_level,
    )
    level_filter = level_filter or ALL_LEVELS
    selected_level = None if level_filter == ALL_LEVELS else int(level_filter[1:])

    trade_root = PRAC_ROOT / trade_code
    if not trade_root.exists():
        st.info("当前工种暂无实操模拟目录")
        return

    matches = []
    for path in sorted(trade_root.glob("*.html")):
        head = _read_head(path)
        levels = _parse_levels(path, head)
        if not levels:
            continue
        if selected_level is not None and selected_level not in levels:
            continue
        ordered_levels = [code for code in level_codes if code in levels]
        matches.append((path, head, ordered_levels))

    if not matches:
        if selected_level is None:
            st.info("当前工种下暂无实操模拟文件")
        else:
            st.info("当前工种和职级下暂无实操模拟文件")
        return

    st.caption(f"共找到 {len(matches)} 个实操模拟")
    for path, head, ordered_levels in matches:
        with st.container(border=True):
            st.markdown(f"##### {_read_title(path, head)}")
            st.caption(
                "适用职级：" +
                "、".join(level_by_code.get(code, f"L{code}") for code in ordered_levels)
            )
            rel = path.relative_to(ROOT).as_posix()
            url = "app/" + quote(rel, safe="/")
            st.link_button(
                "打开模拟",
                url,
                type="primary",
                icon=":material/play_arrow:",
                key=f"prof_prac_open_{trade_code}_{path.parent.name}_{path.stem}",
            )
