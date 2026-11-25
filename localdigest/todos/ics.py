"""ICS 日历文件生成（RFC 5545）。

把「有截止时间的待办」导出成 VEVENT，供 iPhone「设置 → 日历 → 账户 → 添加订阅」
订阅。选 VEVENT 而非 VTODO：iOS 日历订阅对 VEVENT 的支持最稳，VTODO 在订阅场景
常被忽略，而「截止时间提醒」这个诉求用事件表达也更自然。

实现要点（与实施指南骨架的主要差异）：
- 文本字段按 RFC 5545 §3.3.11 转义反斜杠、分号、逗号与换行，否则标题里的逗号会破坏解析；
- 按 §3.1 做 75 字节行折行（UTF-8 字符边界切）；
- ``due_at`` 兼容「纯日期 / naive 日期时间 / 带时区日期时间」三种形态；
- DTSTAMP 必须是 UTC（带 Z），不能用本地时间。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

# 项目面向中国用户，导出的 VCALENDAR 固定用上海时区（与 .env 无关）。
CST = timezone(timedelta(hours=8))
TZID = "Asia/Shanghai"


def _escape_text(s: str | None) -> str:
    """RFC 5545 TEXT 转义：反斜杠、分号、逗号、换行。"""
    s = s or ""
    return (s.replace("\\", "\\\\")
             .replace(";", "\\;")
             .replace(",", "\\,")
             .replace("\r\n", "\\n")
             .replace("\n", "\\n")
             .replace("\r", "\\n"))


def _fold(line: str) -> str:
    """RFC 5545 §3.1 行折行：UTF-8 编码后超 75 字节则折行，续行以空格开头。"""
    if len(line.encode("utf-8")) <= 75:
        return line
    out: list[str] = []
    cur = ""
    cur_len = 0
    for ch in line:
        n = len(ch.encode("utf-8"))
        if cur_len + n > 75:
            out.append(cur)
            cur = " " + ch  # 折行续行首字符必须是空格
            cur_len = 1 + n
        else:
            cur += ch
            cur_len += n
    out.append(cur)
    return "\r\n".join(out)


def _due_is_date_only(s: str) -> bool:
    """判断 due_at 是否为纯日期（YYYY-MM-DD，无时间部分）。"""
    return len(s) == 10 and s[4] == "-" and s[7] == "-"


def _fmt_date(s: str) -> str:
    return date.fromisoformat(s).strftime("%Y%m%d")


def _fmt_datetime(s: str) -> tuple[str, str] | None:
    """解析带时间的截止时间，返回 (本地时间, UTC 时间)。解析失败返回 None。"""
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=CST)  # naive 时间假定就是本地（+08:00）
    else:
        dt = dt.astimezone(CST)
    local = dt.strftime("%Y%m%dT%H%M%S")
    stamp = dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return local, stamp


def _dtstamp(t: dict) -> str:
    """DTSTAMP 取 updated_at/created_at 的 UTC；都脏则用当前时间。"""
    s = t.get("updated_at") or t.get("created_at")
    if s:
        try:
            dt = datetime.fromisoformat(s)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=CST)
            return dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        except ValueError:
            pass
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _todo_event(t: dict) -> list[str] | None:
    """单条待办 → VEVENT 行（未折行）；不能解析截止时间则返回 None。"""
    due = t.get("due_at") or ""
    if not due:
        return None
    try:
        if _due_is_date_only(due):
            start = "DTSTART;VALUE=DATE:" + _fmt_date(due)
        else:
            parsed = _fmt_datetime(due)
            if parsed is None:
                return None
            start = f"DTSTART;TZID={TZID}:{parsed[0]}"
    except ValueError:
        return None

    status = "COMPLETED" if t.get("done") else "CONFIRMED"
    uid = str(t.get("id") or "")
    lines = [
        "BEGIN:VEVENT",
        f"UID:{uid}@localdigest",
        f"DTSTAMP:{_dtstamp(t)}",
        start,
        f"SUMMARY:{_escape_text(t.get('title'))}",
        f"STATUS:{status}",
    ]
    note = t.get("note")
    if note:
        lines.append(f"DESCRIPTION:{_escape_text(note)}")
    lines.append("END:VEVENT")
    return lines


def build_ics(todos: list[dict]) -> str:
    """把待办列表渲染成 VCALENDAR 文本（CRLF 换行，末尾有空行）。

    跳过：无截止时间、已删除（removed）的待办；已完成仍导出（STATUS=COMPLETED）。
    """
    header = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//LocalDigest//CN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "BEGIN:VTIMEZONE",
        f"TZID:{TZID}",
        "BEGIN:STANDARD",
        "DTSTART:19700101T000000",
        "TZOFFSETFROM:+0800",
        "TZOFFSETTO:+0800",
        "TZNAME:CST",
        "END:STANDARD",
        "END:VTIMEZONE",
    ]
    events: list[str] = []
    for t in todos:
        if t.get("removed") or not t.get("due_at"):
            continue
        ev = _todo_event(t)
        if ev:
            events.extend(ev)
    lines = header + events + ["END:VCALENDAR"]
    return "\r\n".join(_fold(l) for l in lines) + "\r\n"