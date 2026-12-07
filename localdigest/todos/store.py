"""待办 CRUD + 幂等操作 + 乐观并发"""
import uuid

import aiosqlite
from localdigest.config import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS todos (
    id TEXT PRIMARY KEY,
    operation_id TEXT UNIQUE,
    request_hash TEXT,
    account TEXT DEFAULT '',
    title TEXT NOT NULL,
    due_at TEXT,
    note TEXT DEFAULT '',
    source_group TEXT DEFAULT '',
    source_message_key TEXT,
    source_sender TEXT DEFAULT '',
    source_text TEXT DEFAULT '',
    category TEXT DEFAULT 'other',
    importance TEXT DEFAULT 'mid',
    done INTEGER DEFAULT 0,
    done_at TEXT,
    removed INTEGER DEFAULT 0,
    removed_at TEXT,
    pinned INTEGER DEFAULT 0,
    push_status TEXT DEFAULT 'pending',
    push_channel TEXT DEFAULT '',
    push_at TEXT,
    created_at TEXT DEFAULT (datetime('now')),
    updated_at TEXT DEFAULT (datetime('now')),
    time_expr TEXT,
    time_confidence REAL,
    time_reason TEXT,
    action_date TEXT,
    event_day TEXT,
    caldav_uid TEXT DEFAULT '',
    caldav_synced_at TEXT,
    caldav_remote_modified TEXT
);
CREATE INDEX IF NOT EXISTS idx_todos_due ON todos(due_at);
CREATE INDEX IF NOT EXISTS idx_todos_done ON todos(done);

CREATE TABLE IF NOT EXISTS analysis_log (
    message_key TEXT PRIMARY KEY,
    account TEXT DEFAULT '',
    table_name TEXT NOT NULL,
    peer TEXT NOT NULL,
    group_name TEXT,
    sender TEXT,
    content TEXT,
    request_hash TEXT,
    is_notice INTEGER NOT NULL DEFAULT 0,
    title TEXT,
    note TEXT DEFAULT '',
    category TEXT,
    importance TEXT,
    due_at TEXT,
    result TEXT NOT NULL DEFAULT 'ignored',
    todo_id TEXT,
    analyzed_at TEXT NOT NULL,
    is_correction INTEGER DEFAULT 0,
    correction_target_id TEXT,
    identity_relevance TEXT,
    related_points TEXT DEFAULT '[]',
    unrelated_points TEXT DEFAULT '[]',
    relevance_reason TEXT DEFAULT '',
    suggest_action TEXT,
    identity_snapshot TEXT DEFAULT '',
    name_list_result TEXT,
    name_list_matches TEXT DEFAULT '[]',
    name_list_summary TEXT DEFAULT '',
    event_day TEXT,
    is_signup INTEGER DEFAULT 0,
    change_type TEXT DEFAULT '',
    target_key TEXT
);
CREATE INDEX IF NOT EXISTS idx_analysis_log_time ON analysis_log(analyzed_at);

CREATE TABLE IF NOT EXISTS blocked_hashes (
    request_hash TEXT PRIMARY KEY,
    source_message_key TEXT,
    created_at TEXT
);

-- P0-7：source_message_key（消息身份，稳定）与 request_hash（措辞哈希，易变）并存。
-- 模型改标题后 request_hash 漂移，靠 source_message_key 仍能命中人工屏蔽/修正。
CREATE TABLE IF NOT EXISTS feedback (
    request_hash TEXT PRIMARY KEY,
    source_message_key TEXT,
    title TEXT,
    note TEXT,
    category TEXT,
    importance TEXT,
    due_at TEXT,
    updated_at TEXT
);

-- 注意：idx_blocked_msgkey / idx_feedback_msgkey 刻意不放在本 SCHEMA 脚本里。
-- source_message_key 是后加列，老库的这两张表仍是无该列的旧结构；
-- CREATE TABLE IF NOT EXISTS 不会重建旧表，若此处就 CREATE INDEX 会
-- 「no such column: source_message_key」直接让 executescript 中断、程序起不来。
-- 这两条索引改在迁移（ALTER TABLE 补列）之后建，见 ensure_schema_sync / init_db。

-- 事件身份索引：把「原通知 + 多次改期」归一到同一件事，用于改期覆盖旧待办。
-- event_key = hash(account|群|归一化标题)，刻意不含 due_at（时间变了仍是同一件事）。
CREATE TABLE IF NOT EXISTS notice_events (
    event_key TEXT PRIMARY KEY,
    current_todo_id TEXT,
    account TEXT DEFAULT '',
    source_group TEXT DEFAULT '',
    normalized_title TEXT DEFAULT '',
    updated_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_notice_events_group ON notice_events(account, source_group);

-- 变更历史：记录每次改期（旧时间→新时间），供 UI 展开「这个通知改过几次」。
CREATE TABLE IF NOT EXISTS notice_event_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_key TEXT,
    old_due TEXT,
    new_due TEXT,
    source_message_key TEXT,
    source_text TEXT DEFAULT '',
    changed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_event_history_key ON notice_event_history(event_key);

-- P2-E：待办↔消息 多对多溯源。todos.source_message_key 仅存主消息（兼容旧版），
-- 改期/多条同事件消息通过本表全量关联，供待办详情列出「来源消息」。
CREATE TABLE IF NOT EXISTS todo_message_links (
    todo_id      TEXT NOT NULL,
    message_key  TEXT NOT NULL,
    account      TEXT DEFAULT '',
    role         TEXT DEFAULT 'source',   -- source / correction / derived
    created_at   TEXT DEFAULT (datetime('now')),
    PRIMARY KEY (todo_id, message_key)
);
CREATE INDEX IF NOT EXISTS idx_todo_links_msg ON todo_message_links(message_key);
CREATE INDEX IF NOT EXISTS idx_todo_links_todo ON todo_message_links(todo_id);
"""

# 老库增量迁移：SQLite 无「ADD COLUMN IF NOT EXISTS」，靠 try 容错补齐后加的列
MIGRATIONS = [
    "ALTER TABLE todos ADD COLUMN source_sender TEXT DEFAULT ''",
    "ALTER TABLE todos ADD COLUMN source_text TEXT DEFAULT ''",
    "ALTER TABLE analysis_log ADD COLUMN request_hash TEXT",
    "ALTER TABLE analysis_log ADD COLUMN note TEXT DEFAULT ''",
    "ALTER TABLE todos ADD COLUMN account TEXT DEFAULT ''",
    "ALTER TABLE analysis_log ADD COLUMN account TEXT DEFAULT ''",
    "ALTER TABLE todos ADD COLUMN time_expr TEXT",
    "ALTER TABLE todos ADD COLUMN time_confidence REAL",
    "ALTER TABLE todos ADD COLUMN time_reason TEXT",
    # 动作日：报名类事项的「消息发布日」，用于今日日程提醒（due_at 仍是活动日）
    "ALTER TABLE todos ADD COLUMN action_date TEXT",
    # 改期审批元数据：标记该判定项是「对已有事件的改期」，并记录目标待办 id。
    # approve() 据此更新原待办而非新建；普通通知这两列为空。
    "ALTER TABLE analysis_log ADD COLUMN is_correction INTEGER DEFAULT 0",
    "ALTER TABLE analysis_log ADD COLUMN correction_target_id TEXT",
    # 每群身份关联标注：证据用 JSON 文本；均不参与 request_hash / 去重键。
    "ALTER TABLE analysis_log ADD COLUMN identity_relevance TEXT",
    "ALTER TABLE analysis_log ADD COLUMN related_points TEXT DEFAULT '[]'",
    "ALTER TABLE analysis_log ADD COLUMN unrelated_points TEXT DEFAULT '[]'",
    "ALTER TABLE analysis_log ADD COLUMN relevance_reason TEXT DEFAULT ''",
    "ALTER TABLE analysis_log ADD COLUMN suggest_action TEXT",
    "ALTER TABLE analysis_log ADD COLUMN identity_snapshot TEXT DEFAULT ''",
    # 名单核对（程序化姓名比对）：均不参与 request_hash / 去重键。
    "ALTER TABLE analysis_log ADD COLUMN name_list_result TEXT",
    "ALTER TABLE analysis_log ADD COLUMN name_list_matches TEXT DEFAULT '[]'",
    "ALTER TABLE analysis_log ADD COLUMN name_list_summary TEXT DEFAULT ''",
    # 报名两阶段：event_day=活动举办日，is_signup=是否报名类通知。
    # 报名消息 due_at 存发布日（今天去报名），活动日存 event_day，
    # 名单命中后再据此派生活动日待办。均不参与 request_hash / 去重键。
    "ALTER TABLE todos ADD COLUMN event_day TEXT",
    "ALTER TABLE analysis_log ADD COLUMN event_day TEXT",
    "ALTER TABLE analysis_log ADD COLUMN is_signup INTEGER DEFAULT 0",
    # P0-7：屏蔽/反馈增加稳定的消息身份键，措辞漂移后仍能命中
    "ALTER TABLE blocked_hashes ADD COLUMN source_message_key TEXT",
    "ALTER TABLE feedback ADD COLUMN source_message_key TEXT",
    # 修改关联：change_type='modification' 表示这条判定是对既有事项的修改，
    # target_key 指向被修改的待办 id（已审批）或原审批行 message_key（未审批）。
    # 不建索引（老库缺列时建索引会让启动崩溃），只做幂等补列。
    "ALTER TABLE analysis_log ADD COLUMN change_type TEXT DEFAULT ''",
    "ALTER TABLE analysis_log ADD COLUMN target_key TEXT",
    # CalDAV 双向同步：UID 与远端 LAST-MODIFIED 指纹，用于双向映射和防回环。
    # 均带默认值/可空，老库缺列时幂等补列，不影响既有判定链。
    "ALTER TABLE todos ADD COLUMN caldav_uid TEXT DEFAULT ''",
    "ALTER TABLE todos ADD COLUMN caldav_synced_at TEXT",
    "ALTER TABLE todos ADD COLUMN caldav_remote_modified TEXT",
]


def ensure_schema_sync(conn) -> None:
    """同步连接上的 schema 初始化 + 迁移（供 GUI / 批准 / 极简日历等直接用 sqlite3 的路径）。"""
    conn.executescript(SCHEMA)
    for stmt in MIGRATIONS:
        try:
            conn.execute(stmt)
        except Exception:
            pass  # 列已存在
    # 索引统一在迁移之后建：source_message_key 是后加列，老库表旧结构下
    # 在 SCHEMA 里建索引会报 no such column，故 SCHEMA 不含这两条，全在这里幂等补建。
    for _idx in (
        "CREATE INDEX IF NOT EXISTS idx_todos_account ON todos(account)",
        "CREATE INDEX IF NOT EXISTS idx_todos_caldav_uid ON todos(caldav_uid)",
        "CREATE INDEX IF NOT EXISTS idx_analysis_account ON analysis_log(account)",
        "CREATE INDEX IF NOT EXISTS idx_blocked_msgkey ON blocked_hashes(source_message_key)",
        "CREATE INDEX IF NOT EXISTS idx_feedback_msgkey ON feedback(source_message_key)",
    ):
        try:
            conn.execute(_idx)
        except Exception:
            pass  # 老库缺列等异常不阻断启动；下次补列成功后再建
    conn.commit()

_conn: aiosqlite.Connection | None = None


def _get_conn() -> aiosqlite.Connection:
    assert _conn is not None, "store 未初始化，请先调用 init_db()"
    return _conn


async def init_db() -> None:
    global _conn
    config.ensure_dirs()
    db_path = config.data_dir / "digest.sqlite3"
    _conn = await aiosqlite.connect(db_path)
    _conn.row_factory = aiosqlite.Row
    await _conn.executescript(SCHEMA)
    await _apply_migrations()
    # 索引统一在迁移之后建（同 ensure_schema_sync）：source_message_key 是后加列，
    # 老库旧表结构下若在 SCHEMA 里建索引会报 no such column，故这里幂等补建。
    for _idx in (
        "CREATE INDEX IF NOT EXISTS idx_todos_account ON todos(account)",
        "CREATE INDEX IF NOT EXISTS idx_todos_caldav_uid ON todos(caldav_uid)",
        "CREATE INDEX IF NOT EXISTS idx_analysis_account ON analysis_log(account)",
        "CREATE INDEX IF NOT EXISTS idx_blocked_msgkey ON blocked_hashes(source_message_key)",
        "CREATE INDEX IF NOT EXISTS idx_feedback_msgkey ON feedback(source_message_key)",
    ):
        try:
            await _conn.execute(_idx)
        except Exception:
            pass  # 老库缺列等异常不阻断启动
    await _conn.commit()
    # P1 影子表：老库自动补齐。aiosqlite 须 await，不能复用同步的 shadow.ensure_schema
    try:
        from localdigest import shadow
        await _conn.executescript(shadow.SCHEMA)
        for _stmt in shadow.MIGRATIONS:
            try:
                await _conn.execute(_stmt)
            except Exception:  # noqa: BLE001 —— 列已存在
                pass
        await _conn.commit()
    except Exception:  # noqa: BLE001 —— 影子表失败不影响主库可用
        pass


async def _apply_migrations() -> None:
    for stmt in MIGRATIONS:
        try:
            await _conn.execute(stmt)
        except Exception:
            pass  # 列已存在


async def close_db() -> None:
    global _conn
    if _conn is not None:
        await _conn.close()
        _conn = None


def link_todo_message(conn, todo_id: str, message_key: str | None,
                      account: str = "", role: str = "source") -> None:
    """P2-E：把一条来源消息关联到待办（幂等，旁路，异常全吞不影响主链）。

    老库缺表时静默跳过——下次 ensure_schema_sync 建表后自然生效。
    """
    if not todo_id or not message_key:
        return
    try:
        conn.execute(
            "INSERT OR IGNORE INTO todo_message_links(todo_id, message_key, account, role) "
            "VALUES(?,?,?,?)", (todo_id, message_key, account or "", role))
    except Exception:  # noqa: BLE001
        pass


def todo_sources(conn, todo_id: str) -> list[dict]:
    """待办的全部来源消息（P2-E，供详情展示）。表不存在时返回空。

    JOIN analysis_log 补齐正文/发送人/群名/平台，避免 UI 只能显示内部 message_key。
    message_key 全局唯一，按它 JOIN 即可，不额外限定 account（老数据 account 可能为空）。
    """
    try:
        rows = conn.execute(
            "SELECT l.message_key, l.account, l.role, l.created_at, "
            "       a.content AS source_text, a.sender AS source_sender, "
            "       a.group_name AS source_group, a.table_name AS platform "
            "FROM todo_message_links l "
            "LEFT JOIN analysis_log a ON a.message_key = l.message_key "
            "WHERE l.todo_id=? ORDER BY l.created_at, l.message_key",
            (todo_id,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            # QML 侧直接拿到可读标签，不必在 delegate 里维护 role→文案映射。
            d["roleText"] = "改期消息" if d.get("role") == "correction" else "原始消息"
            out.append(d)
        return out
    except Exception:  # noqa: BLE001 —— 老库缺列/缺表时退回最小查询，绝不阻塞 GUI
        try:
            rows = conn.execute(
                "SELECT message_key, account, role, created_at FROM todo_message_links "
                "WHERE todo_id=? ORDER BY created_at", (todo_id,)).fetchall()
            return [dict(r) for r in rows]
        except Exception:  # noqa: BLE001
            return []


async def create_todo(data: dict) -> dict:
    db = _get_conn()
    # 说明：guide 原注释称 id「由 SQLite 生成」，但 TEXT PRIMARY KEY 不自增；
    # 这里显式生成 UUID 作为 id（与迭代 7 的字符串 id 兼容），否则前端打勾拿不到 id。
    todo_id = uuid.uuid4().hex
    values = {
        "id": todo_id,
        "title": data.get("title"),
        "due_at": data.get("due_at"),
        "note": data.get("note", ""),
        "category": data.get("category", "other"),
        "importance": data.get("importance", "mid"),
    }
    await db.execute(
        """INSERT INTO todos (id, title, due_at, note, category, importance)
           VALUES (:id, :title, :due_at, :note, :category, :importance)""",
        values,
    )
    await db.commit()
    row = await (await db.execute("SELECT * FROM todos WHERE id=?", (todo_id,))).fetchone()
    return dict(row)


async def get_todos(view: str = "all", limit: int = 50, offset: int = 0) -> list[dict]:
    db = _get_conn()
    where = ""
    if view == "today":
        # 含逾期未完成；另含「动作日=今天」的报名类（due_at 是未来活动日）：
        # 这样报名的提醒今天可见，活动当天仍按 due_at 排序。
        where = ("WHERE removed=0 AND done=0 AND "
                 "(date(due_at)<=date('now','localtime') "
                 "OR date(action_date)=date('now','localtime'))")
    elif view == "week":
        # 含逾期未完成：due_at <= 未来7天
        where = "WHERE removed=0 AND done=0 AND due_at<=datetime('now','localtime','+7 days')"
    elif view == "overdue":
        where = "WHERE removed=0 AND done=0 AND due_at < datetime('now','localtime')"
    elif view == "done":
        where = "WHERE removed=0 AND done=1"
    else:
        where = "WHERE removed=0"
    rows = await (await db.execute(
        f"SELECT * FROM todos {where} ORDER BY pinned DESC, done ASC, due_at IS NULL, due_at ASC LIMIT ? OFFSET ?",
        (limit, offset),
    )).fetchall()
    return [dict(r) for r in rows]


async def update_todo(todo_id: str, data: dict) -> dict | None:
    db = _get_conn()
    fields = {k: v for k, v in data.items()
              if k in ("title", "due_at", "note", "category", "importance", "pinned") and v is not None}
    if not fields:
        return None
    sets = ", ".join(f"{k}=?" for k in fields)
    await db.execute(f"UPDATE todos SET {sets}, updated_at=datetime('now') WHERE id=?", (*fields.values(), todo_id))
    await db.commit()
    row = await (await db.execute("SELECT * FROM todos WHERE id=?", (todo_id,))).fetchone()
    return dict(row) if row else None


async def mark_done(todo_id: str) -> dict | None:
    db = _get_conn()
    await db.execute("UPDATE todos SET done=1, done_at=datetime('now') WHERE id=?", (todo_id,))
    await db.commit()
    row = await (await db.execute("SELECT * FROM todos WHERE id=?", (todo_id,))).fetchone()
    return dict(row) if row else None


async def mark_undone(todo_id: str) -> dict | None:
    db = _get_conn()
    await db.execute("UPDATE todos SET done=0, done_at=NULL WHERE id=?", (todo_id,))
    await db.commit()
    row = await (await db.execute("SELECT * FROM todos WHERE id=?", (todo_id,))).fetchone()
    return dict(row) if row else None


async def delete_todo(todo_id: str) -> None:
    db = _get_conn()
    await db.execute("UPDATE todos SET removed=1, removed_at=datetime('now') WHERE id=?", (todo_id,))
    await db.commit()