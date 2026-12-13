# -*- coding: utf-8 -*-
"""把识别结果中的 bbox 画到原图上，生成注图。"""
from PIL import Image, ImageDraw, ImageFont

from . import config

_SEVERITY_COLORS = {
    "严重": (220, 38, 38),
    "一般": (234, 88, 12),
    "提示": (13, 148, 136),
}
_LABEL_BG = (17, 24, 39)
_LABEL_FG = (255, 255, 255)


def _load_font(size):
    try:
        return ImageFont.truetype(str(config.FONT_BOLD), size)
    except Exception:
        return ImageFont.load_default()


def annotate(image, violations):
    """返回带标注框的 PIL.Image；bbox 为 0~1000 相对坐标。"""
    out = image.convert("RGB").copy()
    draw = ImageDraw.Draw(out)
    width, height = out.size
    base = max(14, int(min(width, height) * 0.028))
    font = _load_font(base)

    for item in violations or []:
        bbox = item.get("bbox")
        if not bbox:
            continue
        try:
            x1, y1, x2, y2 = bbox
        except (TypeError, ValueError):
            continue
        x1 = max(0, min(width - 1, int(x1 / 1000 * width)))
        x2 = max(0, min(width - 1, int(x2 / 1000 * width)))
        y1 = max(0, min(height - 1, int(y1 / 1000 * height)))
        y2 = max(0, min(height - 1, int(y2 / 1000 * height)))
        if x2 <= x1 or y2 <= y1:
            continue

        color = _SEVERITY_COLORS.get(item.get("severity"), _SEVERITY_COLORS["一般"])
        draw.rectangle([x1, y1, x2, y2], outline=color, width=max(2, int(base * 0.18)))

        label = f"{item.get('type', '违章')} · {item.get('severity', '一般')}"
        text_box = draw.textbbox((0, 0), label, font=font)
        text_w = text_box[2] - text_box[0]
        text_h = text_box[3] - text_box[1]
        label_x = x1
        label_y = max(0, y1 - text_h - 8)
        draw.rectangle(
            [label_x, label_y, label_x + text_w + 14, label_y + text_h + 10],
            fill=_LABEL_BG,
        )
        draw.text((label_x + 7, label_y + 3), label, fill=_LABEL_FG, font=font)

    return out
