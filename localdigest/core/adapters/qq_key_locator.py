"""QQ NT 取钥函数的静态定位器（不依赖固定 RVA / 序言）。

思路来自社区 ``qq-win-db-key`` 的 ``windows_ntqq_get_key.ps1``：

1. 在 ``wrapper.node`` 的 ``.rdata`` 里找日志格式串
   ``nt_sqlite3_key_v2: db=%p zDb=%s``；
2. 在 ``.text`` 里找引用该字符串的 RIP-relative ``LEA``（``48 8D 05 disp32``）；
3. 在 PE 异常目录（``.pdata``）里二分查找包含该 LEA 的函数，得到函数入口 RVA。

这样每次升级 QQ 都按当前二进制重新计算，不再依赖「某个版本的固定偏移」或
「函数序言字节不变」。找到的 RVA 仍交给 Frida 在 ``base + rva`` 处 hook。

本模块只读文件、不启动 QQ、不注入进程，失败返回 ``None`` 并把原因写进 log。
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

# 与 wrapper.node 内日志文案保持一致；QQ 改文案时这里会失败并写日志
LOG_PATTERN = b"nt_sqlite3_key_v2: db=%p zDb=%s"

_IMAGE_FILE_MACHINE_AMD64 = 0x8664
_PE32_PLUS_MAGIC = 0x20B
_DIR_EXCEPTION = 3


@dataclass(frozen=True)
class Section:
    name: str
    virtual_address: int
    virtual_size: int
    raw_pointer: int
    raw_size: int


@dataclass(frozen=True)
class QQKeyLocation:
    function_rva: int
    lea_rva: int
    string_rva: int
    image_base: int
    method: str = "string-xref"
    candidates: tuple[int, ...] = ()


def _u16(data: bytes, off: int) -> int:
    return struct.unpack_from("<H", data, off)[0]


def _u32(data: bytes, off: int) -> int:
    return struct.unpack_from("<I", data, off)[0]


def _i32(data: bytes, off: int) -> int:
    return struct.unpack_from("<i", data, off)[0]


def _u64(data: bytes, off: int) -> int:
    return struct.unpack_from("<Q", data, off)[0]


def _rva_to_offset(rva: int, sections: dict[str, Section]) -> int | None:
    for s in sections.values():
        if s.virtual_address <= rva < s.virtual_address + max(s.virtual_size, s.raw_size):
            return s.raw_pointer + (rva - s.virtual_address)
    return None


def _parse_sections(data: bytes) -> tuple[int, int, int, dict[str, Section]]:
    """返回 (image_base, exception_dir_rva, exception_dir_size, sections)。

    结构不合法时抛 ValueError（调用方翻译成日志）。
    """
    if len(data) < 0x40 or data[:2] != b"MZ":
        raise ValueError("不是有效 PE（缺少 MZ）")
    pe = _u32(data, 0x3C)
    if pe + 24 > len(data) or data[pe:pe + 4] != b"PE\0\0":
        raise ValueError("不是有效 PE（缺少 PE 签名）")
    coff = pe + 4
    machine = _u16(data, coff)
    if machine != _IMAGE_FILE_MACHINE_AMD64:
        raise ValueError(f"只支持 x64 PE（machine=0x{machine:X}）")
    nsec = _u16(data, coff + 2)
    opt_size = _u16(data, coff + 16)
    opt = coff + 20
    if opt + opt_size > len(data) or _u16(data, opt) != _PE32_PLUS_MAGIC:
        raise ValueError("只支持 PE32+（x64）")

    image_base = _u64(data, opt + 24)
    nrva = _u32(data, opt + 108) if opt + 112 <= len(data) else 0
    if nrva <= _DIR_EXCEPTION:
        raise ValueError("PE 没有异常目录（.pdata），无法反推函数入口")

    dirs = opt + 112
    exc_rva = _u32(data, dirs + _DIR_EXCEPTION * 8)
    exc_size = _u32(data, dirs + _DIR_EXCEPTION * 8 + 4)

    sections: dict[str, Section] = {}
    sh = opt + opt_size
    for i in range(nsec):
        off = sh + i * 40
        if off + 40 > len(data):
            break
        name = data[off:off + 8].split(b"\0", 1)[0].decode("ascii", "replace")
        sections[name] = Section(
            name=name,
            virtual_address=_u32(data, off + 12),
            virtual_size=_u32(data, off + 8),
            raw_pointer=_u32(data, off + 20),
            raw_size=_u32(data, off + 16),
        )
    if not sections:
        raise ValueError("PE 没有节表")
    return image_base, exc_rva, exc_size, sections


def _find_string_rva(data: bytes, sections: dict[str, Section],
                     pattern: bytes,
                     log: Callable[[str], None]) -> int:
    rdata = sections.get(".rdata")
    # 有些构建把只读数据并进别的节；退化到全文件搜索并反查节
    if rdata is None:
        log("静态定位：没有 .rdata 节，退回全文件搜索字符串")
        hits = [i for i in _find_all(data, pattern)]
        if not hits:
            raise ValueError("找不到 nt_sqlite3_key_v2 日志字符串")
        off = hits[0]
        for s in sections.values():
            if s.raw_pointer <= off < s.raw_pointer + s.raw_size:
                return s.virtual_address + (off - s.raw_pointer)
        raise ValueError("字符串不在任何节内")

    start = rdata.raw_pointer
    end = min(len(data), start + rdata.raw_size)
    idx = data.find(pattern, start, end)
    if idx < 0:
        raise ValueError("找不到 nt_sqlite3_key_v2 日志字符串（QQ 可能改了日志文案）")
    all_hits = len(_find_all(data[start:end], pattern))
    log(f"静态定位：日志字符串命中 {all_hits} 处，采用第一处")
    return rdata.virtual_address + (idx - start)


def _find_all(haystack: bytes, needle: bytes) -> list[int]:
    out: list[int] = []
    i = haystack.find(needle)
    while i >= 0:
        out.append(i)
        i = haystack.find(needle, i + 1)
    return out


def _find_lea_rvas(data: bytes, text: Section, string_rva: int,
                   log: Callable[[str], None]) -> list[int]:
    """扫描 .text 中所有指向 string_rva 的 RIP-relative LEA。"""
    start = text.raw_pointer
    end = min(len(data), start + text.raw_size)
    found: list[int] = []
    # 指令形态固定为 7 字节：48 REX.W | 8D LEA | ModRM(mod=00,r/m=101) | disp32
    i = start
    while True:
        i = data.find(b"\x48\x8d", i, end - 6)
        if i < 0:
            break
        modrm = data[i + 2]
        if (modrm & 0xC7) != 0x05:
            i += 1
            continue
        disp = _i32(data, i + 3)
        instr_rva = text.virtual_address + (i - start)
        target = instr_rva + 7 + disp
        if target == string_rva:
            found.append(instr_rva)
        i += 1
    log(f"静态定位：引用该字符串的 LEA 命中 {len(found)} 处"
        + ("" if not found else "（" + "、".join(f"0x{x:X}" for x in found[:8]) + "）"))
    return found


def _function_for_rva(data: bytes, sections: dict[str, Section],
                      exc_rva: int, exc_size: int, lea_rva: int,
                      log: Callable[[str], None]) -> int:
    off = _rva_to_offset(exc_rva, sections)
    if off is None:
        raise ValueError("异常目录 RVA 不在任何节内")
    count = exc_size // 12
    entries: list[tuple[int, int]] = []
    for i in range(count):
        e = off + i * 12
        if e + 12 > len(data):
            break
        entries.append((_u32(data, e), _u32(data, e + 4)))
    if not entries:
        raise ValueError("异常目录为空（.pdata 不可用）")

    lo, hi = 0, len(entries) - 1
    while lo <= hi:
        mid = (lo + hi) // 2
        begin, end = entries[mid]
        if lea_rva < begin:
            hi = mid - 1
        elif lea_rva >= end:
            lo = mid + 1
        else:
            log(f"静态定位：LEA 落在函数 0x{begin:X}-0x{end:X}，函数入口 0x{begin:X}")
            return begin
    raise ValueError(f"异常目录里没有包含 LEA 0x{lea_rva:X} 的函数（可能被内联/剥离 unwind）")


def locate_in_bytes(data: bytes,
                    log: Callable[[str], None] | None = None) -> QQKeyLocation | None:
    """在 wrapper.node 字节内容里定位取钥函数；失败返回 None 并记录原因。"""
    emit = log or (lambda _m: None)
    try:
        image_base, exc_rva, exc_size, sections = _parse_sections(data)
        emit("静态定位：节表 " + "、".join(
            f"{s.name}(VA=0x{s.virtual_address:X},raw=0x{s.raw_pointer:X})"
            for s in sections.values()))
        string_rva = _find_string_rva(data, sections, LOG_PATTERN, emit)
        emit(f"静态定位：日志字符串 RVA=0x{string_rva:X}")

        text = sections.get(".text")
        if text is None:
            raise ValueError("没有 .text 节")
        leas = _find_lea_rvas(data, text, string_rva, emit)
        if not leas:
            raise ValueError("没有找到引用日志字符串的 LEA（编译器可能换了引用方式）")

        last_error: ValueError | None = None
        for lea in leas:
            try:
                func = _function_for_rva(data, sections, exc_rva, exc_size, lea, emit)
            except ValueError as e:
                last_error = e
                emit(f"静态定位：LEA 0x{lea:X} 反推函数失败：{e}")
                continue
            return QQKeyLocation(function_rva=func, lea_rva=lea,
                                 string_rva=string_rva, image_base=image_base,
                                 candidates=tuple(leas))
        raise last_error or ValueError("所有 LEA 候选都无法反推函数")
    except (ValueError, struct.error) as e:
        emit(f"静态定位失败：{e}")
        return None
    except Exception as e:  # noqa: BLE001 —— 定位失败不应影响后续兜底路径
        emit(f"静态定位异常：{type(e).__name__}: {e}")
        return None


def locate_key_function(wrapper_path: str | Path,
                        log: Callable[[str], None] | None = None) -> QQKeyLocation | None:
    """读取 wrapper.node 文件并定位。

    优先直接读文件（节表里 ``PointerToRawData`` 指向文件偏移）；
    读不到时退回映射视图（此时节表里的值被运行时改成内存地址，需要另行解析）。
    """
    emit = log or (lambda _m: None)
    p = Path(wrapper_path)
    try:
        data = p.read_bytes()
    except OSError as e:
        emit(f"静态定位：直接读取失败（{p}）：{e}，尝试映射视图")
        data = _read_mapped_sections(p, emit)
        if data is None:
            return None
    emit(f"静态定位：分析 {p}（{len(data) // 1024 // 1024} MB）")
    return locate_in_bytes(data, emit)


def _read_mapped_sections(path: Path,
                          emit: Callable[[str], None]) -> bytes | None:
    """映射视图兜底：按内存语义（VirtualAddress/VirtualSize 即地址）拼回文件布局。

    不保证与原文件字节一致，只保证「按 RVA 能读到同一段内容」，定位链依旧成立。
    """
    try:
        raw = path.read_bytes()
    except OSError as e:
        emit(f"静态定位：无法读取任何内容：{e}")
        return None
    try:
        image_base, _exc_rva, _exc_size, sections = _parse_sections(raw)
    except ValueError as e:
        emit(f"静态定位：映射视图解析失败：{e}")
        return None

    # 映射视图里每个节的 VirtualAddress 是真实 VA；减去 ImageBase 得 RVA
    ordered = sorted(sections.values(), key=lambda s: s.virtual_address)
    out = bytearray()
    for s in ordered:
        rva = s.virtual_address - image_base if s.virtual_address >= image_base \
            else s.virtual_address
        if rva < 0:
            continue
        if len(out) < rva:
            out.extend(b"\0" * (rva - len(out)))
        size = max(s.virtual_size, 1)
        out.extend(raw[s.raw_pointer:s.raw_pointer + size].ljust(size, b"\0"))
    emit(f"静态定位：已按映射视图重组 {len(ordered)} 个节")
    return bytes(out)


# ---------------------------------------------------------------- 安装路径探测

def find_wrapper_node() -> Path | None:
    """从注册表/安装目录找当前 QQ 的 wrapper.node（静态定位的兜底来源）。

    优先注册表里的版本号；找不到时若 ``versions/`` 下只有一个目录就用它，
    多个目录无法判断时返回 None（调用方会退回进程模块路径/序言扫描）。
    """
    import json
    import winreg

    uninstall_paths = (
        r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\QQ",
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\NTQQ",
    )
    install_dir = None
    for rel in uninstall_paths:
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rel) as key:
                uninstall, _ = winreg.QueryValueEx(key, "UninstallString")
        except OSError:
            continue
        uninstall = str(uninstall).strip().strip('"')
        idx = uninstall.lower().find(".exe")
        exe = uninstall[:idx + 4] if idx > 0 else uninstall.split(" ")[0]
        install_dir = Path(exe).parent
        break
    if install_dir is None or not install_dir.is_dir():
        return None

    version = None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Tencent\QQNT") as key:
            version, _ = winreg.QueryValueEx(key, "Version")
    except OSError:
        pass
    if not version:
        try:
            cfg = json.loads((install_dir / "config.json").read_text(encoding="utf-8"))
            version = cfg.get("curVersion")
        except (OSError, ValueError):
            version = None

    versions = install_dir / "versions"
    if version:
        cand = versions / str(version) / "resources" / "app" / "wrapper.node"
        if cand.is_file():
            return cand
    if versions.is_dir():
        dirs = [d for d in versions.iterdir() if d.is_dir()]
        if len(dirs) == 1:
            cand = dirs[0] / "resources" / "app" / "wrapper.node"
            if cand.is_file():
                return cand
    return None
