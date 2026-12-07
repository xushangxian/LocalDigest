"""P0-19 回归：派生审批 request_hash 与主链 _sub_hash 一致。"""
import sqlite3
from datetime import datetime, timezone

from localdigest.core.parsers.messages import Message
from localdigest.account_context import set_account
from localdigest.todos.store import SCHEMA
from localdigest.llm.pipeline import _sub_hash
from localdigest.media.signup import derive_event_todo, _event_approval_key


def _conn():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def test_derived_request_hash_uses_main_chain_hash():
    set_account("p0_19_account")
    conn = _conn()
    peer = "wx:g1"
    # 同群一条报名判定（is_signup=1，event_day 非空）
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        "INSERT INTO analysis_log(message_key, account, table_name, peer, group_name, "
        "sender, content, is_notice, title, note, category, importance, result, "
        "analyzed_at, is_signup, event_day) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        ("signup-key", "p0_19_account", "wechat", peer, "报名群", "老师",
         "12月25日举办挑战赛，10:00开始报名", 1, "挑战赛报名", "报名参赛",
         "activity", "mid", "pending_approval", now, 1, "2026-12-25"))
    conn.commit()

    msg = Message(table="wechat", msg_id=99, time=1000, peer=peer,
                  sender_uid="u", sender_nick="", elem_type=1,
                  text="名单", raw=b"")
    key = derive_event_todo(conn, msg, {
        "name_list_result": "selected",
        "name_list_summary": "名单已选中：张三",
        "name_list_matches": ["张三"],
    }, account="p0_19_account")
    assert key, "应派生审批"

    row = conn.execute(
        "SELECT request_hash, due_at, title, note FROM analysis_log "
        "WHERE message_key=?", (key,)).fetchone()
    expected = _sub_hash(row["title"], row["due_at"], row["note"],
                         "activity", "mid")
    assert row["request_hash"] == expected, \
        "派生审批 request_hash 必须等于主链 _sub_hash，否则删待办后重生"
