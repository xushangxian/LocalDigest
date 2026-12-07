"""提取结果缓存（P2-D）：按 (extractor, source_id) 缓存 OCR/ASR/附件摘要。

目的：同一张图片/同一段语音第二次出现时不再跑昂贵模型（实测 OCR 单张 1~3s）。
自包含：自带 SCHEMA 与幂等建表，get/put 前自动 ensure，避免老库迁移踩坑
（参见 P0 schema hotfix：后加列不能在 CREATE TABLE 后立即建索引）。

只缓存**成功**结果；失败不写缓存（让 P0-16 的 failed 态退避重试能生效）。
缓存命中不影响 extract_status 状态机——状态仍由 shadow.messages 记录。
"""
from __future__ import annotations

import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS extract_cache (
    cache_key   TEXT PRIMARY KEY,
    extractor   TEXT NOT NULL,
    source_id   TEXT NOT NULL,
    result_text TEXT NOT NULL,
    hits        INTEGER DEFAULT 0,
    created_at  TEXT DEFAULT (datetime('now')),
    updated_at  TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_extract_cache_source ON extract_cache(source_id);
"""


def ensure_schema(conn: sqlite3.Connection) -> None:
    """幂等建表（每次调用都安全；新库/老库一致）。"""
    conn.executescript(SCHEMA)
    conn.commit()


def cache_key(extractor: str, source_id: str) -> str:
    return f"{extractor}|{source_id}"


def get(conn: sqlite3.Connection | None, extractor: str,
        source_id: str) -> str | None:
    """命中返回缓存文本（并累加 hits），未命中/无连接返回 None。"""
    if conn is None or not source_id:
        return None
    try:
        ensure_schema(conn)
        row = conn.execute(
            "SELECT result_text FROM extract_cache WHERE cache_key=?",
            (cache_key(extractor, source_id),)).fetchone()
        if row is None:
            return None
        conn.execute("UPDATE extract_cache SET hits=hits+1, updated_at=datetime('now') "
                     "WHERE cache_key=?", (cache_key(extractor, source_id),))
        conn.commit()
        return row[0]
    except Exception:  # noqa: BLE001 —— 缓存失败不能影响富化主流程
        return None


def put(conn: sqlite3.Connection | None, extractor: str,
        source_id: str, text: str) -> None:
    """写入成功结果（空文本不缓存）。"""
    if conn is None or not source_id or not (text or "").strip():
        return
    try:
        ensure_schema(conn)
        conn.execute(
            "INSERT INTO extract_cache(cache_key, extractor, source_id, result_text) "
            "VALUES(?,?,?,?) ON CONFLICT(cache_key) DO UPDATE SET "
            "result_text=excluded.result_text, updated_at=datetime('now')",
            (cache_key(extractor, source_id), extractor, source_id, text))
        conn.commit()
    except Exception:  # noqa: BLE001
        pass


def invalidate(conn: sqlite3.Connection | None, extractor: str,
               source_id: str) -> None:
    """删一条缓存，供「手动重跑」入口调用。"""
    if conn is None or not source_id:
        return
    try:
        conn.execute("DELETE FROM extract_cache WHERE cache_key=?",
                     (cache_key(extractor, source_id),))
        conn.commit()
    except Exception:  # noqa: BLE001
        pass


def clear_all(conn: sqlite3.Connection | None) -> int:
    """清空全部缓存（设置页「重建提取缓存」）。返回删除条数。"""
    if conn is None:
        return 0
    try:
        ensure_schema(conn)
        n = conn.execute("SELECT count(*) FROM extract_cache").fetchone()[0]
        conn.execute("DELETE FROM extract_cache")
        conn.commit()
        return int(n)
    except Exception:  # noqa: BLE001
        return 0
