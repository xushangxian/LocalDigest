"""回归：老库缺 source_message_key 列时，schema 初始化不能再抛
「no such column: source_message_key」导致 GUI 起不来（P0-7 引入，现场崩溃）。"""
import sqlite3

from localdigest.todos import store


def _legacy_db() -> sqlite3.Connection:
    """精确模拟 P0-7 之前的老库：完整结构，仅 blocked_hashes / feedback
    缺 source_message_key 列（该列由 P0-7 的 MIGRATIONS 后加）。"""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(store.SCHEMA)
    conn.execute("ALTER TABLE blocked_hashes DROP COLUMN source_message_key")
    conn.execute("ALTER TABLE feedback DROP COLUMN source_message_key")
    conn.commit()
    return conn


def _cols(conn, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def test_legacy_db_schema_init_does_not_crash():
    conn = _legacy_db()
    # 关键：以前这一句会抛 sqlite3.OperationalError: no such column: source_message_key
    store.ensure_schema_sync(conn)
    assert "source_message_key" in _cols(conn, "blocked_hashes")
    assert "source_message_key" in _cols(conn, "feedback")


def test_legacy_db_indexes_created_after_migration():
    conn = _legacy_db()
    store.ensure_schema_sync(conn)
    idx = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert "idx_blocked_msgkey" in idx
    assert "idx_feedback_msgkey" in idx


def test_fresh_db_schema_init_ok():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    store.ensure_schema_sync(conn)
    assert "source_message_key" in _cols(conn, "blocked_hashes")
    assert "source_message_key" in _cols(conn, "feedback")
    idx = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert "idx_blocked_msgkey" in idx
    assert "idx_feedback_msgkey" in idx


def test_schema_script_has_no_msgkey_index():
    """SCHEMA 脚本本身不得含 source_message_key 索引的建表语句（必须在迁移后建）。"""
    assert "CREATE INDEX IF NOT EXISTS idx_blocked_msgkey" not in store.SCHEMA
    assert "CREATE INDEX IF NOT EXISTS idx_feedback_msgkey" not in store.SCHEMA
