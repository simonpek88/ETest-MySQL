# -*- coding: utf-8 -*-
"""石化现场违章 A.I. 识别展示页。

对外只暴露 render_violation_demo()，由 etest.py 在“演示”菜单中调用。
"""
import io

import streamlit as st
from PIL import Image

from . import annotate as annotator
from . import config, detector
from .prompts import VIOLATION_TYPES

_STATE_KEYS = ("vd_image", "vd_result")
_IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}


def _init_state():
    for key in _STATE_KEYS:
        st.session_state.setdefault(key, None)


def _load_samples():
    if not config.SAMPLES_DIR.exists():
        return []
    return sorted(
        str(path) for path in config.SAMPLES_DIR.iterdir()
        if path.suffix.lower() in _IMAGE_EXT
    )


def _severity_mark(severity):
    if severity == "严重":
        return ":red[严重]"
    if severity == "一般":
        return ":orange[一般]"
    return ":teal[提示]"


def _clear_result():
    st.session_state.vd_result = None


def render_violation_demo():
    """渲染违章识别演示页面。"""
    _init_state()
    st.subheader(":orange[石化现场违章 A.I. 识别]", divider="rainbow")
    st.caption("上传现场照片或选用内置样本，点击“开始识别”查看违章标注图与清单。"
               "本页为演示用途，识别结果仅供参考，不作为正式考核或执法依据。")

    with st.expander("识别范围（10 类违章/隐患）", expanded=False):
        for name, severity, rule in VIOLATION_TYPES:
            st.markdown(f"- **{name}**（{severity}）：{rule}")

    samples = _load_samples()
    source = st.segmented_control(
        "图片来源", ["上传照片", "内置样本"], default="上传照片",
        key="vd_source", on_change=_clear_result,
    )

    if source == "内置样本":
        if not samples:
            st.warning("samples 目录下暂无样本图片，请改用上传照片。")
        else:
            picked = st.selectbox(
                "选择样本", samples, key="vd_sample", on_change=_clear_result
            )
            try:
                st.session_state.vd_image = Image.open(picked).convert("RGB")
            except Exception as exc:
                st.error(f"样本读取失败：{exc}")
    else:
        uploaded = st.file_uploader(
            "上传现场照片", type=["jpg", "jpeg", "png", "webp"],
            key="vd_uploader", on_change=_clear_result,
        )
        if uploaded is not None:
            try:
                st.session_state.vd_image = Image.open(
                    io.BytesIO(uploaded.getvalue())
                ).convert("RGB")
            except Exception as exc:
                st.error(f"图片读取失败：{exc}")

    image = st.session_state.vd_image
    if image is not None:
        st.image(image, caption=f"原图（{image.width} × {image.height}）",
                 alt="待识别的石化作业现场照片", width="stretch")

    if st.button("开始识别", type="primary", key="vd_detect", disabled=image is None):
        with st.spinner("正在调用视觉模型识别，请稍候…"):
            result = detector.detect(image)
        st.session_state.vd_result = result

    result = st.session_state.vd_result
    if not result:
        return

    st.divider()
    if result.get("_error"):
        st.error(f"识别失败：{result['_error']}")
        if result.get("raw"):
            st.caption(f"模型原始返回片段：{result['raw']}")
        return

    violations = result.get("violations", [])
    st.markdown(f"**场景概述**：{result.get('scene', '未提供')}")

    marked = annotator.annotate(image, violations)
    st.image(marked, caption="识别注图",
             alt="在原图上标注出违章位置后的识别结果", width="stretch")

    st.markdown("## 违章清单")
    if violations:
        for idx, item in enumerate(violations, 1):
            with st.container(border=True):
                st.markdown(
                    f"### {idx}. {item['type']} · {_severity_mark(item['severity'])} · "
                    f"置信度 {item['confidence']:.0%}"
                )
                st.markdown(f"**判定依据**：{item['evidence']}")
                st.markdown(f"**整改建议**：{item['suggestion']}")
    else:
        st.success("未发现上述 10 类明显违章或隐患。")
    st.info(result.get("summary", "无总结。"))
