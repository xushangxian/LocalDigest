"""修改关联分流：未审批归并原审批项；已审批生成「修改」审批项并更新原待办。"""
import sqlite3
from datetime import datetime, timezone

import pytest

from localdigest.account_context import get_account, set_account
from localdigest.todos.store import SCHEMA
from localdigest.core.parsers.messages import Message
from localdigest.llm.pipeline import (
    apply_notices, find_related_existing, _merge_pending_analysis)
from localdigest.approval import _approve_modification

NOW = datetime.now(timezone.utc).isoformat()
ACCT = "mod_flow"


@pytest.fixture(autouse=True)
def _restore_account():
    """本文件用例都会改全局账号上下文，结束恢复，避免污染其他测试。"""
    prev = get_account()
    yield
    set_account(prev)


def _conn():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def _msg(msg_id: int = 9001, text: str = "答辩时间改为6月10日，地点不变"):
    return Message(table="dingtalk", msg_id=msg_id, time=1000, peer="dt:g1",
                   sender_uid="u", sender_nick="苏晴", elem_type=1,
                   text=text, raw=b"")


def _notice(title="毕业论文答辩", note="6月10日 图书馆",
            due="2026-06-10T09:00:00"):
    return [{
        "title": title, "note": note, "category": "other",
        "importance": "mid", "due_at": due, "is_correction": False,
    }]


def _insert_analysis(conn, key, result, title="毕业论文答辩", todo_id=None,
                     change_type="", target_key=None):
    conn.execute(
        "INSERT INTO analysis_log(message_key, account, table_name, peer, group_name, "
        "sender, content, is_notice, title, note, due_at, category, importance, "
        "result, todo_id, analyzed_at, change_type, target_key) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (key, ACCT, "dingtalk", "dt:g1", "Z25班群", "苏晴", "原通知内容",
         1, title, "原要点", "2026-06-05T09:00:00", "other", "mid", result,
         todo_id, NOW, change_type, target_key))


def test_find_related_existing_pending():
    """同群未审批判定可被识别为可归并目标。"""
    set_account(ACCT)
    conn = _conn()
    _insert_analysis(conn, "orig:pending", "pending_approval")
    conn.commit()

    rel = find_related_existing(conn, ACCT, "Z25班群", "毕业论文答辩时间调整")
    assert rel is not None
    assert rel["kind"] == "pending"
    assert rel["key"] == "orig:pending"


def test_find_related_existing_approved_todo():
    """已审批待办优先于未审批项返回，供生成「修改」审批。"""
    set_account(ACCT)
    conn = _conn()
    conn.execute(
        "INSERT INTO todos(id, account, title, due_at, source_group, removed) "
        "VALUES(?,?,?,?,?,0)",
        ("agent:orig", ACCT, "毕业论文答辩", "2026-06-05T09:00:00", "Z25班群"))
    _insert_analysis(conn, "orig:pending", "pending_approval")
    conn.commit()

    rel = find_related_existing(conn, ACCT, "Z25班群", "毕业论文答辩")
    assert rel is not None
    assert rel["kind"] == "todo"
    assert rel["key"] == "agent:orig"


def test_short_title_never_merges():
    """归一后不足 3 字不做关联，避免泛词误并。"""
    set_account(ACCT)
    conn = _conn()
    _insert_analysis(conn, "orig:pending", "pending_approval", title="通知")
    conn.commit()
    assert find_related_existing(conn, ACCT, "Z25班群", "通知") is None


def test_apply_notice_merges_into_pending():
    """未审批：直接更新原审批消息，不新增审批行。"""
    set_account(ACCT)
    conn = _conn()
    _insert_analysis(conn, "orig:pending", "pending_approval")
    conn.commit()

    results = apply_notices(conn, _msg(), _notice(), "Z25班群", False)
    assert "merged_into_pending" in results
    assert conn.execute(
        "SELECT count(*) FROM analysis_log WHERE result='pending_approval'"
    ).fetchone()[0] == 1
    row = conn.execute(
        "SELECT title, note, content FROM analysis_log WHERE message_key='orig:pending'"
    ).fetchone()
    assert row["note"] == "6月10日 图书馆"
    assert "—— 修改" in row["content"]
    assert "答辩时间改为6月10日" in row["content"]


def test_apply_notice_marks_modification_for_approved():
    """已审批：生成带修改标记的审批项，指向原待办。"""
    set_account(ACCT)
    conn = _conn()
    conn.execute(
        "INSERT INTO todos(id, account, title, due_at, source_group, removed) "
        "VALUES(?,?,?,?,?,0)",
        ("agent:orig", ACCT, "毕业论文答辩", "2026-06-05T09:00:00", "Z25班群"))
    _insert_analysis(conn, "orig:approved", "approved", todo_id="agent:orig")
    conn.commit()

    results = apply_notices(conn, _msg(), _notice(), "Z25班群", False)
    assert "pending_approval" in results
    row = conn.execute(
        "SELECT change_type, target_key FROM analysis_log "
        "WHERE change_type='modification'").fetchone()
    assert row is not None
    assert row["target_key"] == "agent:orig"


def test_correction_message_not_treated_as_modification():
    """改期消息保持原链路，不被当作新建「修改」审批项。"""
    set_account(ACCT)
    conn = _conn()
    conn.execute(
        "INSERT INTO todos(id, account, title, due_at, source_group, removed) "
        "VALUES(?,?,?,?,?,0)",
        ("agent:orig", ACCT, "毕业论文答辩", "2026-06-05T09:00:00", "Z25班群"))
    conn.commit()

    notices = _notice()
    notices[0]["is_correction"] = True
    results = apply_notices(conn, _msg(text="毕业论文答辩改到6月10日"),
                            notices, "Z25班群", False)
    assert "pending_approval" in results
    assert conn.execute(
        "SELECT count(*) FROM analysis_log WHERE change_type='modification'"
    ).fetchone()[0] == 0


def test_approve_modification_updates_original_todo():
    """批准修改项 = 更新原待办（标题/时间/要点），不新建。"""
    set_account(ACCT)
    conn = _conn()
    conn.execute(
        "INSERT INTO todos(id, account, title, due_at, note, source_group, removed) "
        "VALUES(?,?,?,?,?,?,0)",
        ("agent:orig", ACCT, "毕业论文答辩", "2026-06-05T09:00:00",
         "原要点", "Z25班群"))
    row = {
        "title": "毕业论文答辩安排",
        "due_at": "2026-06-10T09:00:00",
        "note": "6月10日 图书馆",
        "content": "答辩时间改为6月10日，地点不变",
        "analyzed_at": NOW,
        "request_hash": "modhash",
    }
    result = _approve_modification(conn, row, "mod:msg", "agent:orig", ACCT)
    assert result is not None
    assert result["ok"] and result["updated"]

    todo = conn.execute(
        "SELECT title, due_at, note FROM todos WHERE id='agent:orig'").fetchone()
    assert todo["title"] == "毕业论文答辩安排"
    assert todo["due_at"] == "2026-06-10T09:00:00"
    assert "6月10日 图书馆" in todo["note"]
    assert conn.execute(
        "SELECT count(*) FROM todos WHERE removed=0").fetchone()[0] == 1
