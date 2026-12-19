# -*- coding: utf-8 -*-
"""ViolationDemo 配置与密钥读取。

复用项目 aikeys 表中的 tyqw 密钥，使用本机 `.fernet.key` 解密，
保持 demo 可独立摘除；运行时仅依赖 mysql_pool 与项目根目录的密钥文件。
"""
import sys
from pathlib import Path

DEMO_DIR = Path(__file__).resolve().parent
ROOT = DEMO_DIR.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.services.crypto import decrypt_config  # noqa: E402

FONT_BOLD = ROOT / "Fonts" / "msyhbd.ttf"
SAMPLES_DIR = DEMO_DIR / "samples"

DASHSCOPE_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
VISION_MODEL = "qwen3-vl-plus"
KEY_NAME = "tyqw"


def get_tyqw_key() -> str:
    """从 aikeys 表读取并解密 tyqw（DashScope）密钥。"""
    from mysql_pool import get_connection

    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute("SELECT aikey FROM aikeys WHERE keyname = %s", (KEY_NAME,))
        row = cur.fetchone()
    finally:
        cur.close()
        conn.close()
    if not row or not row[0]:
        raise RuntimeError(f"aikeys 表中未找到密钥：{KEY_NAME}")
    return decrypt_config(row[0])
