"""自动探测 QQ / 微信本地数据路径（开箱即用，无需手填 .env）。

- QQ：``Documents/Tencent Files/<账号>/nt_qq/nt_db/nt_msg.db``（含 WAL）。
- 微信：安装目录下的 ``Weixin.dll`` + 数据目录 ``db_storage/msg0.db``。

路径规则是探测性（版本/安装位置会变），探测不到时返回空列表，调用方回退到 .env。
"""

from __future__ import annotations

import os
from pathlib import Path


def _home() -> Path:
    return Path(os.path.expanduser("~"))


def discover_qq_db() -> list[Path]:
    """在 Documents/Tencent Files 下探测所有账号的 nt_msg.db。"""
    base = _home() / "Documents" / "Tencent Files"
    out: list[Path] = []
    if not base.is_dir():
        return out
    for d in base.iterdir():
        p = d / "nt_qq" / "nt_db" / "nt_msg.db"
        if p.is_file():
            out.append(p)
    return out


def discover_weixin_dll() -> list[Path]:
    """探测 Weixin.dll / WeChatWin.dll（含版本子目录，如 Weixin\\4.2.0.13\\Weixin.dll）。"""
    pf = Path(os.environ.get("ProgramFiles", "C:/Program Files"))
    pf86 = Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)"))
    base_dirs = [
        pf / "Tencent" / "Weixin",
        pf / "Tencent" / "WeChat",
        pf86 / "Tencent" / "Weixin",
        pf86 / "Tencent" / "WeChat",
    ]
    out: list[Path] = []
    for b in base_dirs:
        if not b.is_dir():
            continue
        for name in ("Weixin.dll", "WeChatWin.dll"):
            for p in b.rglob(name):  # 递归找，覆盖 4.2.0.13 这类版本子目录
                if p not in out:
                    out.append(p)
    return out


def discover_wechat_message_db() -> list[Path]:
    """探测微信消息库 message_0.db（或 message_1.db…，新版 xwechat_files / 旧版 WeChat Files）。"""
    out: list[Path] = []
    for base_name in ("xwechat_files", "WeChat Files"):
        base = _home() / "Documents" / base_name
        if not base.is_dir():
            continue
        for acct in base.iterdir():
            if not acct.is_dir() or acct.name in ("all_users", "Backup"):
                continue
            for name in ("msg_0.db", "msg0.db"):  # 旧版兜底
                p = acct / name
                if p.is_file() and p not in out:
                    out.append(p)
            msg_dir = acct / "db_storage" / "message"
            if msg_dir.is_dir():
                for p in msg_dir.glob("message_*.db"):
                    if "fts" in p.name or "resource" in p.name:
                        continue
                    if p not in out:
                        out.append(p)
    return out


def discover_wechat_contact_db() -> list[Path]:
    """探测微信联系人库 contact.db（用于联系人显示名）。"""
    out: list[Path] = []
    for base_name in ("xwechat_files", "WeChat Files"):
        base = _home() / "Documents" / base_name
        if not base.is_dir():
            continue
        for acct in base.iterdir():
            p = acct / "db_storage" / "contact" / "contact.db"
            if p.is_file() and p not in out:
                out.append(p)
    return out


def discover_wechat_db() -> list[Path]:
    """兼容旧名：返回消息库（同 discover_wechat_message_db）。"""
    return discover_wechat_message_db()


# ---------------------------------------------------------------- 进程名

WECHAT_PROCESS_NAMES = ("weixin.exe", "wechat.exe")
QQ_PROCESS_NAMES = ("qq.exe",)


def find_pids(names: tuple[str, ...]) -> list[int]:
    """按进程名枚举 PID（Toolhelp32 快照）。"""
    import ctypes
    import sys
    from ctypes import wintypes

    if sys.platform != "win32":
        return []
    k32 = ctypes.windll.kernel32
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)
    if snap in (0, -1):
        return []

    class _PE32(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
            ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260),
        ]

    e = _PE32()
    e.dwSize = ctypes.sizeof(_PE32)
    lowered = {n.lower() for n in names}
    pids: list[int] = []
    try:
        if k32.Process32FirstW(snap, ctypes.byref(e)):
            while True:
                if e.szExeFile.lower() in lowered:
                    pids.append(int(e.th32ProcessID))
                if not k32.Process32NextW(snap, ctypes.byref(e)):
                    break
    finally:
        k32.CloseHandle(snap)
    return pids


def find_wechat_pids() -> list[int]:
    return find_pids(WECHAT_PROCESS_NAMES)