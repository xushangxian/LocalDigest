"""审批工作流（同步 sqlite3，供 GUI 直接调用）。

``auto_approve=False`` 时，pipeline 把「判定为通知」的消息记为
``result='pending_approval'``（不直接建待办），在 GUI 审批队列里等用户
批准（建待办）或拒绝。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from localdigest.config import config


def _conn() -> sqlite3.Connection:
    from localdigest.todos.store import ensure_schema_sync
    config.ensure_dirs()
    conn = sqlite3.connect(Path(config.data_dir) / "digest.sqlite3")
    conn.row_factory = sqlite3.Row
    ensure_schema_sync(conn)
    return conn


def _account() -> str:
    from localdigest.account_context import get_account
    return get_account()


def _account_clause(conn) -> tuple[str, tuple]:
    """按当前账号过滤（列在旧库里可能还没有，探测一次后决定是否过滤）。

    - 扫描线程里 ACCOUNT 已设置 → 只看该账号；
    - GUI 里 ACCOUNT 为空 → 只看当前登录的 QQ / 微信账号（外加历史无账号数据）。
    """
    cols = {r[1] for r in conn.execute("PRAGMA table_info(analysis_log)")}
    if "account" not in cols:
        return "", ()
    acct = _account()
    if acct:
        return " AND account=?", (acct,)
    try:
        from localdigest import accounts
        keys = accounts.active_keys()
    except Exception:  # noqa: BLE001
        keys = []
    if not keys:
        return "", ()
    ph = ",".join("?" for _ in keys)
    return f" AND (account IN ({ph}) OR account='')", tuple(keys)


def pending_queue(limit: int = 200, include_low_relevance: bool = False) -> list[dict]:
    """待审批的判定列表（最新在前）。

    P0-13：默认过滤「低相关」项（identity_relevance=unrelated 或
    suggest_action=ignore）——这类是 LLM 判定明确与我无关/建议忽略的噪音，
    不进默认审批列表，但记录仍在库里（不物理丢弃，避免误删真实待办）。
    需要查看时传 ``include_low_relevance=True``（GUI 的「显示低相关」开关）。

    老库缺 identity_relevance/suggest_action 列时自动跳过过滤（保持旧行为）。
    """
    conn = _conn()
    try:
        clause, params = _account_clause(conn)
        low_clause = ""
        if not include_low_relevance:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(analysis_log)")}
            conds = []
            if "identity_relevance" in cols:
                conds.append("IFNULL(identity_relevance,'')!='unrelated'")
            if "suggest_action" in cols:
                conds.append("IFNULL(suggest_action,'')!='ignore'")
            if conds:
                low_clause = " AND " + " AND ".join(conds)
        rows = conn.execute(
            "SELECT * FROM analysis_log WHERE result='pending_approval'" + low_clause +
            clause + " ORDER BY analyzed_at DESC LIMIT ?",
            (*params, limit),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def needs_review_queue(limit: int = 200) -> list[dict]:
    """P0-6：变更待人工恢复列表。

    这些是「用户曾拒绝/屏蔽、对方改了正文」的通知，不自动重建审批，
    由用户在此决定是否恢复。result='needs_review' 不在审批态集合，
    不会被扫描循环当成待审批项反复处理。
    """
    config.ensure_dirs()
    conn = sqlite3.connect(Path(config.data_dir) / "digest.sqlite3")
    conn.row_factory = sqlite3.Row
    try:
        clause, params = _account_clause(conn)
        rows = conn.execute(
            "SELECT * FROM analysis_log WHERE result='needs_review'" + clause +
            " ORDER BY analyzed_at DESC LIMIT ?",
            (*params, limit),
        ).fetchall()
        return [dict(r) for r in rows]
    except sqlite3.OperationalError:
        return []
    finally:
        conn.close()


def filtered_queue(limit: int = 200) -> list[dict]:
    """规则层确定丢弃的消息审计列表（只读，不可审批）。"""
    config.ensure_dirs()
    conn = sqlite3.connect(Path(config.data_dir) / "digest.sqlite3")
    conn.row_factory = sqlite3.Row
    try:
        clause, params = _account_clause(conn)
        rows = conn.execute(
            "SELECT * FROM analysis_log WHERE result='rule_dropped'" + clause +
            " ORDER BY analyzed_at DESC LIMIT ?",
            (*params, limit),
        ).fetchall()
        return [dict(r) for r in rows]
    except sqlite3.OperationalError:
        return []
    finally:
        conn.close()


def pending_count() -> int:
    """待审批数量（供导航未读角标）。轻量查询，不怕表没建。"""
    config.ensure_dirs()
    conn = sqlite3.connect(Path(config.data_dir) / "digest.sqlite3")
    try:
        clause, params = _account_clause(conn)
        row = conn.execute(
            "SELECT count(*) FROM analysis_log WHERE result='pending_approval'" + clause,
            params).fetchone()
        return row[0] if row else 0
    except sqlite3.OperationalError:
        return 0
    finally:
        conn.close()


def _approve_correction(conn, row, message_key: str, target_id: str,
                        acct: str) -> dict:
    """批准一条「改期」判定：更新原待办的截止时间 + 追加改期原文，不新建待办。

    目标待办在归档时已由 apply_notices 查好（correction_target_id），
    这里直接按 id 定位，避免 LLM 标题再次漂移导致找不到。
    """
    from localdigest.llm.pipeline import _append_change_note

    todo = conn.execute(
        "SELECT id, due_at, note FROM todos WHERE id=? AND removed=0",
        (target_id,)).fetchone()
    if todo is None:
        # 目标已被删除 → 返回 None 让 approve() 继续走普通建新待办路径，不丢判定
        return None

    old_due = todo["due_at"]
    new_due = row["due_at"] or None
    # 原文证据链：时间标注取消息发送时间（analysis_log 用 analyzed_at 近似）
    import time as _time
    try:
        from datetime import datetime
        msg_time = datetime.fromisoformat(
            row["analyzed_at"].replace("Z", "+00:00")).timestamp()
    except Exception:  # noqa: BLE001
        msg_time = _time.time()
    base = todo["note"] or ""
    fresh = (row["note"] or "").strip()
    if fresh and fresh not in base:
        base = f"{fresh}；{base}".strip("；")
    new_note = _append_change_note(
        base, old_due, new_due,
        source_text=row["content"] or "", msg_time=msg_time)

    conn.execute(
        "UPDATE todos SET due_at=?, note=?, updated_at=datetime('now') WHERE id=?",
        (new_due, new_note, target_id))
    conn.execute(
        "UPDATE analysis_log SET result='approved', todo_id=? WHERE message_key=?",
        (target_id, message_key))
    # 改期历史留痕（与 auto_approve 路径一致）
    try:
        conn.execute(
            "INSERT INTO notice_event_history"
            "(event_key, old_due, new_due, source_message_key, source_text, changed_at) "
            "VALUES (?,?,?,?,?,datetime('now'))",
            (row["request_hash"], old_due, new_due, message_key,
             (row["content"] or "")[:300]))
    except Exception:  # noqa: BLE001 —— 老库无历史表则忽略
        pass
    conn.commit()
    _notify_todo_change(target_id, "upsert")
    return {"ok": True, "todo_id": target_id, "title": row["title"],
            "updated": True, "old_due": old_due, "new_due": new_due}


def _approve_modification(conn, row, message_key: str, target_id: str,
                          acct: str) -> dict | None:
    """批准一条「修改」判定：更新原待办的标题/要点/时间，不新建。

    与改期路径的区别：修改可能同时改变标题与要点，而不只是截止时间；
    新消息原文同样追加进证据链，便于回溯。目标已被删除则返回 None，
    由 approve() 退回普通建新路径，不丢判定。
    """
    from localdigest.llm.pipeline import _append_change_note

    todo = conn.execute(
        "SELECT id, title, due_at, note FROM todos WHERE id=? AND removed=0",
        (target_id,)).fetchone()
    if todo is None:
        return None

    import time as _time
    try:
        from datetime import datetime
        msg_time = datetime.fromisoformat(
            row["analyzed_at"].replace("Z", "+00:00")).timestamp()
    except Exception:  # noqa: BLE001
        msg_time = _time.time()

    base = todo["note"] or ""
    fresh = (row["note"] or "").strip()
    if fresh and fresh not in base:
        base = f"{fresh}；{base}".strip("；")
    new_note = _append_change_note(
        base, todo["due_at"], row["due_at"] or None,
        source_text=row["content"] or "", msg_time=msg_time)
    new_title = (row["title"] or "").strip() or (todo["title"] or "")

    conn.execute(
        "UPDATE todos SET title=?, due_at=?, note=?, updated_at=datetime('now') "
        "WHERE id=?",
        (new_title, row["due_at"] or None, new_note, target_id))
    conn.execute(
        "UPDATE analysis_log SET result='approved', todo_id=? WHERE message_key=?",
        (target_id, message_key))
    try:
        conn.execute(
            "INSERT INTO todo_message_links(todo_id, message_key, account, role) "
            "VALUES (?,?,?,'correction')",
            (target_id, message_key, acct))
    except Exception:  # noqa: BLE001 —— 老库无表则跳过
        pass
    conn.commit()
    _notify_todo_change(target_id, "upsert")
    return {"ok": True, "todo_id": target_id, "title": new_title,
            "updated": True, "modification": True}


def _notify_todo_change(todo_id: str, action: str = "upsert") -> None:
    """CalDAV/推送钩子；同步层未注册时零副作用。"""
    try:
        from localdigest.sync.hooks import notify
        notify(todo_id, action)
    except Exception:  # noqa: BLE001
        pass


def approve(message_key: str, title: str | None = None) -> dict:
    """批准一条判定 → 建待办（按 request_hash 去重），result→approved。

    返回 dict：``ok``、``todo_id``，可能带 ``already``（已批）或 ``deduped``（正文去重）。
    """
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT * FROM analysis_log WHERE message_key=?", (message_key,)).fetchone()
        if row is None:
            return {"ok": False, "error": "not_found"}
        if row["todo_id"]:
            return {"ok": True, "todo_id": row["todo_id"], "already": True}

        final_title = ((title or "").strip() or (row["title"] or "").strip()
                       or (row["content"] or "").strip()[:40] or "手动待办")

        rh = row["request_hash"]
        acct = row["account"] if "account" in row.keys() else ""

        # ---- 改期项：批准 = 更新原待办（时间 + 原文证据链），不新建 ----------
        keys = row.keys()
        is_corr = bool(row["is_correction"]) if "is_correction" in keys else False
        target_id = (row["correction_target_id"] if "correction_target_id" in keys
                     else None)
        if is_corr and target_id:
            result = _approve_correction(conn, row, message_key, target_id, acct)
            if result is not None:
                return result
            # 目标待办已不存在 → 落到下面的普通建新路径

        # ---- 修改关联项：批准 = 更新原待办（标题/要点/时间），不新建 ----------
        change_type = str(row["change_type"] or "") if "change_type" in keys else ""
        mod_target = (row["target_key"] if "target_key" in keys else None)
        if change_type == "modification" and mod_target:
            result = _approve_modification(conn, row, message_key, mod_target, acct)
            if result is not None:
                return result
            # 目标待办已不存在 → 落到下面的普通建新路径

        # 用户已删除这条内容 → 不再识别
        # P0-7：双读——措辞漂移后 request_hash 变化，用消息身份（message_key 的 base）兜底
        try:
            from localdigest.llm.pipeline import _is_blocked
            _base = message_key.split("#", 1)[0]
            _blocked = _is_blocked(conn, rh, _base)
        except Exception:  # noqa: BLE001 —— 双读失败退回原精确匹配
            _blocked = bool(rh and conn.execute(
                "SELECT 1 FROM blocked_hashes WHERE request_hash=?", (rh,)).fetchone())
        if _blocked:
            conn.execute("UPDATE analysis_log SET result='blocked' WHERE message_key=?", (message_key,))
            conn.commit()
            return {"ok": True, "blocked": True}

        # 正文去重：同 request_hash 已建待办则只关联，不再建
        if rh:
            dup = conn.execute(
                "SELECT id FROM todos WHERE request_hash=? AND removed=0 AND account=? "
                "LIMIT 1", (rh, acct)
            ).fetchone()
            if dup:
                conn.execute(
                    "UPDATE analysis_log SET result='approved', todo_id=? WHERE message_key=?",
                    (dup["id"], message_key))
                conn.commit()
                return {"ok": True, "todo_id": dup["id"], "deduped": True}

        # 动作日 = 原消息发布日（analysis_log 无 source_time，用 analyzed_at 的日期近似）：
        # 报名类事项据此在「今日日程」提醒，due_at 仍是活动日。
        action_date = ""
        try:
            _ts = str(row["analyzed_at"] or "")
            if _ts:
                action_date = _ts[:10]
        except Exception:  # noqa: BLE001
            pass
        # 名单核对结论追加到待办备注（审批详情与卡片都可见）
        final_note = row["note"] or ""
        try:
            keys = row.keys()
            if "name_list_summary" in keys and row["name_list_summary"]:
                from localdigest.media.name_list import append_to_note
                final_note = append_to_note(final_note, {
                    "name_list_summary": row["name_list_summary"]})
        except Exception:  # noqa: BLE001
            pass

        event_day = ""
        try:
            if "event_day" in row.keys():
                event_day = row["event_day"] or ""
        except Exception:  # noqa: BLE001
            pass
        tid = "agent:" + message_key
        try:
            conn.execute(
                "INSERT INTO todos"
                "(id, operation_id, request_hash, title, due_at, note, source_group, "
                "source_sender, source_text, category, importance, account, action_date, event_day) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING",
                (tid, message_key, rh, final_title, row["due_at"], final_note,
                 row["group_name"], row["sender"], row["content"],
                 row["category"] or "other", row["importance"] or "mid", acct,
                 action_date, event_day))
        except sqlite3.OperationalError:
            try:
                # 中间态库：有 action_date，无 event_day
                conn.execute(
                    "INSERT INTO todos"
                    "(id, operation_id, request_hash, title, due_at, note, source_group, "
                    "source_sender, source_text, category, importance, account, action_date) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING",
                    (tid, message_key, rh, final_title, row["due_at"], final_note,
                     row["group_name"], row["sender"], row["content"],
                     row["category"] or "other", row["importance"] or "mid", acct,
                     action_date))
            except sqlite3.OperationalError:
                # 老库无 action_date：退回原列
                conn.execute(
                    "INSERT INTO todos"
                    "(id, operation_id, request_hash, title, due_at, note, source_group, "
                    "source_sender, source_text, category, importance, account) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING",
                    (tid, message_key, rh, final_title, row["due_at"], final_note,
                     row["group_name"], row["sender"], row["content"],
                     row["category"] or "other", row["importance"] or "mid", acct))
        conn.execute(
            "UPDATE analysis_log SET result='approved', todo_id=? WHERE message_key=?",
            (tid, message_key))
        # P2-E：多对多溯源（旁路，异常全吞，老库无表自动跳过）
        try:
            from localdigest.todos.store import link_todo_message
            link_todo_message(conn, tid, message_key, acct, "source")
            # 名单派生项在送审时把「原通知」挂在审批 key 上（role=evidence），
            # 批准时统一迁到真实 todo_id，否则详情按 todo_id 查会丢这条来源。
            conn.execute(
                "UPDATE OR IGNORE todo_message_links SET todo_id=? WHERE todo_id=?",
                (tid, message_key))
        except Exception:  # noqa: BLE001
            pass
        conn.commit()
        _notify_todo_change(tid, "upsert")
        return {"ok": True, "todo_id": tid, "title": final_title}
    finally:
        conn.close()


def reject(message_key: str) -> dict:
    """拒绝一条判定：result→rejected，不建待办。"""
    conn = _conn()
    try:
        cur = conn.execute(
            "UPDATE analysis_log SET result='rejected' WHERE message_key=?", (message_key,))
        conn.commit()
        return {"ok": True, "rejected": cur.rowcount > 0}
    finally:
        conn.close()


def submit_manual_review(content: str, group_name: str = "", sender: str = "",
                         analysis: dict | None = None, sub_index: int = 0) -> dict:
    """把 AI 调试页手动分析的一条通知送进审批队列（result='pending_approval'）。

    手动内容没有真实 QQ 消息，用稳定但合成的 message_key / request_hash 标识。
    批准时与自动流程一致：按 request_hash 去重建待办。
    """
    import hashlib
    from datetime import datetime, timezone

    analysis = analysis or {}
    content = (content or "").strip()
    if not content:
        return {"ok": False, "error": "empty"}

    from localdigest.account_context import get_account

    account = get_account()
    prefix = (account + "|") if account else ""
    title = (analysis.get("title") or "")
    due = analysis.get("due_at") or ""
    note = analysis.get("note") or ""
    # 子通知各自独立：request_hash 含标题/时间/要点；message_key 再带子序号
    rh = hashlib.sha256(
        (prefix + "manual|" + title + "|" + due + "|" + note).encode("utf-8")).hexdigest()
    mk = hashlib.sha256(
        (prefix + "manual|" + group_name + "|" + content + "|" + str(sub_index) + "|"
         + title).encode("utf-8")).hexdigest()

    conn = _conn()
    try:
        conn.execute(
            "INSERT INTO analysis_log"
            "(message_key, account, table_name, peer, group_name, sender, content, "
            "request_hash, is_notice, title, note, category, importance, due_at, result, "
            "todo_id, analyzed_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(message_key) DO UPDATE SET "
            "group_name=excluded.group_name, sender=excluded.sender, content=excluded.content, "
            "request_hash=excluded.request_hash, is_notice=excluded.is_notice, "
            "title=excluded.title, note=excluded.note, category=excluded.category, "
            "importance=excluded.importance, due_at=excluded.due_at, result=excluded.result, "
            "analyzed_at=excluded.analyzed_at",
            # 账号用上面取到的 account：ACCOUNT 是重构前的模块级全局，
            # 迁到 account_context 后这个名字已不存在（NameError 曾让手动送审 100% 失败）
            (mk, account, "manual", "manual", group_name, sender, content, rh,
             # 手动送审的都是「通知」：AI 调试页只对拆出的通知提供送审按钮
             analysis.get("is_notice") if analysis.get("is_notice") is not None else 1,
             analysis.get("title"), analysis.get("note") or "",
             analysis.get("category"), analysis.get("importance"),
             analysis.get("due_at"), "pending_approval", None,
             datetime.now(timezone.utc).isoformat()),
        )
        conn.commit()
        return {"ok": True, "message_key": mk}
    finally:
        conn.close()