"""消息台账：身份去重 + 内容版本 + 处理状态。

表建在应用自己的库（默认 ``data/digest.sqlite3``，**不是** QQ 库）：
  processed_messages —— 按 message_key 去重；content_hash 变化则把 state 重置回 pending
  scan_progress      —— 记录最近一次扫描的结果（耗时/条数），供后续观测
"""

from __future__ import annotations

import hashlib
import sqlite3
import time
from datetime import datetime, timezone

from localdigest.core.messages import Message

SCHEMA = """
CREATE TABLE IF NOT EXISTS processed_messages (
    message_key  TEXT PRIMARY KEY,
    table_name   TEXT NOT NULL,
    peer         TEXT NOT NULL,
    msg_id       INTEGER NOT NULL,
    content_hash TEXT NOT NULL,
    content_key  TEXT,
    state        TEXT NOT NULL DEFAULT 'pending',  -- pending / analyzed
    observed_at  TEXT NOT NULL,
    processed_at TEXT,
    account      TEXT DEFAULT '',
    enrich_sig   TEXT DEFAULT '',      -- 上次成功记录时的富化能力指纹（仅媒体消息）
    fail_count   INTEGER DEFAULT 0,    -- 连续判定失败次数（指数退避用）
    retry_after  REAL DEFAULT 0,       -- 早于此 unix 时间戳不再重试
    msg_time     INTEGER DEFAULT 0     -- 消息原始发送时间（unix 秒），用于同正文跨天不判重
);
CREATE TABLE IF NOT EXISTS scan_progress (
    id           INTEGER PRIMARY KEY CHECK (id = 1),
    last_msg_id  INTEGER NOT NULL DEFAULT 0,
    found        INTEGER NOT NULL DEFAULT 0,
    new          INTEGER NOT NULL DEFAULT 0,
    last_scan_at TEXT NOT NULL
);
"""


# 同正文判重窗口：12 小时内视为重复转发；每天定时发送的相同通知相隔约 24 小时，
# 必须放行才能每天各生成一份待办。可用 monkeypatch 在测试中调整。
SAME_TEXT_DEDUP_WINDOW = 12 * 60 * 60


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _acct() -> str:
    from localdigest.account_context import get_account
    return get_account()


def content_hash(msg: Message, media_signature: str = "") -> str:
    """正文（含元素类型）的 SHA-256，不含时间等易变字段。

    按账号隔离时加账号前缀：两个账号里同一条群号/消息也会得到不同哈希，
    这样「删除即屏蔽」「正文去重」不会跨账号误伤。

    ``media_signature`` 参数保留仅为兼容旧调用方（如 LLM 侧 request_hash），
    **不再参与哈希计算**。富化能力指纹改由 ``ProcessingStore.record`` 作为独立
    字段 ``enrich_sig`` 记录：只在指纹真正变化时触发**一次**重判，并立即把新
    指纹写回台账；若仍把它拼进每轮重算的哈希，一旦某轮走的是不带指纹的路径
    （旧入口 ``run_pipeline``），哈希就会在两个值间反复横跳，同一条媒体消息
    每轮都被判为 ``changed``，形成「审批项出现→消失→重判→再送入」的循环。
    """
    payload = f"{_acct()}|{msg.table}|{msg.elem_type}|{msg.text}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def message_key(msg: Message) -> str:
    """消息身份 = SHA-256(账号 + 表 + 会话 + msg_id)。"""
    payload = f"{_acct()}|{msg.table}|{msg.peer}|{msg.msg_id}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def content_key(msg: Message) -> str:
    """正文身份 = SHA-256(账号 + 归一化正文)。

    同一个群里同一条通知可能以多条消息存在（重复转发、测试数据、多个 msg_id），
    只按 message_key 去重会把它们各分析一遍、各建一套待办。用正文身份做第二层
    去重：只要同账号下这段正文已经处理过，就不再重复分析。
    """
    text = " ".join((msg.text or "").split())
    if len(text) < 4:
        return ""
    return hashlib.sha256(f"{_acct()}|{text}".encode("utf-8")).hexdigest()


def is_dedup_exempt(msg: Message) -> bool:
    """是否命中「定时重复通知各建一份」白名单。

    供判重层与写库/审批层共用：白名单消息不只跳过 12 小时同正文判重，
    还必须跳过「改期归并 / 相似标题合并」，否则每天各发一条的同文通知
    会在写库层被覆盖成同一条待办。消息身份去重、内容变更重判、失败退避
    等都不受影响；配置读取失败一律按「未豁免」处理，保证设置文件损坏时
    退回原有安全行为。
    """
    try:
        from localdigest import settings
        items = settings.get_dedup_config().get("exemptions") or []
    except Exception:  # noqa: BLE001 —— 配置异常不能影响判定链
        return False
    if not items:
        return False

    peer = str(getattr(msg, "peer", "") or "")
    sender = str(getattr(msg, "sender_nick", "") or getattr(msg, "sender_uid", "") or "")
    text = str(getattr(msg, "text", "") or "")
    acct = _acct()
    # 群名也能填：会话显示名由监听页维护，和群号一起作为 peer 候选。
    peer_values = {peer}
    try:
        display = str(settings.get_peer_identity(peer).get("display") or "").strip()
        if display:
            peer_values.add(display)
    except Exception:  # noqa: BLE001
        pass

    for item in items:
        if item.get("account") and item["account"] != acct:
            continue
        want_peer = item.get("peer") or ""
        if want_peer and want_peer not in peer_values:
            continue
        want_sender = item.get("sender") or ""
        if want_sender and want_sender not in sender:
            continue
        want_keyword = item.get("keyword") or ""
        if want_keyword and want_keyword not in text:
            continue
        return True
    return False


# 兼容旧的内部调用名；新代码统一用 is_dedup_exempt。
_is_dedup_exempt = is_dedup_exempt


class ProcessingStore:
    """同步 SQLite 台账（与本项目其余模块一致，用标准 sqlite3，不引 aiosqlite）。"""

    def __init__(self, db_path: str = "data/digest.sqlite3"):
        self.conn = sqlite3.connect(db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        for stmt in (
            "ALTER TABLE processed_messages ADD COLUMN account TEXT DEFAULT ''",
            "ALTER TABLE processed_messages ADD COLUMN content_key TEXT",
            "ALTER TABLE processed_messages ADD COLUMN enrich_sig TEXT DEFAULT ''",
            "ALTER TABLE processed_messages ADD COLUMN fail_count INTEGER DEFAULT 0",
            "ALTER TABLE processed_messages ADD COLUMN retry_after REAL DEFAULT 0",
            "ALTER TABLE processed_messages ADD COLUMN msg_time INTEGER DEFAULT 0",
        ):
            try:
                self.conn.execute(stmt)
            except sqlite3.OperationalError:
                pass  # 列已存在（新库直接由 SCHEMA 创建）
        try:
            self.conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_processed_content "
                "ON processed_messages(content_key, state)")
        except sqlite3.OperationalError:
            pass
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def _account(self) -> str:
        from localdigest.core.messages import get_account
        return get_account()

    def record(self, msg: Message, media_signature: str = "") -> str:
        """记录一条消息并返回四态；旁路写 messages 影子表（失败不影响判定）。

        影子写入刻意放在判定逻辑之外：``_record_state`` 是原样的 P0 实现，
        本方法只在其返回值上追加一次旁路落库。
        """
        state = self._record_state(msg, media_signature)
        self._shadow_record(msg, state)
        return state

    def _shadow_record(self, msg: Message, state: str) -> None:
        try:
            from localdigest import shadow
            shadow.record_message(self.conn, message_key(msg), msg, state)
        except Exception:  # noqa: BLE001 —— 影子表失败不影响判定链
            pass

    def _record_state(self, msg: Message, media_signature: str = "") -> str:
        """原样保留的判重逻辑（P0 行为），返回 ``new``/``changed``/``pending``/``unchanged``。

        - ``new``      ：首次见到，插入台账，state=pending
        - ``changed``  ：正文变了，或媒体富化能力指纹变了 → 重置 state=pending
        - ``pending``  ：内容未变但仍处 pending，且已过失败退避期 → 要重试
        - ``unchanged``：已分析且内容/指纹未变，或仍在退避期 → 跳过

        指纹收敛：调用方显式传入非空 ``media_signature`` 且媒体消息指纹发生变化
        时才触发**一次**重判，并把新指纹写回 ``enrich_sig``；之后每轮指纹相同即
        稳定为 ``unchanged``。调用方不传指纹（空串，旧入口 ``run_pipeline``）时
        视为「未知」，既不触发重判也不覆盖已记录指纹，避免两套入口交替调用导致
        哈希横跳、同一条媒体消息每轮都被判 changed 的循环。
        """
        key = message_key(msg)
        ch = content_hash(msg)                       # 纯正文哈希，不含指纹
        ck = content_key(msg)
        is_media = bool(getattr(msg, "media_kind", ""))
        sig = media_signature if is_media else ""
        old = self.conn.execute(
            "SELECT content_hash, state, enrich_sig, retry_after FROM processed_messages "
            "WHERE message_key=?", (key,)
        ).fetchone()

        if old is None:
            # 同正文判重只吞「同一天内的重复转发」：定时通知每天发同样内容时，
            # msg_time 相隔约 24h，必须放行，否则每天都被当成重复而永不建待办。
            # 老库行 msg_time=0（无法判断时间），保守放行、不误杀新消息。
            msg_time = int(getattr(msg, "time", 0) or 0)
            if ck and msg_time > 0 and self.conn.execute(
                    "SELECT 1 FROM processed_messages WHERE content_key=? "
                    "AND state='analyzed' AND msg_time>0 "
                    "AND ABS(msg_time-?)<=? LIMIT 1",
                    (ck, msg_time, SAME_TEXT_DEDUP_WINDOW)).fetchone():
                # 白名单命中 → 只跳过这层同正文判重（例如 Q 群管家每天发的
                # 晚自习请假）；同一条消息本身仍按 message_key 幂等。
                if is_dedup_exempt(msg):
                    from localdigest import runlog
                    runlog.log(
                        f"[判重豁免 msg#{msg.msg_id}] 定时通知白名单命中，"
                        f"群={msg.peer} 发送者={msg.sender_nick or msg.sender_uid}")
                else:
                    return "unchanged"
            self.conn.execute(
                "INSERT INTO processed_messages"
                "(message_key, table_name, peer, msg_id, content_hash, content_key, "
                "state, observed_at, account, enrich_sig, msg_time) "
                "VALUES (?,?,?,?,?,?,'pending',?,?,?,?)",
                (key, msg.table, msg.peer, msg.msg_id, ch, ck,
                 _now_iso(), self._account(), sig, msg_time),
            )
            self.conn.commit()
            return "new"

        sig_changed = bool(sig) and (old["enrich_sig"] or "") != sig
        if old["content_hash"] != ch or sig_changed:
            self.conn.execute(
                "UPDATE processed_messages SET content_hash=?, enrich_sig=?, state='pending', "
                "fail_count=0, retry_after=0, observed_at=? WHERE message_key=?",
                (ch, sig if sig else (old["enrich_sig"] or ""), _now_iso(), key),
            )
            self.conn.commit()
            return "changed"

        if old["state"] == "pending":
            # 失败退避：还没到重试时间就本轮跳过，避免 LLM 超时后每轮立刻重跑
            if (old["retry_after"] or 0) > time.time():
                return "unchanged"
            return "pending"

        return "unchanged"

    def shadow_extract(self, msg: Message, status: str,
                       confidence: float | None = None) -> None:
        """富化后回填 messages 的 extract_*（旁路，失败只告警）。"""
        try:
            from localdigest import shadow
            shadow.record_extract(self.conn, message_key(msg), msg, status, confidence)
        except Exception:  # noqa: BLE001
            pass

    def shadow_training(self, msg: Message, group_name: str, notices: list[dict],
                        history_titles: list[str] | None = None,
                        identity: dict | None = None,
                        source: str = "llm") -> None:
        """记录一次判定的脱敏训练样本（旁路，失败只告警）。"""
        try:
            from localdigest import shadow
            shadow.record_training(self.conn, message_key(msg), msg, group_name,
                                   notices, history_titles, identity, source=source)
        except Exception:  # noqa: BLE001
            pass

    def record_rule_drop(self, msg: Message, group_name: str,
                         rule: str, reason: str) -> None:
        """规则层确定丢弃的消息留一条审计行。

        用最小列集 + INSERT OR IGNORE：绝不覆盖已经写入的真实判定行，
        也不新增列（note 列由 MIGRATIONS 补齐）。失败只吞异常，不影响判定链。
        """
        try:
            self.conn.execute(
                "INSERT OR IGNORE INTO analysis_log "
                "(message_key, account, table_name, peer, group_name, sender, "
                " content, is_notice, note, result, analyzed_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, 'rule_dropped', ?)",
                (message_key(msg), _acct(), msg.table, msg.peer, group_name or "",
                 msg.sender_nick or "", (msg.text or "")[:500],
                 f"rule={rule}; reason={reason}", _now_iso()),
            )
            self.conn.commit()
        except Exception:  # noqa: BLE001 —— 审计旁路，绝不影响判定
            pass

    def mark_analyzed(self, msg: Message) -> None:
        key = message_key(msg)
        self.conn.execute(
            "UPDATE processed_messages SET state='analyzed', processed_at=?, "
            "fail_count=0, retry_after=0 WHERE message_key=?",
            (_now_iso(), key),
        )
        self.conn.commit()

    def mark_failed(self, msg: Message, base_delay: float = 60.0,
                    max_delay: float = 600.0) -> None:
        """判定/写库失败：不丢消息，但按指数退避推迟下一次重试。

        失败次数越多，间隔越长（base_delay * 2^(n-1)，封顶 max_delay），避免
        LLM 超时等暂时性故障让同一条消息每轮扫描都被重新富化 + 重新送入审批。
        """
        key = message_key(msg)
        row = self.conn.execute(
            "SELECT fail_count FROM processed_messages WHERE message_key=?", (key,)
        ).fetchone()
        n = int(row["fail_count"]) + 1 if row and row["fail_count"] is not None else 1
        delay = min(base_delay * (2 ** min(n - 1, 20)), max_delay)
        self.conn.execute(
            "UPDATE processed_messages SET state='pending', fail_count=?, retry_after=? "
            "WHERE message_key=?",
            (n, time.time() + delay, key),
        )
        self.conn.commit()

    def pending_count(self) -> int:
        return self.conn.execute(
            "SELECT count(*) FROM processed_messages WHERE state='pending'"
        ).fetchone()[0]

    def record_scan(self, last_msg_id: int, found: int, new: int) -> None:
        self.conn.execute(
            "INSERT INTO scan_progress(id, last_msg_id, found, new, last_scan_at) "
            "VALUES (1,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET last_msg_id=excluded.last_msg_id, "
            "found=excluded.found, new=excluded.new, last_scan_at=excluded.last_scan_at",
            (last_msg_id, found, new, _now_iso()),
        )
        self.conn.commit()