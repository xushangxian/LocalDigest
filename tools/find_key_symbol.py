"""静态定位 nt_sqlite3_key_v2 的字符串引用（只读扫描，不注入进程）。

背景：QQ NT 的取钥函数 ``nt_sqlite3_key_v2`` 不导出、无符号、无 PDB。但它的函数名
通常作为字符串常量保留在 .rdata（调试日志/符号注册）。找到字符串文件偏移后，下一步
再定位引用该字符串的 LEA 指令 → 函数 RVA → Frida hook 地址。

用法：tools/find_key_symbol.py [根目录，默认 QQNT 安装目录]
"""

import sys
from pathlib import Path

TARGETS = [
    b"nt_sqlite3_key_v2",
    b"sqlite3_key_v2",
    b"sqlite3_key",
    b"nt_sqlite3_key",
    b"sqlite3_rekey",
]

ROOTS = [
    Path("C:/Program Files/Tencent/QQNT"),
]


def scan_file(path: Path) -> None:
    try:
        data = path.read_bytes()
    except OSError:
        return
    for t in TARGETS:
        start = 0
        while True:
            i = data.find(t, start)
            if i < 0:
                break
            print(f"{path}  '{t.decode():<18}' @ file offset 0x{i:X}")
            start = i + 1


def main() -> int:
    for root in ROOTS:
        if not root.exists():
            print(f"目录不存在：{root}")
            continue
        for p in root.rglob("*"):
            try:
                if not p.is_file():
                    continue
                if p.suffix.lower() == ".node" or p.name.lower() == "qqnt.dll":
                    scan_file(p)
            except OSError:
                pass
    return 0


if __name__ == "__main__":
    sys.exit(main())