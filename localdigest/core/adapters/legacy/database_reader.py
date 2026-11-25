"""快照 + 一致性校验 + 只读打开（迭代 3 最小骨架）。

后半部分（WAL 重放与真机格式校准）在后续迭代补全；本轮实现快照与一致性校验，
``decrypt_database`` / ``open_database`` 作为骨架配合 ``cipher.py`` 使用。
"""

import hashlib
import shutil
import sqlite3
import tempfile
from contextlib import contextmanager
from pathlib import Path

from localdigest.core.adapters.legacy.cipher import CipherParams, decrypt_page

# QQ NT 库文件头魔数：QQ 把标准 SQLite 魔数 "SQLite format 3" 改成了 "SQLite header 3"。
QQNT_HEADER_MAGIC = b"SQLite header 3\x00"


def detect_header_offset(db_copy: Path) -> int:
    """侦测 QQ NT 自定义文件头长度（应跳过的字节数，无则返回 0）。

    QQ NT 的 ``.db`` 文件 = N 字节自定义头 + 若干 4096 字节 SQLCipher 页：
    前 16 字节魔数为 ``SQLite header 3\\x00``，字节 [16:18] 是 BE16 的头长度
    （实测固定 ``04 00`` = 1024）。真正的密文从该偏移后开始，页 1 的 salt 在 ``[N:N+16]``。
    """
    with open(db_copy, "rb") as f:
        head = f.read(32)
    if head[:16] == QQNT_HEADER_MAGIC:
        hlen = int.from_bytes(head[16:18], "big")
        if 0 < hlen < 4096:
            return hlen
    return 0


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def capture_stable(db_path: str) -> tuple[Path, Path | None]:
    """复制 .db 与 .wal 到临时目录，计算 SHA-256 用于一致性校验。"""
    src = Path(db_path)
    tmp = Path(tempfile.mkdtemp(prefix="ldigest_"))
    db_copy = tmp / "db.copy"
    shutil.copy2(src, db_copy)
    wal_copy = None
    wal_src = Path(str(src) + "-wal")
    if wal_src.exists():
        wal_copy = tmp / "db.wal"
        shutil.copy2(wal_src, wal_copy)
    (tmp / "db.sha256").write_text(sha256_file(db_copy), encoding="ascii")
    return db_copy, wal_copy


def decrypt_database(db_copy: Path, key: bytes, params: CipherParams,
                     header_offset: int = 0) -> Path:
    """逐页解密 → 写出明文副本。

    ``header_offset`` 为自定义文件头字节数（QQ NT 实测 1024，见 ``detect_header_offset``）；
    解密前先跳过该偏移，再按 ``page_size`` 逐页读 SQLCipher 页。传 0 表示无自定义头
    （合成测试库）。

    每页输出 ``page_size - reserve`` 字节明文（SQLCipher 逻辑页大小，密文页含 48 字节
    IV/HMAC 保留区），逐页拼接。**不可** 零填到 ``page_size``：否则逻辑页大小
    （如 4048）与输出页步长不符，``quick_check`` 会失败。``key`` 为 encryption_key。
    """
    out = db_copy.with_suffix(".plain")
    with open(db_copy, "rb") as fin, open(out, "wb") as fout:
        fin.seek(header_offset)
        page_no = 1
        while True:
            page = fin.read(params.page_size)
            if not page:
                break
            if len(page) < params.page_size:
                break  # 尾部不完整页忽略
            dec = decrypt_page(page, key, page_no, params)
            fout.write(dec)
            page_no += 1
    return out


@contextmanager
def open_database(db_path: str, key: bytes, params: CipherParams,
                  header_offset: int | None = None):
    """上下文管理器：快照 → 解密 → 只读打开，退出自动清理临时文件。

    ``header_offset`` 传 ``None`` 时自动侦测 QQ NT 自定义文件头（无则 0）；也可显式
    传入偏移量。``key`` 为 encryption_key。真机接入时需先以 ``verify_page`` 验签再解密。
    """
    db_copy, _ = capture_stable(db_path)
    if header_offset is None:
        header_offset = detect_header_offset(db_copy)
    plain = decrypt_database(db_copy, key, params, header_offset=header_offset)
    try:
        uri = f"file:{plain.as_posix()}?mode=ro&immutable=1"
        conn = sqlite3.connect(uri, uri=True)
        assert conn.execute("PRAGMA quick_check").fetchone()[0] == "ok", "quick_check 失败"
        yield conn
        conn.close()
    finally:
        shutil.rmtree(db_copy.parent, ignore_errors=True)