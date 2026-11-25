"""用真实 SQLCipher 库（pysqlcipher3）解密 QQ NT 库，验证捕获的密钥是否可用。

对比手工派生（../cipher.py）——本脚本直接调用 SQLCipher 的 PRAGMA key，KDF/页格式/HMAC
全部由库完成，消除手写派生的误差。先移除 1024 字节自定义文件头，再按社区参数设 PRAGMA。

用法：
    .venv/Scripts/python.exe tools/test_sqlcipher_lib.py <db路径> [--key HEX]

无 --key 时从 data/qq_key.dpapi 读捕获的密钥。会尝试两种密钥解释：
  A. 16 字节原样（x'HEX' 十六进制字面量）
  B. 32 字符 hex 串（当普通字符串密码）
"""

import argparse
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from localdigest.core.memory_reader import DPAPICache  # noqa: E402

HEADER_LEN = 1024

PRAGMAS_COMMON = [
    "PRAGMA cipher_page_size = 4096;",
    "PRAGMA kdf_iter = 4000;",
    "PRAGMA cipher_hmac_algorithm = HMAC_SHA1;",
    "PRAGMA cipher_default_kdf_algorithm = PBKDF2_HMAC_SHA512;",
    "PRAGMA cipher = 'aes-256-cbc';",
]


def try_open(strip_path: Path, key_stmt: str, label: str) -> bool:
    try:
        from pysqlcipher3 import dbapi2 as sqlite
    except Exception as e:  # noqa: BLE001
        print(f"  导入 pysqlcipher3 失败：{e}")
        return False
    try:
        conn = sqlite.connect(f"file:{strip_path.as_posix()}?mode=ro", uri=True)
    except Exception as e:  # noqa: BLE001
        print(f"  [{label}] 打开失败：{e}")
        return False
    try:
        conn.execute(key_stmt)
        for p in PRAGMAS_COMMON:
            conn.execute(p)
        qc = conn.execute("PRAGMA quick_check;").fetchone()[0]
        tables = conn.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
        print(f"  [{label}] quick_check={qc!r}  tables={tables}")
        if qc == "ok":
            names = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name LIMIT 40").fetchall()
            for (n,) in names:
                print(f"      table: {n}")
            return True
    except Exception as e:  # noqa: BLE001
        print(f"  [{label}] 报错：{e}")
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass
    return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("db_path")
    ap.add_argument("--key")
    args = ap.parse_args()

    db = Path(args.db_path)
    if args.key:
        key = bytes.fromhex(args.key)
    else:
        key = DPAPICache("data/qq_key.dpapi").load()
    if not key:
        print("无密钥")
        return 1
    print(f"key({len(key)}b) = {key.hex()}")

    # 去文件头 → 临时裸 SQLCipher 文件
    tmp = Path(tempfile.mkdtemp(prefix="ldigest_sqlcip_"))
    strip = tmp / "strip.db"
    with open(db, "rb") as f:
        f.seek(HEADER_LEN)
        with open(strip, "wb") as o:
            shutil.copyfileobj(f, o)
    print(f"去头后文件：{strip}（{strip.stat().st_size} 字节）")

    ok = False
    # 解释 A：16 字节原样（十六进制字面量）
    ok |= try_open(strip, f'PRAGMA key = "x\'{key.hex()}\'";', f"A 原样16B({key.hex()})")
    # 解释 B：32 字符 hex 串当字符串
    ok |= try_open(strip, f"PRAGMA key = '{key.hex()}';", "B hex串当密码")
    # 解释 C：Latin-1 字符串（原样字节当密码）
    ok |= try_open(strip, f"PRAGMA key = '{key.decode('latin-1')}';", "C latin1串")

    if ok:
        print(">>> 解密成功：密钥与参数正确")
    else:
        print(">>> 三种解释都失败：捕获的密钥可能不是 nt_msg.db 的密钥，或参数/版本不符")
    shutil.rmtree(tmp, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())