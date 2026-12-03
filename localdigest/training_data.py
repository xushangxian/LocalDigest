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
    # rule_dropped 是规则层丢弃的审计行，不是模型判定样本；
    # 排除它，避免门禁分母虚高和负样本重复计数（旧库 NULL result 仍要回填）。
    rows = conn.execute(
        "SELECT * FROM analysis_log "
        "WHERE (result IS NULL OR result != 'rule_dropped')").fetchall()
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


# 只有这些来源算"真实判定样本"：它们经过 LLM/人工确认，是全链漏判风险的最低线。
# rule 是规则层批量落的廉价负例（刷屏闲聊），synthetic 是合成样本——两者都
# 不进门禁分母，否则会把分母撑爆、掩盖正样本不足这个真问题。
JUDGED_SOURCES = ("llm", "backfill", "feedback")
CHEAP_NEGATIVE_SOURCES = ("rule",)


def check_gate(conn: sqlite3.Connection, *, target: int = 500,
               min_positive: int = 50) -> dict:
    """分类器上线门禁：只认真实判定样本，数量达标且正样本够多才放行。

    口径（三条独立，互不淹没）：
    - 判定样本 = source ∈ {llm, backfill, feedback}，数量门槛 ``target``；
    - 正样本 = 判定样本里 is_notice=1，绝对数门槛 ``min_positive``；
    - 规则廉价负例（rule）与合成样本（synthetic）**单独列示，不计入门禁**。

    只设正样本绝对数门槛、不设"正负比例"：通知检测天然极端不平衡，
    硬套 10% 比例会被规则层批量负例带偏，反而放不过真正合格的数据集。

    Args:
        target: 判定样本数门槛，默认 500；小批验证时可临时调低。
        min_positive: 正样本绝对数门槛，默认 50；小批验证时可临时调低。

    Returns:
        dict: passed / reasons / stats / target / min_positive / judged /
              judged_positive / judged_negative / rule_negative / synthetic。
    """
    stats = shadow.training_stats(conn, gate_target=target)
    by_source = dict(stats.get("by_source") or {})
    judged = sum(int(by_source.get(s, 0)) for s in JUDGED_SOURCES)
    rule_negative = sum(int(by_source.get(s, 0)) for s in CHEAP_NEGATIVE_SOURCES)
    synthetic = int(by_source.get("synthetic", 0))

    # training_stats 的 real_positive 是非合成来源里 is_notice=1 的总数；
    # rule 样本恒为 is_notice=0，所以它正好等于判定样本里的正样本数。
    judged_positive = int(stats["real_positive"])
    judged_negative = max(0, judged - judged_positive)

    reasons: list[str] = []
    if judged == 0:
        reasons.append("无任何真实判定样本（仅有规则负例/合成样本或空库）")
    else:
        if judged < target:
            reasons.append(f"判定样本不足：{judged}/{target}")
        if judged_positive < min_positive:
            reasons.append(f"正样本不足：{judged_positive}/{min_positive}")

    return {
        "passed": not reasons,
        "reasons": reasons,
        "stats": stats,
        "target": int(target),
        "min_positive": int(min_positive),
        "judged": judged,
        "judged_positive": judged_positive,
        "judged_negative": judged_negative,
        "rule_negative": rule_negative,
        "synthetic": synthetic,
    }


def redact_existing(conn: sqlite3.Connection) -> dict:
    """对已落库样本补做通用身份标识脱敏（wxid/手机号/@真实姓名）。

    redact() 早期版本只脱敏群名与已知人名，漏了正文里自带的 wxid、手机号、
    @昵称。本函数只跑正则标识脱敏（幂等），不动时间串/业务词，也不改标签字段
    is_notice/source。返回各字段被改写的行数。
    """
    from . import shadow  # 局部导入避免与 shadow 模块的循环依赖

    counts = {"window_text": 0, "title": 0, "label_json": 0}
    fields = list(counts)
    try:
        rows = conn.execute(
            "SELECT id, " + ", ".join(fields) + " FROM ml_training_data").fetchall()
    except Exception:  # noqa: BLE001 —— 表不存在
        return counts
    for row in rows:
        rid = row["id"] if hasattr(row, "keys") else row[0]
        updates: dict[str, str] = {}
        for i, field in enumerate(fields, start=1):
            val = row[field] if hasattr(row, "keys") else row[i]
            if not val:
                continue
            cleaned = shadow.redact_identifiers(str(val))
            if cleaned != str(val):
                updates[field] = cleaned
        if updates:
            sets = ", ".join(f"{k}=?" for k in updates)
            conn.execute(f"UPDATE ml_training_data SET {sets} WHERE id=?",
                         (*updates.values(), rid))
            for k in updates:
                counts[k] += 1
    conn.commit()
    return counts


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
