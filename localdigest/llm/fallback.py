"""规则兜底：小模型没返回可用结果时，用保守规则识别「明显是通知」的消息。

只处理**同时**满足以下两点的消息：
1. 有明确/相对时间表达（X月X日、今天/明天/本周X、HH:MM）；
2. 有事项关键词（会议/培训/考试/作业/报名/截止/调整/地点…）。

目的是避免 `qwen2.5:7b` 这类小模型在复杂 prompt 下偶发返回 [] 或空串，
导致「改成 4月9日开会」这种显然的通知被漏掉。宁可偶尔多一条，也不漏。

P2：判定规则已**迁移**到 :mod:`localdigest.llm.rules`（独立可开关规则层），
本模块 re-export 保持旧调用方兼容；这里只保留「LLM 空结果后的兜底提取」。
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta

# P2 re-export：规则判定与共享词表的唯一真身在 llm.rules，这里转发保持兼容。
from localdigest.llm.rules import (  # noqa: F401
    ACK_RE, ANNOUNCE_WORDS, CHANGE_RE, DATE_RE, EVENT_WORDS, REL_RE, TIME_RE,
    is_ack_only, key_sentences, looks_notifiable, should_drop_short_result,
)

_CN_DIGITS = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
              "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}


def _send_dt(when: datetime | None) -> datetime:
    return when or datetime.now()


def _pick_date(text: str, send: datetime) -> tuple[int, int, int] | None:
    """取生效日期：改期语义取最后一个日期，否则取第一个。"""
    matches = list(DATE_RE.finditer(text))
    if not matches:
        rel = REL_RE.search(text)
        if not rel:
            return None
        base = send.date()
        word = rel.group(0)
        delta = {"今天": 0, "明天": 1, "后天": 2, "大后天": 3}
        if word in delta:
            d = base + timedelta(days=delta[word])
        elif word.startswith("本周"):
            target = "一二三四五六日".index(word[-1].replace("天", "日"))
            d = base - timedelta(days=base.weekday()) + timedelta(days=target)
            if d <= base:
                d += timedelta(days=7)
        elif word.startswith("下周"):
            target = "一二三四五六日".index(word[-1].replace("天", "日"))
            d = base - timedelta(days=base.weekday()) + timedelta(days=7 + target)
        elif word == "下个月":
            d = (base.replace(day=1) + timedelta(days=32)).replace(day=1)
        else:
            return None
        return d.year, d.month, d.day

    m = matches[-1] if CHANGE_RE.search(text) else matches[0]
    month, day = int(m.group(1)), int(m.group(2))
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return None
    year = send.year
    try:
        cand = date(year, month, day)
    except ValueError:
        return None
    # 该月日早于发送日超过 6 个月 → 视为下一年
    if (send.date() - cand).days > 183:
        year += 1
    return year, month, day


def _cn_int(s: str) -> int | None:
    """把「三」「十一」「二十」这类中文数字转成整数（时间场景够用）。"""
    if not s:
        return None
    if s.isdigit():
        return int(s)
    if "十" in s:
        left, _, right = s.partition("十")
        tens = _CN_DIGITS.get(left, 1) if left else 1
        ones = _CN_DIGITS.get(right, 0) if right else 0
        return tens * 10 + ones
    value = 0
    for ch in s:
        if ch not in _CN_DIGITS:
            return None
        value = value * 10 + _CN_DIGITS[ch]
    return value


def _pick_time(text: str, date_match_end: int = 0) -> tuple[int, int] | None:
    """找时间；优先取日期之后的第一个时刻，其次全文第一个。"""
    matches = list(TIME_RE.finditer(text))
    if not matches:
        return None
    chosen = None
    for m in matches:
        if m.start() >= date_match_end:
            chosen = m
            break
    chosen = chosen or matches[0]
    period = chosen.group(1) or ""
    hour = _cn_int(chosen.group(2))
    minute = _cn_int(chosen.group(3) or "0")
    if hour is None or minute is None:
        return None
    if period in ("下午", "晚上", "傍晚") and hour < 12:
        hour += 12
    if period == "中午" and hour < 11:
        hour += 12
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return hour, minute


# 规则兜底标题：寒暄句里「提前」恰好也在 EVENT_WORDS，旧实现按原句顺序取
# 第一个命中词的子句，于是「提前预祝各位同学节日快乐」「要求提前离校」被当成
# 事项标题。这里改为按「真实事项词」打分选句，并显式排除寒暄套话。
_GREETING_RE = re.compile(r"预祝|祝您|祝各位|节日快乐|阖家团圆|新年快乐|大家好")
_TITLE_LEAD_RE = re.compile(r"^(?:请|要求|务必|现将|特此|通知|提前|老师们|同学们|各位|大家)+")
_TITLE_STRONG = ("会议", "例会", "开会", "培训", "讲座", "考试", "测验", "作业",
                 "报告", "论文", "材料", "提交", "报名", "缴费", "截止", "班会",
                 "团建", "比赛", "志愿", "评教", "评优", "测评", "领取", "审批",
                 "请假", "答辩", "活动", "提醒", "注意事项", "安全")
_TITLE_WEAK = ("安排", "登录", "调整", "改为", "延期", "取消", "地点")


def _title(text: str) -> str:
    """从原文提炼一个 ≤20 字标题：按事项词打分，跳过寒暄与纯修饰句。"""
    body = re.sub(r"^[^：:]{0,12}[：:]", "", text.strip())  # 去掉「各位老师：」
    clauses = [c.strip() for c in re.split(r"[，,。；;\n]", body) if c.strip()]

    def _score(c: str) -> int:
        if _GREETING_RE.search(c):
            return -100
        strong = sum(1 for w in _TITLE_STRONG if w in c)
        weak = sum(1 for w in _TITLE_WEAK if w in c)
        return strong * 2 + weak

    best = ""
    best_score = 0
    for c in clauses:
        s = _score(c)
        if s > best_score:
            best, best_score = c, s
    if not best:
        # 没有真实事项词时退回旧的「任意事件词」策略，至少不比原实现差。
        best = next((c for c in clauses if any(w in c for w in EVENT_WORDS)), body)

    t = DATE_RE.sub("", best)
    t = re.sub(r"(上午|早上|中午|下午|晚上|傍晚)?\s*\d{1,2}\s*[:：点时]\s*\d{0,2}",
               "", t)
    t = re.split(r"调整为|改为|改到|延期到|推迟到|提前到|变更到|地点", t)[0]
    t = re.sub(r"^(原定于|定于|将于|关于)+", "", t)
    t = _TITLE_LEAD_RE.sub("", t).strip(" 的了，,。；;：:")
    return t[:20] or body[:20] or text[:20]


_RECRUIT_LEAD_RE = re.compile(r"^(?:现|正在)?(?:招募|报名)+")
_RECRUIT_CLAUSE_RE = re.compile(
    r"(?:现|正在)?(?:招募|招新|征集)([^，,。；;\n]{4,60})")
_TITLE_DATE_RE = re.compile(
    r"^\d{1,2}\s*月\s*\d{1,2}\s*[日号](?:（[^）]*）)?\s*")


def _clean_recruit_body(text: str) -> str:
    s = str(text or "").strip()
    s = re.sub(r"^\d+\s*[.、．)）]\s*", "", s)
    s = _TITLE_DATE_RE.sub("", s)
    s = re.sub(r"^(上午|早上|中午|下午|晚上|傍晚)?\s*"
               r"\d{1,2}\s*[:：点时]\s*\d{0,2}\s*分?", "", s)
    s = re.sub(r"^(?:各位)?同学(?:们)?", "", s)
    s = re.sub(r"^\d+名(?:同学|志愿者)?(?:作为)?", "", s)
    return s.strip(" 的了，,。；;：:")


def extract_event_title(text: str) -> str:
    """给标题质量闸门用的确定性标题：保留活动主体，不用泛化动词开头。

    招募类原文若被规则抽成「现招募<活动名>」，去掉动词前缀再补回「招募」
    后缀，得到「<活动名>招募」；其他通知沿用 _title 的打分逻辑。
    """
    raw = str(text or "")
    # 招募类先按「招募<活动主体>」整段取，避免后文「报名截止/报名链接」抢走标题。
    for m in _RECRUIT_CLAUSE_RE.finditer(raw):
        core = _clean_recruit_body(m.group(1))
        if 4 <= len(core) <= 30:
            return (core if core.endswith(("招募", "报名")) else core + "招募")[:20]

    base = _title(raw)
    core = _RECRUIT_LEAD_RE.sub("", base).strip(" 的了，,。；;：:")
    if (core and any(w in raw for w in ("招募", "报名"))
            and not core.endswith(("招募", "报名"))):
        return (core + "招募")[:20]
    return core or base


def _category(text: str) -> str:
    if "考试" in text or "测验" in text:
        return "exam"
    if any(w in text for w in ("作业", "报告", "论文", "材料")):
        return "homework"
    if any(w in text for w in ("培训", "活动", "讲座", "比赛", "志愿", "班会", "团建")):
        return "activity"
    return "other"


def rule_based_notice(text: str, when: datetime | None = None,
                      my_names: tuple[str, ...] | None = None) -> list[dict]:
    """保守规则兜底；不像通知返回 []。

    P0-15：
      - 超长通知先取关键句（见 key_sentences）再解析；
      - 多条日期时取离发送日最近的一个并标低置信（time_confidence=0.5），
        提示上层「日期可能有歧义需核对」；
      - ``my_names`` 为我的身份别名：原文明确 @/点名我时，通知门槛放宽
        （有点名 + 事项词即可，不强求时间词）。
    """
    text = (text or "").strip()
    raw = text
    text = key_sentences(text)
    # 点名本人判断：@ 或直接出现我的名字 → 视为与我有关的通知候选
    mentioned_me = False
    for n in (my_names or ()):
        n = str(n).strip()
        if n and n in raw:
            mentioned_me = True
            break
    if not looks_notifiable(text) and not (mentioned_me and any(w in text for w in EVENT_WORDS)):
        return []
    send = _send_dt(when)
    picked = _pick_date(text, send)
    dm = list(DATE_RE.finditer(text))
    time_start = dm[-1].end() if (dm and CHANGE_RE.search(text)) else (dm[0].end() if dm else 0)
    hm = _pick_time(text, time_start)

    cancelled = ("取消" in text and not re.search(
        r"改为|调整为|改到|延期到|推迟到|提前到", text))
    due = None
    if picked and not cancelled:
        y, m, d = picked
        if hm:
            due = f"{y:04d}-{m:02d}-{d:02d}T{hm[0]:02d}:{hm[1]:02d}:00"
        else:
            # 只给日期：截止/提交类 23:59:59，其余 00:00:00
            end_of_day = any(w in text for w in (
                "截止", "提交", "报名", "前交", "上交", "交到",
                "交作业", "交报告", "交材料"))
            tail = f"{y:04d}-{m:02d}-{d:02d}T"
            due = tail + ("23:59:59" if end_of_day else "00:00:00")

    cat = _category(text)
    imp = "mid" if due else "low"
    if due:
        try:
            due_dt = datetime.fromisoformat(due)
            if timedelta(0) <= due_dt - send <= timedelta(hours=24):
                imp = "high"
        except ValueError:
            pass

    note = re.sub(r"\s+", " ", text).strip()[:300]
    if cancelled:
        note = "已取消；" + note
    # P0-15：多日期（≥2 个不同的月日）且非改期 → 日期有歧义，标低置信供上层核对。
    distinct_dates = {(int(m.group(1)), int(m.group(2))) for m in dm}
    ambiguous = len(distinct_dates) >= 2 and not CHANGE_RE.search(text)
    result = [{
        "category": cat,
        "importance": imp,
        "title": _title(text),
        "due_at": due,
        "note": note,
    }]
    if ambiguous:
        result[0]["time_confidence"] = 0.5
        result[0]["time_reason"] = "原文含多个日期且无改期词，规则取其一，需人工核对"
    return result
