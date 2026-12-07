# -*- coding: utf-8 -*-
"""重新判定不得降级/改写既有审批行（2026-12-06 用户反馈「未看待办消失」）。

同一消息再次进入判定链时（富化失败重试成功、媒体开关变化、派生重算），
``_record_analysis`` 的 ON CONFLICT 原本无条件整行覆盖——pending_approval
被重判成 ignored 后直接从审批页消失且无法找回。保护规则：
  - approved / blocked / rejected / needs_review：终态行不动；
  - pending_approval：只允许同状态更新，不允许降级；
  - ignored / 空行：允许升级覆盖（文件下载后富化出真通知是用户想要的）。
"""
import sqlite3
from datetime import datetime

from localdigest.core.parsers.messages import Message
from localdigest.llm.pipeline import _record_analysis
from localdigest.todos.store import SCHEMA


def _conn():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def _msg(msg_id: int = 7) -> Message:
    return Message(
        table="group", msg_id=msg_id,
        time=int(datetime(2026, 12, 6, 16, 0).timestamp()),
        peer="1049645918", sender_uid="u_x", sender_nick="张三",
        elem_type=1, text="12月20日23:59前提交期末作业", raw=b"")


_NOTICE = {"is_notice": 1, "title": "提交期末作业", "due_at": "2026-12-20T23:59:59",
           "category": "homework", "importance": "mid"}


def _result(conn, key):
    r = conn.execute("SELECT result FROM analysis_log WHERE message_key=?",
                     (key,)).fetchone()
    return str(r[0]) if r else None


def test_pending_not_downgraded():
    conn = _conn()
    key = "k1"
    _record_analysis(conn, _msg(), "测试群", dict(_NOTICE), "pending_approval", None, key=key)
    assert _result(conn, key) == "pending_approval"
    # 同一消息重新判定为非通知 → 不得覆盖
    _record_analysis(conn, _msg(), "测试群", {"is_notice": 0}, "ignored", None, key=key)
    assert _result(conn, key) == "pending_approval"
    row = conn.execute("SELECT title FROM analysis_log WHERE message_key=?",
                       (key,)).fetchone()
    assert row[0] == "提交期末作业"


def test_pending_updates_within_same_state():
    conn = _conn()
    key = "k2"
    _record_analysis(conn, _msg(), "测试群", dict(_NOTICE), "pending_approval", None, key=key)
    better = dict(_NOTICE, title="提交期末作业（改期）", due_at="2026-12-21T23:59:59")
    _record_analysis(conn, _msg(), "测试群", better, "pending_approval", None, key=key)
    assert _result(conn, key) == "pending_approval"
    row = conn.execute("SELECT title, due_at FROM analysis_log WHERE message_key=?",
                       (key,)).fetchone()
    assert row[0] == "提交期末作业（改期）"
    assert row[1] == "2026-12-21T23:59:59"


def test_terminal_rows_untouched():
    conn = _conn()
    key = "k3"
    _record_analysis(conn, _msg(), "测试群", dict(_NOTICE), "approved", "agent:k3", key=key)
    _record_analysis(conn, _msg(), "测试群", dict(_NOTICE), "pending_approval", None, key=key)
    _record_analysis(conn, _msg(), "测试群", {"is_notice": 0}, "ignored", None, key=key)
    assert _result(conn, key) == "approved"


def test_ignored_can_be_upgraded():
    conn = _conn()
    key = "k4"
    _record_analysis(conn, _msg(), "测试群", {"is_notice": 0}, "ignored", None, key=key)
    _record_analysis(conn, _msg(), "测试群", dict(_NOTICE), "pending_approval", None, key=key)
    assert _result(conn, key) == "pending_approval"


def test_blank_row_can_be_created():
    conn = _conn()
    key = "k5"
    _record_analysis(conn, _msg(), "测试群", dict(_NOTICE), "pending_approval", None, key=key)
    assert _result(conn, key) == "pending_approval"
