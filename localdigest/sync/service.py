"""CalDAV 双向同步调度：手机勾选/删除 → 本地 SQLite（上行）。

设计要点：
- 配置来自 ``settings.get_sync_config()``，默认关闭；缺 URL/账号时直接跳过；
- 每个 VTODO 的 UID 约定 ``<todo_id>@localdigest``，写回时按 UID 定位待办；
- 只有 ``caldav_uid`` 非空且 ``caldav_synced_at`` 有值的待办才参与「远端删除→软删」，
  避免把从未同步过的本地待办误删；
- 冲突按最后修改时间（远端 LAST-MODIFIED / COMPLETED 与本地 updated_at 比较）；
- 下行写入由 ``sync.outbox`` 负责，写完后更新 caldav_synced_at 指纹防回环。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from localdigest import settings
from localdigest.config import config
from localdigest.todos.ics import CST
from localdigest.todos.store import ensure_schema_sync

from .caldav_client import CaldavClient

CST = CST  # 兼容旧导入


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    s = str(value).strip()
    # HTTP 日期（RFC 1123）
    try:
        dt = parsedate_to_datetime(s)
        if dt is not None:
            return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=CST)
    except (TypeError, ValueError, IndexError):
        pass
    # ICS / ISO 时间
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=CST)
    except ValueError:
        pass
    # SQLite datetime('now') 形式
    try:
        return datetime.strptime(s, "%Y-%m-%d %H:%M:%S").replace(tzinfo=CST)
    except ValueError:
        return None


def _newer(remote: datetime | None, local: datetime | None) -> bool:
    """远端是否严格晚于本地（无法解析时保守返回 False，不覆盖本地）。"""
    if remote is None or local is None:
        return False
    return remote > local + timedelta(seconds=1)


def _vtodo(body: str) -> dict | None:
    try:
        import vobject
        cal = vobject.readOne(body)
    except Exception:  # noqa: BLE001 —— 远端脏数据不能中断整轮同步
        return None
    for comp in cal.components():
        if comp.name != "VTODO" or not hasattr(comp, "uid"):
            continue
        status = str(getattr(comp, "status", None) and comp.status.value or "")
        completed = None
        if hasattr(comp, "completed"):
            try:
                completed = comp.completed.value.isoformat()
            except Exception:  # noqa: BLE001
                completed = None
        return {"uid": str(comp.uid.value), "status": status.upper(),
                "completed": completed}
    return None


def _open_db() -> sqlite3.Connection:
    from pathlib import Path
    Path(config.data_dir).mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(Path(config.data_dir) / "digest.sqlite3")
    conn.row_factory = sqlite3.Row
    ensure_schema_sync(conn)
    return conn


def sync_once(client=None, now: datetime | None = None) -> dict:
    """执行一轮上行同步，返回统计字典。"""
    cfg = settings.get_sync_config()
    # 上行（手机→电脑回写）默认关：用户明确不要「回滚」。关掉后手机删日程
    # 不会软删电脑待办，下轮下行会把 VEVENT 重新推送（"复活"）。
    if (not cfg["caldav_enabled"] or not cfg["uplink"]
            or not cfg["caldav_url"] or not cfg["caldav_user"]):
        return {"skipped": True, "reason": "disabled", "checked": 0,
                "completed": 0, "reopened": 0, "removed": 0}
    now = now or datetime.now()
    client = client or CaldavClient(cfg["caldav_url"], cfg["caldav_user"],
                                    cfg["caldav_password"])
    try:
        remotes = client.list_items()
    except Exception as exc:  # noqa: BLE001 —— 网络失败不中断主程序
        return {"skipped": True, "reason": f"list failed: {exc}",
                "checked": 0, "completed": 0, "reopened": 0, "removed": 0}

    parsed: dict[str, dict] = {}
    for item in remotes:
        try:
            body = client.get_item(item.href)
        except Exception:  # noqa: BLE001 —— 单条读取失败跳过
            continue
        info = _vtodo(body)
        if info:
            info["last_modified"] = item.last_modified
            parsed[info["uid"]] = info

    stats = {"skipped": False, "checked": len(parsed), "completed": 0,
             "reopened": 0, "removed": 0, "errors": []}
    conn = _open_db()
    try:
        rows = conn.execute(
            "SELECT id, done, updated_at, caldav_uid, caldav_synced_at, "
            "caldav_remote_modified FROM todos WHERE removed=0"
        ).fetchall()
        by_uid = {r["caldav_uid"]: r for r in rows if r["caldav_uid"]}
        stamp = now.isoformat(timespec="seconds")

        for uid, info in parsed.items():
            row = by_uid.get(uid)
            if row is None:
                continue  # 下行尚未写入的远端条目不处理
            remote_dt = _parse_dt(info["last_modified"])
            if info["status"] == "COMPLETED":
                if row["done"] and not _newer(remote_dt, _parse_dt(row["caldav_remote_modified"])):
                    continue
                done_at = _parse_dt(info["completed"]) or remote_dt or now
                conn.execute(
                    "UPDATE todos SET done=1, done_at=?, updated_at=?, "
                    "caldav_synced_at=?, caldav_remote_modified=? WHERE id=?",
                    (done_at.isoformat(timespec="seconds"), stamp, stamp,
                     info["last_modified"], row["id"]),
                )
                stats["completed"] += 1
            elif info["status"] == "NEEDS-ACTION" and row["done"]:
                if not _newer(remote_dt, _parse_dt(row["caldav_remote_modified"])):
                    continue
                conn.execute(
                    "UPDATE todos SET done=0, done_at=NULL, updated_at=?, "
                    "caldav_synced_at=?, caldav_remote_modified=? WHERE id=?",
                    (stamp, stamp, info["last_modified"], row["id"]),
                )
                stats["reopened"] += 1

        # 远端已删除：仅对确实同步过的条目生效
        for uid, row in by_uid.items():
            if uid in parsed or not row["caldav_synced_at"]:
                continue
            conn.execute(
                "UPDATE todos SET removed=1, removed_at=?, updated_at=? WHERE id=?",
                (stamp, stamp, row["id"]),
            )
            stats["removed"] += 1
        conn.commit()
    finally:
        conn.close()
    return stats


def run_loop(stop_event=None, interval: int | None = None) -> None:
    """常驻轮询（由托盘后台线程调用）。"""
    import time as _time
    while True:
        if stop_event is not None and stop_event.is_set():
            return
        cfg = settings.get_sync_config()
        try:
            # 仅 caldav 模式 + 总开关开启时才有事做；url/ics/off 模式本线程空转。
            if settings.calendar_sync_active():
                # 上行默认关（不要回滚）：只有显式开启才跑，避免把手机删日程
                # 误判成电脑软删。下行每轮都跑，负责把手机删掉的 VEVENT 重新推送复活。
                if cfg["uplink"]:
                    sync_once()
                from .outbox import sync_downlink
                sync_downlink()
        except Exception:  # noqa: BLE001 —— 单轮失败不影响循环
            pass
        _time.sleep(interval or cfg["poll_interval"])


# 待办写库钩子：业务层无需感知 CalDAV，注册后由本模块负责下行。
def _on_todo_changed(todo_id: str, action: str = "upsert") -> None:
    cfg = settings.get_sync_config()
    if settings.calendar_sync_active() and cfg["caldav_downlink"]:
        from .outbox import sync_one_todo
        sync_one_todo(todo_id, action=action)

    pcfg = settings.get_push_config()
    if not pcfg["on_change_enabled"]:
        return
    # 变更实时推送：不受免打扰约束，半夜的新待办也应立刻知道。
    try:
        from pathlib import Path
        from localdigest.push.channels import push
        conn = sqlite3.connect(Path(config.data_dir) / "digest.sqlite3")
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute("SELECT title, due_at, note FROM todos WHERE id=?",
                               (todo_id,)).fetchone()
        finally:
            conn.close()
        if row is None:
            return
        label = {"upsert": "待办更新", "delete": "待办已删除"}.get(action, "待办变更")
        body = "\n".join(x for x in (
            f"截止：{row['due_at']}" if row["due_at"] else "",
            row["note"] or "",
        ) if x)
        push(f"{label}：{row['title']}", body)
    except Exception:  # noqa: BLE001 —— 推送失败绝不影响业务写库
        pass


from .hooks import register as _register_hook  # noqa: E402
_register_hook(_on_todo_changed)
