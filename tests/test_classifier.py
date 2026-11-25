"""P4 分类器：权重缺失降级、置信度分流、collect 接线逃生开关。"""
import os
import sqlite3
import sys
import types

import pytest

from localdigest.core.parsers.messages import Message
from localdigest.ml import classifier as clf
from localdigest.pipeline.collect import collect_once
from localdigest.todos.store import SCHEMA


class FakePipeline:
    """最小 predict_proba 桩：按固定概率响应。"""
    def __init__(self, prob):
        self.prob = prob

    def predict_proba(self, texts):
        return [[1 - self.prob, self.prob] for _ in texts]


@pytest.fixture(autouse=True)
def _reset_model_cache():
    """每个用例前后清空分类器缓存，避免 monkeypatch 恢复 env 后残留旧加载状态。"""
    clf.reset_for_test()
    yield
    clf.reset_for_test()


@pytest.fixture
def model_dir(tmp_path, monkeypatch):
    import joblib
    d = tmp_path / "models"
    d.mkdir()
    joblib.dump(FakePipeline(0.8), d / "notice_classifier.joblib")
    monkeypatch.setenv("LOCALDIGEST_MODEL_DIR", str(d))
    clf.reset_for_test()
    yield d
    clf.reset_for_test()


def test_available_and_probabilities(model_dir):
    assert clf.is_available() is True
    dec = clf.classify_window("任意文本", drop_below=0.3, direct_above=None)
    assert dec is not None and dec.prob == pytest.approx(0.8)
    assert dec.action == "llm", "direct 默认关闭，高置信也走 LLM 抽取"


def test_three_way_thresholds(model_dir):
    low = clf.classify_window("x", drop_below=0.9)
    assert low.action == "drop" and low.used_threshold == 0.9
    mid = clf.classify_window("x", drop_below=0.7, direct_above=0.9)
    assert mid.action == "llm"
    direct = clf.classify_window("x", drop_below=0.7, direct_above=0.75)
    assert direct.action == "direct"


def test_missing_weight_degrades_to_none(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALDIGEST_MODEL_DIR", str(tmp_path / "empty"))
    clf.reset_for_test()
    assert clf.is_available() is False
    assert clf.classify_window("任意文本") is None


def test_corrupt_weight_degrades_to_none(tmp_path, monkeypatch):
    d = tmp_path / "models"
    d.mkdir()
    (d / "notice_classifier.joblib").write_text("not a joblib", encoding="utf-8")
    monkeypatch.setenv("LOCALDIGEST_MODEL_DIR", str(d))
    clf.reset_for_test()
    assert clf.is_available() is False
    assert clf.classify_window("x") is None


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

    def record(self, msg, media_signature=""):
        return "new"

    def mark_analyzed(self, msg):
        self.analyzed.append(msg.msg_id)

    def record_scan(self, *a):
        pass

    def shadow_extract(self, *a, **k):
        pass

    def shadow_training(self, *a, **k):
        self.training.append((a, k))

    def close(self):
        pass


class FakeJudge:
    def __init__(self):
        self.backend = types.SimpleNamespace(usage={})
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
        pass


def _msg(mid, text="明天下午3点开会"):
    return Message(table="group", msg_id=mid, time=1000 + mid, peer="g1",
                   sender_uid="u", sender_nick="n", elem_type=1,
                   text=text, raw=b"")


def _run(msgs, classifier_config, identities=None):
    ledger, judge, repo = FakeLedger(), FakeJudge(), FakeRepo()
    collect_once(
        source=FakeSource(msgs), ledger=ledger, judge=judge, todo_repo=repo,
        now=1000, only_peers={"g1"}, classifier_config=classifier_config,
        rules_config={"enabled": False}, identities=identities,
        on_log=lambda _m: None,
    )
    return ledger, judge


def test_collect_drops_low_confidence_without_llm(model_dir):
    # 权重固定 p=0.8；drop_below=0.9 → 所有消息被丢弃
    ledger, judge = _run([_msg(1)], {"enabled": True, "drop_below": 0.9})
    assert judge.calls == [], "低置信消息不送 LLM"
    assert 1 in ledger.analyzed, "丢弃也要标记 analyzed 防重扫"
    assert any(k.get("source") == "classifier" for _a, k in ledger.training), \
        "分类器丢弃应落 classifier 来源负样本"


def test_collect_force_all_llm_bypasses_classifier(model_dir):
    ledger, judge = _run(
        [_msg(2)], {"enabled": True, "force_all_llm": True, "drop_below": 0.9})
    assert 2 in judge.calls, "逃生开关开启时一律走 LLM"


def test_name_list_message_exempt_from_drop(model_dir):
    """名单图带身份信号：即使分类器判 drop 也必须送 LLM（名单核对不能被短路）。"""
    msg = _msg(10, text="[名单/图片文字识别]\n张三\n李四")
    ledger, judge = _run([msg], {"enabled": True, "drop_below": 0.9})
    assert 10 in judge.calls, "名单图必须进判定层，分类器不得丢弃"
    assert all(k.get("source") != "classifier" for _a, k in ledger.training), \
        "豁免消息不应落 classifier 负样本"


def test_identity_alias_mention_exempt_from_drop(model_dir):
    """正文点名我的 display/aliases：分类器不得丢弃，身份判定要照常跑。"""
    ident = {"display": "张学友", "aliases": "歌神,学友哥", "role": "班长"}
    msg = _msg(11, text="@张学友 明天交材料")
    ledger, judge = _run([msg], {"enabled": True, "drop_below": 0.9},
                         identities={"g1": ident})
    assert 11 in judge.calls, "点名我（display 命中）应豁免 drop"
    # 换别名命中
    msg2 = _msg(12, text="请学友哥统计人数")
    ledger2, judge2 = _run([msg2], {"enabled": True, "drop_below": 0.9},
                           identities={"g1": ident})
    assert 12 in judge2.calls, "点名我（aliases 命中）应豁免 drop"


def test_identity_exempt_requires_min_name_length(model_dir):
    """单字身份名不过滤：否则『明』这类字会误豁免大量普通消息。"""
    from localdigest.pipeline.collect import identity_exempt_from_drop
    assert identity_exempt_from_drop("明天开会", {"display": "明"}) is None
    assert identity_exempt_from_drop("明天开会", {"display": ""}) is None
    assert identity_exempt_from_drop("普通闲聊", None) is None
    assert identity_exempt_from_drop("张学友请注意", {"display": "张学友"}) == \
        "点名「张学友」"


def test_collect_disabled_bypasses_classifier(model_dir):
    ledger, judge = _run([_msg(3)], {"enabled": False, "drop_below": 0.9})
    assert 3 in judge.calls


def test_train_loads_only_real_sources():
    """训练只取真实判定样本，排除规则廉价负例与合成样本。"""
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from tools.train_classifier import load_samples
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE ml_training_data (
            sample_key TEXT, message_key TEXT, window_text TEXT, is_notice INTEGER,
            source TEXT, created_at TEXT);
    """)
    for key, text, label, source in (
        ("a", "真通知", 1, "llm"), ("b", "真负例", 0, "backfill"),
        ("c", "刷屏", 0, "rule"), ("d", "合成", 1, "synthetic"),
    ):
        conn.execute("INSERT INTO ml_training_data VALUES (?,?,?,?,?,?)",
                     (key, key, text, label, source, "2026-01-01"))
    texts, labels = load_samples(conn)
    assert sorted(texts) == ["真负例", "真通知"]
    assert sorted(labels) == [0, 1]


def test_calibrate_respects_recall():
    """阈值校准：找召回达标的最高阈值，且保守不误丢通知。"""
    import numpy as np
    from tools.train_classifier import calibrate_drop_below
    y = [1] * 10 + [0] * 10
    probs = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 0.95] + \
            [0.01, 0.02, 0.03, 0.04, 0.05, 0.06, 0.07, 0.08, 0.09, 0.1]
    t = calibrate_drop_below(y, probs, 0.95)
    assert 0 < t <= 0.1, f"阈值应保守且不为 0，实际 {t}"
    dropped_pos = sum(1 for p, lab in zip(probs, y) if lab == 1 and p < t)
    assert dropped_pos <= 0, "95% 召回下 10 个正样本一个都不能丢"


def test_verify_drop_zone_reports_recall_and_drop_rate():
    """独立验证：丢弃区召回=送LLM正样本/全部正样本，丢弃率=丢弃负样本/全部负样本。"""
    from tools.train_classifier import verify_drop_zone
    # 4 正 6 负，阈值 0.15：正样本误丢 1 条(0.1)，负样本丢弃 2 条(0.05/0.1)
    y = [1, 1, 1, 1, 0, 0, 0, 0, 0, 0]
    probs = [0.5, 0.6, 0.7, 0.1, 0.05, 0.1, 0.2, 0.3, 0.5, 0.9]
    v = verify_drop_zone(y, probs, 0.15)
    assert v["n_pos"] == 4 and v["n_neg"] == 6
    assert v["dropped_pos"] == 1 and v["kept_pos"] == 3
    assert v["drop_zone_recall"] == 0.75
    assert v["dropped_neg"] == 2 and v["neg_drop_rate"] == round(2 / 6, 4)
