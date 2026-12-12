# -*- coding: utf-8 -*-
"""数据库压缩加密备份 / 恢复工具。

用法：
    python db_tool.py init                 # 初始化备份密码（加密写入 aikeys 表的 bskey）
    python db_tool.py backup               # 备份数据库、gzip 压缩并加密，输出到 DB/MySQL_Backup/
    python db_tool.py restore <时间戳>      # 解密（必要时解压）并恢复（手工输入密码）

格式说明：
    新备份流程为 mysqldump -> gzip -> AES-256-CBC，文件名仍为 .sql.enc。
    恢复时按 gzip 魔数自动识别：新备份先解压，旧备份直接按明文 SQL 导入，
    因此已有历史备份仍可正常恢复。

加密说明：
    复用与 commFunc.encrypt/decrypt 相同的算法（MD5 派生 + AES-CBC，Salted__ 格式），
    但采用流式分块处理，适合大文件，且格式与现有密钥存储完全兼容。
"""
import argparse
import base64
import getpass
import shutil
import subprocess
import sys
import tempfile
import zlib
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
KEY_SALT_FILE = ROOT / ".key.salt"       # 主密钥文件（不纳入版本控制）
BKEY = "bskey"                           # 备份密码 keyname
CHUNK = 1024 * 1024                      # 流式加解密分块大小（1MB）
GZIP_LEVEL = 6                           # gzip 压缩级别（6 已接近 9 的压缩率且更快）
GZIP_MAGIC = b"\x1f\x8b"                 # gzip 文件头魔数，用于兼容旧版未压缩备份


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
# 流式 gzip 压缩 / 解压（先压缩再加密，恢复时自动识别旧版未压缩备份）
# ---------------------------------------------------------------------------

class _TransformReader:
    """把源流按块变换后暴露为可读流，供 encrypt_stream 等函数消费。"""

    def __init__(self, source, transform, flush):
        self._source = source
        self._transform = transform
        self._flush = flush
        self._buffer = b""
        self._eof = False

    def read(self, size=-1):
        if size is None or size < 0:
            parts = [self._buffer]
            self._buffer = b""
            while not self._eof:
                block = self._source.read(CHUNK)
                if not block:
                    parts.append(self._flush())
                    self._eof = True
                    break
                parts.append(self._transform(block))
            return b"".join(parts)

        if size == 0:
            return b""

        while len(self._buffer) < size and not self._eof:
            block = self._source.read(CHUNK)
            if not block:
                self._buffer += self._flush()
                self._eof = True
                break
            self._buffer += self._transform(block)

        out = self._buffer[:size]
        self._buffer = self._buffer[size:]
        return out


def _gzip_compress_reader(fin):
    """返回一个读取 fin、输出 gzip 流的只读对象。"""
    compressor = zlib.compressobj(GZIP_LEVEL, zlib.DEFLATED, 16 + zlib.MAX_WBITS)
    return _TransformReader(fin, compressor.compress, compressor.flush)


def _gzip_decompress_reader(fin):
    """返回一个读取 gzip 流、输出原始 SQL 的只读对象。

    结束时校验 eof，避免 gzip 尾部被截断时静默输出不完整 SQL。
    """
    decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)

    def finish():
        tail = decompressor.flush()
        if not decompressor.eof:
            raise zlib.error("gzip 流不完整或已损坏")
        return tail

    return _TransformReader(fin, decompressor.decompress, finish)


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


def _read_master_key():
    """从项目根目录的 .key.salt 读取主密钥（仅去掉行尾换行）。"""
    if not KEY_SALT_FILE.exists():
        raise RuntimeError(f"未找到主密钥文件：{KEY_SALT_FILE}")
    key = KEY_SALT_FILE.read_text(encoding="utf-8").rstrip("\r\n")
    if not key:
        raise RuntimeError(f"主密钥文件为空：{KEY_SALT_FILE}")
    return key


def _read_backup_password():
    """从 aikeys 表读取 bskey，并用 .key.salt 中的主密钥解密得到备份密码。"""
    conn = _get_db_conn()
    try:
        bskey_enc = _read_key(conn, BKEY)
        if not bskey_enc:
            raise RuntimeError("aikeys 表缺少 bskey，请先运行 `python db_tool.py init`")
        return decrypt_str(bskey_enc, _read_master_key()).decode("utf-8")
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
        enc = encrypt_str(password, _read_master_key())
        with conn.cursor() as cur:
            cur.execute("DELETE FROM aikeys WHERE keyname = %s", (BKEY,))
            cur.execute("INSERT INTO aikeys (keyname, aikey) VALUES (%s, %s)", (BKEY, enc))
        conn.commit()
    finally:
        conn.close()
    print(f"已将备份密码加密写入 aikeys 表（keyname={BKEY}）")


def do_backup():
    """执行一次压缩加密备份，返回 (enc_path, enc_name)。

    流程：mysqldump -> gzip -> AES-256-CBC。先写同目录临时文件，
    确认 mysqldump 成功后再原子替换为目标文件，避免留下半截备份。
    """
    password = _read_backup_password()
    ts = datetime.now().strftime("%Y%m%d%H%M%S")
    enc_name = f"ETest-MySQL_Backup_{ts}.sql.enc"
    enc_path = BACKUP_DIR / enc_name
    tmp_path = enc_path.with_name(enc_name + ".tmp")
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)

    err_file = tempfile.TemporaryFile()
    proc = subprocess.Popen(
        ["mysqldump", "--defaults-file=.mysql.cnf", "--databases", DB_NAME],
        stdout=subprocess.PIPE,
        stderr=err_file,
        cwd=str(ROOT),
    )
    try:
        with open(tmp_path, "wb") as fout:
            encrypt_stream(_gzip_compress_reader(proc.stdout), fout, password)

        ret = proc.wait()
        err_file.seek(0)
        stderr = err_file.read().decode("utf-8", "ignore")
        if ret != 0:
            raise RuntimeError(f"mysqldump 失败：{stderr.strip()}")

        tmp_path.replace(enc_path)
        return enc_path, enc_name
    except Exception:
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        tmp_path.unlink(missing_ok=True)
        raise
    finally:
        proc.stdout.close()
        err_file.close()


def cmd_backup():
    enc_path, enc_name = do_backup()
    print(f"备份完成：{enc_name}（{enc_path.stat().st_size / 1024:.0f} KB）")


def cmd_restore(timestamp):
    password = getpass.getpass("请输入备份解密密码：")
    enc_name = f"ETest-MySQL_Backup_{timestamp}.sql.enc"
    enc_path = BACKUP_DIR / enc_name
    if not enc_path.exists():
        raise RuntimeError(f"未找到备份文件：{enc_path}")

    err_file = tempfile.TemporaryFile()
    proc = subprocess.Popen(
        ["mysql", "--defaults-file=.mysql.cnf"],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=err_file,
        cwd=str(ROOT),
    )
    broken_pipe = False
    try:
        with open(enc_path, "rb") as fin, \
                tempfile.SpooledTemporaryFile(max_size=64 * CHUNK) as plain:
            decrypt_stream(fin, plain, password)
            plain.seek(0)
            magic = plain.read(2)
            plain.seek(0)

            try:
                if magic == GZIP_MAGIC:
                    try:
                        shutil.copyfileobj(_gzip_decompress_reader(plain), proc.stdin, CHUNK)
                    except zlib.error as exc:
                        raise RuntimeError(f"备份解压失败，文件可能损坏：{exc}") from exc
                else:
                    head = plain.read(64)
                    plain.seek(0)
                    if not (head.startswith(b"--") or head.startswith(b"/*")
                            or head.startswith(b"CREATE") or head.startswith(b"DROP")):
                        raise RuntimeError("解密后的数据既不是 gzip 也不是 SQL，密码可能不正确")
                    shutil.copyfileobj(plain, proc.stdin, CHUNK)
            except BrokenPipeError:
                broken_pipe = True

        try:
            proc.stdin.close()
        except BrokenPipeError:
            broken_pipe = True
        ret = proc.wait()
        err_file.seek(0)
        stderr = err_file.read().decode("utf-8", "ignore")
        if ret != 0 or broken_pipe:
            raise RuntimeError(f"mysql 导入失败：{stderr.strip() or '进程提前退出'}")
    except Exception:
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        raise
    finally:
        try:
            proc.stdin.close()
        except BrokenPipeError:
            pass
        err_file.close()

    print(f"恢复完成：{enc_name}")


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="数据库压缩加密备份 / 恢复工具")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init", help="初始化备份密码（加密写入 aikeys.bskey）")
    sub.add_parser("backup", help="备份数据库、gzip 压缩并加密")
    p_restore = sub.add_parser("restore", help="解密（必要时解压）并恢复数据库")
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
