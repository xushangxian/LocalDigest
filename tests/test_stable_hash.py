"""P0-7 回归：LLM 措辞漂移后，屏蔽/反馈仍按消息身份命中。

旧实现只按 request_hash(=内容哈希) 查 blocked_hashes/feedback，模型改个
标题措辞键就变 → 用户删除的待办重生、人工修正丢失。
修复：屏蔽/反馈同时记录 source_message_key（消息身份，稳定），读取时双键匹配。
"""
import sqlite3

from localdigest.todos.store import SCHEMA
from localdigest.llm.pipeline import feedback_for_op, is_blocked_op


def _conn():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def _op(rh="rh_old", base="msg-key-001"):
    return {"request_hash": rh, "source_message_key": base}


def test_feedback_hit_by_message_key_when_wording_drifts():
    """模型改标题 → request_hash 变了，但同消息的反馈仍命中。"""
    conn = _conn()
    conn.execute(
        "INSERT INTO feedback(request_hash, source_message_key, title, note, updated_at) "
        "VALUES(?,?,?,?,datetime('now'))",
        ("rh_old", "msg-key-001", "人工改过的标题", "人工备注"))
    conn.commit()
    # 重判时措辞漂移，request_hash 变成 rh_new，但 source_message_key 不变
    fb = feedback_for_op(conn, _op(rh="rh_new_wording_drift"))
    assert fb is not None
    assert fb["title"] == "人工改过的标题"
    assert fb["note"] == "人工备注"


def test_feedback_exact_hash_wins_over_message_key():
    """精确 request_hash 命中优先于消息身份（避免跨子项串味）。"""
    conn = _conn()
    conn.execute(
        "INSERT INTO feedback(request_hash, source_message_key, title, updated_at) "
        "VALUES(?,?,?,datetime('now'))", ("rh_exact", "msg-key-001", "精确标题"))
    conn.execute(
        "INSERT INTO feedback(request_hash, source_message_key, title, updated_at) "
        "VALUES(?,?,?,datetime('now'))", ("rh_other", "msg-key-001", "同消息另一子项"))
    conn.commit()
    fb = feedback_for_op(conn, _op(rh="rh_exact"))
    assert fb["title"] == "精确标题"


def test_blocked_hit_by_message_key_when_wording_drifts():
    conn = _conn()
    conn.execute(
        "INSERT INTO blocked_hashes(request_hash, source_message_key, created_at) "
        "VALUES(?,?,datetime('now'))", ("rh_old", "msg-key-001"))
    conn.commit()
    assert is_blocked_op(conn, _op(rh="rh_new_wording_drift")) is True


def test_blocked_not_cross_message():
    """消息身份不同 → 不屏蔽，避免删了 A 把 B 也吞掉。"""
    conn = _conn()
    conn.execute(
        "INSERT INTO blocked_hashes(request_hash, source_message_key, created_at) "
        "VALUES(?,?,datetime('now'))", ("rh_old", "msg-key-001"))
    conn.commit()
    assert is_blocked_op(conn, _op(rh="rh_new", base="msg-key-999")) is False


def test_legacy_row_without_message_key_still_matches_exact():
    """老库记录 source_message_key 为空 → 退回精确 hash 匹配，保证兼容。"""
    conn = _conn()
    conn.execute(
        "INSERT INTO blocked_hashes(request_hash, created_at) "
        "VALUES(?,datetime('now'))", ("rh_legacy",))
    conn.commit()
    assert is_blocked_op(conn, _op(rh="rh_legacy")) is True


def _shared_conn(name="stable_hash_test"):
    """共享内存库：_conn() 被 monkeypatch 后每次新建连接仍能访问同一库。"""
    conn = sqlite3.connect(f"file:{name}?mode=memory&cache=shared", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def test_delete_todo_writes_message_key(monkeypatch):
    """端到端：delete_todo 删除即屏蔽时，应把消息身份一并写入屏蔽表。"""
    from localdigest.todos import store_sync
    conn = _shared_conn("stable_hash_delete")
    conn.executescript(SCHEMA)
    conn.execute(
        "INSERT INTO todos(id, title, request_hash, source_message_key) "
        "VALUES(?,?,?,?)", ("todo-1", "会议", "rh-doel", "msg-key-001"))
    conn.commit()
    monkeypatch.setattr(store_sync, "_conn", lambda: _shared_conn("stable_hash_delete"))
    store_sync.delete_todo("todo-1")
    row = conn.execute(
        "SELECT request_hash, source_message_key FROM blocked_hashes "
        "WHERE request_hash=?", ("rh-doel",)).fetchone()
    assert row is not None and row["source_message_key"] == "msg-key-001"
    # 措辞漂移后仍能屏蔽
    assert is_blocked_op(conn, _op(rh="rh_drifted", base="msg-key-001")) is True
    conn.close()


def test_edit_todo_writes_message_key(monkeypatch):
    """端到端：edit_todo 反向学习时，应把消息身份写入反馈表。"""
    from localdigest.todos import store_sync
    conn = _shared_conn("stable_hash_edit")
    conn.executescript(SCHEMA)
    conn.execute(
        "INSERT INTO todos(id, title, request_hash, source_message_key, account) "
        "VALUES(?,?,?,?,?)", ("todo-2", "原标题", "rh-edit", "msg-key-002", ""))
    conn.commit()
    monkeypatch.setattr(store_sync, "_conn", lambda: _shared_conn("stable_hash_edit"))
    store_sync.edit_todo("todo-2", {"title": "人工修正标题"})
    fb = feedback_for_op(conn, _op(rh="rh_drifted", base="msg-key-002"))
    assert fb is not None and fb["title"] == "人工修正标题"
    conn.close()
