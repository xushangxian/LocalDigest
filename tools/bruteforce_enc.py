"""穷举 QQ NT 页 1 的解密密钥/盐/IV 布局，找到能还原 'SQLite format 3\\x00' 的那组。

只对第 1 页：尝试多种 salt 来源 / KDF / reserve(决定 IV 位置) / 是否跳盐，各组合解密
页 1 负载后，比对前 16 字节是否等于 SQLite 魔数。命中即证明密钥与布局正确。
"""

import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Crypto.Cipher import AES  # noqa: E402

from localdigest.core.memory_reader import DPAPICache  # noqa: E402

DB = Path(r"C:\Users\Xuchaoyuyuyu\Documents\Tencent Files\2858578071\nt_qq\nt_db\nt_msg.db")
MAGIC = b"SQLite format 3\x00"
PS = 4096
HDR = 1024


def salt_candidates(data: bytes) -> dict:
    s = {}
    s["p1[0:16]"] = data[HDR:HDR + 16]
    s["p1[16:32]"] = data[HDR + 16:HDR + 32]
    s["zeros16"] = bytes(16)
    s["header16..32"] = data[16:32]
    s["header48..64"] = data[48:64]
    try:
        s["hex_3942b1a9"] = bytes.fromhex(data[48:64].decode("ascii"))
    except Exception:  # noqa: BLE001
        pass
    # 整个 1024 头里找随机段：假设盐在头内 16 字节对齐处某个位置（若找不到就空）
    for off in range(64, HDR, 16):
        pass  # 太泛，跳过
    return s


def enc_key_candidates(key: bytes, salt: bytes) -> dict:
    out = {}
    for hname, h in (("sha512", hashlib.sha512), ("sha256", hashlib.sha256), ("sha1", hashlib.sha1)):
        for it in (4000, 256000, 64000, 2):
            for dk in (32, 64):
                d = hashlib.pbkdf2_hmac(hname, key, salt, it, dk)
                out[f"{hname}_{it}_{dk}[0:32]"] = d[:32]
                if dk == 64:
                    out[f"{hname}_{it}_{dk}[32:64]"] = d[32:64]
    # 直接当 key（若 QQ 传的已是派生后密钥）
    if len(key) in (32,):
        out["raw_key"] = key
    return out


def main() -> int:
    key = DPAPICache("data/qq_key.dpapi").load()
    data = DB.read_bytes()
    print(f"key({len(key)}b) = {key.hex()}")
    salts = salt_candidates(data)
    page1 = data[HDR:HDR + PS]

    hits = 0
    for sname, salt in salts.items():
        ekeys = enc_key_candidates(key, salt)
        for ek_name, ek in ekeys.items():
            for reserve in (48, 40, 64, 80, 96, 32, 36, 60):
                iv_off = PS - reserve
                if iv_off + 16 > PS:
                    continue
                iv = page1[iv_off:iv_off + 16]
                for skip in (16, 0):
                    payload = page1[skip:iv_off]
                    if len(payload) % 16 != 0:
                        continue
                    try:
                        plain = AES.new(ek, AES.MODE_CBC, iv=iv).decrypt(payload)
                    except Exception:  # noqa: BLE001
                        continue
                    if plain[:16] == MAGIC:
                        hits += 1
                        print(f"  *** HIT *** salt={sname} enc={ek_name} reserve={reserve} "
                              f"skip={skip}  head={plain[:20]!r}")
    if not hits:
        print("无命中。密钥/盐/布局仍不对。")
    else:
        print(f"共 {hits} 个命中组合")
    return 0


if __name__ == "__main__":
    sys.exit(main())