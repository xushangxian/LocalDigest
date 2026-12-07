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


def test_redact_identifiers_wxid_phone_at_name():
    """通用身份标识（wxid/手机号/@真实姓名）必须脱敏；角色白名单保留。"""
    text = ("[时间][<PERSON_1>] wxid_abc123def456: 请@金前程 联系13812345678，"
            "@所有人 明天开会")
    out = shadow.redact_identifiers(text)
    assert "wxid_abc123def456" not in out and "<UID>" in out
    assert "13812345678" not in out and "<PHONE>" in out
    assert "金前程" not in out and "@<MENTION>" in out
    assert "@所有人" in out, "角色白名单不是隐私，须保留供分类器学习"
    # 幂等：再跑一次结果不变
    assert shadow.redact_identifiers(out) == out


def test_redact_identifiers_idempotent_on_placeholder():
    assert shadow.redact_identifiers("<UID> <PHONE> @<MENTION>") == \
        "<UID> <PHONE> @<MENTION>"


def test_redact_existing_cleans_stored_samples():
    """已落库的历史样本补洗：改文本、不改标签/source。"""
    from localdigest import training_data
    c = _conn()
    c.execute(
        "INSERT INTO ml_training_data (sample_key,message_key,window_text,title,"
        "label_json,is_notice,source,created_at,expires_at) VALUES (?,?,?,?,?,?,?,?,?)",
        ("s1", "m1", "wxid_abc123def456 联系 13812345678", "wxid_abc123def456 通知",
         '{"note":"@金前程"}', 1, "llm", "2026-01-01", "2027-01-01"))
    c.commit()
    counts = training_data.redact_existing(c)
    assert counts["window_text"] == 1 and counts["title"] == 1
    r = c.execute("SELECT window_text,title,label_json,is_notice,source "
                  "FROM ml_training_data WHERE sample_key='s1'").fetchone()
    assert "<UID>" in r["window_text"] and "13812345678" not in r["window_text"]
    assert "<PHONE>" in r["window_text"] and "<UID>" in r["title"]
    assert "金前程" not in r["label_json"]
    assert r["is_notice"] == 1 and r["source"] == "llm", "补洗不得改标签/来源"
    # 再跑一次不再改动（幂等）
    assert training_data.redact_existing(c)["window_text"] == 0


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


def test_name_list_names_redacted_in_window():
    """P3 隐私修复：OCR 名单里的真实姓名不能进训练样本。"""
    text = ("[名单/图片文字识别]\n报名时间\n姓名\n班级\n"
            "2026年11月23日18:00夏宏杰\nA25计算机1\n"
            "2026年11月23日18:00赵瑜彤\nB24物理")
    assert set(shadow.name_list_names(text)) == {"夏宏杰", "赵瑜彤"}
    msg = _msg()
    msg = Message(table=msg.table, msg_id=msg.msg_id, time=msg.time,
                  peer=msg.peer, sender_uid="u", sender_nick="",
                  elem_type=msg.elem_type, text=text, raw=b"")
    window, _raw, _names = shadow.build_window(msg, "班级群")
    assert "夏宏杰" not in window and "赵瑜彤" not in window
    assert "班级群" not in window
    assert "<PERSON_1>" in window and "<PERSON_2>" in window
    assert "<GROUP>" in window


def test_ordinary_text_not_treated_as_name_list():
    """非名单消息不启用姓名提取，避免误伤「时间+事项词」。"""
    assert shadow.name_list_names("11月26日18:30报名开始") == []


def test_name_list_line_format_redacted():
    """另一种 OCR 名单：姓名独占一行 + 下一行班级号，也必须脱敏。"""
    text = ("[名单/图片文字识别]\n1、姓名\n2、班级\n"
            "郑卓凌\nA26数科1\n赵瑜彤\nB24物理\n曾华龙\nB24数学3")
    names = shadow.name_list_names(text)
    assert {"郑卓凌", "赵瑜彤", "曾华龙"}.issubset(set(names))
    assert "班级" not in names
    msg = _msg()
    msg = Message(table=msg.table, msg_id=msg.msg_id, time=msg.time,
                  peer=msg.peer, sender_uid="u", sender_nick="",
                  elem_type=msg.elem_type, text=text, raw=b"")
    window, _raw, _n = shadow.build_window(msg, "班级群")
    for name in ("郑卓凌", "赵瑜彤", "曾华龙"):
        assert name not in window
