"""迭代 5 测试程序：从解密后的明文库读出消息，供人工核对是否读得出来。

用法
    # 先确保已解密出明文库（迭代 3 产出）：
    .venv/Scripts/python.exe tools/decrypt_qq.py "<nt_msg.db>" --out data/nt_msg.plain

    # 再读消息（默认显示最近 30 条）：
    .venv/Scripts/python.exe tools/read_messages.py

    # 指定库 / 条数 / 同时落一份 UTF-8 文件（控制台乱码时可打开文件看）：
    .venv/Scripts/python.exe tools/read_messages.py --db data/nt_msg.plain --limit 50 --out data/messages.txt

验证点
    - 能打印出「时间 + 群号/好友 + 发送者 + 正文」即解析成功。
    - 若控制台中文乱码（GBK），看 --out 导出的 UTF-8 文件，或把终端切到 UTF-8。
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from localdigest.core.messages import iter_messages, fmt_time, load_peer_names

# 尽量让 stdout 以 UTF-8 输出（Windows Terminal / 现代终端能正确显示中文、emoji）
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


def main() -> int:
    ap = argparse.ArgumentParser(description="读取 QQ NT 明文库中的消息")
    ap.add_argument("--db", default="data/nt_msg.plain", help="明文 SQLite 路径")
    ap.add_argument("--limit", type=int, default=30, help="显示最近 N 条")
    ap.add_argument("--out", help="同时导出到 UTF-8 文件（可选）")
    args = ap.parse_args()

    db = Path(args.db)
    if not db.exists():
        print(f"明文库不存在：{db}。先跑 decrypt_qq.py 解密。", file=sys.stderr)
        return 1

    msgs = list(iter_messages(db))
    if not msgs:
        print("没有解析出任何消息。")
        return 2

    # 群名/好友名：先取最近联系表（无需额外解密），再用 group_names.json（来自 group_info.db）覆盖补齐
    peer_names = load_peer_names(db)
    gj = Path("data/group_names.json")
    if gj.exists():
        try:
            peer_names.update(json.loads(gj.read_text(encoding="utf-8")))
        except (json.JSONDecodeError, OSError):
            pass

    stats = Counter(m.table for m in msgs)
    types = Counter(m.elem_type for m in msgs)
    print(f"共读到 {len(msgs)} 条消息（群聊 {stats['group']} / 私聊 {stats['c2c']}）；"
          f"元素类型分布 {dict(types)}\n")

    # 最近 N 条（按时间倒序）
    recent = sorted(msgs, key=lambda m: m.time or 0, reverse=True)[: args.limit]
    lines = []
    for m in recent:
        content = m.text or "[无文本]"
        if m.table == "group":
            who = m.sender_nick or m.sender_uid or "我"
            gname = peer_names.get(m.peer)
            loc = f"{gname}({m.peer})" if gname else m.peer
            line = f"{fmt_time(m.time)}  [群聊 {loc}]  {who} | {content}"
        else:
            direction = "我" if m.is_self else "对方"
            fname = peer_names.get(m.peer)
            friend = f"{fname}({m.peer})" if fname else m.peer
            line = f"{fmt_time(m.time)}  [私聊 {friend}]  {direction} | {content}"
        lines.append(line)
        print(line)

    if args.out:
        out = Path(args.out)
        out.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"\n已导出 {len(lines)} 条到 {out}（UTF-8）")

    return 0


if __name__ == "__main__":
    sys.exit(main())