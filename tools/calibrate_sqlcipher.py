"""真机 SQLCipher 参数校准：确认密钥/IV/salt 后暴力试 HMAC 布局。

用法：
    .venv/Scripts/python.exe tools/calibrate_sqlcipher.py <db路径> [--dpapi PATH]

用 capture_key.py 抓到的真密钥（DPAPI 缓存）读真实 nt_msg.db 的第 1、2 页，做两件事：
  1. 加密密钥验证：用 PBKDF2-HMAC-SHA512(key, salt, 4000, 32) + 页尾 IV 解密第 1 页负载，
     看前 16 字节是否 == "SQLite format 3\\x00"（不强制回填，直接验证）。
  2. HMAC 布局校准：对若干候选 auth_key 派生 / MAC 哈希 / 输入拼接布局逐一验签，
     找出对第 1、2 页都通过的那组。
"""

import argparse
import hashlib
import hmac
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Crypto.Cipher import AES  # noqa: E402

from localdigest.core.memory_reader import DPAPICache  # noqa: E402

SQLITE_MAGIC = b"SQLite format 3\x00"
PAGE_SIZE = 4096
HEADER = 1024  # QQ NT 自定义文件头
SALT_LEN = 16


def read_page(db_path: Path, header: int, page_no: int) -> bytes:
    with open(db_path, "rb") as f:
        f.seek(header + (page_no - 1) * PAGE_SIZE)
        return f.read(PAGE_SIZE)


def enc_key_candidates(raw_key: bytes, salt: bytes):
    out = {}
    out["pbkdf2_sha512_4000_32"] = hashlib.pbkdf2_hmac("sha512", raw_key, salt, 4000, 32)
    out["pbkdf2_sha512_4000_64[0:32]"] = hashlib.pbkdf2_hmac("sha512", raw_key, salt, 4000, 64)[:32]
    out["pbkdf2_sha1_4000_32"] = hashlib.pbkdf2_hmac("sha1", raw_key, salt, 4000, 32)
    out["pbkdf2_sha512_256000_32"] = hashlib.pbkdf2_hmac("sha512", raw_key, salt, 256000, 32)
    return out


def auth_key_candidates(enc_key: bytes, salt: bytes):
    xor = bytes(b ^ 0x3A for b in salt)
    out = {}
    out["sha512_xor3a_2"] = hashlib.pbkdf2_hmac("sha512", enc_key, xor, 2, 32)
    out["sha512_salt_2"] = hashlib.pbkdf2_hmac("sha512", enc_key, salt, 2, 32)
    out["sha1_xor3a_2"] = hashlib.pbkdf2_hmac("sha1", enc_key, xor, 2, 32)
    out["sha1_salt_2"] = hashlib.pbkdf2_hmac("sha1", enc_key, salt, 2, 32)
    out["sha512_xor3a_4000"] = hashlib.pbkdf2_hmac("sha512", enc_key, xor, 4000, 32)
    # SQLCipher 4 HMAC key = 后 32 字节的 64 字节派生，截 [32:64]
    buf = hashlib.pbkdf2_hmac("sha512", enc_key, xor, 2, 64)
    out["sha512_xor3a_2_64[32:64]"] = buf[32:64]
    return out


def mac_inputs(payload: bytes, page_no: int, iv: bytes):
    """候选 HMAC 输入拼接（返回 dict: 名称 -> bytes）。"""
    le = page_no.to_bytes(4, "little")
    be = page_no.to_bytes(4, "big")
    return {
        "pgnum_le + payload": le + payload,
        "pgnum_be + payload": be + payload,
        "payload": payload,
        "payload + pgnum_le": payload + le,
        "payload + pgnum_be": payload + be,
        "payload + iv": payload + iv,
        "pgnum_le + payload + iv": le + payload + iv,
        "pgnum_be + payload + iv": be + payload + iv,
        "payload + pgnum_le + iv": payload + le + iv,
        "payload + pgnum_be + iv": payload + be + iv,
        "iv + payload": iv + payload,
        "pgnum_le + iv + payload": le + iv + payload,
    }


def page_slices(page: bytes, page_no: int, reserve: int):
    """返回 (payload 起始切片候选, iv, stored_mac)。"""
    base = PAGE_SIZE - reserve
    iv = page[base:base + 16]
    stored = page[base + 16:base + 16 + 20]  # HMAC-SHA1 = 20 字节
    if page_no == 1:
        # 第 1 页前 16 字节盐：密文是否含盐区，两种可能
        return {
            "exclude_salt": page[16:base],
            "include_salt": page[0:base],
        }, iv, stored
    return {"whole": page[0:base]}, iv, stored


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("db_path")
    ap.add_argument("--dpapi", default="data/qq_key.dpapi")
    args = ap.parse_args()

    db = Path(args.db_path)
    raw_key = DPAPICache(args.dpapi).load()
    if not raw_key:
        print("无密钥缓存")
        return 1
    print(f"key len={len(raw_key)}  hex={raw_key.hex()}")

    header = 1024
    p1 = read_page(db, header, 1)
    p2 = read_page(db, header, 2)
    po_salt = p1[:16]
    po_iv_region = p1[4048:4064]  # 占位

    # ---- 1. 验证加密密钥（解密第 1 页负载，看真实魔数）----
    print("\n===== 加密密钥验证（第 1 页负载解密后前 16 字节）=====")
    ekeys = enc_key_candidates(raw_key, po_salt)
    best_enc = None
    for name, ek in ekeys.items():
        for slice_name, payload in page_slices(p1, 1, 48)[0].items():
            # IV 取页尾 reserve 前 16 字节（reserve=48 => IV@[4048:4064]）
            iv = p1[4048:4064]
            try:
                plain = AES.new(ek, AES.MODE_CBC, iv=iv).decrypt(payload)
            except Exception as e:  # noqa: BLE001
                continue
            head = plain[:16]
            flag = "HIT" if head == SQLITE_MAGIC else "---"
            print(f"  {flag} enc={name:<28} slice={slice_name:<14} head={head!r}")
            if head == SQLITE_MAGIC:
                best_enc = ek
    print("best enc:", "FOUND" if best_enc else "NONE")

    # ---- 2. HMAC 布局校准 ----
    print("\n===== HMAC 布局校准（页 1 + 页 2）=====")
    if best_enc is None:
        # 仍用最可能的 enc_key 继续
        best_enc = ekeys["pbkdf2_sha512_4000_32"]
    akeys = auth_key_candidates(best_enc, po_salt)
    reserves = [48, 64, 80]
    for reserve in reserves:
        p1_slices, p1_iv, p1_mac = page_slices(p1, 1, reserve)
        p2_slices, p2_iv, p2_mac = page_slices(p2, 2, reserve)
        for ak_name, ak in akeys.items():
            for mname, mfn in mac_inputs(b"", 1, p1_iv).items():  # 占位取 key
                for algo in ("sha1", "sha512"):
                    hfn = hashlib.sha1 if algo == "sha1" else hashlib.sha512
                    ok1 = ok2 = False
                    for _s, pl1 in p1_slices.items():
                        if hmac.compare_digest(hmac.new(ak, mac_inputs(pl1, 1, p1_iv)[mname], hfn).digest(), p1_mac):
                            ok1 = True
                    for _s, pl2 in p2_slices.items():
                        if hmac.compare_digest(hmac.new(ak, mac_inputs(pl2, 2, p2_iv)[mname], hfn).digest(), p2_mac):
                            ok2 = True
                    if ok1 and ok2:
                        print(f"  *** HIT *** reserve={reserve} auth={ak_name} mac={algo} input={mname}")
                    elif ok1 or ok2:
                        print(f"  partial: reserve={reserve} auth={ak_name} mac={algo} input={mname} p1={ok1} p2={ok2}")
    print("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())