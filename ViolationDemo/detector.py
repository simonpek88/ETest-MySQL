# -*- coding: utf-8 -*-
"""调用 qwen-vl 识别现场照片，并把模型返回规范成结构化结果。"""
import base64
import io
import json
import re
from functools import lru_cache

import httpx
from openai import OpenAI

from . import config, prompts

_ALLOWED_SEVERITY = {"严重", "一般", "提示"}

_DASHSCOPE_TIMEOUT = httpx.Timeout(600.0, connect=10.0)


@lru_cache(maxsize=1)
def _get_client():
    # DashScope 为国内接口，强制直连，不受系统代理开关影响
    return OpenAI(
        api_key=config.get_tyqw_key(),
        base_url=config.DASHSCOPE_BASE_URL,
        http_client=httpx.Client(trust_env=False, timeout=_DASHSCOPE_TIMEOUT),
    )


def _extract_json(text):
    if not text:
        return None
    s = text.strip()
    s = re.sub(r"^```(?:json)?\s*", "", s)
    s = re.sub(r"\s*```$", "", s)
    start, end = s.find("{"), s.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        return json.loads(s[start:end + 1])
    except json.JSONDecodeError:
        return None


def _normalize(data):
    violations = []
    for item in data.get("violations") or []:
        if not isinstance(item, dict):
            continue
        bbox = item.get("bbox")
        if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
            try:
                bbox = [float(v) for v in bbox]
            except (TypeError, ValueError):
                bbox = None
        else:
            bbox = None
        severity = str(item.get("severity", "一般")).strip()
        if severity not in _ALLOWED_SEVERITY:
            severity = "一般"
        try:
            confidence = float(item.get("confidence", 0))
        except (TypeError, ValueError):
            confidence = 0.0
        violations.append({
            "type": str(item.get("type", "未分类违章")).strip(),
            "severity": severity,
            "bbox": bbox,
            "confidence": min(max(confidence, 0.0), 1.0),
            "evidence": str(item.get("evidence", "")).strip(),
            "suggestion": str(item.get("suggestion", "")).strip(),
        })
    return {
        "scene": str(data.get("scene", "")).strip(),
        "summary": str(data.get("summary", "")).strip(),
        "violations": violations,
    }


def detect(image):
    """image 为 PIL.Image，返回规范化的识别结果字典。"""
    try:
        buf = io.BytesIO()
        image.convert("RGB").save(buf, format="JPEG", quality=88)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        response = _get_client().chat.completions.create(
            model=config.VISION_MODEL,
            messages=[
                {"role": "system", "content": prompts.SYSTEM_PROMPT},
                {"role": "user", "content": [
                    {"type": "text", "text": prompts.USER_PROMPT},
                    {"type": "image_url", "image_url": {
                        "url": f"data:image/jpeg;base64,{b64}"}},
                ]},
            ],
            temperature=0.1,
            max_tokens=1400,
        )
        content = response.choices[0].message.content
        data = _extract_json(content)
        if data is None:
            return {
                "_error": "模型返回内容无法解析为 JSON",
                "raw": (content or "")[:600],
            }
        return _normalize(data)
    except Exception as exc:
        return {"_error": f"{type(exc).__name__}: {exc}"}
