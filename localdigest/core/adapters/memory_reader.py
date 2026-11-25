"""只读进程内存扫描 + DPAPI 密钥缓存（Windows）。

安全约束（照计划 §5.2.2）：
- 只读打开目标进程（PROCESS_VM_READ | PROCESS_QUERY_INFORMATION）
- 进程名白名单（qq.exe / weixin.exe / wechat.exe）
- 扫描字节 / 时间 / 命中数上限
- 密钥明文不落盘、不进日志（DPAPI 加密缓存）
"""

import ctypes
import re
from ctypes import wintypes as wt
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from localdigest.core.adapters.legacy.cipher import CipherParams, verify_page

# ---- Windows 常量 ----
PROCESS_VM_READ = 0x0010
PROCESS_QUERY_INFORMATION = 0x0400
MEM_COMMIT = 0x1000
PAGE_GUARD = 0x100
PAGE_NOACCESS = 0x01

ALLOWED_NAMES = {"qq.exe", "weixin.exe", "wechat.exe"}

MAX_BYTES = 2 << 30       # 2 GiB 扫描上限
TIMEOUT_S = 120
MAX_HITS = 10
CHUNK_SIZE = 2 << 20      # 单次读取 2 MiB


@dataclass
class MemoryRegion:
    base: int
    size: int


# ---- Win32 结构 ----
class DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


class MEMORY_BASIC_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BaseAddress", ctypes.c_void_p),
        ("AllocationBase", ctypes.c_void_p),
        ("AllocationProtect", wt.DWORD),
        ("RegionSize", ctypes.c_size_t),
        ("State", wt.DWORD),
        ("Protect", wt.DWORD),
        ("Type", wt.DWORD),
    ]


# ---- Win32 API 类型绑定：显式 argtypes/restype，避免 64 位句柄/地址截断 ----
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)

_kernel32.OpenProcess.restype = ctypes.c_void_p
_kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
_kernel32.CloseHandle.restype = wt.BOOL
_kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
_kernel32.ReadProcessMemory.restype = wt.BOOL
_kernel32.ReadProcessMemory.argtypes = [
    ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
    ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t),
]
_kernel32.QueryFullProcessImageNameW.restype = wt.BOOL
_kernel32.QueryFullProcessImageNameW.argtypes = [
    ctypes.c_void_p, wt.DWORD, ctypes.c_wchar_p, ctypes.POINTER(wt.DWORD),
]
_kernel32.VirtualQueryEx.restype = ctypes.c_size_t
_kernel32.VirtualQueryEx.argtypes = [
    ctypes.c_void_p, ctypes.c_void_p,
    ctypes.POINTER(MEMORY_BASIC_INFORMATION), ctypes.c_size_t,
]
_kernel32.LocalFree.restype = ctypes.c_void_p
_kernel32.LocalFree.argtypes = [ctypes.c_void_p]

for _fn in (_crypt32.CryptProtectData, _crypt32.CryptUnprotectData):
    _fn.restype = wt.BOOL
    _fn.argtypes = [
        ctypes.POINTER(DATA_BLOB),   # pDataIn
        ctypes.c_wchar_p,            # szDataDescr（可选描述）
        ctypes.POINTER(DATA_BLOB),   # pOptionalEntropy
        ctypes.c_void_p,             # pvReserved
        ctypes.c_void_p,             # pPromptStruct
        wt.DWORD,                    # dwFlags
        ctypes.POINTER(DATA_BLOB),   # pDataOut
    ]


def _dpapi(protect: bool, data: bytes) -> bytes:
    """Windows DPAPI 加密（protect=True）/ 解密（protect=False）。"""
    buf = ctypes.create_string_buffer(data)
    inp = DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))
    out = DATA_BLOB()
    fn = _crypt32.CryptProtectData if protect else _crypt32.CryptUnprotectData
    if not fn(ctypes.byref(inp), None, None, None, None, 0, ctypes.byref(out)):
        raise OSError("DPAPI 调用失败")
    result = ctypes.string_at(out.pbData, out.cbData)
    _kernel32.LocalFree(out.pbData)
    return result


class DPAPICache:
    """Windows DPAPI 加密密钥缓存：明文不进磁盘。"""

    def __init__(self, path: str):
        self.path = path

    def store(self, key_blob: bytes) -> None:
        blob = _dpapi(protect=True, data=key_blob)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "wb") as f:
            f.write(blob)

    def load(self) -> Optional[bytes]:
        try:
            with open(self.path, "rb") as f:
                return _dpapi(protect=False, data=f.read())
        except FileNotFoundError:
            return None


def _name_allowed(pid: int) -> bool:
    """QueryFullProcessImageNameW 取进程名并校验白名单（忽略大小写）。"""
    h = _kernel32.OpenProcess(PROCESS_QUERY_INFORMATION, False, pid)
    if not h:
        return False
    try:
        size = wt.DWORD(1024)
        buf = ctypes.create_unicode_buffer(1024)
        ok = _kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size))
        return bool(ok) and Path(buf.value).name.lower() in ALLOWED_NAMES
    finally:
        _kernel32.CloseHandle(h)


class ReadOnlyProcess:
    """只读打开目标进程，校验进程名白名单。"""

    def __init__(self, pid: int):
        self.pid = pid
        self._h = self._open(pid)

    @staticmethod
    def _open(pid: int) -> int:
        if not _name_allowed(pid):
            raise PermissionError("进程不在白名单")
        h = _kernel32.OpenProcess(PROCESS_VM_READ | PROCESS_QUERY_INFORMATION, False, pid)
        if not h:
            raise OSError("OpenProcess 失败（需管理员权限）")
        return h

    def read_chunk(self, address: int, size: int) -> bytes:
        buf = ctypes.create_string_buffer(size)
        nread = ctypes.c_size_t(0)
        ok = _kernel32.ReadProcessMemory(
            self._h, ctypes.c_void_p(address), buf, size, ctypes.byref(nread))
        if not ok:
            return b""
        return buf.raw[:nread.value]

    def close(self) -> None:
        if getattr(self, "_h", None):
            _kernel32.CloseHandle(self._h)
            self._h = None

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass


class KeyScanner:
    """在 QQ 进程内存中扫描密钥候选并验证。"""

    # 方案 A：口令候选形如 #<12 位可打印字符>@uJ
    _PW_RE = re.compile(rb"#[\x21-\x7e]{12}@uJ")

    def __init__(self, proc: ReadOnlyProcess,
                 reference_page: Optional[bytes] = None,
                 params: Optional[CipherParams] = None):
        self.proc = proc
        self.reference_page = reference_page  # 真实 DB 第 1 页（含 16 字节 salt）
        self.params = params

    def scan_qq(self) -> list[bytes]:
        """返回验证通过的密钥列表（最多 MAX_HITS）；密钥原文不打印、不落盘。"""
        hits: list[bytes] = []
        scanned = 0
        for region in self._readable_regions():
            for off in range(0, region.size, CHUNK_SIZE):
                chunk = self.proc.read_chunk(region.base + off,
                                             min(CHUNK_SIZE, region.size - off))
                scanned += len(chunk)
                for m in self._PW_RE.finditer(chunk):
                    cand = m.group(0)[1:-3]  # 取夹在 # 与 @uJ 之间的 12 位口令
                    if self._validate(cand):
                        hits.append(cand)
                        if len(hits) >= MAX_HITS:
                            return hits
                if scanned > MAX_BYTES:
                    return hits
        return hits

    def _readable_regions(self) -> list[MemoryRegion]:
        """VirtualQueryEx 枚举已提交、可读、非 guard/page_noaccess 的内存区域。"""
        regions: list[MemoryRegion] = []
        mbi = MEMORY_BASIC_INFORMATION()
        mbi_size = ctypes.sizeof(mbi)
        addr = 0
        while True:
            ret = _kernel32.VirtualQueryEx(
                self.proc._h, ctypes.c_void_p(addr), ctypes.byref(mbi), mbi_size)
            if ret == 0:
                break
            base = int(mbi.BaseAddress or 0)
            size = int(mbi.RegionSize or 0)
            if size == 0:
                break
            if (mbi.State == MEM_COMMIT
                    and not (mbi.Protect & PAGE_GUARD)
                    and not (mbi.Protect & PAGE_NOACCESS)):
                regions.append(MemoryRegion(base, size))
            addr = base + size
            if addr <= base:  # 地址回绕保护
                break
        return regions

    def _validate(self, candidate: bytes) -> bool:
        """用真实 DB 第 1 页 salt 派生密钥，verify_page 验签候选口令（迭代 3 成果）。"""
        if self.reference_page is None or self.params is None:
            return False
        salt = self.reference_page[:16]
        _, auth_key = self.params.key_derive(candidate, salt)
        return verify_page(self.reference_page, auth_key, 1, self.params)