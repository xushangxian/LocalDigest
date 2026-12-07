"""生成 CalDAV / 手机日历兼容性测试文件（从项目真实待办取数）。

输出 data/caldav_test_localdigest.ics，同一 VCALENDAR 混合：
- VEVENT（带 VALARM）：验证 MIUI 日历导入与提醒；
- VTODO（NEEDS-ACTION / COMPLETED）：验证 DAVx⁵ + Tasks.org 显示与勾选。

复用 localdigest.todos.ics 的转义/折行/时间格式函数，保证与生产导出一致。
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from localdigest.config import config  # noqa: E402
from localdigest.todos import ics  # noqa: E402


def load_todos(limit: int = 5) -> list[dict]:
    conn = sqlite3.connect(config.data_dir / "digest.sqlite3")
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT id,title,due_at,done,removed,note,updated_at "
            "FROM todos WHERE removed=0 AND due_at IS NOT NULL "
            "ORDER BY updated_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def vtodo_lines(t: dict) -> list[str]:
    due = t["due_at"]
    if ics._due_is_date_only(due):
        due_line = "DUE;VALUE=DATE:" + ics._fmt_date(due)
    else:
        parsed = ics._fmt_datetime(due)
        if parsed is None:
            return []
        due_line = f"DUE;TZID={ics.TZID}:{parsed[0]}"
    status = "COMPLETED" if t.get("done") else "NEEDS-ACTION"
    lines = [
        "BEGIN:VTODO",
        f"UID:{t['id']}@localdigest",
        f"DTSTAMP:{ics._dtstamp(t)}",
        due_line,
        f"SUMMARY:{ics._escape_text(t['title'])}",
        f"STATUS:{status}",
    ]
    if t.get("done"):
        lines.append(f"COMPLETED:{ics._dtstamp(t)}")
    if t.get("note"):
        lines.append(f"DESCRIPTION:{ics._escape_text(t['note'])}")
    lines.append("END:VTODO")
    return lines


def build(todos: list[dict], kind: str = "all") -> str:
    header = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//LocalDigest//CN",
        "CALSCALE:GREGORIAN",
    ]
    if kind == "all":
        header.append("METHOD:PUBLISH")  # CalDAV PUT 不接受 METHOD，故仅混合文件保留
    tz = [
        "BEGIN:VTIMEZONE", f"TZID:{ics.TZID}", "BEGIN:STANDARD",
        "DTSTART:19700101T000000", "TZOFFSETFROM:+0800",
        "TZOFFSETTO:+0800", "TZNAME:CST", "END:STANDARD", "END:VTIMEZONE",
    ]
    lines = header + (tz if kind in ("all", "events") else [])
    for i, t in enumerate(todos):
        # 前两条做成 VEVENT（带 30 分钟提醒），其余做成 VTODO
        if i < 2 and kind in ("all", "events"):
            parsed = ics._fmt_datetime(t["due_at"]) if not ics._due_is_date_only(t["due_at"]) else None
            if parsed:
                lines += [
                    "BEGIN:VEVENT",
                    f"UID:test-event-{i}@localdigest",
                    f"DTSTAMP:{ics._dtstamp(t)}",
                    f"DTSTART;TZID={ics.TZID}:{parsed[0]}",
                    f"SUMMARY:{ics._escape_text(t['title'])} (VEVENT 测试)",
                    "STATUS:CONFIRMED",
                    "BEGIN:VALARM", "TRIGGER:-PT30M", "ACTION:DISPLAY",
                    "DESCRIPTION:30 分钟后开始", "END:VALARM", "END:VEVENT",
                ]
                continue
        if kind in ("all", "todos"):
            lines += vtodo_lines(t)

    # 项目库当前待办均为已完成，补两条合成样本覆盖「未完成 / 手机勾选完成」
    from datetime import datetime, timedelta
    base = (datetime.now() + timedelta(days=1)).replace(
        hour=9, minute=0, second=0, microsecond=0)
    synthetic = [
        {"id": "test:needs-action", "title": "[测试] 未完成待办（请在 Tasks.org 勾选）",
         "due_at": base.isoformat(), "done": 0, "note": "手机勾选后应反向同步电脑",
         "updated_at": datetime.now().isoformat()},
        {"id": "test:completed", "title": "[测试] 已完成待办（应显示完成态）",
         "due_at": (base + timedelta(days=1)).isoformat(), "done": 1,
         "note": "COMPLETED 状态验证", "updated_at": datetime.now().isoformat()},
    ]
    if kind in ("all", "todos"):
        for t in synthetic:
            lines += vtodo_lines(t)
    lines.append("END:VCALENDAR")
    return "\r\n".join(ics._fold(x) for x in lines) + "\r\n"


def main() -> None:
    todos = load_todos()
    # 必须写 bytes：Windows 文本模式会把 \n 再转成 \r\n，造出 \r\r\n 损坏折行。
    for kind, name in (("all", "caldav_test_localdigest.ics"),
                       ("events", "caldav_test_events.ics"),
                       ("todos", "caldav_test_todos.ics")):
        out = config.data_dir / name
        out.write_bytes(build(todos, kind).encode("utf-8"))
        print(f"wrote {out}")
    done = sum(1 for t in todos if t.get("done"))
    print(f"source: {len(todos)} todos, {done} completed")


if __name__ == "__main__":
    main()
