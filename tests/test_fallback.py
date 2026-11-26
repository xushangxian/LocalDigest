"""P0-9 回归：is_ack_only 不得误杀单字有效内容。"""
from localdigest.llm.fallback import is_ack_only, looks_notifiable, _title


def test_ack_patterns_are_dropped():
    for text in ("", "1", "12", "收到", "好的", "OK", "ok", "+1", "收到谢谢", "谢谢！"):
        assert is_ack_only(text), f"应为接龙: {text!r}"


def test_more_ack_patterns():
    # P0-9：ACK_RE 补齐常用应答口语
    for text in ("明白了", "知道了", "好嘞", "收到啦"):
        assert is_ack_only(text), f"应为接龙: {text!r}"


def test_single_chinese_char_is_not_ack():
    # P0-9：旧实现 len<=2 且无两个中文 → 一票否决，单字有效内容被误杀。
    # 注意「好」「对」本身是 ACK 词/口语应答，不在此断言内。
    for text in ("嗯", "行", "去", "来", "对不"):
        assert not is_ack_only(text), f"单字有效内容不应判接龙: {text!r}"


def test_real_content_is_not_ack():
    for text in ("周六开会", "明天交作业", "会议改到周五", "报名截止"):
        assert not is_ack_only(text), f"不应判接龙: {text}"


def test_looks_notifiable_requires_time_and_event():
    assert looks_notifiable("明天下午3点开会")
    assert not looks_notifiable("哈哈哈")
    assert not looks_notifiable("x" * 501)


def test_title_skips_greetings():
    """跨机日志：LLM 未连通时规则兜底曾给出「提前预祝各位同学节日快乐」。"""
    greeting = ("亲爱的同学们：\n2026年中秋节假期即将到来，提前预祝各位同学节日快乐，"
                "阖家团圆！现将假期安全相关注意事项提醒如下，请同学们牢固树立安全意识。")
    title = _title(greeting)
    assert "预祝" not in title
    assert "节日快乐" not in title
    assert title


def test_title_prefers_real_topic_over_modifier():
    """跨机日志：转发学院通知曾被兜底成「要求提前离校」，真实事项是请假审批。"""
    text = ("转发学院通知：临近国庆，学生又会以各种理由请假不上课，要求提前离校，"
            "请老师们严格请假审批，对照课表，有课的不允许请假提前离校，谢谢@所有人")
    title = _title(text)
    assert "请假审批" in title or "离校" not in title
    assert "要求提前" not in title
