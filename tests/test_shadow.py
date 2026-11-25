"""P1 影子落库：脱敏、三表写入、幂等、过期清理、失败旁路。"""
import sqlite3
from datetime import datetime, timedelta, timezone

from localdigest.core.parsers.messages import Message
from localdigest import shadow


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    shadow.ensure_schema(c)
    return c


def _msg(text="明天下午3点在203开会，请李四参加") -> Message:
    return Message(table="group", msg_id=1001, time=1730000000, peer="123456",
                   sender_uid="u_test", sender_nick="张三", elem_type=1,
                   text=text, raw=b"")


def test_ensure_schema_creates_three_tables():
    c = _conn()
    names = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"messages", "ml_training_data", "pipeline_metrics"} <= names


def test_platform_of():
    assert shadow.platform_of("wx:abc") == "wechat"
    assert shadow.platform_of("dt:abc") == "dingtalk"
    assert shadow.platform_of("123456") == "qq"


def test_redact_keeps_time_expression():
    text, mapping = shadow.redact(
        "张三老师明天下午3点在203开会，李四是联系人", "毕设群",
        ["张三", "李四", "毕设群"])
    assert "张三" not in text and "李四" not in text and "毕设群" not in text
    assert "明天下午3点" in text and "203" in text
    assert set(mapping.values()) == {"张三", "李四"}, "群名未出现在文本中时不应产生映射"


def test_message_and_extract_upsert():
    c = _conn()
    m = _msg()
    shadow.record_message(c, "k1", m, "new")
    r = c.execute("SELECT platform, ledger_state, extract_status, raw_content "
                  "FROM messages WHERE message_key='k1'").fetchone()
    assert r["platform"] == "qq" and r["ledger_state"] == "new"
    assert r["extract_status"] == "none"

    shadow.record_extract(c, "k1", m, "done")
    r = c.execute("SELECT extract_status FROM messages WHERE message_key='k1'").fetchone()
    assert r["extract_status"] == "done"


def test_training_samples_positive_negative_and_redacted():
    c = _conn()
    m = _msg()
    notice = {"is_notice": True, "title": "张三主持的会议", "time_expr": "明天下午3点",
              "due_at": "2026-11-26T15:00:00", "category": "other", "importance": "mid"}
    shadow.record_training(c, "k1", m, "毕设群", [notice],
                           identity={"display": "张三", "aliases": ["张三"]})
    shadow.record_training(c, "k2", m, "群B", [], None, None)

    rows = [dict(x) for x in c.execute(
        "SELECT is_notice, window_text, title, group_redacted "
        "FROM ml_training_data ORDER BY sample_key")]
    assert {r["is_notice"] for r in rows} == {0, 1}, "正负面样本都要有"
    for r in rows:
        assert "张三" not in r["window_text"] + r["title"]
        assert "毕设群" not in r["window_text"]
        assert r["group_redacted"] == "<GROUP>"
    assert any("明天下午3点" in r["window_text"] for r in rows), "时间串须保留"


def test_training_sample_idempotent():
    c = _conn()
    m = _msg()
    shadow.record_training(c, "k1", m, "群", [{"is_notice": True, "title": "会议"}])
    shadow.record_training(c, "k1", m, "群", [{"is_notice": True, "title": "会议"}])
    assert c.execute("SELECT count(*) FROM ml_training_data").fetchone()[0] == 1


def test_metric_and_purge_expired():
    c = _conn()
    shadow.record_metric(
        c, duration_ms=1200, found=10, processed=2, failed=1,
        created=1, pending_approval=1, skipped_dedup=0,
        usage={"calls": 2, "prompt_tokens": 100, "completion_tokens": 50,
               "total_tokens": 150, "reported": True, "rule_drops": 3})
    r = dict(c.execute("SELECT llm_calls, total_tokens, rule_drops, failed "
                       "FROM pipeline_metrics").fetchone())
    assert r == {"llm_calls": 2, "total_tokens": 150, "rule_drops": 3, "failed": 1}

    # 造一条过期样本并清理
    old = (datetime.now(timezone.utc) - timedelta(days=200)).isoformat()
    c.execute("INSERT INTO ml_training_data(sample_key,message_key,window_text,"
              "created_at,expires_at) VALUES ('old','old','x',?,?)", (old, old))
    c.commit()
    shadow.purge_expired(c)
    assert c.execute("SELECT count(*) FROM ml_training_data WHERE sample_key='old'").fetchone()[0] == 0


def test_shadow_write_failure_never_raises():
    # 传一个没有 commit/execute 的坏连接，所有写函数必须吞异常
    class Broken:
        def execute(self, *a, **k):
            raise RuntimeError("boom")
        def commit(self):
            raise RuntimeError("boom")
    b = Broken()
    shadow.record_message(b, "k", _msg(), "new")
    shadow.record_training(b, "k", _msg(), "群", [{"is_notice": True}])
    shadow.record_metric(b, duration_ms=0, found=0, processed=0, failed=0,
                         created=0, pending_approval=0, skipped_dedup=0, usage={})
    shadow.purge_expired(b)
