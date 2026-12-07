"""CalDAV 下行：本地待办 → 手机 VEVENT 事件集合，以及单条变更钩子。

手机端用小米/鸿蒙原生日历的 CalDAV 账户连 ``localdigest-events`` 集合；
VEVENT 才能被系统日历显示（VTODO 安卓日历不认）。完成态用 ``[已完成]``
标题前缀表达（见 ``ics._todo_event``）。``build_vtodo`` 保留仅供旧测试/回退。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

from localdigest import settings
from localdigest.config import config
from localdigest.todos import ics
from localdigest.todos.store import ensure_schema_sync

from .caldav_client import CaldavClient


def _uid(todo: dict) -> str:
    """生成稳定且适合作为 CalDAV 资源名的 UID。

    本地待办 ID 可能是带 ``#``/``:`` 的长哈希（如 agent:...#...）。Radicale
    对过长的资源路径会返回 400，特殊字符也会给不同客户端带来兼容问题。
    对这类 ID 取 SHA-256 短摘要：稳定、短、纯 ASCII，且仍保证一条待办对应
    一个 UID。短 ID 保持原格式，兼容已有测试与旧同步数据。
    """
    existing = todo.get("caldav_uid")
    if existing:
        return existing
    todo_id = str(todo.get("id") or "")
    if len(todo_id) <= 40 and all(ch.isalnum() or ch in "-_" for ch in todo_id):
        return f"{todo_id}@localdigest"
    import hashlib
    digest = hashlib.sha256(todo_id.encode("utf-8")).hexdigest()[:24]
    return f"ld-{digest}@localdigest"


def build_vtodo(todo: dict) -> str:
    """单条待办 → 单个 VTODO 文本（CRLF + 75 字节折行，符合 RFC 5545）。"""
    due = todo.get("due_at") or ""
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//LocalDigest//CN",
        "CALSCALE:GREGORIAN", "BEGIN:VTODO",
        f"UID:{_uid(todo)}",
        f"DTSTAMP:{ics._dtstamp(todo)}",
        f"LAST-MODIFIED:{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}",
    ]
    if due:
        if ics._due_is_date_only(due):
            lines.append("DUE;VALUE=DATE:" + ics._fmt_date(due))
        else:
            parsed = ics._fmt_datetime(due)
            if parsed:
                lines.append(f"DUE;TZID={ics.TZID}:{parsed[0]}")
    lines.append(
        f"STATUS:{'COMPLETED' if todo.get('done') else 'NEEDS-ACTION'}")
    if todo.get("done"):
        done_at = todo.get("done_at")
        parsed = ics._fmt_datetime(done_at) if done_at else None
        lines.append(f"COMPLETED:{parsed[1] if parsed else ics._dtstamp(todo)}")
    lines.append(f"SUMMARY:{ics._escape_text(todo.get('title'))}")
    if todo.get("note"):
        lines.append(f"DESCRIPTION:{ics._escape_text(todo['note'])}")
    lines += ["END:VTODO", "END:VCALENDAR", ""]
    return "\r\n".join(ics._fold(x) for x in lines)


def _open_db() -> sqlite3.Connection:
    from pathlib import Path
    Path(config.data_dir).mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(Path(config.data_dir) / "digest.sqlite3")
    conn.row_factory = sqlite3.Row
    ensure_schema_sync(conn)
    return conn


def _client(cfg: dict, injected=None):
    if injected is not None:
        return injected
    return CaldavClient(cfg["event_url"], cfg["caldav_user"],
                        cfg["caldav_password"])


def sync_one_todo(todo_id: str, client=None, action: str = "upsert") -> bool:
    """变更钩子入口：只同步一条，失败吞掉（不影响业务写库）。"""
    cfg = settings.get_sync_config()
    if not settings.calendar_sync_active() or not cfg["caldav_downlink"]:
        return False
    if not cfg["event_url"] or not cfg["caldav_user"]:
        return False
    conn = _open_db()
    try:
        row = conn.execute("SELECT * FROM todos WHERE id=?", (todo_id,)).fetchone()
        if row is None and action == "delete":
            # 已被软删的行仍能查到；真删掉时按约定 UID 删除远端
            uid = f"{todo_id}@localdigest"
            try:
                return _client(cfg, client).put_item(uid, "") is not None
            except Exception:  # noqa: BLE001
                return False
        if row is None:
            return False
        todo = dict(row)
        if todo.get("removed"):
            action = "delete"
    finally:
        conn.close()
    cli = _client(cfg, client)
    uid = _uid(todo)
    try:
        if action == "delete":
            return bool(cli.delete_item(f"/{uid}.ics"))
        # 无截止时间的待办在 ICS 里没有对应 VEVENT（ics._todo_event 返回 None），
        # 跳过写入，避免 PUT 空内容把已有条目搞脏。
        body = ics.build_vevent(todo, uid=uid)
        if not body:
            return False
        ok = cli.put_item(uid, body)
        if ok:
            conn = _open_db()
            try:
                stamp = datetime.now().isoformat(timespec="seconds")
                conn.execute(
                    "UPDATE todos SET caldav_uid=?, caldav_synced_at=?, "
                    "caldav_remote_modified=? WHERE id=?",
                    (uid, stamp, stamp, todo_id))
                conn.commit()
            finally:
                conn.close()
        return ok
    except Exception:  # noqa: BLE001
        return False


def sync_downlink(client=None, limit: int = 500) -> dict:
    """全量下行对齐：新增/更新的待办写入，远端多余的条目删除。"""
    cfg = settings.get_sync_config()
    if not settings.calendar_sync_active() or not cfg["caldav_downlink"]:
        return {"skipped": True, "reason": "disabled", "put": 0, "deleted": 0}
    cli = _client(cfg, client)
    try:
        remotes = cli.list_items()
    except Exception as exc:  # noqa: BLE001
        return {"skipped": True, "reason": f"list failed: {exc}",
                "put": 0, "deleted": 0}
    remote_uids = {r.uid for r in remotes}
    stats = {"skipped": False, "put": 0, "deleted": 0, "errors": []}
    conn = _open_db()
    try:
        rows = conn.execute(
            "SELECT * FROM todos WHERE removed=0 ORDER BY updated_at DESC LIMIT ?",
            (limit,)).fetchall()
        for row in rows:
            todo = dict(row)
            uid = _uid(todo)
            if uid in remote_uids and todo.get("caldav_synced_at"):
                # 防回环：本地更新时间不晚于上次同步指纹 → 跳过
                if str(todo.get("updated_at") or "") <= str(todo["caldav_synced_at"]):
                    continue
            if sync_one_todo(todo["id"], client=cli):
                stats["put"] += 1
        # 远端存在但本地已删除/不存在 → 删除远端
        all_local = {_uid(dict(r)) for r in conn.execute(
            "SELECT id, caldav_uid FROM todos").fetchall()}
        for r in remotes:
            if r.uid not in all_local:
                if cli.delete_item(r.href):
                    stats["deleted"] += 1
    finally:
        conn.close()
    return stats
