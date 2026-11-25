"""[已弃用] SQLCipher 密钥派生 + HMAC 页认证 + AES-CBC 页解密。

⚠️ 迭代 5 推倒重写后，真机解密不再走本模块。本模块的 ``derive_qq_keys`` 含
``salt XOR 0x3A`` + 2 次迭代的**非标准变换**（不是 SQLCipher 的 KDF），是之前
「真钥匙也解不出第 1 页魔数」的根因。真机统一解密请用
``localdigest.core.ntqq_decrypt``（剥 1024 头 + sqlcipher3 官方 PRAGMA 序列）。
本模块仅保留给合成自洽测试（test_cipher.py），不要用于真实 QQ 库。

QQ 页格式（reserve=48，HMAC-SHA1）：
    [0:16]        第 1 页 salt（其余页全 0，不参与加密）
    [16:end]      加密负载（end = page_size - reserve；第 1 页负载长度 = page_size - reserve - 16）
    [end:end+16]  IV（页尾 16 字节）
    [end+16:end+36]  HMAC-SHA1（20 字节）
    [end+36:end+48]  预留 12 字节
"""

import hashlib
import hmac
from dataclasses import dataclass
from typing import Callable

from Crypto.Cipher import AES

# 第 1 页明文魔数：写密文时这 16 字节被 salt 占用，解密后必须回填，否则 SQLite 不认。
SQLITE_MAGIC = b"SQLite format 3\x00"


@dataclass(frozen=True)
class CipherParams:
    page_size: int          # 页面大小，QQ 为 4096
    reserve: int            # 页尾保留区，QQ 为 48
    key_derive: Callable    # 密钥派生函数：raw_key, salt -> (enc_key, auth_key)
    hmac_hash: str          # "sha1" 或 "sha512"


def derive_qq_keys(raw_key: bytes, salt: bytes) -> tuple[bytes, bytes]:
    """QQ 密钥派生（原计划 §5.2.1）。

    encryption_key = PBKDF2(password, salt, 4000, HMAC-SHA512, dklen=32)
    auth_key       = PBKDF2(encryption_key, salt XOR 0x3A, 2, HMAC-SHA512, dklen=32)
    """
    enc_key = hashlib.pbkdf2_hmac("sha512", raw_key, salt, 4000, dklen=32)
    salted_salt = bytes(b ^ 0x3A for b in salt)
    auth_key = hashlib.pbkdf2_hmac("sha512", enc_key, salted_salt, 2, dklen=32)
    return enc_key, auth_key


def _hmac_fn(auth_key: bytes, algorithm: str) -> Callable[[bytes], bytes]:
    hasher = hashlib.sha1 if algorithm == "sha1" else hashlib.sha512
    return lambda m: hmac.new(auth_key, m, hasher).digest()


def _payload_range(params: CipherParams, page_number: int) -> tuple[int, int]:
    """返回加密负载在页内的 [start, end)。第 1 页前 16 字节是 salt，不参与加密。"""
    start = 16 if page_number == 1 else 0
    end = params.page_size - params.reserve
    return start, end


def _tail_fields(page: bytes, params: CipherParams) -> tuple[bytes, bytes]:
    """从页尾 reserve 区读出 (IV, 存储的 HMAC)。"""
    base = params.page_size - params.reserve
    iv = page[base:base + 16]
    stored_mac = page[base + 16:base + 16 + 20]  # HMAC-SHA1 固定为 20 字节
    return iv, stored_mac


def mac_input(payload: bytes, page_number: int, iv: bytes) -> bytes:
    """HMAC 输入布局：payload + 页号(LE32) + IV。

    ⚠️ 该拼接顺序为 QQ 常用布局，不同版本或有差异；接入真机库时需复核（见迭代 3.3 说明）。
    """
    return payload + page_number.to_bytes(4, "little") + iv


def verify_page(page: bytes, auth_key: bytes, page_number: int,
                params: CipherParams, algorithm: str = "sha1") -> bool:
    """解密前先验签：重算 HMAC 与页尾存储值做常量时间比较。"""
    start, end = _payload_range(params, page_number)
    payload = page[start:end]
    iv, stored_mac = _tail_fields(page, params)
    calc = _hmac_fn(auth_key, algorithm)(mac_input(payload, page_number, iv))
    return hmac.compare_digest(calc, stored_mac)


def decrypt_page(page: bytes, enc_key: bytes, page_number: int,
                 params: CipherParams) -> bytes:
    """AES-CBC 解密单页；第 1 页回填 'SQLite format 3\\0' 魔数。

    返回 ``page_size - reserve`` 字节的明文内容（不含页尾 IV/MAC 保留区）。
    """
    start, end = _payload_range(params, page_number)
    payload = page[start:end]
    iv, _ = _tail_fields(page, params)
    plain = AES.new(enc_key, AES.MODE_CBC, iv=iv).decrypt(payload)
    if page_number == 1:
        # 前 16 字节被 salt 占用，解密后回填 SQLite 魔数
        plain = SQLITE_MAGIC + plain
    return plain