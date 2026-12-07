"""影子表补列幂等：重复调用不再刷 duplicate column 告警。"""
import sqlite3

from localdigest import runlog, shadow


def test_ensure_schema_is_idempotent(monkeypatch, tmp_path):
    warns = []
    monkeypatch.setattr(runlog, "warn", lambda msg, topic=None: warns.append(msg))
    conn = sqlite3.connect(str(tmp_path / "shadow.db"))
    conn.execute("CREATE TABLE pipeline_metrics (round_at TEXT, account TEXT)")
    conn.commit()

    shadow.ensure_schema(conn)
    shadow.ensure_schema(conn)

    cols = {r[1] for r in conn.execute("PRAGMA table_info(pipeline_metrics)")}
    assert {"truncated", "classifier_calls", "classifier_drops"} <= cols
    assert not any("duplicate column" in w for w in warns), warns
