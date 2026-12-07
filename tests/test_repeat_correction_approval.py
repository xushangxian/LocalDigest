"""定时重复通知必须每天各建一份；任何截止时间修改都必须先审批。

回归用户实测：QQ「测试」群的同文「晚自习请假」消息被写库层当成改期，
覆盖旧待办的 due_at 且不进审批。根因是白名单只作用于扫描判重，没有传到
pipeline；同时 upsert_notice_todo 的 is_correction 分支直接 UPDATE。
"""
from __future__ import annotations

import sqlite3

import pytest

from localdigest import approval, settings as settings_mod
from localdigest.account_context import get_account, set_account
from localdigest.core.messages import Message
from localdigest.llm import pipeline as pl
from localdigest.todos import store_sync
from localdigest.todos.store import ensure_schema_sync

ACCT = "qq:test"
PEER = "123456"


class _NoClose:
    """让使用 with/close 的模块在不关闭内存库的前提下复用同一连接。"""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def close(self) -> None:
        pass


@pytest.fixture
def acct():
    prev = get_account()
    set_account(ACCT)
    yield
    set_account(prev)


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    ensure_schema_sync(conn)
    return conn


def _msg(mid: int, day: int,
         text: str = "晚自习请假，请于17:30分之前填写上报") -> Message:
    return Message(table="group", msg_id=mid, time=day * 86400, peer=PEER,
                   sender_uid="u_bot", sender_nick="Q群管家", elem_type=1,
                   text=text, raw=b"")


def _notice(due: str) -> list[dict]:
    return [{"is_notice": True, "title": "晚自习请假上报", "time_expr": "17:30",
             "due_at": due, "note": "晚自习请假，请于17:30分之前填写上报",
             "category": "other", "importance": "mid", "is_correction": True}]


def _whitelist(monkeypatch, enabled: bool = True) -> None:
    items = ([{"peer": PEER, "sender": "Q群管家", "keyword": "晚自习请假"}]
             if enabled else [])
    monkeypatch.setattr(settings_mod, "get_dedup_config", lambda: {"exemptions": items})
    monkeypatch.setattr(settings_mod, "get_peer_identity", lambda key: {})


def _op(oid: str, due: str, src: str) -> dict:
    return {"operation_id": oid, "request_hash": oid + "#req",
            "title": "晚自习请假上报", "due_at": due,
            "note": "晚自习请假", "source_group": "测试",
            "source_message_key": src, "source_sender": "Q群管家",
            "source_text": "晚自习请假，请于17:30分之前填写上报",
            "category": "other", "importance": "mid"}


def test_whitelisted_daily_notice_creates_separate_todos_with_auto_approve(
        monkeypatch, acct):
    _whitelist(monkeypatch)
    conn = _conn()
    r1 = pl.apply_notices(conn, _msg(1, 20000),
                          _notice("2026-12-05T17:30:00"), "测试", True)
    r2 = pl.apply_notices(conn, _msg(2, 20001),
                          _notice("2026-12-06T17:30:00"), "测试", True)
    assert r1 == r2 == ["created"]
    dues = [r[0] for r in conn.execute(
        "SELECT due_at FROM todos WHERE removed=0 ORDER BY due_at")]
    assert dues == ["2026-12-05T17:30:00", "2026-12-06T17:30:00"]
    assert conn.execute(
        "SELECT COUNT(*) FROM analysis_log WHERE result='pending_approval'").fetchone()[0] == 0


def test_correction_requires_approval_even_with_auto_approve(monkeypatch, acct):
    """非白名单真改期：自动审批也不能直接改旧待办时间，必须先落审批。"""
    _whitelist(monkeypatch, enabled=False)
    conn = _conn()
    old_id = "agent:op-old"
    assert pl.upsert_notice_todo(
        conn, _op("op-old", "2026-12-05T17:30:00", "mk-old")) == "created"

    results = pl.apply_notices(conn, _msg(3, 20002),
                               _notice("2026-12-06T17:30:00"), "测试", True)
    assert results == ["pending_approval"]
    row = conn.execute(
        "SELECT message_key, correction_target_id, due_at FROM analysis_log "
        "WHERE result='pending_approval'").fetchone()
    assert row is not None
    assert row["correction_target_id"] == old_id
    assert conn.execute("SELECT due_at FROM todos WHERE id=?", (old_id,)).fetchone()[0] \
        == "2026-12-05T17:30:00"
    assert conn.execute("SELECT COUNT(*) FROM notice_event_history").fetchone()[0] == 0

    monkeypatch.setattr(approval, "_conn", lambda: _NoClose(conn))
    res = approval.approve(row["message_key"])
    assert res["updated"] and res["new_due"] == "2026-12-06T17:30:00"
    assert conn.execute("SELECT due_at FROM todos WHERE id=?", (old_id,)).fetchone()[0] \
        == "2026-12-06T17:30:00"
    assert conn.execute("SELECT COUNT(*) FROM notice_event_history").fetchone()[0] == 1


def test_whitelisted_notice_not_merged_into_pending(monkeypatch, acct):
    """审批模式下，白名单消息每天各生成一条独立审批项。"""
    _whitelist(monkeypatch)
    conn = _conn()
    r1 = pl.apply_notices(conn, _msg(11, 20000),
                          _notice("2026-12-05T17:30:00"), "测试", False)
    r2 = pl.apply_notices(conn, _msg(12, 20001),
                          _notice("2026-12-06T17:30:00"), "测试", False)
    assert r1 == r2 == ["pending_approval"]
    rows = conn.execute(
        "SELECT due_at FROM analysis_log WHERE result='pending_approval'").fetchall()
    assert [r["due_at"] for r in rows] == ["2026-12-05T17:30:00", "2026-12-06T17:30:00"]


def test_merge_pending_rejects_different_source(monkeypatch, acct):
    """同标题不同来源消息不能悄悄改掉旧审批行的截止时间。"""
    _whitelist(monkeypatch, enabled=False)
    conn = _conn()
    first = _msg(21, 20000)
    pl.apply_notices(conn, first, _notice("2026-12-05T17:30:00"), "测试", False)
    pending = conn.execute(
        "SELECT message_key, due_at FROM analysis_log "
        "WHERE result='pending_approval'").fetchone()
    key = pending["message_key"]
    other = _msg(22, 20001)
    op = _op("op-22", "2026-12-06T17:30:00", pl.message_key(other))
    assert pl._merge_pending_analysis(conn, key, op, other) is False
    row = conn.execute(
        "SELECT due_at FROM analysis_log WHERE message_key=?", (key,)).fetchone()
    assert row["due_at"] == "2026-12-05T17:30:00"


def test_manual_dedup_keeps_daily_repeat_from_different_messages(monkeypatch, acct):
    """「清理重复待办」也不能隐藏不同来源的每日同文待办。"""
    conn = _conn()
    rows = [
        ("agent:a1", "op-a1", "2026-12-05T17:30:00", "mk-a1"),
        ("agent:a2", "op-a2", "2026-12-06T17:30:00", "mk-a2"),
        ("agent:a3", "op-a3", "2026-12-05T17:30:00", "mk-a1"),  # 同来源变体
    ]
    for tid, oid, due, src in rows:
        conn.execute(
            "INSERT INTO todos (id, operation_id, request_hash, title, due_at, "
            "account, source_group, source_message_key, source_text, category, importance) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (tid, oid, oid + "#req", "晚自习请假上报", due, ACCT, "测试", src,
             "晚自习请假", "other", "mid"))
    conn.commit()
    monkeypatch.setattr(store_sync, "_conn", lambda: _NoClose(conn))
    assert store_sync.dedupe_agent_todos() == 1
    left = [r[0] for r in conn.execute(
        "SELECT id FROM todos WHERE removed=0 ORDER BY id")]
    assert left == ["agent:a1", "agent:a2"]
