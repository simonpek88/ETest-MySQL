# coding utf-8
"""本地大模型（llama.cpp llama-server）的连接配置与文本清理。

模型服务由本机独立启动，项目只通过 OpenAI 兼容接口调用；地址与模型别名
可用环境变量 ETEST_LOCAL_LLM_URL / ETEST_LOCAL_LLM_MODEL 覆盖。
"""
import os
import re
import socket
from urllib.parse import urlsplit

DEFAULT_BASE_URL = "http://127.0.0.1:8766/v1"
DEFAULT_MODEL = "qwen3.5-4b-local"

_THINK_BLOCK_RE = re.compile(r"<think\b[^>]*>.*?</think\s*>", re.IGNORECASE | re.DOTALL)
_THINK_START_RE = re.compile(r"<think\b", re.IGNORECASE)


def get_local_config():
    return {
        "base_url": os.getenv("ETEST_LOCAL_LLM_URL", DEFAULT_BASE_URL).rstrip("/"),
        "model": os.getenv("ETEST_LOCAL_LLM_MODEL", DEFAULT_MODEL),
    }


def local_server_available(timeout=0.3):
    """只对本地端口做一次 TCP 探活，不构造 HTTP 客户端，登录时调用几乎无感。"""
    try:
        parts = urlsplit(get_local_config()["base_url"])
        host = parts.hostname or "127.0.0.1"
        port = parts.port or (443 if parts.scheme == "https" else 80)
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except (OSError, ValueError):
        return False


def strip_think(text):
    """剥掉 Qwen3 系列可能夹带的 <think>...</think> 思考块，避免破坏 JSON 解析。"""
    value = "" if text is None else str(text)
    value = _THINK_BLOCK_RE.sub("", value)
    unfinished = _THINK_START_RE.search(value)
    if unfinished:
        value = value[:unfinished.start()]
    return value.strip()
