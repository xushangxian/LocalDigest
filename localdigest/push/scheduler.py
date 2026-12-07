"""推送调度：截止时间前提醒 + 免打扰。

单次轮询 ``push_once``（可测、幂等）：
  1. 免打扰时段 → 直接返回 quiet=True（不查询、不推送）；
  2. 否则查「未完成 + 未删除 + 有截止时间 + 未推送成功 + 截止时间已进入提醒窗口」；
  3. 逐条经所有已配置渠道推送，任一渠道成功即记 push_status='sent'，全失败记
     'failed'，并把成功渠道名写入 push_channel、时刻写入 push_at。

因 push_status 一旦置 'sent' 就不会再进候选，故同一条待办至多推一次（除非内容
变化被重置回 pending——当前不存在该路径，预留）。
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta

from localdigest import settings
from localdigest.config import config
from localdigest.push.channels import in_quiet_hours, push


def _parse_due(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s)
    except (ValueError, TypeError):
        return None


def _open_conn() -> sqlite3.Connection:
    config.ensure_dirs()
    conn = sqlite3.connect(config.data_dir / "digest.sqlite3")
    conn.row_factory = sqlite3.Row
    return conn


def pushable_todos(now: datetime, lead_minutes: int = 60) -> list[dict]:
    """查出待推待办：截止时间 <= 现在 + lead 分钟（含已逾期），且未推送过。

    用 Python 解析比对截止时间，避免 SQL 字符串比较在「纯日期 / 带时区」混合
    格式下排序错乱。
    """
    conn = _open_conn()
    try:
        rows = conn.execute(
            "SELECT * FROM todos WHERE removed=0 AND done=0 AND due_at IS NOT NULL "
            "AND push_status IN ('pending','failed')",
        ).fetchall()
    finally:
        conn.close()

    deadline = now + timedelta(minutes=lead_minutes)
    out: list[dict] = []
    for r in rows:
        due = _parse_due(r["due_at"])
        if due is None:
            continue
        if due <= deadline:
            out.append(dict(r))
    out.sort(key=lambda t: t["due_at"])
    return out


def _detail(t: dict) -> str:
    """推送正文（标题另传），拼截止时间 / 来源群名 / 备注。"""
    lines: list[str] = []
    due = t.get("due_at")
    if due:
        lines.append(f"截止：{due}")
    group = (t.get("source_group") or "").strip()
    if group:
        lines.append(f"来源：{group}")
    note = (t.get("note") or "").strip()
    if note:
        lines.append(note)
    return "\n".join(lines) or str(t.get("title") or "")


def mark_pushed(todo_id: str, status: str, channel: str) -> None:
    conn = _open_conn()
    try:
        conn.execute(
            "UPDATE todos SET push_status=?, push_channel=?, push_at=? WHERE id=?",
            (status, channel, datetime.now().isoformat(), todo_id),
        )
        conn.commit()
    finally:
        conn.close()


def push_once(now: datetime | None = None, lead_minutes: int | None = None,
              sender=None, on_due=None) -> dict:
    """单次推送轮询，返回 {"quiet", "checked", "sent", "due"}。

    - ``lead_minutes``：None 时读设置 ``push.lead_minutes``（默认 60）；
      显式传值仍优先，便于测试与调用方定制；
    - ``sender``：外部渠道（默认三渠道 HTTP），可注入便于测试；
    - ``on_due``：本地提醒回调，每到一个待办 **不受免打扰影响** 都会调用，
      用于桌面通知（免打扰只约束网络推送）。
    - ``push.deadline_enabled=False`` 时整轮跳过（设置页开关）。
    """
    now = now or datetime.now()
    pcfg = settings.get_push_config()
    if not pcfg["deadline_enabled"]:
        return {"quiet": False, "checked": 0, "sent": 0, "due": 0,
                "disabled": True}
    if lead_minutes is None:
        lead_minutes = pcfg["lead_minutes"]
    if in_quiet_hours(now) and on_due is None:
        return {"quiet": True, "checked": 0, "sent": 0, "due": 0}

    items = pushable_todos(now, lead_minutes)
    notified = 0
    if on_due is not None:
        for t in items:
            try:
                on_due(t)
                notified += 1
            except Exception:  # noqa: BLE001 —— 单条提醒失败不影响其它
                pass

    if in_quiet_hours(now):
        return {"quiet": True, "checked": len(items), "sent": 0, "due": notified}

    sender = sender or push
    sent = 0
    for t in items:
        result = sender(t["title"], _detail(t))
        ok = any(result.values())
        succeeded = ",".join(k for k, v in result.items() if v)
        mark_pushed(t["id"], "sent" if ok else "failed", succeeded)
        if ok:
            sent += 1
    return {"quiet": False, "checked": len(items), "sent": sent, "due": notified}


def run_loop(interval: int = 300) -> None:
    """阻塞式后台循环（供托盘线程 / 独立线程调用，迭代 10 接入）。"""
    import time as _time
    while True:
        try:
            push_once()
        except Exception:  # noqa: BLE001 —— 单次失败不中断后台循环
            pass
        _time.sleep(interval)