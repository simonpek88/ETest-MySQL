# -*- coding: utf-8 -*-
"""数据库压缩加密备份 / 恢复工具。

用法：
    python db_tool.py init                 # 初始化备份密码（加密写入 aikeys 表的 bskey）
    python db_tool.py backup               # 备份数据库、gzip 压缩并加密，输出到 DB/MySQL_Backup/
    python db_tool.py restore <时间戳>      # 解密（必要时解压）并恢复（手工输入密码）

格式说明：
    新备份流程为 mysqldump -> gzip -> AES-256-CBC，文件名仍为 .sql.enc。
    恢复时按 gzip 魔数自动识别：新备份先解压，旧备份直接按明文 SQL 导入，
    因此已有历史备份仍可正常恢复。备份会生成同名 .sha256 校验文件并在完成后回读自检；
    恢复前自动保存当前库快照（文件名带 `_snapshot` 标识），并校验备份文件与解密后 SQL 的完整性。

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
from hashlib import md5, sha256
if sys.platform == "win32":
    import msvcrt
else:
    msvcrt = None
from Crypto import Random
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad, unpad

from mysql_pool import get_connection

from app.paths import BACKUP_DIR, ROOT, SALT_FILE

# 路径常量统一由 app.paths 提供（以项目根目录为基准，不写死绝对路径）
DB_NAME = "etest-mysql"
BKEY = "bskey"                           # 备份密码 keyname
CHUNK = 1024 * 1024                      # 流式加解密分块大小（1MB）
GZIP_LEVEL = 6                           # gzip 压缩级别（6 已接近 9 的压缩率且更快）
GZIP_MAGIC = b"\x1f\x8b"                 # gzip 文件头魔数，用于兼容旧版未压缩备份
DUMP_EOF_MARK = b"-- Dump completed on"   # mysqldump 结束标记，用于校验 SQL 完整性


def input_password(prompt):
    """读取密码，按输入长度回显 *，退格可删除；非 Windows 退化为 getpass。"""
    if msvcrt is None:
        return getpass.getpass(prompt)
    sys.stdout.write(prompt)
    sys.stdout.flush()
    chars = []
    while True:
        ch = msvcrt.getwch()
        if ch in ("\r", "\n"):
            sys.stdout.write("\n")
            break
        if ch == "\x03":
            sys.stdout.write("\n")
            raise KeyboardInterrupt
        if ch in ("\x08", "\x7f"):
            if chars:
                chars.pop()
                sys.stdout.write("\b \b")
                sys.stdout.flush()
            continue
        if ch in ("\x00", "\xe0"):
            msvcrt.getwch()
            continue
        if ch < " ":
            continue
        chars.append(ch)
        sys.stdout.write("*")
        sys.stdout.flush()
    return "".join(chars)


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
# 备份完整性校验（SHA256 校验文件 + 备份后回读自检）
# ---------------------------------------------------------------------------

def _hash_stream(stream):
    """计算流中剩余内容的 SHA256，计算后回到调用前的位置。"""
    start = stream.tell()
    stream.seek(0)
    digest = sha256()
    while True:
        chunk = stream.read(CHUNK)
        if not chunk:
            break
        digest.update(chunk)
    stream.seek(start)
    return digest.hexdigest()


def _sha256_file(path):
    with open(path, "rb") as fin:
        return _hash_stream(fin)


def _checksum_path(enc_path):
    return enc_path.with_name(enc_path.name + ".sha256")


def _read_checksums(enc_path):
    """读取 .sha256 校验文件；不存在返回 None。"""
    path = _checksum_path(enc_path)
    if not path.exists():
        return None
    result = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            result[key.strip()] = value.strip()
    return result


def _write_checksums(enc_path, sql_hash):
    """记录加密文件与明文 SQL 的 SHA256。"""
    _checksum_path(enc_path).write_text(
        f"ENC_SHA256={_sha256_file(enc_path)}\nSQL_SHA256={sql_hash}\n",
        encoding="utf-8",
    )


def _verify_backup(enc_path, password):
    """回读解密并解压备份，校验 SQL 完整性，返回明文 SQL 的 SHA256。"""
    with enc_path.open("rb") as fin:
        plain = tempfile.SpooledTemporaryFile(max_size=64 * CHUNK)
        decrypt_stream(fin, plain, password)
        plain.seek(0)
        magic = plain.read(2)
        plain.seek(0)
        if magic == GZIP_MAGIC:
            reader = _gzip_decompress_reader(plain)  # finish() 会校验 gzip 尾部
        else:
            head = plain.read(64)
            plain.seek(0)
            if not (head.startswith(b"--") or head.startswith(b"/*")
                    or head.startswith(b"CREATE") or head.startswith(b"DROP")):
                raise RuntimeError("备份内容既不是 gzip 也不是 SQL，密码可能不正确")
            reader = plain
        digest = sha256()
        tail = b""
        while True:
            chunk = reader.read(CHUNK)
            if not chunk:
                break
            digest.update(chunk)
            tail = (tail + chunk[-128:])[-128:]
    if DUMP_EOF_MARK not in tail:
        raise RuntimeError("备份 SQL 不完整：未找到 mysqldump 结束标记")
    return digest.hexdigest()


# ---------------------------------------------------------------------------
# 读取 aikeys 表中的 bskey
# ---------------------------------------------------------------------------

def _get_db_conn():
    return get_connection()


def _read_key(conn, keyname):
    with conn.cursor() as cur:
        cur.execute("SELECT aikey FROM aikeys WHERE keyname = %s", (keyname,))
        row = cur.fetchone()
        return row[0] if row else None


def _read_master_key():
    """从项目根目录的 .key.salt 读取主密钥（仅去掉行尾换行）。"""
    if not SALT_FILE.exists():
        raise RuntimeError(f"未找到主密钥文件：{SALT_FILE}")
    key = SALT_FILE.read_text(encoding="utf-8").rstrip("\r\n")
    if not key:
        raise RuntimeError(f"主密钥文件为空：{SALT_FILE}")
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
    password = input_password("请输入备份密码（用于加密数据库备份）：")
    confirm = input_password("请再次输入确认：")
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


def do_backup(snapshot=False):
    """执行一次压缩加密备份，返回 (enc_path, enc_name)。

    snapshot=True 时文件名带 `_snapshot` 后缀，用于恢复前自动留快照。
    流程：mysqldump -> gzip -> AES-256-CBC。先写同目录临时文件，
    确认 mysqldump 成功后再原子替换为目标文件，避免留下半截备份。
    """
    password = _read_backup_password()
    ts = datetime.now().strftime("%Y%m%d%H%M%S")
    suffix = "_snapshot" if snapshot else ""
    enc_name = f"ETest-MySQL_Backup_{ts}{suffix}.sql.enc"
    enc_path = BACKUP_DIR / enc_name
    tmp_path = enc_path.with_name(enc_name + ".tmp")
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)

    err_file = tempfile.TemporaryFile()
    proc = subprocess.Popen(
        ["mysqldump", "--defaults-file=.mysql.cnf", "--default-character-set=utf8mb4",
         "--databases", DB_NAME],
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
        sql_hash = _verify_backup(enc_path, password)
        _write_checksums(enc_path, sql_hash)
        return enc_path, enc_name
    except Exception:
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        tmp_path.unlink(missing_ok=True)
        enc_path.unlink(missing_ok=True)
        _checksum_path(enc_path).unlink(missing_ok=True)
        raise
    finally:
        proc.stdout.close()
        err_file.close()


def cmd_backup():
    enc_path, enc_name = do_backup()
    print(f"备份完成：{enc_name}（{enc_path.stat().st_size / 1024:.0f} KB）")


def cmd_restore(timestamp):
    print("恢复前先备份当前数据库…")
    try:
        _, snap_name = do_backup(snapshot=True)
        print(f"已保存恢复前快照：{snap_name}")
    except Exception as exc:
        print(f"警告：恢复前自动备份失败（{exc}），继续恢复", file=sys.stderr)

    password = input_password("请输入备份解密密码：")
    enc_name = f"ETest-MySQL_Backup_{timestamp}.sql.enc"
    enc_path = BACKUP_DIR / enc_name
    if not enc_path.exists():
        raise RuntimeError(f"未找到备份文件：{enc_path}")

    checksums = _read_checksums(enc_path)
    if checksums is None:
        print("警告：该备份没有 .sha256 校验文件，跳过文件完整性校验", file=sys.stderr)
    elif checksums.get("ENC_SHA256") and checksums["ENC_SHA256"] != _sha256_file(enc_path):
        raise RuntimeError("备份文件校验失败：内容与 .sha256 不符，文件可能已损坏")

    err_file = tempfile.TemporaryFile()
    proc = subprocess.Popen(
        ["mysql", "--defaults-file=.mysql.cnf", "--default-character-set=utf8mb4"],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=err_file,
        cwd=str(ROOT),
    )
    broken_pipe = False
    try:
        with open(enc_path, "rb") as fin, \
                tempfile.SpooledTemporaryFile(max_size=64 * CHUNK) as plain, \
                tempfile.SpooledTemporaryFile(max_size=64 * CHUNK) as sql:
            decrypt_stream(fin, plain, password)
            plain.seek(0)
            magic = plain.read(2)
            plain.seek(0)

            if magic == GZIP_MAGIC:
                try:
                    shutil.copyfileobj(_gzip_decompress_reader(plain), sql, CHUNK)
                except zlib.error as exc:
                    raise RuntimeError(f"备份解压失败，文件可能损坏：{exc}") from exc
            else:
                head = plain.read(64)
                plain.seek(0)
                if not (head.startswith(b"--") or head.startswith(b"/*")
                        or head.startswith(b"CREATE") or head.startswith(b"DROP")):
                    raise RuntimeError("解密后的数据既不是 gzip 也不是 SQL，密码可能不正确")
                shutil.copyfileobj(plain, sql, CHUNK)

            sql.seek(0, 2)
            size = sql.tell()
            sql.seek(max(0, size - 128))
            tail = sql.read()
            sql.seek(0)
            if DUMP_EOF_MARK not in tail:
                raise RuntimeError("备份 SQL 不完整：未找到 mysqldump 结束标记，文件可能损坏")
            if checksums and checksums.get("SQL_SHA256") and \
                    checksums["SQL_SHA256"] != _hash_stream(sql):
                raise RuntimeError("备份 SQL 校验失败：解密内容与 .sha256 不符，文件可能损坏")

            try:
                shutil.copyfileobj(sql, proc.stdin, CHUNK)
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
