# coding utf-8
"""AI 接口 OpenAI 客户端构造。

国内模型接口（通义千问 / DeepSeek 等）走直连，不受系统代理开关影响。
"""
from functools import lru_cache

import httpx
from openai import OpenAI

# OpenAI SDK 默认超时较长（10 分钟）；传入自定义 http_client 时显式沿用，
# 避免退回 httpx 默认的 5 秒超时导致长回答被掐断。
_AI_TIMEOUT = httpx.Timeout(600.0, connect=10.0)


def make_openai_client(api_key, base_url, **kwargs):
    """构造 OpenAI 兼容客户端：国内接口一律强制直连，不受系统代理影响。"""
    http_client = httpx.Client(trust_env=False, timeout=_AI_TIMEOUT)
    return OpenAI(api_key=api_key, base_url=base_url, http_client=http_client, **kwargs)


@lru_cache(maxsize=8)
def make_cached_openai_client(api_key, base_url, **kwargs):
    """复用客户端，避免每次解析都新建 httpx 客户端（本机实测约 1 秒）。"""
    return make_openai_client(api_key=api_key, base_url=base_url, **kwargs)
