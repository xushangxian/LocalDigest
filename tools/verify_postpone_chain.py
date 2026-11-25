"""多次延期链 / 事件归并 验证脚本（只读临时库，绝不碰真实数据）。

运行：
    .venv/Scripts/python.exe tools/verify_postpone_chain.py

验证四个场景：
  1. 跨很长时间的多次延期链 → 归并成同一个待办，截止取最新，变更历史可追溯；
  2. 标题漂移（LLM 起了不同标题）→ 相似度兜底仍能命中（阈值可配置）；
  3. 加固点：改期判定时模型 prompt 确实携带 notice_events 里的原标题
     （即使该标题早已不在 analysis_log 的最近记录里）；
  4. 短标题保护 + 无关事件不被误并。

每个场景输出 PASS / FAIL，全部通过时退出码 0，否则 1。
"""

from __future__ import annotations

import sqlite3
import sys
import tempfile
from datetime import datetime
from pathlib import Path

# 让脚本从项目根运行时能 import localdigest
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from localdigest.core.parsers.messages import Message  # noqa: E402
from localdigest.todos.store import ensure_schema_sync  # noqa: E402
from localdigest.llm import pipeline as P  # noqa: E402

PASS, FAIL = "PASS", "FAIL"
_results: list[tuple[str, str, str]] = []


def _ts(s: str) -> float:
    return datetime.strptime(s, "%Y-%m-%d %H:%M").timestamp()


def _msg(mid: int, text: str, when: str = "2026-12-01 09:00") -> Message:
    return Message(table="group", msg_id=mid, time=_ts(when), peer="测试毕设",
                   sender_uid="u1", sender_nick="老师", elem_type=1, text=text, raw=b"")


def _notice(title: str, due: str, corr: bool, note: str = "") -> dict:
    return {"is_notice": True, "category": "activity", "importance": "mid",
            "title": title, "time_expr": due[:16], "due_at": due,
            "is_correction": corr, "note": note or due[:16]}


def _new_db() -> tuple[Path, sqlite3.Connection]:
    db = Path(tempfile.mkdtemp()) / "verify.sqlite3"
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    ensure_schema_sync(conn)
    return db, conn


def _record(conn, title, due, corr, note="", mid=1):
    """模拟一次判定结果落库（走真实 apply_notices）。"""
    return P.apply_notices(conn, _msg(mid, note or title),
                           [_notice(title, due, corr, note)], "测试毕设", True)


def check(name: str, ok: bool, detail: str) -> None:
    status = PASS if ok else FAIL
    _results.append((status, name, detail))
    print(f"[{status}] {name}\n       {detail}")


# ---------------------------------------------------------------- 场景 1
def scenario_1_cross_time_chain() -> None:
    print("\n=== 场景 1：跨 19 天的多次延期链 ===")
    _, conn = _new_db()
    r1 = _record(conn, "教学研讨会", "2026-12-25T14:00:00", False, "12月25日14:00；学院会议室", 1)
    r2 = _record(conn, "教学研讨会", "2026-12-28T14:00:00", True, "12月28日14:00", 2)
    r3 = _record(conn, "教学研讨会", "2026-12-30T15:00:00", True, "12月30日15:00", 3)
    rows = conn.execute("SELECT * FROM todos WHERE removed=0").fetchall()
    hist = conn.execute("SELECT old_due,new_due FROM notice_event_history ORDER BY id").fetchall()
    ok = (r1 == ["created"] and r2 == ["updated"] and r3 == ["updated"]
          and len(rows) == 1 and rows[0]["due_at"] == "2026-12-30T15:00:00"
          and len(hist) == 2)
    check("跨期延期归并为单一待办", ok,
          f"写入={r1}/{r2}/{r3} 待办数={len(rows)} 截止={rows[0]['due_at'] if rows else '-'} 历史={len(hist)}条")
    conn.close()


# ---------------------------------------------------------------- 场景 2
def scenario_2_title_drift() -> None:
    print("\n=== 场景 2：标题漂移的相似度兜底 ===")
    _, conn = _new_db()
    _record(conn, "教学研讨会", "2026-12-25T14:00:00", False, "原通知", 1)
    # LLM 把延期消息标题写成了「研讨会时间调整」——与原标题不完全一致
    r2 = _record(conn, "研讨会时间调整", "2026-12-28T14:00:00", True, "延期", 2)
    rows = conn.execute("SELECT * FROM todos WHERE removed=0").fetchall()
    n1 = P._normalized_event_title("教学研讨会")
    n2 = P._normalized_event_title("研讨会时间调整")
    sim = __import__("difflib").SequenceMatcher(None, n1, n2).ratio()
    ok = r2 == ["updated"] and len(rows) == 1
    check("标题漂移仍归并（阈值0.60）", ok,
          f"相似度={sim:.3f} 写入={r2} 待办数={len(rows)}（若 FAIL 说明阈值需再调低或标题差太远）")
    conn.close()


# ---------------------------------------------------------------- 场景 3
def scenario_3_prompt_carries_title() -> None:
    print("\n=== 场景 3：改期 prompt 携带 notice_events 原标题 ===")
    _, conn = _new_db()
    # 原通知登记到 todos + notice_events
    P.apply_notices(conn, _msg(1, "教学研讨会通知"),
                    [_notice("教学研讨会", "2026-12-25T14:00:00", False)], "测试毕设", True)
    # 往 analysis_log 塞 5 条更近的无关通知，模拟「原标题被挤出最近5条」
    for i in range(5):
        conn.execute(
            "INSERT INTO analysis_log(message_key,table_name,peer,group_name,account,"
            "title,is_notice,analyzed_at) VALUES (?,?,?,?,?,?,1,?)",
            (f"noise-{i}", "group", "测试毕设", "测试毕设", "",
             f"无关事项{i}", f"2026-12-2{i} 09:00:00"))
    conn.commit()

    # 用假后端捕获送入模型的 prompt
    captured: dict[str, str] = {}

    class SpyBackend:
        def complete(self, prompt, *args, **kwargs):
            captured["prompt"] = prompt
            return '[{"is_notice":true,"category":"activity","importance":"mid","title":"教学研讨会","time_expr":"12月28日","due_at":"2026-12-28T14:00:00","is_correction":true,"note":"延期"}]'

        def usage(self):
            return {}

        def reset_usage(self):
            pass

    titles = P.recent_notice_titles(conn, "", "测试毕设")
    P.analyze_message(SpyBackend(), _msg(2, "更正：研讨会延期到12月28日", "2026-12-10 09:00"),
                      "测试毕设", history_titles=titles)
    prompt = captured.get("prompt", "")
    has_hint = ("本群近期通知标题" in prompt) or ("本群已有事项标题" in prompt)
    ok = "教学研讨会" in prompt and has_hint
    check("prompt 携带 notice_events 原标题", ok,
          f"查到标题={titles} prompt含原标题={'教学研讨会' in prompt} 含沿用提示={has_hint}"
          f"（不受最近5条挤压影响）")
    conn.close()


# ---------------------------------------------------------------- 场景 4
def scenario_4_no_false_merge() -> None:
    print("\n=== 场景 4：短标题保护 + 无关事件不误并 ===")
    _, conn = _new_db()
    _record(conn, "会议", "2026-12-25T14:00:00", False, "短标题原通知", 1)
    # 「会议安排」与「会议」相似度可能过阈值，但归一化后「会议」<2字应被跳过
    r2 = _record(conn, "会议安排", "2026-12-28T14:00:00", True, "另一件事", 2)
    rows = conn.execute("SELECT * FROM todos WHERE removed=0").fetchall()
    ok = r2 == ["created"] and len(rows) == 2
    check("短标题不触发模糊误并", ok,
          f"写入={r2} 待办数={len(rows)}（期望2，短标题只用精确匹配）")
    conn.close()


def scenario_5_approval_chain() -> None:
    print("\n=== 场景 5：改期走审批 → approve 更新原待办 ===")
    import shutil
    import localdigest.approval as A
    tmpdir = Path(tempfile.mkdtemp())
    db = tmpdir / "t.sqlite3"
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    ensure_schema_sync(conn)
    # 原通知（auto）→ 改期（手动审批）
    _record(conn, "教学研讨会", "2026-12-25T14:00:00", False, "原通知", 1)
    P.apply_notices(conn, _msg(2, "更正：延期到12月28日，地点海洋楼B305", "2026-12-10 09:00"),
                    [_notice("教学研讨会", "2026-12-28T14:00:00", True, "12月28日")],
                    "测试毕设", False)
    appr = conn.execute(
        "SELECT * FROM analysis_log WHERE result='pending_approval'").fetchone()
    conn.commit()
    conn.close()
    # approval 模块用 config.data_dir/digest.sqlite3
    shutil.copy(db, tmpdir / "digest.sqlite3")
    old_dir = A.config.data_dir
    A.config.data_dir = tmpdir
    try:
        res = A.approve(appr["message_key"])
    finally:
        A.config.data_dir = old_dir
    c2 = sqlite3.connect(tmpdir / "digest.sqlite3")
    c2.row_factory = sqlite3.Row
    n = c2.execute("SELECT count(*) FROM todos WHERE removed=0").fetchone()[0]
    row = c2.execute("SELECT due_at,note FROM todos WHERE removed=0").fetchone()
    log = c2.execute("SELECT result FROM analysis_log WHERE message_key=?",
                     (appr["message_key"],)).fetchone()
    c2.close()
    ok = (n == 1 and row["due_at"] == "2026-12-28T14:00:00"
          and "海洋楼B305" in row["note"] and "改期原文]" in row["note"]
          and res.get("updated") and log["result"] == "approved")
    check("改期审批同意后更新原事件+原文入note", ok,
          f"待办数={n} 截止={row['due_at']} note含原文={'海洋楼B305' in row['note']} "
          f"updated={res.get('updated')}")


def scenario_6_note_evidence_chain() -> None:
    print("\n=== 场景 6：多次改期原文证据链累积 ===")
    _, conn = _new_db()
    _record(conn, "教学研讨会", "2026-12-25T14:00:00", False, "原note", 1)
    for mid, text, due in ((2, "更正：改到12月28日", "2026-12-28T14:00:00"),
                           (3, "再更正：改到12月30日", "2026-12-30T15:00:00")):
        P.apply_notices(conn, _msg(mid, text, f"2026-12-{10+mid*5} 09:00"),
                        [_notice("教学研讨会", due, True, "新")], "测试毕设", True)
    row = conn.execute("SELECT due_at,note FROM todos WHERE removed=0").fetchone()
    n = conn.execute("SELECT count(*) FROM todos WHERE removed=0").fetchone()[0]
    ok = (n == 1 and row["due_at"] == "2026-12-30T15:00:00"
          and "改到12月28日" in row["note"] and "改到12月30日" in row["note"]
          and row["note"].count("改期原文]") == 2)
    check("多次改期原文全部累积", ok,
          f"待办数={n} 原文条数={row['note'].count('改期原文]')} 截止={row['due_at']}")
    conn.close()


def main() -> int:
    print("=" * 60)
    print("多次延期链 / 事件归并 验证（临时库，不碰真实数据）")
    print("=" * 60)
    for fn in (scenario_1_cross_time_chain, scenario_2_title_drift,
               scenario_3_prompt_carries_title, scenario_4_no_false_merge,
               scenario_5_approval_chain, scenario_6_note_evidence_chain):
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            check(fn.__name__, False, f"场景异常：{type(e).__name__}: {e}")
    failed = [r for r in _results if r[0] == FAIL]
    print("\n" + "=" * 60)
    print(f"结果：{len(_results) - len(failed)}/{len(_results)} 通过")
    if failed:
        print("失败项：" + "、".join(r[1] for r in failed))
        return 1
    print("全部通过 ✓")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
