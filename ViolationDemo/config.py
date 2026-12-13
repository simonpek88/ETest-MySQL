# -*- coding: utf-8 -*-
"""ViolationDemo 配置与密钥读取。

复用项目 aikeys 表中的 tyqw 密钥，但不 import commFunc / app.* 业务模块，
保持 demo 可独立摘除。运行时仅依赖 mysql_pool 与项目根目录的 .key.salt。
"""
import base64
import sys
from hashlib import md5
from pathlib import Path

from Crypto.Cipher import AES

DEMO_DIR = Path(__file__).resolve().parent
ROOT = DEMO_DIR.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SALT_FILE = ROOT / ".key.salt"
FONT_BOLD = ROOT / "Fonts" / "msyhbd.ttf"
SAMPLES_DIR = DEMO_DIR / "samples"

DASHSCOPE_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
VISION_MODEL = "qwen3-vl-plus"
KEY_NAME = "tyqw"


def _read_master_key() -> str:
    if not SALT_FILE.exists():
        raise RuntimeError(f"未找到主密钥文件：{SALT_FILE}")
    key = SALT_FILE.read_text(encoding="utf-8").rstrip("\r\n")
    if not key:
        raise RuntimeError(f"主密钥文件为空：{SALT_FILE}")
    return key


def _bytes_to_key(data, salt, output=48):
    data = data.encode("utf-8")
    assert len(salt) == 8
    data += salt
    key = md5(data).digest()
    final_key = key
    while len(final_key) < output:
        key = md5(key + data).digest()
        final_key += key
    return final_key[:output]


def _unpad(data):
    return data[:-(data[-1] if isinstance(data[-1], int) else ord(data[-1]))]


def _decrypt(encrypted, passphrase) -> bytes:
    encrypted = base64.b64decode(encrypted)
    assert encrypted[0:8] == b"Salted__"
    salt = encrypted[8:16]
    key_iv = _bytes_to_key(passphrase, salt, 32 + 16)
    key, iv = key_iv[:32], key_iv[32:]
    aes = AES.new(key, AES.MODE_CBC, iv)
    return _unpad(aes.decrypt(encrypted[16:]))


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
    return _decrypt(row[0], _read_master_key()).decode("utf-8")
