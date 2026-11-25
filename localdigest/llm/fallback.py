"""规则兜底：小模型没返回可用结果时，用保守规则识别「明显是通知」的消息。

只处理**同时**满足以下两点的消息：
1. 有明确/相对时间表达（X月X日、今天/明天/本周X、HH:MM）；
2. 有事项关键词（会议/培训/考试/作业/报名/截止/调整/地点…）。

目的是避免 `qwen2.5:7b` 这类小模型在复杂 prompt 下偶发返回 [] 或空串，
导致「改成 4月9日开会」这种显然的通知被漏掉。宁可偶尔多一条，也不漏。
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta

EVENT_WORDS = (
    "会议", "例会", "开会", "培训", "讲座", "考试", "测验", "活动", "作业",
    "报告", "论文", "材料", "提交", "报名", "缴费", "截止", "班会", "团建",
    "比赛", "志愿", "地点", "调整", "改为", "延期", "提前", "取消",
    "评教", "评优", "评奖", "测评", "登录", "领取", "安排",
)
ANNOUNCE_WORDS = ("通知", "公告", "请相互转告", "请各位", "请大家", "务必", "安排", "地点", "领取")
DATE_RE = re.compile(r"(\d{1,2})\s*[月/]\s*(\d{1,2})\s*[日号]?")
REL_RE = re.compile(r"今天|明天|后天|大后天|本周[一二三四五六日天]|下周[一二三四五六日天]|下个月")
_CN_DIGITS = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
              "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
TIME_RE = re.compile(
    r"(上午|早上|中午|下午|晚上|傍晚)?\s*"
    r"(\d{1,2}|[零一二两三四五六七八九十]{1,3})\s*[:：点时]\s*(\d{1,2})?")
CHANGE_RE = re.compile(r"调整为|改为|改到|延期到|推迟到|提前到|变更到")


# 接龙/响应用语：这些本身就是「不是通知」的典型，模型常把它们幻想成通知
# P0-9：补「明白了/收到啦/好的嘞」等常见应答口语；单字「好」「对」不再一票否决。
ACK_RE = re.compile(
    r"^(收到|收到啦|收到咯|好的?|好嘞|好哒|了解|知道了|明白|明白了|已阅|"
    r"ok|OK|Ok|谢谢|感谢|1|2|\+1|收到谢谢|收到收到)[!！。.~～\s]*$")

# 纯数字/纯符号/纯接龙序号——不含任何中日韩文字或拉丁字母时才算「纯接龙」。
_NON_TEXT_RE = re.compile(r"^[\d\+\-\*\.\,\!\?\!\~\?\s/\\|·、,，。!！?？~～:：;；()（）]+$")


def is_ack_only(text: str) -> bool:
    """纯应答/接龙消息（「1」「收到」「OK」等）。

    P0-9：取消旧实现 ``len<=2`` 一票否决——那会把「对」「嗯」「好」这类
    单字有效内容误杀。现在只有三类才判接龙：空串、纯数字/符号、ACK 正则命中。
    """
    t = " ".join((text or "").split())
    if not t:
        return True
    # 纯数字/符号且不含任何文字（含单字「1」「12」「+1」「...」）
    if not re.search(r"[\u4e00-\u9fffA-Za-z]", t) and _NON_TEXT_RE.match(t):
        return True
    return bool(ACK_RE.match(t))


def should_drop_short_result(text: str) -> bool:
    """P0-8：判定 LLM 已抽取结果的短原文是否应被"过短"规则丢弃。

    旧逻辑（pipeline.py 内联）白名单只有 5 个词，「周六开会」「周四培训」
    这类真实短通知被误杀。改为复用 EVENT_WORDS 全量事项词白名单：
    只要短文本命中任一事项词或有相对/绝对时间词，就保留抽取结果。

    注意：此函数只用于**后置**校验 LLM 抽取结果，不负责前置拦截；
    前置拦截接龙由 is_ack_only 承担，P2 会把过短过滤真正前移到规则层。
    """
    t = (text or "").strip()
    if not t:
        return True
    if len(t) > 4:
        return False
    # 命中任一事项词（会议/开会/培训/考试/报名/缴费/截止…）→ 真通知，保留
    if any(w in t for w in EVENT_WORDS):
        return False
    # 有明确时间表达（明天/周五/3点/9月1日）也可能是真通知，保留
    if DATE_RE.search(t) or REL_RE.search(t) or TIME_RE.search(t):
        return False
    return True


def key_sentences(text: str, limit: int = 500) -> str:
    """P0-15：从超长文本里截取含时间/事项词的关键句，供兜底规则判断。

    旧实现 ``len(text) > 500 → False`` 会把长通知（缴费/答辩等常超 500 字）
    整条漏掉。按句切分后只保留「有时间词或有事项词」的句子，拼到 limit 字以内；
    若无命中则退回原文前 limit 字（保持旧行为的部分可读性）。
    """
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    parts = re.split(r"(?<=[。！？!?；;\n])", text)
    picked: list[str] = []
    total = 0
    for p in parts:
        p = p.strip()
        if not p:
            continue
        useful = (DATE_RE.search(p) or REL_RE.search(p) or TIME_RE.search(p)
                  or any(w in p for w in EVENT_WORDS))
        if not useful:
            continue
        if total + len(p) > limit:
            break
        picked.append(p)
        total += len(p)
    return "".join(picked) if picked else text[:limit]


def looks_notifiable(text: str) -> bool:
    raw = (text or "").strip()
    if not raw:
        return False
    # P0-15：长通知不再直接丢弃，先取关键句再判断
    text = key_sentences(raw)
    if is_ack_only(raw):
        return False
    has_time = bool(DATE_RE.search(text) or REL_RE.search(text)
                    or re.search(r"\d{1,2}\s*[:：]\s*\d{2}", text))
    has_event = any(w in text for w in EVENT_WORDS)
    if has_time and has_event:
        return True
    # 没有时间、但有明确的通知/公告措辞与事项词 → 也是通知（占位 / 纯告知型）
    return has_event and any(w in text for w in ANNOUNCE_WORDS) and len(text) >= 12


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


def _title(text: str) -> str:
    """从原文提炼一个 ≤20 字标题：去掉寒暄、日期、时刻、改期词、地点词。"""
    body = re.sub(r"^[^：:]{0,12}[：:]", "", text.strip())  # 去掉「各位老师：」
    for c in re.split(r"[，,。；;\n]", body):
        if not any(w in c for w in EVENT_WORDS):
            continue
        t = DATE_RE.sub("", c)
        t = re.sub(r"(上午|早上|中午|下午|晚上|傍晚)?\s*\d{1,2}\s*[:：点时]\s*\d{0,2}",
                   "", t)
        t = re.split(r"调整为|改为|改到|延期到|推迟到|提前到|变更到|地点", t)[0]
        t = re.sub(r"^(原定于|定于|将于|关于)+", "", t).strip(" 的了，,。；;：:")
        if t:
            return t[:20]
    return body[:20] or text[:20]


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
