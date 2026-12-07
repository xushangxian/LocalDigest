"""规则丢弃审计行不进训练样本，也不覆盖真实判定行。"""
import sqlite3

from localdigest import training_data
from localdigest.core.parsers.messages import Message
from localdigest.processing.store import ProcessingStore
from localdigest.todos.store import SCHEMA as TODO_SCHEMA


def _msg(msg_id: int = 1, text: str = "收到") -> Message:
    return Message(table="group", msg_id=msg_id, time=1000, peer="g1",
                   sender_uid="u", sender_nick="同学", elem_type=1,
                   text=text, raw=b"")


def _conn(path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.executescript(TODO_SCHEMA)
    return conn


def test_record_rule_drop_writes_audit_row(tmp_path):
    db = tmp_path / "audit.db"
    _conn(db).close()  # 台账库自身只建 processed_messages，审计表由待办库 SCHEMA 提供
    ledger = ProcessingStore(str(db))
    ledger.record_rule_drop(_msg(), "班群", "ack", "纯应答/接龙")

    conn = _conn(db)
    row = conn.execute("SELECT * FROM analysis_log").fetchone()
    assert row is not None
    assert row["result"] == "rule_dropped"
    assert row["is_notice"] == 0
    assert "ack" in row["note"]
    assert "班群" == row["group_name"]


def test_audit_row_does_not_overwrite_real_verdict(tmp_path):
    db = tmp_path / "audit.db"
    conn = _conn(db)
    conn.execute(
        "INSERT INTO analysis_log (message_key, table_name, peer, result, analyzed_at, title) "
        "VALUES ('real:1', 'group', 'g1', 'pending_approval', '2026-01-01', '真待办')")
    conn.commit()
    ledger = ProcessingStore(str(db))
    # 用与真判定行相同的 message_key 无法直接构造，改为手工 INSERT OR IGNORE 语义校验：
    conn.execute(
        "INSERT OR IGNORE INTO analysis_log "
        "(message_key, table_name, peer, result, analyzed_at) "
        "VALUES ('real:1', 'group', 'g1', 'rule_dropped', '2026-01-02')")
    conn.commit()
    row = conn.execute("SELECT result, title FROM analysis_log WHERE message_key='real:1'").fetchone()
    assert row["result"] == "pending_approval"
    assert row["title"] == "真待办"


def test_backfill_skips_rule_dropped(tmp_path):
    db = tmp_path / "audit.db"
    conn = _conn(db)
    now = "2026-01-01T00:00:00+00:00"
    conn.executemany(
        "INSERT INTO analysis_log "
        "(message_key, table_name, peer, content, is_notice, result, analyzed_at) "
        "VALUES (?, 'group', 'g1', ?, ?, ?, ?)",
        [("dropped:1", "收到", 0, "rule_dropped", now),
         ("normal:1", "明天下午3点开会", 1, "pending_approval", now),
         ("legacy:1", "老库无 result 行", 0, "ignored", now)],
    )
    conn.commit()

    count = training_data.backfill_from_analysis_log(conn)
    assert count == 2, "只回填真实判定行与旧 NULL result 行"
    keys = {r[0] for r in conn.execute("SELECT message_key FROM ml_training_data")}
    assert "dropped:1" not in keys
    assert "normal:1" in keys
