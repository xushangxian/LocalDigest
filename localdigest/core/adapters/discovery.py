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


def _wechat_install_roots() -> list[Path]:
    """收集微信可能安装的位置（覆盖自定义盘符/目录）。

    顺序：运行中进程的可执行路径 → 注册表卸载信息 → 环境变量 →
    Program Files 标准位置。取钥用的 Weixin.dll 必须和当前运行的微信
    版本一致，所以「进程路径」优先级最高。
    """
    roots: list[Path] = []

    def add(value) -> None:
        if not value:
            return
        p = Path(str(value).strip().strip('"'))
        if p.is_dir() and p not in roots:
            roots.append(p)

    # 1) 运行中微信 exe 所在目录（及其版本父目录）
    try:
        for exe in find_process_image_paths(WECHAT_PROCESS_NAMES):
            add(exe.parent)
            add(exe.parent.parent)
    except Exception:  # noqa: BLE001 —— 探测失败继续走其它路径
        pass

    # 2) 注册表：微信没运行时也能找到安装位置
    try:
        import winreg
        hives = (
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Tencent"),
        )
        for hive, subkey in hives:
            try:
                key = winreg.OpenKey(hive, subkey)
            except OSError:
                continue
            i = 0
            while True:
                try:
                    name = winreg.EnumKey(key, i)
                except OSError:
                    break
                i += 1
                low = name.lower()
                if "weixin" not in low and "wechat" not in low and "微信" not in name:
                    continue
                try:
                    child = winreg.OpenKey(key, name)
                    for value in ("InstallLocation", "InstallDir", "Path"):
                        try:
                            loc, _ = winreg.QueryValueEx(child, value)
                        except OSError:
                            continue
                        add(loc)
                    winreg.CloseKey(child)
                except OSError:
                    continue
            winreg.CloseKey(key)
    except Exception:  # noqa: BLE001 —— 非 Windows / 无权限时跳过
        pass

    # 3) 用户显式指定：LOCALDIGEST_WEIXIN_DLL 可指向 dll 文件或其目录
    add(os.environ.get("LOCALDIGEST_WEIXIN_DLL", ""))

    # 4) 标准路径兜底
    pf = Path(os.environ.get("ProgramFiles", "C:/Program Files"))
    pf86 = Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)"))
    for base in (pf / "Tencent" / "Weixin", pf / "Tencent" / "WeChat",
                 pf86 / "Tencent" / "Weixin", pf86 / "Tencent" / "WeChat"):
        add(base)
    return roots


def discover_weixin_dll() -> list[Path]:
    """探测 Weixin.dll / WeChatWin.dll（含版本子目录，如 Weixin\\4.2.0.13\\Weixin.dll）。"""
    out: list[Path] = []

    def add(p: Path) -> None:
        if p.is_file() and p not in out:
            out.append(p)

    explicit = os.environ.get("LOCALDIGEST_WEIXIN_DLL", "").strip().strip('"')
    if explicit:
        add(Path(explicit))          # 显式指向 dll 文件本身

    for root in _wechat_install_roots():
        # 只在安装目录及两层子目录找；盘符根目录不展开，避免扫整块盘
        candidates = [root]
        if len(root.parts) > 1:
            try:
                candidates += [p for p in root.iterdir() if p.is_dir()]
                for sub in list(candidates[1:]):
                    candidates += [p for p in sub.iterdir() if p.is_dir()]
            except OSError:
                pass
        for base in candidates:
            for name in ("Weixin.dll", "WeChatWin.dll"):
                add(base / name)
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


def find_process_image_paths(names: tuple[str, ...]) -> list[Path]:
    """按进程名取 exe 完整路径（QueryFullProcessImageNameW）。

    find_pids 只给 PID；取钥用的 Weixin.dll 与 exe 同目录（或其版本子目录），
    所以必须知道安装目录。这同时解决「微信装在非 Program Files 位置」时
    discover_weixin_dll 找不到 dll 的问题。
    """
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
    matches: list[int] = []
    try:
        if k32.Process32FirstW(snap, ctypes.byref(e)):
            while True:
                if e.szExeFile.lower() in lowered:
                    matches.append(int(e.th32ProcessID))
                if not k32.Process32NextW(snap, ctypes.byref(e)):
                    break
    finally:
        k32.CloseHandle(snap)

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    out: list[Path] = []
    for pid in matches:
        h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            continue
        try:
            size = wintypes.DWORD(1024)
            buf = ctypes.create_unicode_buffer(1024)
            if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)) and buf.value:
                p = Path(buf.value)
                if p not in out:
                    out.append(p)
        finally:
            k32.CloseHandle(h)
    return out