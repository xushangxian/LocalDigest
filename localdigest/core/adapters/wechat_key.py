"""WeChat 4.x 密钥自动提取（可移植：换机器/账号也能运行时自动抓到当前密钥）。

算法照抄 LifeArchiveProject/WeChatDataAnalysis 的 key_v4.py + dll_key_scan.py：

  1. 扫描 Weixin.dll 代码里的 ``mov rdx, imm64`` ×4 花样，得到 32 字节「内部 XOR 密钥」；
  2. 扫描微信进程内存，用固定字节花样定位 key 指针，读出 32 字节「原始密钥」；
  3. 原始密钥 XOR 内部密钥 → 用 PBKDF2-HMAC-SHA512 校正 DB 首页 → 命中即最终 32 字节密钥。

仅用标准库 ctypes + re + struct + multiprocessing + pycryptodome，无需 pymem / yara / pefile。
"""

from __future__ import annotations

import ctypes
import hmac
import multiprocessing
import re
import struct
from ctypes import wintypes
from pathlib import Path

from Crypto.Hash import SHA512
from Crypto.Protocol.KDF import PBKDF2

# ---- 密码学常量（照抄 key_v4.py）----
IV_SIZE = 16
HMAC_SHA512_SIZE = 64
KEY_SIZE = 32
AES_BLOCK_SIZE = 16
ROUND_COUNT = 256000
PAGE_SIZE = 4096
SALT_SIZE = 16

# ---- Windows 常量 ----
PROCESS_VM_READ = 0x0010
PROCESS_QUERY_INFORMATION = 0x0400
MEM_COMMIT = 0x1000
MEM_PRIVATE = 0x20000

if __import__("os").name == "nt":
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _OpenProcess = _k32.OpenProcess
    _OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _OpenProcess.restype = wintypes.HANDLE
    _ReadProcessMemory = _k32.ReadProcessMemory
    _ReadProcessMemory.argtypes = [wintypes.HANDLE, wintypes.LPCVOID, wintypes.LPVOID,
                                   ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
    _ReadProcessMemory.restype = wintypes.BOOL
    _VirtualQueryEx = _k32.VirtualQueryEx
    _CloseHandle = _k32.CloseHandle
else:
    _OpenProcess = _ReadProcessMemory = _VirtualQueryEx = _CloseHandle = None


class _MBI(ctypes.Structure):
    _fields_ = [
        ("BaseAddress", ctypes.c_void_p),
        ("AllocationBase", ctypes.c_void_p),
        ("AllocationProtect", ctypes.c_ulong),
        ("RegionSize", ctypes.c_size_t),
        ("State", ctypes.c_ulong),
        ("Protect", ctypes.c_ulong),
        ("Type", ctypes.c_ulong),
    ]


# ---- 1. DLL 内部 XOR 密钥扫描（mov rdx, imm64 ×4）----
_DLL_PATTERN = re.compile(
    b"\x48\xBA(.{8}).{3,8}?\x48\xBA(.{8}).{3,8}?\x48\xBA(.{8}).{3,8}?\x48\xBA(.{8}).{3,8}?\x48\x85\xC0",
    re.DOTALL,
)


def extract_internal_key(dll_path: str | Path) -> bytes:
    """扫描 Weixin.dll 文件，返回 32 字节内部 XOR 密钥（可能有多个候选，取第一个非重复）。"""
    data = Path(dll_path).read_bytes()
    keys: list[bytes] = []
    for m in _DLL_PATTERN.finditer(data):
        key = m.group(1) + m.group(2) + m.group(3) + m.group(4)
        if len(key) == KEY_SIZE:
            keys.append(key)
    # 去重，通常第一个即有区分度
    seen = []
    for k in keys:
        if k not in seen:
            seen.append(k)
    if not seen:
        raise RuntimeError("Weixin.dll 中未找到内部密钥花样")
    return seen[0]


# ---- 2. 密码学：XOR + 校验 ----

def _xor_raw_key(raw: bytes, internal: bytes | None) -> bytes:
    if internal is None:
        return raw
    if len(raw) != KEY_SIZE or len(internal) != KEY_SIZE:
        raise ValueError("raw/internal 密钥均须 32 字节")
    return bytes(a ^ b for a, b in zip(raw, internal))


def _is_ok(passphrase: bytes, page_buf: bytes, internal_db_key: bytes | None) -> bool:
    """校验 32 字节候选密钥：PBKDF2 + HMAC-SHA512 校验 DB 首页（照抄 key_v4.is_ok）。"""
    if len(page_buf) < PAGE_SIZE:
        return False
    salt = page_buf[:SALT_SIZE]
    mac_salt = bytes(x ^ 0x3A for x in salt)
    passphrase = _xor_raw_key(passphrase, internal_db_key)
    new_key = PBKDF2(passphrase, salt, dkLen=KEY_SIZE, count=ROUND_COUNT, hmac_hash_module=SHA512)
    mac_key = PBKDF2(new_key, mac_salt, dkLen=KEY_SIZE, count=2, hmac_hash_module=SHA512)
    reserve = IV_SIZE + HMAC_SHA512_SIZE
    reserve = ((reserve + AES_BLOCK_SIZE - 1) // AES_BLOCK_SIZE) * AES_BLOCK_SIZE
    start, end = SALT_SIZE, PAGE_SIZE
    mac = hmac.new(mac_key, page_buf[start:end - reserve + IV_SIZE], SHA512)
    mac.update(struct.pack("<I", 1))
    hash_mac = mac.digest()
    off = end - reserve + IV_SIZE
    return hash_mac == page_buf[off:off + len(hash_mac)]


def _is_potential_key(key: bytes) -> bool:
    if len(key) != KEY_SIZE:
        return False
    if len(set(key)) < 15:
        return False
    if sum(32 <= b <= 126 for b in key) > 24:
        return False
    return True


# ---- 3. 内存扫描：定位 key 指针 ----

# 固定 22 字节花样（去掉前 6 个通配符），用于快速定位 key 地址 stub
_MEM_ANCHOR = bytes.fromhex(
    "00 00 00 00 00 00 00 00 00 00 20 00 00 00 00 00 00 00 2f 00 00 00 00")
_MEM_PREFIX = 6  # 花样前面 6 个通配字节


def _get_memory_regions(pid: int) -> list[tuple[int, int]]:
    if _VirtualQueryEx is None:
        raise RuntimeError("内存扫描仅支持 Windows")
    h = _OpenProcess(PROCESS_VM_READ | PROCESS_QUERY_INFORMATION, False, pid)
    if not h:
        raise RuntimeError(f"无法打开进程 PID {pid}（需管理员权限）")
    regions = []
    mbi = _MBI()
    addr = 0
    try:
        while _VirtualQueryEx(h, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi)):
            if mbi.State == MEM_COMMIT and mbi.Type == MEM_PRIVATE:
                regions.append((int(mbi.BaseAddress or 0), int(mbi.RegionSize)))
            addr = int(mbi.BaseAddress or 0) + int(mbi.RegionSize)
    finally:
        _CloseHandle(h)
    return regions


def _read_mem(pid: int, addr: int, size: int) -> bytes:
    h = _OpenProcess(PROCESS_VM_READ | PROCESS_QUERY_INFORMATION, False, pid)
    if not h:
        return b""
    try:
        buf = ctypes.create_string_buffer(size)
        n = ctypes.c_size_t(0)
        ok = _ReadProcessMemory(h, ctypes.c_void_p(addr), buf, size, ctypes.byref(n))
        return buf.raw[:n.value] if ok else b""
    finally:
        _CloseHandle(h)


def _find_anchor_offsets(region: bytes) -> list[int]:
    """在内存块里搜固定 22 字节锚点，返回锚点前的指针偏移列表。"""
    offsets = []
    idx = 0
    while True:
        idx = region.find(_MEM_ANCHOR, idx)
        if idx == -1:
            break
        if idx >= _MEM_PREFIX:
            offsets.append(idx - _MEM_PREFIX)
        idx += 1
    return offsets


def _scan_region(pid: int, base: int, size: int) -> list[bytes]:
    mem = _read_mem(pid, base, size)
    if not mem:
        return []
    keys = []
    for off in _find_anchor_offsets(mem):
        addr_bytes = mem[off:off + 8]
        if len(addr_bytes) != 8:
            continue
        ptr = struct.unpack("<Q", addr_bytes)[0]
        if ptr == 0:
            continue
        key = _read_mem(pid, ptr, KEY_SIZE)
        if len(key) == KEY_SIZE:
            keys.append(key)
    return keys


def _extract_raw_key_candidates(pid: int) -> list[bytes]:
    regions = _get_memory_regions(pid)
    candidates: list[bytes] = []
    for base, size in regions:
        candidates.extend(_scan_region(pid, base, size))
    # 去重 + 熵过滤
    uniq = list(dict.fromkeys(candidates))
    return [k for k in uniq if _is_potential_key(k)]


# ---- 顶层：自动取钥 ----

def extract_wechat_key(dll_path: str | Path, db_path: str | Path, pid: int,
                       progress=None) -> str | None:
    """自动提取微信密钥，返回 64 位 hex；失败返回 None。

    参数：Weixin.dll 路径、加密库路径（msg0.db，取首页做校验）、微信进程 PID。
    ``progress`` 可选：接收诊断文字（内存候选数等），失败时用于定位卡在哪一步。
    """
    report = progress or (lambda _msg: None)
    internal = extract_internal_key(dll_path)
    db = Path(db_path)
    with open(db, "rb") as f:
        page = f.read(PAGE_SIZE)
    if len(page) < PAGE_SIZE:
        report(f"库首页不足 {PAGE_SIZE} 字节，跳过校验")
        return None

    candidates = _extract_raw_key_candidates(pid)
    report(f"内存扫描得到 {len(candidates)} 个候选密钥")
    for raw in candidates:
        if _is_ok(raw, page, internal):
            final = _xor_raw_key(raw, internal)
            report("候选密钥通过 DB 首页校验")
            return final.hex()
    report("所有候选均未通过校验（微信版本/内部密钥可能不匹配）")
    return None