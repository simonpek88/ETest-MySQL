# -*- coding: utf-8 -*-
"""OpenRouter 模型自动发现。

从 OpenRouter 公开接口 ``/api/v1/models`` 拉取当前可用模型, 按预置系列前缀
分组并取每个系列最新的若干个, 供画像/评测页面的模型下拉使用。带 1 小时缓存,
失败时回退到 state.OPENROUTER_MODELS 静态清单。
"""
import logging
import re

import requests
import streamlit as st

from app.state import OPENROUTER_MODELS

MODELS_URL = "https://openrouter.ai/api/v1/models"
REQUEST_TIMEOUT = 15
MODELS_PER_SERIES = 2

# 系列定义: (id 前缀, 必须包含的关键字或空串)
# qwen 用 "max" 过滤掉 35b 等非旗舰小模型; 其余系列按前缀即可
# 中文别名优先复用 state.OPENROUTER_MODELS, 未登记的新模型用 API 原名兜底
SERIES_PREFIXES = (
    ("qwen/qwen", "max"),
    ("z-ai/glm-", ""),
    ("minimax/minimax-", ""),
    ("tencent/hy", ""),
    ("xiaomi/mimo-", ""),
    ("nvidia/nemotron-", ""),
    ("meta/muse-", ""),
)

# 这些后缀属于特殊部署变体, 不作为可选模型展示 (:free 保留)
_VARIANT_SUFFIX = re.compile(r":(tee|batch|exacto)$", re.IGNORECASE)
_EXTRA_VARIANT = re.compile(r"-(legal|ultraspeed|mopd)$", re.IGNORECASE)


def _isVariant(modelId):
    """是否是需要过滤的特殊部署变体。"""
    return bool(_VARIANT_SUFFIX.search(modelId) or _EXTRA_VARIANT.search(modelId))


def _displayName(modelId, apiName):
    """优先用已登记的中文别名, 否则用 API 原名。"""
    for name, mid in OPENROUTER_MODELS.items():
        if mid == modelId:
            return name
    return _toText(apiName) or modelId


def _toText(value):
    return "" if value is None else str(value).strip()


@st.cache_data(ttl="1h", show_spinner="正在获取 OpenRouter 模型列表...")
def _fetchModels():
    """拉取并按系列取最新模型, 返回 {显示名: model id}。失败返回空字典。"""
    try:
        resp = requests.get(MODELS_URL, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        items = resp.json().get("data", [])
    except Exception as e:
        logging.warning("获取 OpenRouter 模型列表失败: %s", e)
        return {}

    bySeries = {prefix: [] for prefix, _ in SERIES_PREFIXES}
    for item in items:
        if not isinstance(item, dict):
            continue
        modelId = _toText(item.get("id"))
        if not modelId or _isVariant(modelId):
            continue
        for prefix, keyword in SERIES_PREFIXES:
            if modelId.startswith(prefix) and (not keyword or keyword in modelId):
                bySeries[prefix].append(item)
                break

    result = {}
    for prefix, _ in SERIES_PREFIXES:
        models = sorted(bySeries[prefix], key=lambda m: m.get("created", 0) or 0, reverse=True)
        for item in models[:MODELS_PER_SERIES]:
            modelId = _toText(item.get("id"))
            if modelId:
                result[_displayName(modelId, item.get("name"))] = modelId
    return result


def getOpenRouterModels():
    """返回 OpenRouter 可选模型 {显示名: model id}, 接口失败时回退静态清单。"""
    models = _fetchModels()
    if models:
        return models
    return dict(OPENROUTER_MODELS)


def refreshOpenRouterModels():
    """清除缓存, 下次调用会重新拉取。用于手动刷新按钮。"""
    _fetchModels.clear()
