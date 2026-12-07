"""P0-6 回归：用户拒绝/屏蔽后对方改正文 → 仅提示待人工恢复，不自动恢复审批。

- approved / pending_approval：永远短路（原行为）
- rejected / blocked + 正文未变：短路
- rejected / blocked + 正文变化：needs_review（写提示，不自动建审批）
"""
import sqlite3

from localdigest.core.parsers.messages import Message
from localdigest.llm.pipeline import approval_gate, mark_needs_review
from localdigest.todos.store import SCHEMA
from localdigest.processing.store import message_key


def _conn():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def _msg(text="明天下午3点开会"):
    return Message(table="group", msg_id=7001, time=1730000000, peer="12345",
                   sender_uid="u1", sender_nick="张三", elem_type=1,
                   text=text, raw=b"")


def _insert_approval(conn, msg, result, content=None):
    key = message_key(msg)
    conn.execute(
        "INSERT OR REPLACE INTO analysis_log"
        "(message_key, account, table_name, peer, group_name, sender, content, "
        " request_hash, is_notice, title, result, analyzed_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,datetime('now'))",
        (key, "", msg.table, msg.peer, "测试群", "张三",
         content if content is not None else msg.text, "rh", 1, "会议", result))
    conn.commit()


def test_no_record_passes():
    conn = _conn()
    assert approval_gate(conn, _msg()) == "pass"


def test_approved_and_pending_always_skip():
    for result in ("approved", "pending_approval"):
        conn = _conn()
        msg = _msg()
        _insert_approval(conn, msg, result)
        assert approval_gate(conn, msg) == "skip", result
        # 即使正文变了，已批准/待审批仍短路
        assert approval_gate(conn, _msg("改到周五")) == "skip", result


def test_rejected_same_content_skips():
    conn = _conn()
    msg = _msg()
    _insert_approval(conn, msg, "rejected")
    assert approval_gate(conn, msg) == "skip"


def test_rejected_changed_content_needs_review():
    conn = _conn()
    msg = _msg("明天下午3点开会")
    _insert_approval(conn, msg, "rejected", content="明天下午3点开会")
    changed = _msg("改到本周五下午2点开会")
    assert approval_gate(conn, changed) == "needs_review"


def test_blocked_changed_content_needs_review():
    conn = _conn()
    msg = _msg()
    _insert_approval(conn, msg, "blocked", content="原文")
    assert approval_gate(conn, _msg("改期后的新正文")) == "needs_review"


def test_mark_needs_review_does_not_touch_original():
    """写 needs_review 提示不得覆盖原审批行。"""
    conn = _conn()
    msg = _msg()
    _insert_approval(conn, msg, "rejected", content="原文")
    changed = _msg("改期后的新正文")
    mark_needs_review(conn, changed)
    rows = conn.execute(
        "SELECT message_key, result FROM analysis_log "
        "WHERE message_key LIKE ? ORDER BY message_key",
        (message_key(msg) + "%",)).fetchall()
    assert len(rows) == 2
    results = {r["result"] for r in rows}
    assert results == {"rejected", "needs_review"}
    # 原审批行 result 保持 rejected
    orig = conn.execute("SELECT result FROM analysis_log WHERE message_key=?",
                        (message_key(msg),)).fetchone()
    assert orig["result"] == "rejected"
