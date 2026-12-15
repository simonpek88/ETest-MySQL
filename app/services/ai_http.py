# coding utf-8
"""AI 接口 OpenAI 客户端构造。

国内模型接口（通义千问 / Kimi / DeepSeek / DashScope 等）走直连，
不受系统代理开关影响；OpenRouter 属于外网接口，保留走系统代理。
"""
import httpx
from openai import OpenAI

# OpenAI SDK 默认超时较长（10 分钟）；传入自定义 http_client 时显式沿用，
# 避免退回 httpx 默认的 5 秒超时导致长回答被掐断。
_AI_TIMEOUT = httpx.Timeout(600.0, connect=10.0)


def is_openrouter(base_url):
    """是否为需要走系统代理的 OpenRouter 外网接口。"""
    return "openrouter.ai" in str(base_url or "").lower()


def make_openai_client(api_key, base_url, **kwargs):
    """构造 OpenAI 兼容客户端：OpenRouter 走系统代理，其余国内接口强制直连。"""
    if is_openrouter(base_url):
        return OpenAI(api_key=api_key, base_url=base_url, **kwargs)
    http_client = httpx.Client(trust_env=False, timeout=_AI_TIMEOUT)
    return OpenAI(api_key=api_key, base_url=base_url, http_client=http_client, **kwargs)
