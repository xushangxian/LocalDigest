"""实时监听范围守卫：扫描中途清空/取消监听 → 本轮立即中止，不再调 LLM。

背景（2026-12-06 用户实测）：清空已监听数据 + 取消监听范围后，进行中的
扫描轮仍用启动时的范围快照把全部历史消息逐条送 LLM，既烧 token 又产生
一堆垃圾审批。修复＝collect_once 增加 scope_provider，每条消息处理前重读。
"""
import sqlite3

from localdigest.core.parsers.messages import Message
from localdigest.pipeline.collect import collect_once
from localdigest.todos.store import SCHEMA


class FakeLedger:
    def record(self, msg, media_signature=""):
        return "new"

    def mark_analyzed(self, msg):
        self.analyzed = getattr(self, "analyzed", 0) + 1

    def record_scan(self, *a, **k):
        pass

    def shadow_extract(self, *a, **k):
        pass

    def shadow_training(self, *a, **k):
        pass

    def close(self):
        pass


class RecordingJudge:
    """记录 analyze 调用次数；返回空通知（不写待办）。"""
    backend = None

    def __init__(self):
        self.calls = 0

    def analyze(self, msg, gname, **kwargs):
        self.calls += 1
        return []


class FakeRepo:
    def __init__(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    def connection(self):
        return self.conn

    def close(self):
        self.conn.close()


def _msg(i: int, peer: str = "g1") -> Message:
    return Message(table="group_msg_table", msg_id=1000 + i, time=1765000000 + i,
                   peer=peer, sender_uid="u1", sender_nick="n",
                   elem_type=1,
                   text=f"请全体同学于12月9日下午2点到A305参加期末考核动员班会"
                        f"，务必准时到场，请相互转告。（第{i}条）",
                   raw=b"")


class ListSource:
    """返回预置 QQ 消息流的最小 source。"""

    def __init__(self, msgs):
        self._msgs = msgs

    def peers(self, only_peers=None, min_time=None):
        return iter(self._msgs)


def _run(msgs, provider=None, only_peers=None, **extra):
    judge = RecordingJudge()
    result = collect_once(
        source=ListSource(msgs), ledger=FakeLedger(), judge=judge,
        todo_repo=FakeRepo(), now=1765000100,
        only_peers=only_peers if only_peers is not None else {"g1", "g2"},
        scope_provider=provider,
        classifier_config={"force_all_llm": True},
        on_log=lambda _m: None,
        **extra,
    )
    return judge, result


def test_scope_cleared_midstream_aborts_round():
    """第 3 条消息前范围被清空 → 剩余消息不判定、不调 LLM。"""
    state = {"n": 0}

    def provider():
        state["n"] += 1
        return {"g1"} if state["n"] <= 2 else set()

    judge, result = _run([_msg(i) for i in range(5)], provider=provider)
    assert judge.calls == 2, f"前 2 条应判定，实际 {judge.calls}"
    assert result.scope_aborted is True
    assert result.monitor_none is True


def test_no_provider_keeps_old_behavior():
    """不传 scope_provider → 全部判定（旧行为，回归保护）。"""
    judge, result = _run([_msg(i) for i in range(3)], provider=None)
    assert judge.calls == 3
    assert result.scope_aborted is False


def test_peer_removed_midstream_skips_only_that_peer():
    """g2 被移出范围 → g2 的消息跳过，g1 照常判定，不中止。"""
    msgs = [_msg(0), _msg(1, "g2"), _msg(2), _msg(3, "g2"), _msg(4)]
    judge, result = _run(msgs, provider=lambda: {"g1"})
    assert judge.calls == 3, "只有 g1 的 3 条应判定"
    assert result.scope_aborted is False


def test_provider_raising_falls_back_to_snapshot():
    """供给函数抛异常 → 回退启动时快照，行为与旧版一致。"""

    def provider():
        raise RuntimeError("settings unavailable")

    judge, result = _run([_msg(i) for i in range(3)], provider=provider)
    assert judge.calls == 3
    assert result.scope_aborted is False


def test_batch_mode_flush_skipped_after_abort():
    """批量判定模式：中止后收集簇不再送 LLM。"""
    state = {"n": 0}

    def provider():
        state["n"] += 1
        return {"g1"} if state["n"] <= 1 else set()

    judge, result = _run([_msg(i) for i in range(4)], provider=provider,
                         batch_enabled=True, cluster_window=300)
    assert judge.calls == 0, "中止后批量判定不应调用 LLM"
    assert result.scope_aborted is True
