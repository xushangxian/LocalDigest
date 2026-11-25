"""hexdump wrapper.node 中 nt_sqlite3_key_v2 字符串附近的字节，判断其存储结构。"""

import sys
from pathlib import Path

PATH = Path(r"C:\Program Files\Tencent\QQNT\versions\9.9.30-48762\resources\app\wrapper.node")


def dump(data: bytes, off: int, size: int) -> None:
    print(f"--- 0x{off:X} ({size:#x} bytes) ---")
    chunk = data[off:off + size]
    for i in range(0, len(chunk), 16):
        b = chunk[i:i + 16]
        hx = " ".join(f"{x:02X}" for x in b)
        asc = "".join(chr(x) if 32 <= x < 127 else "." for x in b)
        print(f"0x{off+i:08X}  {hx:<47}  {asc}")


def main() -> int:
    data = PATH.read_bytes()
    dump(data, 0x3F2A270, 0x70)   # 字符串簇 1（含 nt_sqlite3_key_v2 @0x3F2A2B5）
    dump(data, 0x3F4D660, 0x90)   # 字符串簇 2（sqlite3_key/sqlite3_rekey 密集区）
    dump(data, 0x400F4D0, 0x70)   # 字符串簇 3（含 nt_sqlite3_key_v2 @0x400F512）
    return 0


if __name__ == "__main__":
    sys.exit(main())