"""报名标题「报名：」前缀单测。"""
from __future__ import annotations

import datetime

from localdigest.media.signup import apply_signup_timing


class Msg:
    def __init__(self, text: str, ts=None):
        self.text = text
        self.time = ts or int(datetime.datetime(2026, 11, 29, 10, 0).timestamp())
        self.msg_id = 1


def test_signup_title_gets_prefix():
    a = apply_signup_timing(Msg("报名志愿者招募，点击填写问卷"), {"title": "志愿者招募", "category": "notice"})
    assert a["is_signup"] == 1
    assert a["title"] == "报名：志愿者招募"
    assert a["due_at"].startswith("2026-11-29T23:59:59")


def test_signup_title_prefix_is_idempotent():
    a = apply_signup_timing(Msg("报名开始"), {"title": "报名：辩论赛"})
    assert a["title"] == "报名：辩论赛"
    a2 = apply_signup_timing(Msg("报名开始"), {"title": "报名: 辩论赛"})
    assert a2["title"] == "报名: 辩论赛"


def test_non_signup_title_unchanged():
    a = apply_signup_timing(Msg("明天下午三点开会"), {"title": "会议通知", "category": "notice"})
    assert a["is_signup"] == 0
    assert a["title"] == "会议通知"


def test_event_derivation_strips_signup_prefix():
    """名单派生「参加：」待办时去掉原报名的「报名：」，避免双层前缀。"""
    import sqlite3
    from localdigest.account_context import set_account
    from localdigest.media.signup import derive_event_todo
    from localdigest.todos.store import SCHEMA

    set_account("title_prefix_test")
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    now = "2026-11-29T10:00:00+00:00"
    conn.execute(
        "INSERT INTO analysis_log(message_key, account, table_name, peer, group_name, "
        "sender, content, is_notice, title, note, category, importance, result, "
        "analyzed_at, is_signup, event_day) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        ("s-key", "title_prefix_test", "dingtalk", "dt:g", "群", "苏晴", "招募",
         1, "报名：志愿者招募", "报名", "activity", "mid", "approved", now, 1,
         "2026-12-05"))
    conn.commit()
    from datetime import datetime
    from localdigest.core.parsers.messages import Message
    msg = Message(table="dingtalk", msg_id=8,
                  time=int(datetime(2026, 11, 29, 10).timestamp()),
                  peer="dt:g", sender_uid="u", sender_nick="苏晴", elem_type=1,
                  text="[名单/图片文字识别]\n刘雨柔\n入选（周六）", raw=b"")
    key = derive_event_todo(conn, msg, {
        "name_list_result": "selected",
        "name_list_summary": "名单中出现了你的名字：刘雨柔",
        "name_list_matches": ["刘雨柔"],
    }, account="title_prefix_test")
    assert key
    title = conn.execute(
        "SELECT title FROM analysis_log WHERE message_key=?", (key,)).fetchone()[0]
    assert title == "参加：志愿者招募"
