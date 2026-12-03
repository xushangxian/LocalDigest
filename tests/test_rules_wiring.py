"""P2-B 前置接线：规则层在 collect_once 里拦截 ack，且总开关可关回 P0。"""
import sqlite3

from localdigest.core.parsers.messages import Message
from localdigest.pipeline.collect import collect_once
from localdigest.todos.store import SCHEMA


class FakeSource:
    def __init__(self, msgs):
        self.msgs = msgs

    def peers(self, only_peers=None):
        return self.msgs

    def wechat_messages(self, only_peers=None, min_time=None):
        return None


class FakeLedger:
    def __init__(self):
        self.analyzed = []
        self.training = []
        self.rule_drops = []

    def record_rule_drop(self, msg, group_name, rule, reason):
        self.rule_drops.append((msg.msg_id, rule, reason))

    def record(self, msg, media_signature=""):
        return "new"

    def mark_analyzed(self, msg):
        self.analyzed.append(msg.msg_id)

    def record_scan(self, last_msg_id, total, pending):
        pass

    def shadow_extract(self, *a, **k):
        pass

    def shadow_training(self, *a, **k):
        self.training.append((a, k))

    def close(self):
        pass


class FakeBackend:
    def __init__(self):
        self.usage = {"rule_drops": 0}

    def record_rule_drop(self):
        self.usage["rule_drops"] += 1


class FakeJudge:
    def __init__(self):
        self.backend = FakeBackend()
        self.calls = []

    def analyze(self, msg, group_name):
        self.calls.append(msg.msg_id)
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


def _msg(mid, text):
    return Message(table="group", msg_id=mid, time=1000 + mid, peer="g1",
                   sender_uid="u", sender_nick="n", elem_type=1,
                   text=text, raw=b"")


def _run(msgs, rules_config):
    ledger, judge, repo = FakeLedger(), FakeJudge(), FakeRepo()
    collect_once(
        source=FakeSource(msgs), ledger=ledger, judge=judge, todo_repo=repo,
        now=1000, only_peers={"g1"}, rules_config=rules_config,
        # 本测试只验证规则层行为；强制全量 LLM 隔离 P4 分类器，避免真实权重干扰断言。
        classifier_config={"force_all_llm": True},
        on_log=lambda _m: None,
    )
    return ledger, judge


def test_ack_dropped_by_rule_layer():
    """规则层开：ack 消息在 collect 被拦，不进 judge.analyze。"""
    ledger, judge = _run([_msg(1, "收到")], {"enabled": True})
    assert judge.calls == [], "ack 不应送 LLM"
    assert 1 in ledger.analyzed, "被拦消息仍要标记 analyzed 防重扫"
    assert judge.backend.usage["rule_drops"] == 1, "应记 rule_drops 指标"
    assert len(ledger.rule_drops) == 1, "规则丢弃要留审计行"
    assert ledger.rule_drops[0][1] == "ack"


def test_rule_layer_off_ack_reaches_pipeline_gate():
    """总开关关：ack 进入判定链（pipeline 内 is_ack_only 门再拦，回到 P0）。"""
    ledger, judge = _run([_msg(2, "收到")], {"enabled": False})
    assert 2 in judge.calls, "关闭规则层后 ack 应进入 pipeline 判定"
    assert judge.backend.usage["rule_drops"] == 0


def test_real_notice_reaches_judge():
    """真通知无论规则层开关都进入判定。"""
    ledger, judge = _run([_msg(3, "明天下午3点开会")], {"enabled": True})
    assert 3 in judge.calls


def test_url_dropped_by_default():
    ledger, judge = _run([_msg(4, "https://example.com/x")], {})
    assert judge.calls == []
    assert judge.backend.usage["rule_drops"] == 1


def test_rule_drop_records_negative_sample():
    """P3 样本链路：规则丢弃落负样本（空 notices），并标 source=rule。"""
    ledger, _judge = _run([_msg(5, "收到")], {"enabled": True})
    assert len(ledger.training) == 1
    args, kwargs = ledger.training[0]
    assert args[2] == [], "空 notices = 负样本"
    assert kwargs.get("source") == "rule"
