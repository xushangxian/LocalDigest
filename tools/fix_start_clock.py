"""修正历史待办的 due_at：用通知原文里的真实「开始时刻」替换日终占位时间。

背景
----
报名两阶段逻辑把报名待办 due_at 写成发布日 23:59:59，名单命中派生的活动待办
写成活动日 23:59:59，都丢失了原文的「15:30 开始」。日历时间分割线需要真实时刻。

本脚本：
1. 先备份 data/digest.sqlite3 → digest.sqlite3.bak-开始时刻-<时间戳>；
2. 扫 todos 里两类待办：
   - ``agent:evt:*``（名单命中派生的活动待办）：用 event_day + 关联报名记录的开始时刻；
   - ``agent:*`` 且 is_signup 语义（报名待办）：保留 due_at=发布日不变（那是「今天去报名」），
     不改成活动时刻，避免破坏提醒语义；
3. 仅当能从 note/source_text 解析出明确 HH:MM 且日期不变时才 UPDATE due_at。

用法
----
    .venv/Scripts/python.exe tools/fix_start_clock.py          # 执行修正
    .venv/Scripts/python.exe tools/fix_start_clock.py --dry-run  # 只看会改什么
"""
from __future__ import annotations

import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from localdigest.media.signup import extract_start_clock  # noqa: E402


def db_path() -> Path:
    return ROOT / "data" / "digest.sqlite3"


def clock_source(conn: sqlite3.Connection, todo: sqlite3.Row) -> str:
    """取该活动待办对应的开始时刻文本：优先关联的报名分析记录 note。"""
    title = (todo["title"] or "")
    group = (todo["source_group"] or "")
    event_day = (todo["event_day"] or "")[:10]
    # 关联报名分析记录：同群、同活动日、报名类，note 里通常有「15:30开始」。
    rows = conn.execute(
        "SELECT note, content FROM analysis_log WHERE group_name=? AND is_signup=1 "
        "AND event_day=? ORDER BY analyzed_at DESC",
        (group, event_day)).fetchall()
    for note, content in rows:
        c = extract_start_clock(note or "") or extract_start_clock(content or "")
        if c:
            return c
    # 退而求其次：待办自身 note / 原文
    c = extract_start_clock(todo["note"] or "") or extract_start_clock(todo["source_text"] or "")
    return c


def main() -> None:
    dry = "--dry-run" in sys.argv
    p = db_path()
    if not p.exists():
        print(f"数据库不存在：{p}")
        return
    conn = sqlite3.connect(p)
    conn.row_factory = sqlite3.Row
    cols = {r[1] for r in conn.execute("PRAGMA table_info(todos)")}
    if "event_day" not in cols:
        print("todos 表无 event_day 列，跳过")
        return

    targets = conn.execute(
        "SELECT id, title, due_at, event_day, source_group, note, source_text "
        "FROM todos WHERE removed=0 AND id LIKE 'agent:evt:%' "
        "AND IFNULL(event_day,'')!=''").fetchall()

    plan: list[tuple[str, str, str, str]] = []  # id, old_due, new_due, title
    for t in targets:
        old = (t["due_at"] or "")[:10]
        clock = clock_source(conn, t)
        if not clock:
            continue
        # 日期必须与 event_day 一致才算「日终占位」需修正；跨日的如实保留。
        new = f"{old}T{clock}:00"
        if (t["due_at"] or "") == new:
            continue
        # 只在原 due_at 是该日的 00:00:00 / 23:59:59 占位时改，避免覆盖用户手动时间。
        tail = (t["due_at"] or "")[11:]
        if tail not in ("00:00:00", "23:59:59"):
            print(f"[跳过-已有具体时刻] {t['title']} due={t['due_at']}")
            continue
        plan.append((t["id"], t["due_at"] or "", new, t["title"]))

    if not plan:
        print("没有需要修正的历史待办")
        return

    print(f"{'【试运行】' if dry else ''}将修正 {len(plan)} 条：")
    for tid, old, new, title in plan:
        print(f"  {title}\n    {old} → {new}")

    if dry:
        return

    bak = p.with_name(f"digest.sqlite3.bak-开始时刻-{datetime.now():%Y%m%d-%H%M%S}")
    shutil.copy2(p, bak)
    print(f"已备份：{bak}")
    for tid, old, new, title in plan:
        conn.execute("UPDATE todos SET due_at=?, updated_at=datetime('now') WHERE id=?",
                     (new, tid))
    conn.commit()
    print(f"完成，修正 {len(plan)} 条 due_at")


if __name__ == "__main__":
    main()
