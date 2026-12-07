"""名单截图的「周六/周日」定位，以及无引用名单图的派生门禁。"""
import sqlite3
from datetime import datetime, timezone

from localdigest.account_context import set_account
from localdigest.core.parsers.messages import Message
from localdigest.media.signup import (
    derive_event_todo, guess_event_day, guess_weekday_day)
from localdigest.todos.store import SCHEMA


def _conn():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def _msg(peer: str, msg_id: int = 7, text: str = "") -> Message:
    return Message(
        table="dingtalk",
        msg_id=msg_id,
        time=int(datetime(2026, 11, 25, 10, 0).timestamp()),
        peer=peer,
        sender_uid="u", sender_nick="苏晴", elem_type=1,
        text=text or "[名单/图片文字识别]\n姓名\n刘雨柔\n入选名单（周六）",
        raw=b"",
    )


def _selected() -> dict:
    return {
        "name_list_result": "selected",
        "name_list_summary": "名单中出现了你的名字：刘雨柔",
        "name_list_matches": ["刘雨柔"],
    }


# ---------------------------------------------------------------- 周几定位

def test_weekday_sunday_publish_goes_next_week():
    """周日发图写「周六」→ 当周已过，顺延下一周（用户 2026-11-29 口径）。"""
    assert guess_weekday_day("周六上午场名单", "2026-11-29") == "2026-12-05"


def test_weekday_midweek_keeps_this_week():
    assert guess_weekday_day("名单：周六", "2026-11-25") == "2026-11-28"


def test_weekday_explicit_next():
    assert guess_weekday_day("下周日专场", "2026-11-25") == "2026-12-06"


def test_weekday_cn_digits_and_none():
    assert guess_weekday_day("礼拜六", "2026-11-25") == "2026-11-28"
    assert guess_weekday_day("周6", "2026-11-25") == "2026-11-28"
    assert guess_weekday_day("没有时间信息", "2026-11-25") == ""


def test_absolute_date_beats_weekday():
    assert guess_event_day("11月26日（周六）活动", "2026-11-25") == "2026-11-26"
    assert guess_event_day("周六活动", "2026-11-25") == "2026-11-28"


# ---------------------------------------------------------------- 无引用派生

def test_no_reference_requires_name_hit():
    """没有引用原通知的名单图：名字没命中不建待办，命中才建。"""
    set_account("wd_no_ref")
    conn = _conn()
    peer = "dt:g_wd"
    msg = _msg(peer)

    assert derive_event_todo(conn, msg, {"name_list_result": "not_found"},
                             account="wd_no_ref") == ""

    key = derive_event_todo(conn, msg, _selected(), account="wd_no_ref")
    assert key
    row = conn.execute(
        "SELECT title, due_at, note FROM analysis_log WHERE message_key=?",
        (key,)).fetchone()
    assert row["title"].startswith("名单入选：")
    assert row["due_at"][:10] == "2026-11-28"      # 图里周六 → 发布当周
    assert "需核对" in row["note"]


def test_no_reference_without_weekday_is_not_guessed():
    """图里既没有引用、也没有周几 → 不派生，避免造一个猜出来的日期。"""
    set_account("wd_no_hint")
    conn = _conn()
    msg = _msg("dt:g_none", text="[名单/图片文字识别]\n姓名\n刘雨柔")
    assert derive_event_todo(conn, msg, _selected(),
                             account="wd_no_hint") == ""


def test_reference_writes_evidence_link():
    """有引用：关联证据 role=evidence 指向原报名通知。"""
    set_account("wd_ref")
    conn = _conn()
    peer = "dt:g_ref"
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        "INSERT INTO analysis_log(message_key, account, table_name, peer, group_name, "
        "sender, content, is_notice, title, note, category, importance, result, "
        "analyzed_at, is_signup, event_day) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        ("signup-key", "wd_ref", "dingtalk", peer, "志愿者群", "苏晴", "招募观众",
         1, "学生表彰大会观众招募", "报名", "activity", "mid", "approved", now, 1,
         "2026-11-25"))
    conn.commit()

    key = derive_event_todo(conn, _msg(peer), _selected(), account="wd_ref")
    assert key
    row = conn.execute(
        "SELECT todo_id, role FROM todo_message_links WHERE message_key='signup-key'"
    ).fetchone()
    assert row is not None
    assert row["todo_id"] == key
    assert row["role"] == "evidence"
    title = conn.execute(
        "SELECT title FROM analysis_log WHERE message_key=?", (key,)).fetchone()[0]
    assert title.startswith("参加：")
