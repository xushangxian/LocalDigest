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


def test_weekend_this_and_next():
    """跨机案例：5-14(周四)发「本周末期末考试」→ 5-16(周六)；已过则顺延。"""
    r = parse_time_expr("本周末", datetime(2026, 5, 14, 12, 22))
    assert r.due_at == "2026-05-16T00:00:00"
    assert r.confidence > 0.5
    r2 = parse_time_expr("下周末", datetime(2026, 5, 14, 12, 22))
    assert r2.due_at == "2026-05-23T00:00:00"
    # 周六当天说「本周末」→ 顺延下周，不会给出过去日期
    r3 = parse_time_expr("本周末", datetime(2026, 5, 16, 12, 22))
    assert r3.due_at.startswith("2026-05-23")


def test_day_only_without_change_word():
    """跨机案例：「截止时间27日」单独成句也要解析，且低置信标需核对。"""
    r = parse_time_expr("截止时间27日", datetime(2026, 9, 24, 11, 8))
    assert r.due_at == "2026-09-27T23:59:59"
    assert 0 < r.confidence <= 0.5
    # 已过去的日号 → 滚到下个月
    r2 = parse_time_expr("截止时间27日", datetime(2026, 9, 28, 11, 8))
    assert r2.due_at == "2026-10-27T23:59:59"


def test_dash_date_formats():
    """「2-16」「5-14」短横线写法与「5月14日」等价。"""
    when = datetime(2026, 5, 14, 12, 22)
    assert parse_time_expr("2-16", when).due_at == "2026-02-16T00:00:00"
    assert parse_time_expr("5-14", when).due_at == "2026-05-14T00:00:00"
    assert parse_time_expr("5月14日", when).due_at == "2026-05-14T00:00:00"
