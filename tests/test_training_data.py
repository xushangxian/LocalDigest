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
