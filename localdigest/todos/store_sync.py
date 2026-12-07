"""待办同步存取（标准 sqlite3，供桌面 GUI / 日历服务直接调用，无需 asyncio）。

与 ``store.py``（aiosqlite，供原 web 的 FastAPI 用）并列；本模块面向桌面 GUI。
"""

from __future__ import annotations

import sqlite3
import uuid
from pathlib import Path

from localdigest.config import config


def _conn() -> sqlite3.Connection:
    from localdigest.todos.store import ensure_schema_sync
    config.ensure_dirs()
    conn = sqlite3.connect(Path(config.data_dir) / "digest.sqlite3")
    conn.row_factory = sqlite3.Row
    ensure_schema_sync(conn)
    return conn


def _notify_change(todo_id: str, action: str) -> None:
    """CalDAV/推送钩子：默认无回调，零副作用。"""
    try:
        from localdigest.sync.hooks import notify
        notify(todo_id, action)
    except Exception:  # noqa: BLE001 —— 同步层缺失或异常不能影响业务写库
        pass


def get_todos(view: str = "all", limit: int = 500, offset: int = 0,
              account: str | None = None) -> list[dict]:
    """account 为空 = 全部账号；传账号 key（如 qq:123）= 只看该账号的待办。"""
    # 今日/本周都包含逾期未完成项：逾期没做完的事仍需出现在视野里，
    # 否则一过零点/过了截止时刻就从「今日」消失，用户很容易漏掉。
    where = {
        "active": "removed=0 AND done=0",
        "done": "removed=0 AND done=1",
        "today": "removed=0 AND done=0 AND date(due_at)<=date('now','localtime')",
        "week": "removed=0 AND done=0 AND due_at<=datetime('now','localtime','+7 days')",
        "overdue": "removed=0 AND done=0 AND due_at < datetime('now','localtime')",
    }.get(view, "removed=0")
    params: tuple = ()
    if account is not None:
        where += " AND account=?"
        params = (account,)
    conn = _conn()
    try:
        rows = conn.execute(
            f"SELECT * FROM todos WHERE {where} "
            "ORDER BY pinned DESC, done ASC, due_at IS NULL, due_at ASC LIMIT ? OFFSET ?",
            (*params, limit, offset),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def create_todo(data: dict) -> dict:
    conn = _conn()
    try:
        tid = uuid.uuid4().hex
        from localdigest.account_context import get_account
        account = get_account()
        conn.execute(
            "INSERT INTO todos (id, title, due_at, note, category, importance, account) "
            "VALUES (?,?,?,?,?,?,?)",
            (tid, data.get("title"), data.get("due_at"), data.get("note", ""),
             data.get("category", "other"), data.get("importance", "mid"), account))
        conn.commit()
        row = conn.execute("SELECT * FROM todos WHERE id=?", (tid,)).fetchone()
        result = dict(row)
        _notify_change(tid, "upsert")
        return result
    finally:
        conn.close()


def update_todo(todo_id: str, data: dict) -> dict | None:
    conn = _conn()
    try:
        fields = {k: v for k, v in data.items()
                  if k in ("title", "due_at", "note", "category", "importance", "pinned")
                  and v is not None}
        if fields:
            sets = ", ".join(f"{k}=?" for k in fields)
            conn.execute(
                f"UPDATE todos SET {sets}, updated_at=datetime('now') WHERE id=?",
                (*fields.values(), todo_id))
            conn.commit()
        row = conn.execute("SELECT * FROM todos WHERE id=?", (todo_id,)).fetchone()
        result = dict(row) if row else None
        if fields:
            _notify_change(todo_id, "upsert")
        return result
    finally:
        conn.close()


def mark_done(todo_id: str) -> dict | None:
    return _set_done(todo_id, done=True)


def mark_undone(todo_id: str) -> dict | None:
    return _set_done(todo_id, done=False)


def _set_done(todo_id: str, done: bool) -> dict | None:
    conn = _conn()
    try:
        if done:
            conn.execute("UPDATE todos SET done=1, done_at=datetime('now') WHERE id=?", (todo_id,))
        else:
            conn.execute("UPDATE todos SET done=0, done_at=NULL WHERE id=?", (todo_id,))
        conn.commit()
        row = conn.execute("SELECT * FROM todos WHERE id=?", (todo_id,)).fetchone()
        result = dict(row) if row else None
        _notify_change(todo_id, "upsert")
        return result
    finally:
        conn.close()


def delete_todo(todo_id: str) -> None:
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT request_hash, source_message_key FROM todos WHERE id=?",
            (todo_id,)).fetchone()
        conn.execute(
            "UPDATE todos SET removed=1, removed_at=datetime('now') WHERE id=?", (todo_id,))
        # P0-7：删除即屏蔽。同时记录正文哈希 + 稳定消息身份，
        # 模型改标题后 request_hash 漂移，靠 source_message_key 仍能屏蔽。
        if row and (row["request_hash"] or row["source_message_key"]):
            try:
                conn.execute(
                    "INSERT OR IGNORE INTO blocked_hashes "
                    "(request_hash, source_message_key, created_at) "
                    "VALUES (?,?, datetime('now'))",
                    (row["request_hash"], row["source_message_key"]))
            except sqlite3.OperationalError:
                # 老库缺列：退回只写 request_hash
                if row["request_hash"]:
                    conn.execute(
                        "INSERT OR IGNORE INTO blocked_hashes (request_hash, created_at) "
                        "VALUES (?, datetime('now'))", (row["request_hash"],))
        conn.commit()
        _notify_change(todo_id, "delete")
    finally:
        conn.close()


def edit_todo(todo_id: str, data: dict) -> dict | None:
    """编辑待办；若为 agent 生成（有 request_hash），同步记录修正反馈供 AI 反向学习。"""
    updated = update_todo(todo_id, data)
    if updated and updated.get("request_hash"):
        _record_feedback(updated["request_hash"], data, updated)
    return updated


def _record_feedback(rh: str, data: dict, updated: dict) -> None:
    conn = _conn()
    try:
        # P0-7：反馈同时记录稳定消息身份，模型改措辞后仍能按 source_message_key 命中
        base = updated.get("source_message_key")
        payload = (
            rh, base,
            data.get("title", updated.get("title")),
            data.get("note", updated.get("note")),
            data.get("category", updated.get("category")),
            data.get("importance", updated.get("importance")),
            data.get("due_at", updated.get("due_at")),
        )
        try:
            conn.execute(
                "INSERT INTO feedback "
                "(request_hash, source_message_key, title, note, category, importance, due_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,datetime('now')) "
                "ON CONFLICT(request_hash) DO UPDATE SET "
                "source_message_key=excluded.source_message_key, "
                "title=excluded.title, note=excluded.note, category=excluded.category, "
                "importance=excluded.importance, due_at=excluded.due_at, updated_at=excluded.updated_at",
                payload)
        except sqlite3.OperationalError:
            # 老库缺列：退回原 7 列写法
            conn.execute(
                "INSERT INTO feedback (request_hash, title, note, category, importance, due_at, updated_at) "
                "VALUES (?,?,?,?,?,?,datetime('now')) "
                "ON CONFLICT(request_hash) DO UPDATE SET "
                "title=excluded.title, note=excluded.note, category=excluded.category, "
                "importance=excluded.importance, due_at=excluded.due_at, updated_at=excluded.updated_at",
                (rh, payload[2], payload[3], payload[4], payload[5], payload[6]))
        conn.commit()
    finally:
        conn.close()


def get_feedback(rh: str) -> dict | None:
    conn = _conn()
    try:
        row = conn.execute("SELECT * FROM feedback WHERE request_hash=?", (rh,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()

def dedupe_agent_todos() -> int:
    """清理「同账号 + 同标题 + 同截止」的重复 AI 待办，保留最新一条。

    只处理 id 以 agent: 开头的待办，手建待办不动。返回被隐藏（removed=1）的数量。
    """
    conn = _conn()
    try:
        # 老库可能没有 source_message_key 列：用常量占位，别让清理功能整体崩。
        cols = {r[1] for r in conn.execute("PRAGMA table_info(todos)")}
        src_expr = "source_message_key" if "source_message_key" in cols else "''"
        rows = conn.execute(
            f"SELECT id, account, title, due_at, created_at, event_day, "
            f"{src_expr} AS source_message_key FROM todos "
            "WHERE removed=0 AND id LIKE 'agent:%' "
            "ORDER BY created_at desc, id"
        ).fetchall()
        from localdigest.llm.pipeline import _same_event

        def _signup_pair(a: dict, b: dict) -> bool:
            """两阶段重复：报名提醒「X」与名单命中派生「参加：X」同活动日。"""
            if not a.get("event_day") or a["event_day"] != b.get("event_day"):
                return False
            if a.get("account") != b.get("account"):
                return False
            ta, tb = a["title"], b["title"]
            if ta.startswith("参加："):
                return tb in ta or ta[3:] in tb
            if tb.startswith("参加："):
                return ta in tb or tb[3:] in ta
            return False

        kept: list[dict] = []
        dup_ids: list[str] = []
        for r in rows:
            item = {"account": r["account"] or "", "title": r["title"] or "",
                    "due_at": r["due_at"] or "", "id": r["id"],
                    "event_day": r["event_day"] or "",
                    "source": r["source_message_key"] or ""}
            same = next((k for k in kept
                         if k["account"] == item["account"]
                         # 不同来源消息的相同通知（如每天定时的晚自习请假）
                         # 不是重复待办，不能在这里被隐藏。
                         and not (k.get("source") and item["source"]
                                  and k["source"] != item["source"])
                         and (
                             (k["due_at"] == item["due_at"]
                              and _same_event(k, item))
                             or _signup_pair(k, item)
                         )), None)
            if same is None:
                kept.append(item)
                continue
            # 两阶段重复：优先保留「参加：活动」派生待办，移除报名提醒。
            # rows 按 created_at desc，报名提醒通常更新 → 默认会误删派生待办，
            # 这里显式纠正：当前是派生、kept 是报名提醒时互换。
            if (_signup_pair(same, item)
                    and item["title"].startswith("参加：")
                    and not same["title"].startswith("参加：")):
                dup_ids.append(same["id"])
                kept.remove(same)
                kept.append(item)
            else:
                dup_ids.append(r["id"])
        for tid in dup_ids:
            conn.execute(
                "UPDATE todos SET removed=1, removed_at=datetime('now') WHERE id=?",
                (tid,))
            conn.execute(
                "UPDATE analysis_log SET result='rejected' "
                "WHERE todo_id=? AND result IN ('approved','pending_approval')",
                (tid,))
        # 审批队列里同一件事的重复条目也一并清理（保留最早的）
        pend = conn.execute(
            "SELECT message_key, account, title, due_at FROM analysis_log "
            "WHERE result='pending_approval' ORDER BY analyzed_at"
        ).fetchall()
        kept_p: list[dict] = []
        dup_pending: list[str] = []
        for r in pend:
            item = {"account": r["account"] or "", "title": r["title"] or "",
                    "due_at": r["due_at"] or "",
                    "source": (r["message_key"] or "").split("#", 1)[0]}
            if next((k for k in kept_p if k["account"] == item["account"]
                     and not (k.get("source") and item["source"]
                              and k["source"] != item["source"])
                     and k["due_at"] == item["due_at"] and _same_event(k, item)), None):
                dup_pending.append(r["message_key"])
            else:
                kept_p.append(item)
        for mk in dup_pending:
            conn.execute(
                "UPDATE analysis_log SET result='rejected' WHERE message_key=?", (mk,))
        conn.commit()
        return len(dup_ids)
    finally:
        conn.close()
