"""P1 影子落库：消息、训练样本、流水线指标的旁路表。

设计约束（与判定链解耦）：
- 本模块所有写函数**内部吞掉异常**（只写 runlog.warn），调用方无需 try/except；
  影子表写失败绝不能改变判定结果、绝不能中断采集。
- 三张表都建在应用自己的库 ``data/digest.sqlite3``，走 ``CREATE TABLE IF NOT EXISTS``，
  老库自动补齐，不删不改任何旧表。
- ``ml_training_data`` 落盘前**脱敏**：群名 → ``<GROUP>``，已知人名 → ``<PERSON_n>``；
  时间表达式（日期/时刻/相对时间词）刻意保留，因为它是训练标签的一部分。
  不保存人名/群名原值，也不保存映射表。
- 保留期默认 180 天，可在 settings.json 的 ``ml.retention_days`` 调整。

本模块被 ProcessingStore 与 runtime 引用；为避免循环 import，不反向 import 这两者。
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Iterable

# ---------------------------------------------------------------- schema

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    message_key       TEXT PRIMARY KEY,
    account           TEXT DEFAULT '',
    platform          TEXT DEFAULT 'qq',
    table_name        TEXT DEFAULT '',
    peer              TEXT DEFAULT '',
    msg_id            INTEGER DEFAULT 0,
    sender            TEXT DEFAULT '',
    time              INTEGER DEFAULT 0,
    elem_type         INTEGER DEFAULT 0,
    content           TEXT DEFAULT '',        -- 送入判定的正文（富化后覆盖）
    raw_content       TEXT DEFAULT '',        -- 富化前原文
    media_kind        TEXT DEFAULT '',
    extract_status    TEXT DEFAULT 'none',    -- none/pending/done/failed/skipped
    extractor         TEXT DEFAULT '',        -- ocr/asr/attachment/none
    extract_confidence REAL,
    ledger_state      TEXT DEFAULT '',        -- new/changed/pending/unchanged
    observed_at       TEXT NOT NULL,
    updated_at        TEXT
);
CREATE INDEX IF NOT EXISTS idx_messages_platform ON messages(platform, time);
CREATE INDEX IF NOT EXISTS idx_messages_state ON messages(ledger_state);

CREATE TABLE IF NOT EXISTS ml_training_data (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    sample_key       TEXT UNIQUE NOT NULL,
    message_key      TEXT NOT NULL,
    account          TEXT DEFAULT '',
    platform         TEXT DEFAULT '',
    group_redacted   TEXT DEFAULT '<GROUP>',
    window_text      TEXT NOT NULL,          -- 脱敏后的判定窗口（保留时间表达式）
    time_expr        TEXT DEFAULT '',        -- 输出里的时间串（标签的一部分）
    is_notice        INTEGER DEFAULT 0,
    title            TEXT DEFAULT '',
    category         TEXT DEFAULT '',
    importance       TEXT DEFAULT '',
    due_at           TEXT,
    label_json       TEXT DEFAULT '{}',      -- 完整输出（脱敏后）JSON，供 M10 回流
    source           TEXT DEFAULT 'llm',     -- llm / rule / feedback（预留）
    created_at       TEXT NOT NULL,
    expires_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ml_training_expire ON ml_training_data(expires_at);
CREATE INDEX IF NOT EXISTS idx_ml_training_label ON ml_training_data(is_notice);
CREATE INDEX IF NOT EXISTS idx_ml_training_msg ON ml_training_data(message_key);

CREATE TABLE IF NOT EXISTS pipeline_metrics (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    round_at         TEXT NOT NULL,
    account          TEXT DEFAULT '',
    duration_ms      INTEGER DEFAULT 0,
    found            INTEGER DEFAULT 0,
    processed        INTEGER DEFAULT 0,
    llm_calls        INTEGER DEFAULT 0,
    prompt_tokens    INTEGER DEFAULT 0,
    completion_tokens INTEGER DEFAULT 0,
    total_tokens     INTEGER DEFAULT 0,
    usage_reported   INTEGER DEFAULT 0,
    rule_drops       INTEGER DEFAULT 0,
    failed           INTEGER DEFAULT 0,
    created          INTEGER DEFAULT 0,
    pending_approval INTEGER DEFAULT 0,
    skipped_dedup    INTEGER DEFAULT 0,
    truncated        INTEGER DEFAULT 0   -- P0-14：本轮通知数截断丢弃的条数
);
CREATE INDEX IF NOT EXISTS idx_pipeline_metrics_time ON pipeline_metrics(round_at);
"""

# 老库若已有同名表但缺列，追加迁移（不删不改名）
MIGRATIONS: tuple[str, ...] = (
    "ALTER TABLE pipeline_metrics ADD COLUMN truncated INTEGER DEFAULT 0",
)

DEFAULT_RETENTION_DAYS = 180


# ---------------------------------------------------------------- helpers

def _warn(msg: str) -> None:
    try:
        from localdigest import runlog
        runlog.warn("[影子落库] " + msg)
    except Exception:  # noqa: BLE001 —— 日志也不能影响主流程
        pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime | None = None) -> str:
    return (dt or _now()).isoformat()


def _retention_days() -> int:
    try:
        from localdigest.settings import get_ml_config
        return int(get_ml_config()["retention_days"])
    except Exception:  # noqa: BLE001
        return DEFAULT_RETENTION_DAYS


def ensure_schema(conn: sqlite3.Connection) -> None:
    """建三张影子表 + 补列。任何异常只告警，不抛出。"""
    try:
        conn.executescript(SCHEMA)
        for stmt in MIGRATIONS:
            try:
                conn.execute(stmt)
            except sqlite3.OperationalError as e:
                _warn(f"补列失败（可能已存在）：{e}")
        conn.commit()
    except Exception as e:  # noqa: BLE001
        _warn(f"建表失败：{type(e).__name__}: {e}")


def platform_of(peer: str) -> str:
    """按 peer 前缀推断平台（QQ 无前缀 / 微信 wx: / 钉钉 dt:）。"""
    p = str(peer or "")
    if p.startswith("wx:"):
        return "wechat"
    if p.startswith("dt:"):
        return "dingtalk"
    return "qq"


def _fmt_time(ts: int) -> str:
    if not ts:
        return ""
    try:
        dt = datetime.fromtimestamp(ts)
        return dt.strftime("%Y-%m-%d %H:%M") + " 周" + "一二三四五六日"[dt.weekday()]
    except Exception:  # noqa: BLE001
        return str(ts)


def _expected_extractor(media_kind: str) -> str:
    return {
        "image": "ocr", "inline_image": "ocr",
        "audio": "asr", "wechat_audio": "asr",
        "file": "attachment",
    }.get(media_kind or "", "none")


# ---------------------------------------------------------------- 脱敏

def redact(text: str, group_name: str = "",
           names: Iterable[str] = ()) -> tuple[str, dict[str, str]]:
    """脱敏文本：群名→<GROUP>，人名→<PERSON_n>；时间表达式原样保留。

    只替换**明确已知**的人名（发送者昵称/uid、群身份 aliases）：项目没有 NER 模型，
    不猜测正文里未登记的人名，避免误伤「明天」「本周」等时间词。
    返回 (脱敏文本, 占位符→原名映射)，映射**仅供调用方在内存里使用，不落库**。
    """
    out = str(text or "")
    mapping: dict[str, str] = {}

    # 群名最长优先（避免同名子串先把长名打断）
    g = str(group_name or "").strip()
    if len(g) >= 2 and g in out:
        out = out.replace(g, "<GROUP>")
        mapping["<GROUP>"] = g

    # 人名：去重、去空、长度降序，长名先替换；编号独立于 <GROUP>，从 1 开始
    candidates = {str(n).strip() for n in names if n and str(n).strip()}
    candidates.discard(g)
    person_no = 0
    for name in sorted(candidates, key=len, reverse=True):
        if len(name) < 2 or name not in out:
            continue
        person_no += 1
        token = f"<PERSON_{person_no}>"
        out = out.replace(name, token)
        mapping[token] = name
    return out, mapping


def build_window(msg, group_name: str = "",
                 history_titles: list[str] | None = None,
                 identity: dict | None = None) -> tuple[str, str, list[str]]:
    """构造脱敏后的判定窗口 + 时间串 + 人名列表。

    格式与 prompts._row 对齐（``[时间][发送者] 正文``），便于后续训练分类器时
    与线上 prompt 对齐；标题行同样脱敏。
    """
    ident = identity or {}
    names: list[str] = []
    for key in ("sender_nick", "sender_uid"):
        val = str(getattr(msg, key, "") or "").strip()
        if val:
            names.append(val)
    for alias in (ident.get("aliases") or []):
        if str(alias).strip():
            names.append(str(alias).strip())
    if ident.get("display"):
        names.append(str(ident["display"]).strip())

    sender = str(getattr(msg, "sender_nick", "") or getattr(msg, "sender_uid", "") or "?")
    content = str(getattr(msg, "text", "") or "[非文本]")
    line = f"[{_fmt_time(int(getattr(msg, 'time', 0) or 0))}][{sender}] {content}"
    redacted_line, _ = redact(line, group_name, names)
    # 群名恒替换为固定占位符，不保留原文（无论它是否出现在正文里）
    redacted_group = "<GROUP>" if group_name else ""

    chunks = [f"群名/会话：{redacted_group}", redacted_line]
    if history_titles:
        clean = [redact(t, group_name, names)[0] for t in history_titles[:5]]
        chunks.append("【本群近期通知标题】\n" + "\n".join(f"- {t}" for t in clean))
    return "\n".join(chunks), str(getattr(msg, "text", "") or ""), names


def _redact_notice(notice: dict, group_name: str, names: Iterable[str]) -> dict:
    """把一条输出（通知）里的可见字段脱敏，保留结构与时间串。"""
    out: dict = {}
    for key in ("is_notice", "title", "note", "time_expr", "category", "importance",
                "due_at", "is_correction", "identity_relevance", "suggest_action"):
        if key not in notice:
            continue
        val = notice.get(key)
        if isinstance(val, str):
            out[key] = redact(val, group_name, names)[0]
        else:
            out[key] = val
    return out


# ---------------------------------------------------------------- 写入（全部旁路）

def record_message(conn: sqlite3.Connection, key: str, msg, state: str) -> None:
    """upsert 一条消息影子。``key`` 由 processing.store.message_key(msg) 生成。"""
    try:
        now = _iso()
        media_kind = str(getattr(msg, "media_kind", "") or "")
        status = "pending" if media_kind else "none"
        extractor = _expected_extractor(media_kind) if media_kind else "none"
        text = str(getattr(msg, "text", "") or "")
        conn.execute(
            "INSERT INTO messages(message_key, account, platform, table_name, peer, "
            "msg_id, sender, time, elem_type, content, raw_content, media_kind, "
            "extract_status, extractor, ledger_state, observed_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(message_key) DO UPDATE SET "
            "content=excluded.content, raw_content=excluded.raw_content, "
            "media_kind=excluded.media_kind, ledger_state=excluded.ledger_state, "
            "account=excluded.account, platform=excluded.platform, updated_at=excluded.updated_at",
            (key, "", platform_of(getattr(msg, "peer", "")),
             str(getattr(msg, "table", "") or ""), str(getattr(msg, "peer", "") or ""),
             int(getattr(msg, "msg_id", 0) or 0),
             str(getattr(msg, "sender_nick", "") or getattr(msg, "sender_uid", "") or ""),
             int(getattr(msg, "time", 0) or 0), int(getattr(msg, "elem_type", 0) or 0),
             text, text, media_kind, status, extractor, str(state or ""), now, now),
        )
        conn.commit()
    except Exception as e:  # noqa: BLE001
        _warn(f"record_message 失败：{type(e).__name__}: {e}")


def record_extract(conn: sqlite3.Connection, key: str, msg,
                   status: str, confidence: float | None = None) -> None:
    """富化后回填 extract_* 与富化正文。"""
    try:
        text = str(getattr(msg, "text", "") or "")
        media_kind = str(getattr(msg, "media_kind", "") or "")
        conn.execute(
            "UPDATE messages SET content=?, extract_status=?, extractor=?, "
            "extract_confidence=?, updated_at=? WHERE message_key=?",
            (text, status, _expected_extractor(media_kind), confidence, _iso(), key),
        )
        conn.commit()
    except Exception as e:  # noqa: BLE001
        _warn(f"record_extract 失败：{type(e).__name__}: {e}")


def record_training(conn: sqlite3.Connection, key: str, msg,
                    group_name: str, notices: list[dict],
                    history_titles: list[str] | None = None,
                    identity: dict | None = None,
                    source: str = "llm") -> None:
    """记录一次判定的脱敏窗口与输出。通知逐条样本，非通知记一条负样本。"""
    try:
        window, _raw, names = build_window(msg, group_name, history_titles, identity)
        redacted_group = "<GROUP>" if group_name else ""
        acct = ""
        try:
            from localdigest.account_context import get_account
            acct = get_account()
        except Exception:  # noqa: BLE001
            pass
        now = _now()
        expires = _iso(now + timedelta(days=_retention_days()))
        platform = platform_of(getattr(msg, "peer", ""))

        items = [dict(n) for n in (notices or []) if isinstance(n, dict)]
        if not items:
            items = [{"is_notice": False}]
        for i, item in enumerate(items):
            clean = _redact_notice(item, group_name, names)
            sample_key = f"{key}#{i}"
            conn.execute(
                "INSERT INTO ml_training_data(sample_key, message_key, account, platform, "
                "group_redacted, window_text, time_expr, is_notice, title, category, "
                "importance, due_at, label_json, source, created_at, expires_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(sample_key) DO UPDATE SET window_text=excluded.window_text, "
                "label_json=excluded.label_json, is_notice=excluded.is_notice, "
                "title=excluded.title, category=excluded.category, "
                "importance=excluded.importance, due_at=excluded.due_at, "
                "time_expr=excluded.time_expr, source=excluded.source",
                (sample_key, key, acct, platform, redacted_group, window,
                 str(clean.get("time_expr") or ""), 1 if clean.get("is_notice", True) else 0,
                 str(clean.get("title") or ""), str(clean.get("category") or ""),
                 str(clean.get("importance") or ""), clean.get("due_at"),
                 json.dumps(clean, ensure_ascii=False), source, _iso(now), expires),
            )
        conn.commit()
    except Exception as e:  # noqa: BLE001
        _warn(f"record_training 失败：{type(e).__name__}: {e}")


def record_metric(conn: sqlite3.Connection, *, duration_ms: int,
                  found: int, processed: int, failed: int,
                  created: int, pending_approval: int, skipped_dedup: int,
                  usage: dict | None = None, truncated: int = 0) -> None:
    """写一行本轮聚合指标。``usage`` 来自 backend.usage（_UsageRecorder）。

    ``truncated`` 为 P0-14 截断丢弃条数（llm_output + todo_ops），便于对账
    「14 事项消息只建了 12 条」这类问题。
    """
    try:
        u = dict(usage or {})
        acct = ""
        try:
            from localdigest.account_context import get_account
            acct = get_account()
        except Exception:  # noqa: BLE001
            pass
        # P0-14：老库可能尚未补 truncated 列 → 探测后决定写不写，绝不因新列报错。
        cols = {r[1] for r in conn.execute("PRAGMA table_info(pipeline_metrics)")}
        has_trunc = "truncated" in cols
        sql = (
            "INSERT INTO pipeline_metrics(round_at, account, duration_ms, found, processed, "
            "llm_calls, prompt_tokens, completion_tokens, total_tokens, usage_reported, "
            "rule_drops, failed, created, pending_approval, skipped_dedup"
            + (", truncated" if has_trunc else "") + ") VALUES ("
            + ("?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?" if has_trunc else "?,?,?,?,?,?,?,?,?,?,?,?,?,?,?")
            + ")"
        )
        params = [
            _iso(), acct, int(duration_ms), int(found), int(processed),
            int(u.get("calls", 0)), int(u.get("prompt_tokens", 0)),
            int(u.get("completion_tokens", 0)), int(u.get("total_tokens", 0)),
            1 if u.get("reported") else 0, int(u.get("rule_drops", 0)),
            int(failed), int(created), int(pending_approval), int(skipped_dedup),
        ]
        if has_trunc:
            params.append(int(truncated))
        conn.execute(sql, params)
        conn.commit()
    except Exception as e:  # noqa: BLE001
        _warn(f"record_metric 失败：{type(e).__name__}: {e}")


def purge_expired(conn: sqlite3.Connection) -> None:
    """删除过期训练样本（每轮开始调用一次，低开销）。"""
    try:
        conn.execute("DELETE FROM ml_training_data WHERE expires_at < ?", (_iso(),))
        conn.commit()
    except Exception as e:  # noqa: BLE001
        _warn(f"purge_expired 失败：{type(e).__name__}: {e}")


__all__ = [
    "SCHEMA", "DEFAULT_RETENTION_DAYS", "ensure_schema", "platform_of",
    "redact", "build_window", "record_message", "record_extract",
    "record_training", "record_metric", "purge_expired",
]
