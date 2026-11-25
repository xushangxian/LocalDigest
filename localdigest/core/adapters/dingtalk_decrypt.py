"""钉钉数据库解密：AES-128-ECB 逐页解密 + WAL 合并，产出标准 SQLite 明文库。

移植自 ``dingtalk-db-decrypt-main/scripts/decrypt_dingtalk.py``。

钉钉不用 SQLCipher，而是整库（含头部）按 4096 字节逐页 AES-ECB 加密；最新消息
大多还在 WAL 里没 checkpoint，因此必须合并 WAL 才能拿到完整数据。本模块只做
「密文库 + key → 明文库」这一件事，取钥见 :mod:`dingtalk_key`，解析见
:mod:`localdigest.core.parsers.dingtalk_messages`。
"""

from __future__ import annotations

import sqlite3
import struct
from pathlib import Path

from Crypto.Cipher import AES

from localdigest.core.adapters.dingtalk_key import PAGE

# WAL 帧头 24 字节：pageno(4) + dbsize(4) + salt1(4) + salt2(4) + crc1(4) + crc2(4)
_WAL_HEADER = 32
_FRAME_HEADER = 24


def decrypt_and_merge(db_path: str | Path, wal_path: str | Path | None,
                      key: bytes, out_path: str | Path) -> bool:
    """解密主库页并合并 WAL，写出明文库。返回 ``PRAGMA integrity_check`` 是否 ok。

    key 必须是 16 字节 AES key（:func:`dingtalk_key.derive_key` 的产物）。
    """
    cipher = AES.new(key, AES.MODE_ECB)

    def dec_page(b: bytes) -> bytes:
        return cipher.decrypt(b) if len(b) == PAGE else b

    # 1) 解密主库页（按 1-based 页号存）
    with open(db_path, "rb") as f:
        dbraw = f.read()
    npages = len(dbraw) // PAGE
    pages: dict[int, bytes] = {}
    for i in range(npages):
        pages[i + 1] = dec_page(dbraw[i * PAGE:(i + 1) * PAGE])

    # 2) 合并 WAL：解析帧头，找到最后一个 dbsize!=0 的提交点，按页号覆盖
    final_size = npages
    wal = Path(wal_path) if wal_path else None
    if wal and wal.is_file():
        try:
            w = wal.read_bytes()
        except OSError:
            w = b""
        if len(w) >= _WAL_HEADER:
            pgsz = struct.unpack(">I", w[8:12])[0]
            if pgsz == PAGE:
                salt1, salt2 = w[16:20], w[20:24]
                framesz = _FRAME_HEADER + pgsz
                nframes = (len(w) - _WAL_HEADER) // framesz
                last_commit = -1
                for i in range(nframes):
                    off = _WAL_HEADER + i * framesz
                    if off + _FRAME_HEADER > len(w):
                        break
                    # salt 不符说明该帧属上一代 WAL，停止
                    if w[off + 8:off + 12] != salt1 or w[off + 12:off + 16] != salt2:
                        break
                    dbsize = struct.unpack(">I", w[off + 4:off + 8])[0]
                    if dbsize != 0:
                        last_commit = i
                        final_size = dbsize
                if last_commit >= 0:
                    for i in range(last_commit + 1):
                        off = _WAL_HEADER + i * framesz
                        pageno = struct.unpack(">I", w[off:off + 4])[0]
                        payload = w[off + _FRAME_HEADER:off + _FRAME_HEADER + pgsz]
                        if pageno > 0:
                            pages[pageno] = dec_page(payload)

    # 3) 按最终大小顺序写出（缺页补零）
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "wb") as o:
        for pno in range(1, final_size + 1):
            o.write(pages.get(pno, b"\x00" * PAGE))

    # 4) 完整性校验
    try:
        con = sqlite3.connect(out)
        try:
            result = con.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            con.close()
        return str(result).lower() == "ok"
    except sqlite3.Error:
        return False


__all__ = ["decrypt_and_merge"]
