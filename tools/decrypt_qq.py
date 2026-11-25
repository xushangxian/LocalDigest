"""NTQQ 数据库「统一解密」CLI（推倒重写版，对齐 QQDecrypt 流程）。

用法
    .venv/Scripts/python.exe tools/decrypt_qq.py <nt_msg.db> [--key-hex HEX]
    .venv/Scripts/python.exe tools/decrypt_qq.py <nt_msg.db>            # 读 DPAPI 缓存 data/qq_key.dpapi
    .venv/Scripts/python.exe tools/decrypt_qq.py <nt_msg.db> --hmac HMAC_SHA512   # gpro 频道库

流程（= 社区 QQBackup/nt_msg_db_util 的 1.decrypt.py）
    1. 剥掉 1024 字节 NTQQ 自定义头
    2. sqlcipher3 按固定 PRAGMA 顺序解密（cipher_page_size -> key -> kdf_iter -> hmac -> kdf_algorithm）
    3. 逐表搬到明文 sqlite3，输出 <db>.plain

取钥（本脚本不负责）
    Windows 上 NTQQ 的 SQLCipher 口令是 16 字节 ASCII、账号固定、由服务端 OIDB 0xcde
    返回，无法离线算出。推荐用社区 qq-win-db-key 的 windows_ntqq_get_key.ps1（调试器
    挂载，官方标注已确认可用），或本仓库 tools/frida/capture_key.py hook 后 DPAPI 缓存。
"""

from __future__ import annotations

import argparse
import pathlib
import sqlite3
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from localdigest.core.memory_reader import DPAPICache
from localdigest.core.ntqq_decrypt import (
    decrypt_ntqq,
    detect_header_size,
)


def _load_key(args: argparse.Namespace) -> bytes:
    if args.key_hex:
        return bytes.fromhex(args.key_hex)
    if args.key_ascii:
        return args.key_ascii.encode("ascii")
    return DPAPICache(args.dpapi).load()  # 可能返回 None


def _report(plain_path: pathlib.Path) -> None:
    print(f"\n明文库：{plain_path} ({plain_path.stat().st_size:,} bytes)")
    with sqlite3.connect(f"file:{plain_path.as_posix()}?mode=ro&immutable=1", uri=True) as conn:
        print("quick_check =", conn.execute("PRAGMA quick_check").fetchone()[0])
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()
        print(f"表（{len(rows)} 张）：")
        for (name,) in rows:
            try:
                cnt = conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
            except sqlite3.Error as e:
                cnt = f"<err {e}>"
            print(f"  {name:<28} {cnt} 行")


def main() -> int:
    ap = argparse.ArgumentParser(description="NTQQ 数据库统一解密（QQDecrypt 流程）")
    ap.add_argument("db_path", help="原始加密库路径（含 1024 字节头）")
    ap.add_argument("--key-hex", dest="key_hex", help="密钥 hex（与 --key-ascii / DPAPI 三选一）")
    ap.add_argument("--key-ascii", dest="key_ascii", help="密钥原文字符串（16 字节 ASCII 口令）")
    ap.add_argument("--dpapi", default="data/qq_key.dpapi", help="DPAPI 密钥缓存路径")
    ap.add_argument("--out", help="明文输出路径（默认 <db>.plain）")
    ap.add_argument("--hmac", default="HMAC_SHA1", choices=["HMAC_SHA1", "HMAC_SHA512"],
                    help="cipher_hmac_algorithm（nt_msg.db 用 HMAC_SHA1；gpro 用 HMAC_SHA512）")
    args = ap.parse_args()

    db_path = pathlib.Path(args.db_path)
    if not db_path.exists():
        print(f"文件不存在：{db_path}", file=sys.stderr)
        return 1

    key = _load_key(args)
    if not key:
        print("未提供密钥：用 --key-hex HEX / --key-ascii STR，或先跑 capture_key.py 生成 DPAPI 缓存。",
              file=sys.stderr)
        return 1
    print(f"密钥长度 = {len(key)} 字节（原文不回显）")

    hdr = detect_header_size(db_path)
    print(f"自定义文件头 = {hdr} 字节" if hdr else "未检测到自定义文件头（按 0 字节处理）")

    out = pathlib.Path(args.out) if args.out else db_path.with_suffix(".plain")
    try:
        decrypt_ntqq(db_path, key, out, hmac_algorithm=args.hmac)
    except Exception as e:  # noqa: BLE001
        print(f"[错误] 解密失败：{e}", file=sys.stderr)
        print("  提示：key 错 / key 非 nt_msg.db 的（可能是 login.db 的 20 字节 key）"
              "/ HMAC 算法不符 / 该库无 1024 字节头。", file=sys.stderr)
        return 2

    _report(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
