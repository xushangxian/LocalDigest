"""P3 样本工程：历史判定回填 + 合成样本生成（CLI 见 tools/training_data.py）。

重要口径：``synthetic`` 样本**只用于跑通训练/验证管线**，不计入 P3 上线门禁；
门禁只统计真实样本（source = llm / rule / backfill）。合成样本可一键清除。
所有落库文本均已是脱敏格式：群名 <GROUP>、人名 <PERSON_n>、时间表达式保留。
"""
from __future__ import annotations

import json
import random
import sqlite3
from datetime import datetime, timedelta, timezone

from localdigest import shadow
from localdigest.core.parsers.messages import Message

SYNTHETIC_SOURCE = "synthetic"
REAL_SOURCES = ("llm", "rule", "backfill")

# (正文, 标题, 分类, 时间串, 截止日占位)
_POSITIVE_TEMPLATES = (
    ("12月25日14:00在会议室召开全体会议，请准时参加", "全体会议", "activity", "12月25日14:00", "2026-12-25T14:00:00"),
    ("明天上午9点在教学楼301进行高等数学考试，携带学生证", "高等数学考试", "exam", "明天上午9点", "2026-11-26T09:00:00"),
    ("本周五17:00前提交实验报告到学习通，逾期不候", "提交实验报告", "homework", "本周五17:00", "2026-11-27T17:00:00"),
    ("12月20日报名校园志愿者活动，名额有限", "志愿者报名", "activity", "12月20日", "2026-12-20T23:59:59"),
    ("请各位同学于1月5日前完成缴费，否则影响选课", "缴费通知", "other", "1月5日", "2027-01-05T23:59:59"),
    ("原定周三的班会改到周四下午3点，地点不变", "班会改期", "activity", "周四下午3点", "2026-11-26T15:00:00"),
    ("下周一8:30开始毕业论文答辩，请提前准备材料", "毕业论文答辩", "exam", "下周一8:30", "2026-11-30T08:30:00"),
    ("讲座调整为周五晚上7点线上举行，链接另行通知", "讲座调整", "activity", "周五晚上7点", "2026-11-27T19:00:00"),
    ("10月15日10:00进行消防演练，全体师生务必参加", "消防演练", "activity", "10月15日10:00", "2026-10-15T10:00:00"),
    ("请于本月底前交齐材料中要求的两份表格", "交材料", "homework", "本月底", "2026-11-30T23:59:59"),
    ("周六上午团建活动集合地点改为南门", "团建活动", "activity", "周六上午", "2026-11-28T09:00:00"),
    ("通知：12月1日起图书馆开放时间调整为7:00-22:00", "图书馆开放时间调整", "other", "12月1日", "2026-12-01T07:00:00"),
)

_NEGATIVE_TEMPLATES = (
    ("收到", "", "", "", ""),
    ("好的，明白了", "", "", "", ""),
    ("1", "", "", "", ""),
    ("+1", "", "", "", ""),
    ("哈哈哈", "", "", "", ""),
    ("https://example.com/article/12345", "", "", "", ""),
    ("[表情]", "", "", "", ""),
    ("今天天气真不错", "", "", "", ""),
    ("你觉得呢？", "", "", "", ""),
    ("在吗？", "", "", "", ""),
    ("好的谢谢老师", "", "", "", ""),
    ("昨天那部电影我看过了", "", "", "", ""),
    ("这个链接我打不开", "", "", "", ""),
    ("大家早上好", "", "", "", ""),
    ("明白了，稍后回复", "", "", "", ""),
)


def backfill_from_analysis_log(conn: sqlite3.Connection) -> int:
    """从 analysis_log 历史判定脱敏回填样本（幂等，source=backfill）。

    只回填库里已有的真实判定；分析日志的 group_name 常为空，此时无法替换
    正文里的群名——这是历史数据本身的限制，不会把原文原样带进 window_text
    之外的字段。
    """
    shadow.ensure_schema(conn)
    rows = conn.execute("SELECT * FROM analysis_log").fetchall()
    done = 0
    for row in rows:
        r = dict(row)
        key = str(r.get("message_key") or "")
        if not key:
            continue
        identity = None
        try:
            snap = r.get("identity_snapshot")
            if snap:
                identity = json.loads(snap)
        except Exception:  # noqa: BLE001
            pass
        sender = str(r.get("sender") or "")
        msg = Message(
            table=str(r.get("table_name") or "group"),
            msg_id=0,
            time=0,
            peer=str(r.get("peer") or ""),
            sender_uid=sender,
            sender_nick=sender,
            elem_type=1,
            text=str(r.get("content") or ""),
            raw=b"",
        )
        notices: list[dict] = []
        if int(r.get("is_notice") or 0):
            notices = [{
                "is_notice": True,
                "title": str(r.get("title") or ""),
                "note": str(r.get("note") or ""),
                "category": str(r.get("category") or "other"),
                "importance": str(r.get("importance") or "mid"),
                "due_at": r.get("due_at"),
            }]
        shadow.record_training(
            conn, key, msg, str(r.get("group_name") or ""), notices,
            None, identity, source="backfill")
        done += 1
    return done


def check_gate(conn: sqlite3.Connection, *, target: int = 500,
               min_class_ratio: float = 0.10) -> dict:
    """分类器上线门禁：只认真实样本，数量达标且正负比例合理才放行。

    合成样本（source=synthetic）永不计数——它只用于跑通训练管线，不能冒充
    真实判定把门禁"刷"过去。判定结果结构化返回，便于 CLI/GUI/训练脚本共用。

    Args:
        target: 真实样本数门槛，默认 500；小批验证时可临时调低（不放宽比例要求）。
        min_class_ratio: 正负样本各自占比下限，默认 0.10，防止一边倒。

    Returns:
        dict: passed / reasons / stats / target / min_class_ratio / real_positive /
              real_negative / class_ratio。
    """
    stats = shadow.training_stats(conn, gate_target=target)
    real = int(stats["real"])
    real_pos = int(stats["real_positive"])
    real_neg = real - real_pos
    ratio = (min(real_pos, real_neg) / real) if real else 0.0

    reasons: list[str] = []
    if real < target:
        reasons.append(f"真实样本不足：{real}/{target}")
    if real == 0:
        reasons.append("无任何真实样本（仅有合成或空库）")
    elif ratio < min_class_ratio:
        reasons.append(
            f"正负比例失衡：正 {real_pos} / 负 {real_neg}，"
            f"少数类占比 {ratio:.1%} < {min_class_ratio:.1%}")

    return {
        "passed": not reasons,
        "reasons": reasons,
        "stats": stats,
        "target": int(target),
        "min_class_ratio": float(min_class_ratio),
        "real_positive": real_pos,
        "real_negative": real_neg,
        "class_ratio": round(ratio, 4),
    }


def clear_synthetic(conn: sqlite3.Connection) -> int:
    """删除全部合成样本，返回删除条数。"""
    try:
        cur = conn.execute(
            "DELETE FROM ml_training_data WHERE source=?", (SYNTHETIC_SOURCE,))
        conn.commit()
        return int(cur.rowcount)
    except Exception:  # noqa: BLE001 —— 表不存在视为 0 条
        return 0


def generate_synthetic(conn: sqlite3.Connection, count: int = 500,
                       *, seed: int = 42, positive_ratio: float = 0.55) -> int:
    """生成脱敏格式的合成样本，固定 source=synthetic（可一键清除）。

    只用于验证训练管线与分流逻辑，不冒充真实样本、不计入上线门禁。
    sample_key 固定编号，重复运行为覆盖更新，不会产生重复样本。
    """
    shadow.ensure_schema(conn)
    rng = random.Random(seed)
    now = datetime.now(timezone.utc)
    expires = (now + timedelta(days=shadow.DEFAULT_RETENTION_DAYS)).isoformat()
    created = now.isoformat()
    platforms = ("qq", "wechat", "dingtalk")
    written = 0
    for i in range(max(0, int(count))):
        positive = rng.random() < positive_ratio
        text, title, category, time_expr, due = rng.choice(
            _POSITIVE_TEMPLATES if positive else _NEGATIVE_TEMPLATES)
        sender_no = rng.randint(1, 4)
        day = f"2026-11-{rng.randint(10, 25):02d}"
        clock = f"{rng.randint(8, 20):02d}:{rng.randint(0, 59):02d}"
        window = (f"群名/会话：<GROUP>\n"
                  f"[{day} {clock}][<PERSON_{sender_no}>] {text}")
        note = text[:120]
        if not positive:
            note = ""
        label = {
            "is_notice": bool(positive),
            "title": title,
            "note": note,
            "category": category if positive else "other",
            "importance": rng.choice(("high", "mid", "low")) if positive else "mid",
            "due_at": due or None,
            "time_expr": time_expr,
        }
        conn.execute(
            "INSERT INTO ml_training_data(sample_key, message_key, account, platform, "
            "group_redacted, window_text, time_expr, is_notice, title, category, "
            "importance, due_at, label_json, source, created_at, expires_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(sample_key) DO UPDATE SET window_text=excluded.window_text, "
            "label_json=excluded.label_json, is_notice=excluded.is_notice, "
            "title=excluded.title, category=excluded.category, "
            "importance=excluded.importance, due_at=excluded.due_at, "
            "time_expr=excluded.time_expr",
            (f"synthetic-{i:04d}", f"synthetic-msg-{i:04d}", "",
             rng.choice(platforms), "<GROUP>", window, time_expr,
             1 if positive else 0, title,
             category if positive else "other", label["importance"], due or None,
             json.dumps(label, ensure_ascii=False), SYNTHETIC_SOURCE,
             created, expires))
        written += 1
    conn.commit()
    return written
