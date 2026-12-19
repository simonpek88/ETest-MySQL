# coding utf-8
"""本地密钥加密与用户密码哈希。

- aikeys 等配置使用 Fernet 对称加密，密钥只存本机 `.fernet.key`，不进版本库。
- 用户密码使用 Argon2id 哈希，数据库只存哈希，不再存可逆密文。
"""
import base64

from argon2 import PasswordHasher
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.paths import FERNET_KEY_FILE

_hasher = PasswordHasher()


def generate_fernet_key(force=False):
    """生成本机 Fernet 密钥；迁移脚本调用，应用运行时不自动生成。"""
    if FERNET_KEY_FILE.exists() and not force:
        raise RuntimeError(f"密钥文件已存在：{FERNET_KEY_FILE}")
    key = Fernet.generate_key()
    FERNET_KEY_FILE.write_bytes(key)
    return key


def _key_bytes():
    if not FERNET_KEY_FILE.exists():
        raise RuntimeError(f"未找到本地密钥文件：{FERNET_KEY_FILE}")
    key = FERNET_KEY_FILE.read_bytes().strip()
    if not key:
        raise RuntimeError(f"本地密钥文件为空：{FERNET_KEY_FILE}")
    return key


def _fernet():
    return Fernet(_key_bytes())


def backup_fernet():
    """从本机密钥派生备份专用子密钥，避免备份和 aikeys 共用同一把密钥。"""
    raw = base64.urlsafe_b64decode(_key_bytes())
    derived = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=b"etest-db-backup",
        info=b"etest-db-backup-v1",
    ).derive(raw)
    return Fernet(base64.urlsafe_b64encode(derived))


def encrypt_config(value):
    """加密配置值，返回可直接存库的 Fernet token 字符串。"""
    return _fernet().encrypt(str(value).encode("utf-8")).decode("ascii")


def decrypt_config(token):
    """解密配置值；token 无效时抛异常，由调用方决定如何处理。"""
    return _fernet().decrypt(str(token).encode("ascii")).decode("utf-8")


def hash_password(password):
    """生成 Argon2id 密码哈希。"""
    return _hasher.hash(str(password))


def verify_password(password, hashed):
    """校验密码；任何异常都视为校验失败。"""
    try:
        return _hasher.verify(str(hashed), str(password))
    except Exception:
        return False
