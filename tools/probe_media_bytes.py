"""阶段0 探针：dump 真实 QQ 图片/语音消息的 protobuf 全部字段，定位媒体字节来源。

只读，不改任何业务数据/源码。输出写到 data/probe_media_report.txt（UTF-8）。

用法：
    .venv/Scripts/python.exe tools/probe_media_bytes.py --limit 8
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from localdigest.core.parsers.messages import body_of, _read_varint


def preview(val: bytes, n: int = 80) -> str:
    h = val[:n].hex()
    txt = "".join(chr(c) if 32 <= c < 127 else "." for c in val[:n])
    return f"len={len(val)} hex={h}{'...' if len(val) > n else ''} ascii={txt}"


def parse_fields(b: bytes):
    """返回 [(字段号, wire类型, 原始bytes或int)]，保留 wire 类型。"""
    out = []
    i = 0
    while i < len(b):
        try:
            tag, i = _read_varint(b, i)
        except ValueError:
            break
        fn, wt = tag >> 3, tag & 7
        if fn == 0:
            break
        if wt == 0:
            v, i = _read_varint(b, i)
            out.append((fn, wt, v))
        elif wt == 2:
            ln, i = _read_varint(b, i)
            out.append((fn, wt, b[i:i + ln]))
            i += ln
        elif wt == 1:
            out.append((fn, wt, b[i:i + 8]))
            i += 8
        elif wt == 5:
            out.append((fn, wt, b[i:i + 4]))
            i += 4
        else:
            out.append((fn, wt, b[i:]))
            break
    return out


def dump(b: bytes, indent: str, lines: list, depth: int = 0):
    for fn, wt, val in parse_fields(b):
        if wt == 0:
            lines.append(f"{indent}F{fn} varint = {val}")
        else:
            raw = val if isinstance(val, bytes) else bytes(val)
            lines.append(f"{indent}F{fn} wire{wt} {preview(raw)}")
            if depth < 2 and len(raw) >= 2:
                sub = parse_fields(raw)
                if len(sub) >= 2 and all(0 < f < 100000 for f, _, _ in sub):
                    lines.append(f"{indent}  └─ 疑似嵌套 protobuf（{len(sub)} 字段）:")
                    dump(raw, indent + "    ", lines, depth + 1)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="data/nt_msg.plain")
    ap.add_argument("--limit", type=int, default=8, help="每种类型 dump 几条")
    ap.add_argument("--out", default="data/probe_media_report.txt")
    args = ap.parse_args()

    db = Path(args.db)
    if not db.exists():
        print(f"明文库不存在：{db}", file=sys.stderr)
        return 1

    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro&immutable=1", uri=True)
    conn.row_factory = sqlite3.Row
    lines: list[str] = []
    found = {"image": 0, "voice": 0, "other": 0}
    type_count: dict[int, int] = {}

    for table in ("group_msg_table", "c2c_msg_table"):
        try:
            cur = conn.execute(f"SELECT [40001],[40020],[40021],[40050],[40093],[40800] "
                               f"FROM {table} WHERE [40800] IS NOT NULL")
        except sqlite3.Error as e:
            lines.append(f"表 {table} 读取失败：{e}")
            continue
        for row in cur:
            blob = row["40800"]
            if not blob:
                continue
            body = body_of(blob)
            fields = parse_fields(body)
            et = None
            for fn, wt, val in fields:
                if fn == 45002:
                    et = val if isinstance(val, int) else int.from_bytes(val, "little")
                    break
            type_count[et] = type_count.get(et, 0) + 1
            kind = {2: "image", 10: "voice"}.get(et)
            if kind is None or found[kind] >= args.limit:
                continue
            found[kind] += 1
            lines.append("=" * 90)
            lines.append(f"[{kind}] table={table} msg_id={row['40001']} "
                         f"time={row['40050']} peer={row['40021']} elem_type={et}")
            lines.append(f"外层 blob len={len(blob)}，内层 body len={len(body)}")
            dump(body, "  ", lines)
            lines.append("")

    conn.close()
    lines.insert(0, f"元素类型分布（45002）：{dict(type_count)}")
    lines.insert(1, f"dump 数量：{found}")
    out = Path(args.out)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"探针完成 → {out}")
    print(f"元素类型分布：{dict(type_count)}")
    print(f"dump 数量：{found}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
