"""WeChat 4.x 数据库解密 CLI。

用法：
    .venv/Scripts/python.exe tools/decrypt_wechat.py <msg0.db> --key-hex HEX [--out data/wechat_msg.plain]

密钥是 32 字节原始密钥（64 位 hex），由外部工具（wx_key 原生库 / 内存扫描）取得，
离线算不出，与 QQ 的 16 字节 ASCII 口令不同。
"""

import argparse
import pathlib
import sqlite3
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from localdigest.core.wechat_decrypt import decrypt_wechat


def main() -> int:
    ap = argparse.ArgumentParser(description="WeChat 4.x 数据库解密（SQLCipher）")
    ap.add_argument("db_path", help="WeChat 原始加密库路径（如 msg0.db）")
    ap.add_argument("--key-hex", dest="key_hex", help="32 字节密钥的 hex（64 字符）")
    ap.add_argument("--out", help="明文输出路径（默认 data/wechat_msg.plain）")
    args = ap.parse_args()

    db = pathlib.Path(args.db_path)
    if not db.exists():
        print(f"文件不存在：{db}", file=sys.stderr)
        return 1
    if not args.key_hex or len(args.key_hex) != 64:
        print("需提供 32 字节密钥：--key-hex <64位hex>（由 wx_key / 内存扫描取得）", file=sys.stderr)
        return 1

    key = bytes.fromhex(args.key_hex)
    out = pathlib.Path(args.out or "data/wechat_msg.plain")
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        decrypt_wechat(db, key, out)
    except Exception as e:  # noqa: BLE001 —— 错钥/HMAC 不符等
        print(f"[错误] 解密失败：{e}", file=sys.stderr)
        print("  提示：key 错 / 非 32 字节 / 不是该库的密钥。", file=sys.stderr)
        return 2

    with sqlite3.connect(out) as conn:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    print(f"解密成功：{out}，{len(tables)} 张表")
    return 0


if __name__ == "__main__":
    sys.exit(main())