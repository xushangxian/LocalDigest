"""WeChat 4.x 密钥自动捕获 CLI（可移植：换机器/账号也能运行时抓当前密钥）。

用法（需管理员权限）：
    .venv/Scripts/python.exe tools/capture_wechat_key.py --dll "C:\\...\\Weixin.dll" --db "C:\\...\\msg0.db"

流程：自动找微信进程 PID → 扫 Weixin.dll 取内部密钥 + 扫内存取原始密钥 → XOR + 校验
→ DPAPI 缓存到 data/wechat_key.dpapi（本地加密，明文不落盘）。
"""

import argparse
import ctypes
import sys
from ctypes import wintypes
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from localdigest.core.memory_reader import DPAPICache
from localdigest.core.wechat_key import extract_wechat_key

_WX_NAMES = ("weixin.exe", "wechat.exe")
_TH32CS_SNAPPROCESS = 0x2


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


def _find_wx_pids() -> list[int]:
    """枚举所有微信进程 PID（WeChat 4.x 是多进程，需逐个尝试取钥）。"""
    pids: list[int] = []
    if sys.platform != "win32":
        return pids
    k32 = ctypes.windll.kernel32
    snap = k32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if snap in (0, -1):
        return pids
    entry = _PROCESSENTRY32W()
    entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
    try:
        if k32.Process32FirstW(snap, ctypes.byref(entry)):
            while True:
                if entry.szExeFile.lower() in _WX_NAMES:
                    pids.append(int(entry.th32ProcessID))
                if not k32.Process32NextW(snap, ctypes.byref(entry)):
                    break
    finally:
        k32.CloseHandle(snap)
    return pids


def main() -> int:
    ap = argparse.ArgumentParser(description="WeChat 4.x 密钥自动捕获")
    ap.add_argument("--dll", help="Weixin.dll 路径")
    ap.add_argument("--db", help="加密库路径（message_0.db）")
    ap.add_argument("--out", default="data/wechat_key.dpapi", help="密钥 DPAPI 缓存路径")
    args = ap.parse_args()

    if not args.dll or not Path(args.dll).exists():
        print("需 --dll 指向 Weixin.dll（微信安装目录下）", file=sys.stderr)
        return 1
    if not args.db or not Path(args.db).exists():
        print("需 --db 指向 message_0.db（微信数据目录 db_storage/message 下）", file=sys.stderr)
        return 1

    pids = _find_wx_pids()
    if not pids:
        print("未找到微信进程（Weixin.exe），请先启动并登录微信", file=sys.stderr)
        return 1
    print(f"[*] 微信 PID = {pids}")

    for pid in pids:
        hexkey = extract_wechat_key(args.dll, args.db, pid)
        if hexkey:
            DPAPICache(args.out).store(bytes.fromhex(hexkey))
            print(f"[+] 密钥已缓存到 {args.out}（{len(hexkey) // 2} 字节，明文不回显）")
            return 0
    print("[-] 取钥失败：内存里没校验到有效密钥（可能需管理员权限 / 微信版本不同）", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())