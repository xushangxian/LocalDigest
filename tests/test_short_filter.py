"""P0-8 回归：过短通知不得被误杀，闲聊仍应被前置丢弃。"""
from localdigest.llm.fallback import should_drop_short_result


def test_short_notice_with_event_word_survives():
    # 白名单已扩到 fallback.EVENT_WORDS：开会/培训/考试/报名等短通知都能进审批
    for text in ("周六开会", "周四培训", "明天考试", "后天报名", "周一班会"):
        assert not should_drop_short_result(text), f"短通知不应被丢弃: {text!r}"


def test_genuine_short_chatter_is_dropped():
    for text in ("去哪玩", "哈哈哈", "在吗呀", "随便吧"):
        assert should_drop_short_result(text), f"短闲聊应被丢弃: {text!r}"


def test_empty_is_dropped():
    assert should_drop_short_result("")
