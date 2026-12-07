"""定时通知每天各建一份待办：判重必须按消息时间放行跨天相同正文。

同时回归 v0.3.6 实测的 NameError：upsert_notice_todo 用了未定义的 rh，
导致 AI 判定成功后所有写库都失败（日志「判定/写库失败：name 'rh' is not defined」）。
"""
import sqlite3

from localdigest.account_context import get_account, set_account
from localdigest.core.messages import Message
from localdigest.llm.pipeline import upsert_notice_todo
from localdigest.processing.store import ProcessingStore
from localdigest.todos.store import ensure_schema_sync


def _msg(msg_id: int, when: int, text: str = "明天下午三点前提交表格") -> Message:
    return Message(table="group", msg_id=msg_id, time=when, peer="g1",
                   sender_uid="u1", sender_nick="班长", elem_type=1,
                   text=text, raw=b"")


def _mark_analyzed(store: ProcessingStore, msg: Message) -> None:
    from localdigest.processing.store import message_key
    store.conn.execute(
        "UPDATE processed_messages SET state='analyzed' WHERE message_key=?",
        (message_key(msg),))
    store.conn.commit()


def test_same_text_next_day_is_not_deduped():
    store = ProcessingStore(":memory:")
    first = _msg(1001, 1_760_000_000)
    assert store.record(first) == "new"
    _mark_analyzed(store, first)

    # 24 小时后群里又发了一模一样的定时通知：必须进入分析，不能吞掉。
    tomorrow = _msg(1002, 1_760_000_000 + 24 * 3600)
    assert store.record(tomorrow) == "new"


def test_same_text_within_window_still_deduped():
    store = ProcessingStore(":memory:")
    first = _msg(2001, 1_760_000_000)
    assert store.record(first) == "new"
    _mark_analyzed(store, first)

    # 同一天内的重复转发仍按老规则判重。
    duplicate = _msg(2002, 1_760_000_000 + 5 * 60)
    assert store.record(duplicate) == "unchanged"


def test_legacy_row_without_msg_time_does_not_block_new_message():
    store = ProcessingStore(":memory:")
    first = _msg(3001, 0)
    assert store.record(first) == "new"
    _mark_analyzed(store, first)

    # 老库升级后老行 msg_time=0：信息不足时保守放行，避免误杀。
    assert store.record(_msg(3002, 1_760_000_000)) == "new"


def test_upsert_notice_todo_writes_without_nameerror():
    prev = get_account()
    try:
        set_account("")
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        ensure_schema_sync(conn)
        op = {
            "operation_id": "agent:op#daily1",
            "request_hash": "req-daily-1",
            "title": "每日提交表格",
            "due_at": "2026-12-07T15:00:00",
            "note": "每天下午三点前提交",
            "source_group": "g1",
            "source_message_key": "mk-1",
            "source_sender": "班长",
            "source_text": "明天下午三点前提交表格",
            "category": "other",
            "importance": "mid",
        }
        assert upsert_notice_todo(conn, op) == "created"
        assert conn.execute(
            "SELECT 1 FROM todos WHERE operation_id='agent:op#daily1'").fetchone()
    finally:
        set_account(prev)


def test_daily_same_title_same_due_keeps_separate_todos():
    """即使 LLM 没把日期区分开，不同来源消息的相同通知也各建一份。"""
    prev = get_account()
    try:
        set_account("")
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        ensure_schema_sync(conn)
        base = {
            "request_hash": "req-same-daily",  # 标题/截止/备注都相同 → 哈希相同
            "title": "每日健康打卡",
            "due_at": "",
            "note": "每天九点前打卡",
            "source_group": "g1",
            "source_sender": "机器人",
            "source_text": "每天九点前打卡",
            "category": "other",
            "importance": "mid",
        }
        first = dict(base, operation_id="agent:op#day1", source_message_key="mk-day1")
        second = dict(base, operation_id="agent:op#day2", source_message_key="mk-day2")
        assert upsert_notice_todo(conn, first) == "created"
        assert upsert_notice_todo(conn, second) == "created"
        assert conn.execute(
            "SELECT COUNT(*) FROM todos WHERE id LIKE 'agent:%'").fetchone()[0] == 2
    finally:
        set_account(prev)
