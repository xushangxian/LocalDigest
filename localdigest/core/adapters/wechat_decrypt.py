"""WeChat 4.x 数据库手动解密（PBKDF2 + AES-256-CBC + HMAC-SHA512 逐页）。

为什么不用 sqlcipher3：微信 4.x 扫描到的 32 字节密钥是 **PBKDF2 的输入**，而
sqlcipher3 的 ``PRAGMA key = x'…'`` 原始密钥模式会跳过 PBKDF2 直接用做 AES 密钥，
导致 HMAC 对不上（实测报 ``hmac check failed``）。故照 LifeArchiveProject/
WeChatDataAnalysis 的 key_v4.py 参数，手动做标准 SQLCipher 页解密。

页格式（page=4096，reserve=80=IV16+HMAC64）：
  第 1 页：[0:16]salt [16:4016]密文 [4016:4032]IV [4032:4096]HMAC-SHA512
  其余页：[0:4016]密文 [4016:4032]IV [4032:4096]HMAC-SHA512
HMAC 输入 = 密文 + IV + 页号(LE32)。
"""

from __future__ import annotations

import hashlib
import hmac
import struct
from functools import lru_cache
from pathlib import Path

from Crypto.Cipher import AES

PAGE_SIZE = 4096
SALT_SIZE = 16
IV_SIZE = 16
HMAC_SIZE = 64
RESERVE = IV_SIZE + HMAC_SIZE  # 80
KEY_SIZE = 32
ROUND_COUNT = 256000
SQLITE_MAGIC = b"SQLite format 3\x00"


@lru_cache(maxsize=16)
def _derive_keys(key32: bytes, salt: bytes) -> tuple[bytes, bytes]:
    """派生 AES/HMAC 密钥。25.6 万轮 PBKDF2 很贵，按 (key, salt) 缓存。

    多账号归属识别会对同一把候选 key 逐个库做 ``key_matches_wechat``，
    再对选中的库做 ``decrypt_wechat``；两者用相同 salt 时结果完全相同，
    缓存后一个账号只算一次而不是「库数 × 2」次。salt 来自库首页，参与
    cache key，不同库不会串味；maxsize=16 限制常驻内存。
    """
    enc_key = hashlib.pbkdf2_hmac("sha512", key32, salt, ROUND_COUNT, dklen=KEY_SIZE)
    salted_salt = bytes(b ^ 0x3A for b in salt)
    auth_key = hashlib.pbkdf2_hmac("sha512", enc_key, salted_salt, 2, dklen=KEY_SIZE)
    return enc_key, auth_key


def decrypt_wechat(db_path: str | Path, key: bytes, out_path: str | Path) -> Path:
    """用 32 字节密钥手动解密 WeChat 4.x 库到明文 sqlite3，返回输出路径。

    逐页流式读写：旧实现 ``read_bytes()`` 整库入内存，再 ``bytearray`` 拼出
    完整明文，最后 ``bytes(plain)`` 又复制一次——峰值约 3 倍库大小，几百 MB
    的消息库会瞬间吃掉上 GB 内存。这里一次只读/写一页，峰值固定 4KB。
    HMAC 校验失败时删除已写出的部分文件，保持「失败不留残缺快照」的旧语义。
    """
    db_path = Path(db_path)
    out_path = Path(out_path)
    if len(key) != KEY_SIZE:
        raise ValueError(f"WeChat 密钥需 32 字节，实际 {len(key)} 字节")

    end = PAGE_SIZE - RESERVE  # 4016
    enc_key: bytes | None = None
    auth_key: bytes | None = None
    try:
        with db_path.open("rb") as fin, out_path.open("wb") as fout:
            p = 0
            while True:
                page = fin.read(PAGE_SIZE)
                if len(page) < PAGE_SIZE:  # 与原实现一致：尾部不足一页忽略
                    break
                if p == 0:
                    salt = page[:SALT_SIZE]
                    enc_key, auth_key = _derive_keys(key, salt)
                page_num = p + 1
                start = SALT_SIZE if p == 0 else 0
                payload = page[start:end]
                iv = page[end:end + IV_SIZE]
                stored_mac = page[end + IV_SIZE:end + IV_SIZE + HMAC_SIZE]

                calc = hmac.new(auth_key, payload + iv + struct.pack("<I", page_num),
                                hashlib.sha512).digest()
                if not hmac.compare_digest(calc, stored_mac):
                    raise ValueError(f"HMAC 校验失败（第 {p} 页）——密钥与该库不匹配")

                dec = AES.new(enc_key, AES.MODE_CBC, iv=iv).decrypt(payload)
                if p == 0:
                    dec = SQLITE_MAGIC + dec  # 第 1 页前 16 字节被 salt 占用，回填魔数
                fout.write(dec)
                fout.write(b"\x00" * RESERVE)  # 补回 80 字节保留区，凑成 4096 逻辑页
                p += 1
    except Exception:
        out_path.unlink(missing_ok=True)
        raise
    return out_path

def key_matches_wechat(db_path: str | Path, key: bytes) -> bool:
    """只校验第 1 页 HMAC：判断这把 32 字节密钥是否属于该库（几乎零开销）。"""
    try:
        p = Path(db_path)
        with p.open("rb") as f:
            page = f.read(PAGE_SIZE)
        if len(page) < PAGE_SIZE or len(key) != KEY_SIZE:
            return False
        salt = page[:SALT_SIZE]
        enc_key, auth_key = _derive_keys(key, salt)
        payload = page[SALT_SIZE:PAGE_SIZE - RESERVE]
        iv = page[PAGE_SIZE - RESERVE:PAGE_SIZE - RESERVE + IV_SIZE]
        stored = page[PAGE_SIZE - HMAC_SIZE:PAGE_SIZE]
        calc = hmac.new(auth_key, payload + iv + struct.pack("<I", 1),
                        hashlib.sha512).digest()
        return hmac.compare_digest(calc, stored)
    except (OSError, ValueError):
        return False
