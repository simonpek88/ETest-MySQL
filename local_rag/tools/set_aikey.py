# -*- coding: utf-8 -*-
"""本地明文输入 keyname 与 API Key，加密后写入 aikeys 表。

用法（项目根或本 tools/ 目录下均可）：
  python local_rag/tools/set_aikey.py             # 交互式明文输入
  python local_rag/tools/set_aikey.py --list      # 只看已有 keyname（不显示密钥）
  python local_rag/tools/set_aikey.py --keyname tencent_tokenhub --key '明文key'

加密方式与 commFunc.getEncryptKeys 一致：本机 .fernet.key + Fernet，
数据库只存加密后的 token，不保存明文。
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.services.crypto import decrypt_config, encrypt_config
from mysql_pool import get_connection


def list_keynames(cur):
    cur.execute("SELECT ID, keyname FROM aikeys ORDER BY ID")
    rows = cur.fetchall()
    if not rows:
        print("aikeys 表为空")
        return
    print("已有 keyname:")
    for key_id, name in rows:
        print(f"  {key_id:>3}  {name}")


def main():
    ap = argparse.ArgumentParser(description="明文输入 API Key 并加密写入 aikeys 表")
    ap.add_argument("--keyname", help="配置名，如 tencent_tokenhub / deepseek / tyqw")
    ap.add_argument("--key", help="明文 API Key（不填则交互式输入）")
    ap.add_argument("--list", action="store_true", help="只列出已有 keyname 后退出")
    args = ap.parse_args()

    conn = get_connection()
    try:
        cur = conn.cursor()
        if args.list:
            list_keynames(cur)
            return

        keyname = (args.keyname if args.keyname is not None
                   else input("请输入 keyname: ")).strip()
        if not keyname:
            print("keyname 不能为空")
            return
        plain = (args.key if args.key is not None
                 else input("请输入明文 API Key: ")).strip()
        if not plain:
            print("API Key 不能为空")
            return

        token = encrypt_config(plain)
        cur.execute("SELECT ID FROM aikeys WHERE keyname = %s", (keyname,))
        row = cur.fetchone()
        if row:
            cur.execute("UPDATE aikeys SET aikey = %s WHERE ID = %s", (token, row[0]))
            action = "更新"
        else:
            cur.execute("INSERT INTO aikeys(keyname, aikey) VALUES(%s, %s)", (keyname, token))
            action = "新增"
        conn.commit()

        # 回读校验：解密结果与输入明文一致，全程不打印明文
        cur.execute("SELECT aikey FROM aikeys WHERE keyname = %s", (keyname,))
        saved = cur.fetchone()[0]
        if decrypt_config(saved) != plain:
            raise RuntimeError("写入校验失败：解密结果与输入不一致")
        print(f"{action}成功：keyname={keyname}，密文长度={len(saved)}，回读校验通过")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
