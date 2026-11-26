"""P2-A 规则层：逐条开关 + 总开关（关闭时回到 P0 行为）。"""
import pytest

from localdigest.llm import rules


def test_ack_rules_drop():
    for text in ("收到", "OK", "1", "+1", "知道了", "...", ""):
        d = rules.evaluate(text)
        assert d.drop, f"{text!r} 应判接龙/非文本"
        assert d.rule in rules.RULE_NAMES


def test_real_notices_pass():
    for text in ("明天下午3点开会", "12月25日缴电费截止", "周五培训请参加",
                 "毕业论文答辩改到下周三"):
        assert not rules.evaluate(text).drop, f"{text!r} 不应被规则丢弃"


def test_new_url_and_emoji_rules():
    assert rules.evaluate("https://example.com/abc").rule == "url_only"
    assert rules.evaluate("😀🎉👍").rule == "emoji_only"


def test_per_rule_switch():
    # 关掉 ack 后，「收到」不再被 ack 规则丢弃
    cfg = {"enabled": True, "rules": {"ack": False}}
    assert rules.evaluate("收到", cfg).rule != "ack"


def test_master_switch_off_restores_p0_behavior():
    """总开关关：任何消息都不 drop（对照 P0：由 pipeline 的 is_ack_only 门负责）。"""
    cfg = {"enabled": False}
    for text in ("收到", "https://x.com", "😀", "1"):
        assert not rules.evaluate(text, cfg).drop, f"关闭规则层不应丢弃 {text!r}"


def test_fallback_shim_still_exports_rules():
    """fallback 兼容 shim：旧调用方 import 不破。"""
    from localdigest.llm.fallback import (  # noqa: F401
        EVENT_WORDS, is_ack_only, key_sentences, looks_notifiable,
        rule_based_notice, should_drop_short_result,
    )
    assert is_ack_only("收到")
    assert rule_based_notice("明天开会")


def test_get_rules_config_defaults(monkeypatch):
    from localdigest import settings
    monkeypatch.setattr(settings, "load_settings", lambda: {})
    cfg = settings.get_rules_config()
    assert cfg["enabled"] is True
    assert cfg["rules"] == {}


def test_get_rules_config_reads_settings(monkeypatch):
    from localdigest import settings
    monkeypatch.setattr(settings, "load_settings",
                        lambda: {"rules": {"enabled": False,
                                           "rules": {"ack": False, "url_only": True}}})
    cfg = settings.get_rules_config()
    assert cfg["enabled"] is False
    assert cfg["rules"]["ack"] is False
    assert cfg["rules"]["url_only"] is True


def test_vague_discussion_dropped():
    """跨机案例：讨论/建议语气、无时间无实义事项 → 前置丢弃，不进 LLM。"""
    assert rules.evaluate("溢出看学校安排吧，要么再开一节课要么踢掉多余的重选，").rule == "vague_discussion"
    assert rules.evaluate("要不我们再考虑一下").drop
    assert rules.evaluate("建议学校增加名额").drop


def test_vague_discussion_not_kill_real_notices():
    """有时间或强事项词的真实通知必须放行。"""
    for text in ("会议改为周五下午3点", "明天下午3点开会",
                 "请大家于本周五前提交报名材料", "截止27日",
                 "讲座安排如下，周六上午9点",
                 "要么周六考试要么周日考试，请全体同学注意"):
        assert not rules.evaluate(text).drop, text
