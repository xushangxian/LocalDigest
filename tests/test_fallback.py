"""P0-9 回归：is_ack_only 不得误杀单字有效内容。"""
from localdigest.llm.fallback import is_ack_only, looks_notifiable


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
