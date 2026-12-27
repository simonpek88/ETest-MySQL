"""企业知识库两个入口共用的站室设置。"""

import streamlit as st

from app.services.ai_mode import (
    can_set_knowledge_live,
    get_knowledge_live,
    set_knowledge_live,
)
from app.state import K


def render_knowledge_live_setting(page):
    station = st.session_state.get(K.StationCN, "默认")
    enabled = get_knowledge_live(station)
    if not can_set_knowledge_live():
        st.caption("问答方式 · 强制实时检索" if enabled else "问答方式 · 优先使用历史答案")
        return enabled

    key = f"knowledge_live_{page}_{station}"
    error_key = f"{key}_error"
    st.session_state[key] = enabled

    def save():
        try:
            set_knowledge_live(st.session_state[key])
        except Exception:
            st.session_state[error_key] = True

    st.toggle(
        "知识库实时更新", key=key, on_change=save,
        help="开启后同题也重新检索。关闭时优先复用有效的历史答案，未命中时实时检索。对本站室生效。",
    )
    if st.session_state.pop(error_key, False):
        st.error("保存知识库实时更新设置时发生错误，请检查当前开关状态。")
    return enabled
