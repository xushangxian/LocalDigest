"""中文时间解析：绝对/相对/改期语义。"""
from datetime import datetime

from localdigest.llm.timeparse import is_correction, parse_time_expr

SEND = datetime(2026, 11, 25, 10, 0)  # 周三


def test_absolute_date_time():
    r = parse_time_expr("11月28日14:30开会", SEND)
    assert r.due_at == "2026-11-28T14:30:00"
    assert r.confidence > 0.5


def test_relative_tomorrow():
    r = parse_time_expr("明天下午三点交作业", SEND)
    assert r.due_at == "2026-11-26T15:00:00"


def test_end_of_day_for_deadline():
    r = parse_time_expr("本周五前提交报告", SEND)
    assert r.due_at and r.due_at.endswith("T00:00:00") is False
    assert r.due_at.startswith("2026-11-27")


def test_no_time_returns_none():
    r = parse_time_expr("随便聊聊")
    assert r.due_at is None


def test_correction_detection():
    assert is_correction("会议改为周五")
    assert not is_correction("明天开会")
