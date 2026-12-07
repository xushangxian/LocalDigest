"""P3 样本工程：历史回填、合成样本与门禁统计口径。"""
import sqlite3

from localdigest import shadow, training_data
from localdigest.todos.store import SCHEMA


def _conn():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.executescript(SCHEMA)
    shadow.ensure_schema(c)
    return c


def _log(c, key, is_notice, content):
    c.execute(
        "INSERT INTO analysis_log(message_key, table_name, peer, sender, content, "
        "is_notice, title, category, result, analyzed_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?)",
        (key, "group", "g1", "张老师", content, is_notice,
         "开会" if is_notice else "", "activity" if is_notice else "other",
         "approved", "2026-11-25T10:00:00"))


def test_backfill_is_idempotent_and_keeps_labels():
    c = _conn()
    _log(c, "m1", 1, "12月25日14:00在会议室开会")
    _log(c, "m2", 0, "收到")
    assert training_data.backfill_from_analysis_log(c) == 2
    assert training_data.backfill_from_analysis_log(c) == 2  # 覆盖更新，不重复
    rows = c.execute("SELECT * FROM ml_training_data").fetchall()
    assert len(rows) == 2
    by_key = {r["message_key"]: r for r in rows}
    assert by_key["m1"]["is_notice"] == 1
    assert by_key["m2"]["is_notice"] == 0
    assert by_key["m1"]["source"] == "backfill"
    # 发送者已脱敏，不出现原文人名
    assert "张老师" not in by_key["m1"]["window_text"]
    assert "<PERSON_1>" in by_key["m1"]["window_text"]


def test_synthetic_samples_are_marked_and_redacted():
    c = _conn()
    assert training_data.generate_synthetic(c, 60) == 60
    rows = c.execute("SELECT * FROM ml_training_data").fetchall()
    assert len(rows) == 60
    assert {r["source"] for r in rows} == {"synthetic"}
    assert all("<GROUP>" in r["window_text"] for r in rows)
    assert all("<PERSON_" in r["window_text"] for r in rows)
    labels = {r["is_notice"] for r in rows}
    assert labels == {0, 1}, "正负样本都要有"
    # 重复生成覆盖更新，不叠加
    assert training_data.generate_synthetic(c, 60) == 60
    assert c.execute("SELECT count(*) FROM ml_training_data").fetchone()[0] == 60
    # 可一键清除
    assert training_data.clear_synthetic(c) == 60
    assert c.execute("SELECT count(*) FROM ml_training_data").fetchone()[0] == 0


def test_stats_gate_counts_real_samples_only():
    c = _conn()
    _log(c, "m1", 1, "明天开会")
    _log(c, "m2", 0, "收到")
    training_data.backfill_from_analysis_log(c)
    training_data.generate_synthetic(c, 500)
    s = shadow.training_stats(c)
    assert s["total"] == 502
    assert s["real"] == 2
    assert s["synthetic"] == 500
    assert s["gate_count"] == 2, "合成样本绝不能计入上线门禁"
    assert s["remaining"] == 498
    assert s["by_source"] == {"backfill": 2, "synthetic": 500}


def test_stats_on_missing_table_returns_zero():
    c = sqlite3.connect(":memory:")
    s = shadow.training_stats(c)
    assert s["total"] == 0 and s["remaining"] == 500


def test_gate_rejects_when_judged_samples_short():
    c = _conn()
    # 2 条真实判定 + 500 条合成，合成绝不把门禁刷过
    _log(c, "m1", 1, "明天开会")
    _log(c, "m2", 0, "收到")
    training_data.backfill_from_analysis_log(c)
    training_data.generate_synthetic(c, 500)
    g = training_data.check_gate(c)
    assert g["passed"] is False
    assert any("判定样本不足" in r for r in g["reasons"])
    assert g["judged"] == 2 and g["synthetic"] == 500


def test_gate_passes_with_small_target_and_min_positive():
    c = _conn()
    _log(c, "m1", 1, "明天开会")
    _log(c, "m2", 0, "收到")
    training_data.backfill_from_analysis_log(c)
    g = training_data.check_gate(c, target=2, min_positive=1)
    assert g["passed"] is True
    assert g["reasons"] == []
    assert g["target"] == 2 and g["judged_positive"] == 1


def test_gate_rejects_when_positive_too_few_even_if_total_enough():
    """总数够但正样本不够 → 拒绝（新版门禁：绝对数，不看比例）。"""
    c = _conn()
    for i in range(5):
        _log(c, f"m{i}", 0, "收到")
    training_data.backfill_from_analysis_log(c)
    g = training_data.check_gate(c, target=3, min_positive=2)
    assert g["passed"] is False
    assert any("正样本不足" in r for r in g["reasons"])
    assert g["judged_positive"] == 0 and g["judged_negative"] == 5


def test_gate_cheap_rule_negatives_do_not_inflate_count():
    """规则廉价负例再多，也不能把判定样本数与正样本数撑起来。"""
    c = _conn()
    _log(c, "m1", 1, "明天开会")
    training_data.backfill_from_analysis_log(c)
    # 直接塞 300 条 rule 负样本
    from localdigest.core.parsers.messages import Message
    from localdigest import shadow
    for i in range(300):
        m = Message(table="group", msg_id=1000 + i, time=0, peer="g",
                    sender_uid="u", sender_nick="n", elem_type=1,
                    text="收到", raw=b"")
        shadow.record_training(c, f"rule-{i}", m, "", [], None, source="rule")
    g = training_data.check_gate(c, target=500, min_positive=50)
    assert g["rule_negative"] == 300
    assert g["judged"] == 1, "规则负例不得计入判定样本"
    assert g["judged_positive"] == 1
    assert any("判定样本不足" in r for r in g["reasons"])
