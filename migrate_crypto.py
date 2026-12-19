# coding utf-8
"""一次性加密迁移：aikeys 改 Fernet，用户密码改 Argon2id。

用法：
    python migrate_crypto.py migrate          # 执行迁移（旧密文存回滚表）
    python migrate_crypto.py rollback         # 从回滚表恢复旧密文
    python migrate_crypto.py drop-rollback    # 验证通过后删除回滚表

迁移全程在内存中解密→重加密，不落明文；日志只记录条数和名称。
"""
import argparse
import base64
import sys
from datetime import datetime

from mysql_pool import get_connection

from app.paths import SALT_FILE
from app.services.crypto import (decrypt_config, encrypt_config,
                                 generate_fernet_key, hash_password,
                                 verify_password)
from commFunc import decrypt

AI_ROLLBACK = "aikeys_crypto_rollback"
USER_ROLLBACK = "users_crypto_rollback"


def _master_key():
    if not SALT_FILE.exists():
        raise RuntimeError(f"未找到主密钥文件：{SALT_FILE}")
    key = SALT_FILE.read_text(encoding="utf-8").rstrip("\r\n")
    if not key:
        raise RuntimeError(f"主密钥文件为空：{SALT_FILE}")
    return key


def _is_old_aes(value):
    try:
        return base64.b64decode(str(value))[:8] == b"Salted__"
    except Exception:
        return False


def _prepare_schema(cur):
    cur.execute("ALTER TABLE aikeys MODIFY COLUMN aikey TEXT")
    cur.execute(
        f"CREATE TABLE IF NOT EXISTS {AI_ROLLBACK} ("
        "ID INT AUTO_INCREMENT PRIMARY KEY, keyname TINYTEXT, old_value TEXT, "
        "migrated_at DATETIME)"
    )
    cur.execute(
        f"CREATE TABLE IF NOT EXISTS {USER_ROLLBACK} ("
        "ID INT AUTO_INCREMENT PRIMARY KEY, userName INT, old_value TEXT, "
        "migrated_at DATETIME)"
    )


def migrate():
    master = _master_key()
    generate_fernet_key()
    conn = get_connection()
    cur = conn.cursor()
    try:
        _prepare_schema(cur)
        conn.commit()

        now = datetime.now()
        ai_done, ai_skip = 0, 0
        cur.execute("SELECT ID, keyname, aikey FROM aikeys")
        for row_id, keyname, encrypted in cur.fetchall():
            if not _is_old_aes(encrypted):
                ai_skip += 1
                continue
            plain = decrypt(encrypted.encode("utf-8"), master).decode("utf-8")
            new_token = encrypt_config(plain)
            if decrypt_config(new_token) != plain:
                raise RuntimeError(f"aikey 校验失败：{keyname}")
            cur.execute(
                f"INSERT INTO {AI_ROLLBACK}(keyname, old_value, migrated_at) VALUES(%s, %s, %s)",
                (keyname, encrypted, now),
            )
            cur.execute("UPDATE aikeys SET aikey = %s WHERE ID = %s", (new_token, row_id))
            ai_done += 1

        user_done, user_skip = 0, 0
        cur.execute("SELECT ID, userName, userPassword FROM users")
        for row_id, username, encrypted in cur.fetchall():
            if not _is_old_aes(encrypted):
                user_skip += 1
                continue
            plain = decrypt(encrypted.encode("utf-8"), master).decode("utf-8")
            new_hash = hash_password(plain)
            if not verify_password(plain, new_hash):
                raise RuntimeError(f"密码校验失败：{username}")
            cur.execute(
                f"INSERT INTO {USER_ROLLBACK}(userName, old_value, migrated_at) VALUES(%s, %s, %s)",
                (username, encrypted, now),
            )
            cur.execute("UPDATE users SET userPassword = %s WHERE ID = %s", (new_hash, row_id))
            user_done += 1

        conn.commit()
        print(f"aikeys: 迁移 {ai_done} 条，跳过 {ai_skip} 条")
        print(f"用户密码: 迁移 {user_done} 条，跳过 {user_skip} 条")
        print("旧密文已存回滚表；验证通过前请勿删除")
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


def rollback():
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(f"SELECT keyname, old_value FROM {AI_ROLLBACK}")
        for keyname, old_value in cur.fetchall():
            cur.execute("UPDATE aikeys SET aikey = %s WHERE keyname = %s", (old_value, keyname))
        cur.execute(f"SELECT userName, old_value FROM {USER_ROLLBACK}")
        for username, old_value in cur.fetchall():
            cur.execute("UPDATE users SET userPassword = %s WHERE userName = %s", (old_value, username))
        conn.commit()
        print("旧密文已恢复；请同步回退代码后再启动应用")
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


def drop_rollback():
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(f"DROP TABLE IF EXISTS {AI_ROLLBACK}")
        cur.execute(f"DROP TABLE IF EXISTS {USER_ROLLBACK}")
        conn.commit()
        print("回滚表已删除")
    finally:
        cur.close()
        conn.close()


def main():
    parser = argparse.ArgumentParser(description="加密迁移工具")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("migrate", help="迁移 aikeys 与用户密码")
    sub.add_parser("rollback", help="从回滚表恢复旧密文")
    sub.add_parser("drop-rollback", help="验证通过后删除回滚表")
    args = parser.parse_args()
    if args.cmd == "migrate":
        migrate()
    elif args.cmd == "rollback":
        rollback()
    elif args.cmd == "drop-rollback":
        drop_rollback()


if __name__ == "__main__":
    main()
