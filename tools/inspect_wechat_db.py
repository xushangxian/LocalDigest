"""解密并检查微信明文库表结构（用于写解析器，不打印密钥）。

用法：
    .venv/Scripts/python.exe tools/inspect_wechat_db.py --db <message_0.db> [--contact <contact.db>] [--session <session.db>]
密钥从 data/wechat_key.dpapi 读取，直接喂解密，全程不回显。
"""

import argparse
import io
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from localdigest.core.memory_reader import DPAPICache  # noqa: E402
from localdigest.core.wechat_decrypt import decrypt_wechat  # noqa: E402


def _dump(db_path: Path, key: bytes, label: str) -> None:
    tmp = Path(tempfile.mkdtemp()) / "plain.db"
    try:
        decrypt_wechat(db_path, key, tmp)
    except Exception as e:  # noqa: BLE001
        print(f"[{label}] 解密失败：{type(e).__name__}: {e}")
        return
    conn = sqlite3.connect(tmp)
    tables = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
    print(f"\n===== {label} （{len(tables)} 张表）=====")
    for t in tables:
        cols = conn.execute(f"PRAGMA table_info({t})")
        col_names = [c[1] for c in cols]
        if not col_names:
            continue
        rows = conn.execute(f"SELECT * FROM {t} LIMIT 3").fetchall()
        print(f"\n## {t} 列={col_names}")
        for r in rows:
            print("   ", r)
    conn.close()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", help="message_0.db 路径")
    ap.add_argument("--contact", help="contact.db 路径")
    ap.add_argument("--session", help="session.db 路径")
    ap.add_argument("--key", default="data/wechat_key.dpapi", help="密钥 DPAPI 缓存")
    args = ap.parse_args()

    key = DPAPICache(args.key).load()
    if not key:
        print("无密钥缓存，先跑 capture_wechat_key.py", file=sys.stderr)
        return 1

    for path, label in ((args.db, "message"), (args.contact, "contact"), (args.session, "session")):
        if path and Path(path).exists():
            _dump(Path(path), key, label)
    return 0


if __name__ == "__main__":
    sys.exit(main())