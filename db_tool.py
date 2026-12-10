# -*- coding: utf-8 -*-
"""数据库加密备份 / 恢复工具。

用法：
    python db_tool.py init                 # 初始化备份密码（加密写入 aikeys 表的 bskey）
    python db_tool.py backup               # 备份数据库并加密，输出到 DB/MySQL_Backup/
    python db_tool.py restore <时间戳>      # 解密并恢复（手工输入密码）

加密说明：
    复用与 commFunc.encrypt/decrypt 相同的算法（MD5 派生 + AES-CBC，Salted__ 格式），
    但采用流式分块处理，适合大文件，且格式与现有密钥存储完全兼容。
"""
import argparse
import base64
import getpass
import subprocess
import sys
from datetime import datetime
from hashlib import md5
from pathlib import Path

from Crypto import Random
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad, unpad

# 项目根目录（脚本所在目录），后续路径均以此为基准，不写死绝对路径
ROOT = Path(__file__).resolve().parent
MYSQL_CNF = ROOT / ".mysql.cnf"          # MySQL 登录配置（供 pymysql 读取）
BACKUP_DIR = ROOT / "DB" / "MySQL_Backup"  # 备份输出目录
DB_NAME = "etest-mysql"
KEY_TEXT = "key_text"                    # 主密钥 keyname
BKEY = "bskey"                           # 备份密码 keyname
CHUNK = 1024 * 1024                      # 流式加解密分块大小（1MB）


# ---------------------------------------------------------------------------
# 加密（与 commFunc.encrypt/decrypt 算法一致，流式分块版本）
# ---------------------------------------------------------------------------

def _bytes_to_key(data, salt, output=48):
    """由口令 + 盐派生密钥（与 commFunc.bytes_to_key 一致）。"""
    data = data.encode("utf-8")
    assert len(salt) == 8, len(salt)
    data += salt
    key = md5(data).digest()
    final_key = key
    while len(final_key) < output:
        key = md5(key + data).digest()
        final_key += key
    return final_key[:output]


def _derive(passphrase, salt):
    key_iv = _bytes_to_key(passphrase, salt, 32 + 16)
    return key_iv[:32], key_iv[32:]


def encrypt_str(message, passphrase):
    """加密短字符串，返回 base64 字符串（与 commFunc.encrypt 同格式）。"""
    salt = Random.new().read(8)
    key, iv = _derive(passphrase, salt)
    aes = AES.new(key, AES.MODE_CBC, iv)
    raw = aes.encrypt(pad(message.encode("utf-8"), 16))
    return base64.b64encode(b"Salted__" + salt + raw).decode("ascii")


def decrypt_str(encrypted, passphrase):
    """解密短字符串（与 commFunc.decrypt 同格式），返回 bytes。"""
    data = base64.b64decode(encrypted)
    if data[:8] != b"Salted__":
        raise ValueError("无效的加密数据")
    salt = data[8:16]
    key, iv = _derive(passphrase, salt)
    aes = AES.new(key, AES.MODE_CBC, iv)
    return unpad(aes.decrypt(data[16:]), 16)


def encrypt_stream(fin, fout, passphrase):
    """流式加密：从 fin 读取，加密后写入 fout。"""
    salt = Random.new().read(8)
    key, iv = _derive(passphrase, salt)
    aes = AES.new(key, AES.MODE_CBC, iv)
    fout.write(b"Salted__" + salt)

    buffer = b""
    while True:
        chunk = fin.read(CHUNK)
        if not chunk:
            break
        buffer += chunk
        n = (len(buffer) // 16) * 16
        if n:
            fout.write(aes.encrypt(buffer[:n]))
            buffer = buffer[n:]
    fout.write(aes.encrypt(pad(buffer, 16)))


def decrypt_stream(fin, fout, passphrase):
    """流式解密：从 fin 读取，解密后写入 fout。"""
    header = fin.read(16)
    if len(header) < 16 or header[:8] != b"Salted__":
        raise ValueError("无效的加密文件（缺少 Salted__ 头）")
    salt = header[8:16]
    key, iv = _derive(passphrase, salt)
    aes = AES.new(key, AES.MODE_CBC, iv)

    prev = b""
    while True:
        chunk = fin.read(CHUNK)
        if not chunk:
            break
        if prev:
            fout.write(aes.decrypt(prev))
        prev = chunk
    if prev:
        try:
            fout.write(unpad(aes.decrypt(prev), 16))
        except ValueError as exc:
            raise ValueError("解密失败，密码可能不正确") from exc


# ---------------------------------------------------------------------------
# 读取 aikeys 表中的 bskey
# ---------------------------------------------------------------------------

def _get_db_conn():
    import pymysql
    return pymysql.connect(read_default_file=str(MYSQL_CNF), database=DB_NAME)


def _read_key(conn, keyname):
    with conn.cursor() as cur:
        cur.execute("SELECT aikey FROM aikeys WHERE keyname = %s", (keyname,))
        row = cur.fetchone()
        return row[0] if row else None


def _read_backup_password():
    """从 aikeys 表读取 bskey，并用主密钥解密得到备份密码。"""
    conn = _get_db_conn()
    try:
        key_text = _read_key(conn, KEY_TEXT)
        if not key_text:
            raise RuntimeError("aikeys 表缺少 key_text 主密钥")
        bskey_enc = _read_key(conn, BKEY)
        if not bskey_enc:
            raise RuntimeError("aikeys 表缺少 bskey，请先运行 `python db_tool.py init`")
        return decrypt_str(bskey_enc, key_text).decode("utf-8")
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 命令实现
# ---------------------------------------------------------------------------

def cmd_init():
    password = getpass.getpass("请输入备份密码（用于加密数据库备份）：")
    confirm = getpass.getpass("请再次输入确认：")
    if password != confirm:
        raise RuntimeError("两次输入不一致")
    if not password:
        raise RuntimeError("密码不能为空")

    conn = _get_db_conn()
    try:
        key_text = _read_key(conn, KEY_TEXT)
        if not key_text:
            raise RuntimeError("aikeys 表缺少 key_text 主密钥")
        enc = encrypt_str(password, key_text)
        with conn.cursor() as cur:
            cur.execute("DELETE FROM aikeys WHERE keyname = %s", (BKEY,))
            cur.execute("INSERT INTO aikeys (keyname, aikey) VALUES (%s, %s)", (BKEY, enc))
        conn.commit()
    finally:
        conn.close()
    print(f"已将备份密码加密写入 aikeys 表（keyname={BKEY}）")


def do_backup():
    """执行一次加密备份，返回 (enc_path, enc_name)。"""
    password = _read_backup_password()
    ts = datetime.now().strftime("%Y%m%d%H%M%S")
    enc_name = f"ETest-MySQL_Backup_{ts}.sql.enc"
    enc_path = BACKUP_DIR / enc_name
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)

    proc = subprocess.Popen(
        ["mysqldump", "--defaults-file=.mysql.cnf", "--databases", DB_NAME],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=str(ROOT),
    )
    try:
        with open(enc_path, "wb") as fout:
            encrypt_stream(proc.stdout, fout, password)
    except Exception:
        proc.kill()
        enc_path.unlink(missing_ok=True)
        raise
    finally:
        proc.stdout.close()

    stderr = proc.stderr.read().decode("utf-8", "ignore")
    proc.stderr.close()
    ret = proc.wait()
    if ret != 0:
        enc_path.unlink(missing_ok=True)
        raise RuntimeError(f"mysqldump 失败：{stderr.strip()}")

    return enc_path, enc_name


def cmd_backup():
    _enc_path, enc_name = do_backup()
    print(f"备份完成：{enc_name}")


def cmd_restore(timestamp):
    password = getpass.getpass("请输入备份解密密码：")
    enc_name = f"ETest-MySQL_Backup_{timestamp}.sql.enc"
    enc_path = BACKUP_DIR / enc_name
    if not enc_path.exists():
        raise RuntimeError(f"未找到备份文件：{enc_path}")

    proc = subprocess.Popen(
        ["mysql", "--defaults-file=.mysql.cnf"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=str(ROOT),
    )
    try:
        with open(enc_path, "rb") as fin:
            decrypt_stream(fin, proc.stdin, password)
    except Exception:
        proc.kill()
        raise
    finally:
        proc.stdin.close()

    stderr = proc.stderr.read().decode("utf-8", "ignore")
    proc.stderr.close()
    ret = proc.wait()
    if ret != 0:
        raise RuntimeError(f"mysql 导入失败：{stderr.strip()}")

    print(f"恢复完成：{enc_name}")


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="数据库加密备份 / 恢复工具")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init", help="初始化备份密码（加密写入 aikeys.bskey）")
    sub.add_parser("backup", help="备份数据库并加密")
    p_restore = sub.add_parser("restore", help="解密并恢复数据库")
    p_restore.add_argument("timestamp", help="备份时间戳，例如 20261210170926")

    args = parser.parse_args()

    try:
        if args.cmd == "init":
            cmd_init()
        elif args.cmd == "backup":
            cmd_backup()
        elif args.cmd == "restore":
            cmd_restore(args.timestamp)
    except KeyboardInterrupt:
        print("\n已取消", file=sys.stderr)
        sys.exit(130)
    except Exception as exc:
        print(f"错误：{exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
