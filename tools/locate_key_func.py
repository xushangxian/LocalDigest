"""静态定位 nt_sqlite3_key_v2 函数入口（wrapper.node，capstone + pefile 版）。

方法：pefile 映射字符串 RVA → 在 .text 中找引用它的 rip-relative LEA/MOV（及 movabs 绝对地址）
→ capstone 反汇编命中附近 → 回溯函数序言得到入口 RVA（+ ImageBase 即运行时 VA）。
"""

import struct
import sys
from pathlib import Path

from capstone import Cs, CS_ARCH_X86, CS_MODE_64

import pefile

DEFAULT = Path(r"C:\Program Files\Tencent\QQNT\versions\9.9.30-48762\resources\app\wrapper.node")
STR_FMT_FILE_OFF = 0x3F2A2B5   # "nt_sqlite3_key_v2: db=%p zDb=%s"（hexdump 实测起始）
STR_NOKEY_FILE_OFF = 0x400F512  # "nt_sqlite3_key_v2: no key provided"（hexdump 实测起始）

REXES = (0x48, 0x4C)
MODRMS = (0x05, 0x0D, 0x15, 0x1D, 0x25, 0x2D, 0x35, 0x3D)


def main() -> int:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT
    data = path.read_bytes()
    pe = pefile.PE(str(path))
    image_base = pe.OPTIONAL_HEADER.ImageBase
    text = next(s for s in pe.sections if s.Name.rstrip(b"\x00") == b".text")
    text_rva = text.VirtualAddress
    text_raw = data[text.PointerToRawData:text.PointerToRawData + text.SizeOfRawData]
    print(f"ImageBase=0x{image_base:X}  .text RVA=0x{text_rva:X} raw=0x{text.PointerToRawData:X} "
          f"size=0x{text.SizeOfRawData:X}")

    for label, foff in (("entry-fmt", STR_FMT_FILE_OFF), ("nokey-fmt", STR_NOKEY_FILE_OFF)):
        rva = pe.get_rva_from_offset(foff)
        va = image_base + rva
        print(f"\n[{label}] file off 0x{foff:X} -> RVA 0x{rva:X} -> VA 0x{va:X}")
        hits = []
        # 1) rip-relative lea/mov
        for i in range(len(text_raw) - 6):
            if text_raw[i] in REXES and text_raw[i + 1] in (0x8D, 0x8B) and text_raw[i + 2] in MODRMS:
                disp = struct.unpack_from("<i", text_raw, i + 3)[0]
                org = text_rva + i
                target = (org + 7 + disp) & 0xFFFFFFFFFFFFFFFF
                if target == rva:
                    hits.append((org, "rip-rel"))
        # 2) movabs 绝对地址（imm64 = image_base + rva，小端 8 字节）
        pat = struct.pack("<Q", va)
        k = 0
        while True:
            k = text_raw.find(pat, k)
            if k < 0:
                break
            hits.append((text_rva + k - 1, "movabs?"))  # 前一字节为 opcode；粗略
            k += 1
        print(f"  命中 {len(hits)} 处引用")
        md = Cs(CS_ARCH_X86, CS_MODE_64)
        for org, kind in hits[:4]:
            off = org - text_rva
            print(f"  [{kind}] 引用指令 @ RVA 0x{org:X}")
            # 向上回溯函数入口：找 0xCC 填充块结束 + 反汇编确认
            j = off - 1
            while j > 0 and text_raw[j] in (0xCC, 0x90, 0x00):
                j -= 1
            # 打印回溯到的入口附近反汇编
            start = max(0, j - 16)
            code = text_raw[j:j + 64]
            print(f"    疑似入口 RVA 0x{text_rva + j:X}，附近反汇编：")
            for insn in md.disasm(code, text_rva + j):
                print(f"      0x{insn.address:08X}  {insn.mnemonic:<8} {insn.op_str}")
    return 0


if __name__ == "__main__":
    sys.exit(main())