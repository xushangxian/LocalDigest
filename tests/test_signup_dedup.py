"""名单命中派生的「参加：X」与报名提醒「X」不得重复并存。"""
import sqlite3
from datetime import datetime, timezone

from localdigest.account_context import set_account
from localdigest.todos.store import SCHEMA
from localdigest.core.parsers.messages import Message
from localdigest.media.signup import (
    derive_event_todo, has_selected_event, archive_superseded_signup)
from localdigest.todos.store_sync import dedupe_agent_todos


def _conn():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def _msg(peer="dt:g1", msg_id=42):
    return Message(table="dingtalk", msg_id=msg_id, time=1000, peer=peer,
                   sender_uid="u", sender_nick="苏晴", elem_type=1,
                   text="[名单/图片文字识别]\n姓名\n张三\n刘雨柔", raw=b"")


def test_derived_todo_archives_signup_reminder():
    """派生「参加：X」时，同活动的报名提醒（X）被归档，不留两条。"""
    set_account("dedup_a")
    conn = _conn()
    peer = "dt:g1"
    now = datetime.now(timezone.utc).isoformat()
    # 报名提醒已批准成正式待办：due=发布日，event_day=活动日
    conn.execute(
        "INSERT INTO todos(id, account, title, due_at, event_day, source_group, removed) "
        "VALUES(?,?,?,?,?,?,0)",
        ("agent:signup", "dedup_a", "学生表彰大会观众招募", "2026-11-24T23:59:59",
         "2026-11-25", "志愿者群"))
    # 同群报名判定记录（派生的数据源）
    conn.execute(
        "INSERT INTO analysis_log(message_key, account, table_name, peer, group_name, "
        "sender, content, is_notice, title, note, category, importance, result, "
        "analyzed_at, is_signup, event_day) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        ("signup-key", "dedup_a", "dingtalk", peer, "志愿者群", "苏晴", "招募观众",
         1, "学生表彰大会观众招募", "报名", "activity", "mid", "approved", now, 1,
         "2026-11-25"))
    conn.commit()

    key = derive_event_todo(conn, _msg(peer), {
        "name_list_result": "selected",
        "name_list_summary": "命中刘雨柔",
        "name_list_matches": ["刘雨柔"],
    }, account="dedup_a")
    assert key, "应派生活动待办"
    reminder = conn.execute(
        "SELECT removed FROM todos WHERE id='agent:signup'").fetchone()
    assert reminder["removed"] == 1, "报名提醒应被归档（removed=1）"
    # 派生记录自身仍在
    assert conn.execute(
        "SELECT 1 FROM analysis_log WHERE message_key=?", (key,)).fetchone()


def test_signup_arriving_after_selection_is_archived():
    """报名通知晚于名单命中时也归并：has_selected_event + archive。"""
    set_account("dedup_b")
    conn = _conn()
    peer = "dt:g2"
    now = datetime.now(timezone.utc).isoformat()
    # 名单命中已派生活动待办
    conn.execute(
        "INSERT INTO analysis_log(message_key, account, table_name, peer, group_name, "
        "sender, content, is_notice, title, result, analyzed_at, "
        "name_list_result, is_signup, event_day) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        ("evt:derived", "dedup_b", "dingtalk", peer, "志愿者群", "苏晴", "名单",
         1, "参加：学生表彰大会观众招募", "pending_approval", now,
         "selected", 0, "2026-11-25"))
    conn.commit()

    assert has_selected_event(conn, peer) is True
    # 报名提醒刚建好 → 归并掉
    conn.execute(
        "INSERT INTO todos(id, account, title, due_at, event_day, source_group, removed) "
        "VALUES(?,?,?,?,?,?,0)",
        ("agent:signup2", "dedup_b", "学生表彰大会观众招募", "2026-11-24T23:59:59",
         "2026-11-25", "志愿者群"))
    n = archive_superseded_signup(
        conn, peer=peer, group_name="志愿者群", account="dedup_b",
        event_day="2026-11-25", source_title="学生表彰大会观众招募")
    assert n >= 1
    assert conn.execute(
        "SELECT removed FROM todos WHERE id='agent:signup2'").fetchone()["removed"] == 1


def test_dedupe_agent_todos_prefers_derived_event(tmp_path):
    """存量清理：两条并存时保留「参加：X」，移除「X」而不是反过来。"""
    set_account("dedup_c")
    # dedupe_agent_todos 用模块自己的 _conn()，需指向真实文件库
    db = tmp_path / "digest.sqlite3"
    conn = sqlite3.connect(str(db))
    conn.executescript(SCHEMA)
    # 派生待办更早、报名提醒更新（created_at desc 会先遍历到报名提醒）
    conn.execute(
        "INSERT INTO todos(id, account, title, due_at, event_day, source_group, "
        "created_at, removed) VALUES(?,?,?,?,?,?,?,0)",
        ("agent:evt", "dedup_c", "参加：学生表彰大会观众招募",
         "2026-11-25T15:30:00", "2026-11-25", "志愿者群", "2026-11-26 17:12:13"))
    conn.execute(
        "INSERT INTO todos(id, account, title, due_at, event_day, source_group, "
        "created_at, removed) VALUES(?,?,?,?,?,?,?,0)",
        ("agent:signup", "dedup_c", "学生表彰大会观众招募",
         "2026-11-24T23:59:59", "2026-11-25", "志愿者群", "2026-11-26 17:12:18"))
    conn.commit()
    conn.close()

    import localdigest.todos.store_sync as ss
    # monkeypatch _conn 到每次返回独立连接（模块内会 close）
    orig = ss._conn
    ss._conn = lambda: _file_conn(db)
    try:
        removed = dedupe_agent_todos()
    finally:
        ss._conn = orig
    check = sqlite3.connect(str(db))
    check.row_factory = sqlite3.Row
    assert removed == 1
    assert check.execute(
        "SELECT removed FROM todos WHERE id='agent:evt'").fetchone()["removed"] == 0
    assert check.execute(
        "SELECT removed FROM todos WHERE id='agent:signup'").fetchone()["removed"] == 1
    check.close()


def _file_conn(db):
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    return conn


def test_archive_not_cross_group():
    """归档严格限同会话/同账号，不误伤其他群的相同标题待办。"""
    set_account("dedup_d")
    conn = _conn()
    conn.execute(
        "INSERT INTO todos(id, account, title, due_at, event_day, source_group, removed) "
        "VALUES(?,?,?,?,?,?,0)",
        ("agent:other", "dedup_d", "学生表彰大会观众招募", "2026-11-24T23:59:59",
         "2026-11-25", "别的群"))
    conn.commit()
    n = archive_superseded_signup(
        conn, peer="dt:g3", group_name="志愿者群", account="dedup_d",
        event_day="2026-11-25", source_title="学生表彰大会观众招募")
    assert n == 0
