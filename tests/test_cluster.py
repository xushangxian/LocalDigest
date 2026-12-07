"""事件簇分簇：延续词必并、独立事项不并。"""
import pytest

from localdigest.core.parsers.messages import Message
from localdigest.llm.cluster import group_messages, has_correction, is_continuation


def _msg(mid: int, t: int, text: str, peer: str = "g1") -> Message:
    return Message(table="group", msg_id=mid, time=t, peer=peer,
                   sender_uid="u", sender_nick="张三", elem_type=1,
                   text=text, raw=b"")


def test_continuation_words_merge():
    msgs = [
        _msg(1, 1000, "下周有个研讨会"),
        _msg(2, 1060, "补充：11月25日14:00，学院会议室"),
        _msg(3, 1120, "再更正，地点改到海洋楼B305"),
    ]
    clusters = group_messages(msgs)
    assert len(clusters) == 1
    assert len(clusters[0]) == 3
    assert has_correction(clusters[0].messages)


def test_independent_topics_do_not_merge():
    """P0-11：60s 内双方≤60字但无共享事项词/时间词 → 不并簇（防误吞第二条）。"""
    msgs = [
        _msg(1, 1000, "周五开会"),
        _msg(2, 1040, "交电费"),
    ]
    clusters = group_messages(msgs)
    assert len(clusters) == 2, "独立事项不应并簇"


def test_shared_topic_short_messages_do_merge():
    """P0-11：共享事项词的两条短消息仍可并簇（保留「通知→补充」合并能力）。"""
    msgs = [
        _msg(1, 1000, "周五开会"),
        _msg(2, 1040, "开会地点改成301"),
    ]
    clusters = group_messages(msgs)
    assert len(clusters) == 1
    assert len(clusters[0]) == 2


def test_different_peer_never_merge():
    msgs = [_msg(1, 1000, "补充：明天开会", "g1"), _msg(2, 1010, "补充：明天考试", "g2")]
    assert len(group_messages(msgs)) == 2


def test_is_continuation():
    assert is_continuation(_msg(1, 0, "补充：内容"))
    assert not is_continuation(_msg(1, 0, "明天开会"))
