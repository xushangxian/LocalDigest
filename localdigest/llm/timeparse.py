"""确定性中文时间解析：把「下周X一节课前 / 月底前 / 原定X现改Y」等复杂表达
算成绝对 ISO 时间，供小模型结果交叉校验与覆盖。

设计原则
--------
* 小模型（qwen2.5:7b）擅长「是不是通知、是什么事」，不擅长日期算术。
  因此本模块只做一件事：把原文里的时间串**确定性地**算成绝对时间。
* 纯规则、无状态、可单测；不 import 任何 LLM / fallback 代码，避免循环依赖。
* 输出 ``ParseResult`` 带 confidence，低置信由上层在 UI 标「需核对」。

与 fallback.py 的关系：fallback 仍保留它自己的保守解析（供模型返回空时兜底），
本模块是「扶正」后的主力解析器，由 pipeline 在模型返回后融合调用。
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta

# ---- 正则 ------------------------------------------------------------------
# 支持「5月14日」「5/14」「2-16」「5－14」（全角横线）四种绝对日期写法。
DATE_RE = re.compile(r"(\d{1,2})\s*[月/\-－]\s*(\d{1,2})\s*[日号]?")
# 「X号」单独出现（如「原定5号改为8号」「截止时间27日」里没有「月」）
DAY_ONLY_RE = re.compile(r"(?<!\d)(\d{1,2})\s*[日号](?!\s*\d)")
REL_DAY_RE = re.compile(
    r"今天|明天|后天|大后天|本周[一二三四五六日天]|下周[一二三四五六日天]|"
    r"下个月|下月|本月底|这个月底|月底|月末|"
    r"本周末|这周末|这个周末|周末|下周末")
MONTH_END_RE = re.compile(r"本月底|这个月底|月底|月末")
NEXT_MONTH_DAY_RE = re.compile(r"(下个月|下月)\s*(\d{1,2})\s*[日号]?")
_WEEK_RE = re.compile(r"(本|下)周([一二三四五六日天])")
TODAY_RE = re.compile(r"今天|今日")
TOMORROW_RE = re.compile(r"明天|明日")
AFTER_TOMORROW_RE = re.compile(r"后天")
DAY_AFTER_RE = re.compile(r"大后天")
# 相对时限：「下周X一节课前」「周一早上第一节课前」「周五下班前」
FIRST_CLASS_RE = re.compile(r"一节课前|第一节课前|第1节课前|上课前|早八前|一节课前")
END_OF_MONTH_HINT = ("月底前", "月底之前", "月末前", "本月底前")

_CN_DIGITS = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
              "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
TIME_RE = re.compile(
    r"(上午|早上|中午|下午|晚上|傍晚|早晨)?\s*"
    r"(\d{1,2}|[零一二两三四五六七八九十]{1,3})\s*[:：点时]\s*(\d{1,2}|半)?")
HALF_RE = re.compile(r"点半|半点")
# 改期语义：显式改期词 + 「原定X / 现改为Y」「原X → 现Y」结构
CHANGE_RE = re.compile(
    r"调整为|改为|改到|延期到|推迟到|提前到|变更到|改期|更正|"
    r"原定|原计划|现定|现改为|现调整到|时间改为|时间调整")
END_OF_DAY_WORDS = ("截止", "提交", "报名", "前交", "上交", "交到",
                    "交作业", "交报告", "交材料", "务必", "之前交", "前提交")


@dataclass
class ParseResult:
    due_at: str | None          # ISO "YYYY-MM-DDTHH:MM:SS"，无法解析为 None
    confidence: float           # 0.0~1.0
    matched_text: str           # 匹配到的时间原文串（溯源用）
    is_change: bool             # 是否含改期语义
    reason: str                 # 简述解析依据

    def as_dict(self) -> dict:
        return {
            "due_at": self.due_at,
            "confidence": round(self.confidence, 2),
            "matched_text": self.matched_text,
            "is_change": self.is_change,
            "reason": self.reason,
        }


def _cn_int(s: str | None) -> int | None:
    if not s:
        return None
    s = s.strip()
    if s.isdigit():
        return int(s)
    if s == "半":
        return 30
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


def _send_dt(when: datetime | None) -> datetime:
    return when or datetime.now()


def _weekday(ch: str) -> int | None:
    return "一二三四五六日".find(ch.replace("天", "日"))


def _iso(y: int, m: int, d: int, hh: int = 0, mm: int = 0, ss: int = 0) -> str:
    return f"{y:04d}-{m:02d}-{d:02d}T{hh:02d}:{mm:02d}:{ss:02d}"


def _month_range(year: int, month: int) -> tuple[int, int]:
    return calendar.monthrange(year, month)


def _resolve_date(text: str, send: datetime):
    """返回 (date|None, matched, conf, reason, is_change)。

    日期选取策略：
    * 含改期词 → 取**最后**一个日期（新时间），并记录 is_change；
    * 否则取第一个日期；
    * 相对表达（明天/下周X/月底）换算成绝对日期。
    """
    is_change = bool(CHANGE_RE.search(text))
    base = send.date()

    # 1) 下个月X号
    nm = NEXT_MONTH_DAY_RE.search(text)
    if nm:
        first = (base.replace(day=1) + timedelta(days=32)).replace(day=1)
        day = int(nm.group(2))
        if 1 <= day <= _month_range(first.year, first.month)[1]:
            d = first.replace(day=day)
            return d, nm.group(0), 0.88, "下个月X号", is_change
        return None, nm.group(0), 0.2, "下个月日期非法", is_change

    # 2) 相对日词
    rel_matches = list(REL_DAY_RE.finditer(text))
    if rel_matches:
        rel = rel_matches[-1] if is_change else rel_matches[0]
        word = rel.group(0)
        if word in ("本月底", "这个月底", "月底", "月末"):
            last = _month_range(base.year, base.month)[1]
            return base.replace(day=last), word, 0.62, "月底(月末最后一天)", is_change
        if word in ("下个月", "下月"):
            first = (base.replace(day=1) + timedelta(days=32)).replace(day=1)
            last = _month_range(first.year, first.month)[1]
            return first.replace(day=last), word, 0.55, "下月底", is_change
        if TODAY_RE.search(word):
            d = base
        elif DAY_AFTER_RE.search(word):
            d = base + timedelta(days=3)
        elif AFTER_TOMORROW_RE.search(word):
            d = base + timedelta(days=2)
        elif TOMORROW_RE.search(word):
            d = base + timedelta(days=1)
        elif "周末" in word:
            # 「本周末/这周末/周末」= 本周六（已过则下周六）；
            # 「下周末」= 下周六。发送日 2026-05-14(周四) → 本周末 2026-05-16(周六)。
            monday = base - timedelta(days=base.weekday())
            saturday_offset = 5  # 周一=0 → 周六=5
            base_sat = monday + timedelta(days=saturday_offset)
            if word == "下周末":
                d = base_sat + timedelta(days=7)
            elif base_sat <= base:  # 周六/周日发「本周末」→ 顺延到下周
                d = base_sat + timedelta(days=7)
            else:
                d = base_sat
        elif "周" in word:
            wm = _WEEK_RE.search(word)
            if not wm:
                return None, word, 0.2, "周表达无法解析", is_change
            target = _weekday(wm.group(2))
            if target is None or target < 0:
                return None, word, 0.2, "周几无法解析", is_change
            monday = base - timedelta(days=base.weekday())
            if wm.group(1) == "下":
                d = monday + timedelta(days=7 + target)
            else:  # 本周X：已过则视为下周X
                d = monday + timedelta(days=target)
                if d <= base:
                    d += timedelta(days=7)
        else:
            return None, word, 0.2, "相对日期未识别", is_change
        return d, word, 0.80, f"相对日期({word})", is_change

    # 3) 绝对日期 X月X日 / X/X
    matches = list(DATE_RE.finditer(text))
    if matches:
        m = matches[-1] if is_change else matches[0]
        month, day = int(m.group(1)), int(m.group(2))
        if not (1 <= month <= 12 and 1 <= day <= 31):
            return None, m.group(0), 0.2, "日期非法", is_change
        year = send.year
        try:
            cand = date(year, month, day)
        except ValueError:
            return None, m.group(0), 0.2, "日期不存在", is_change
        if (base - cand).days > 183:  # 早于发送日 6 个月以上 → 明年
            try:
                cand = date(year + 1, month, day)
            except ValueError:
                return None, m.group(0), 0.2, "跨年日期非法", is_change
        return cand, m.group(0), 0.95, "绝对日期", is_change

    # 4) 仅 X号/日
    #   - 改期上下文（「原定5号改为8号」）：取最后一个，置信 0.6；
    #   - 普通上下文（「截止时间27日」）：也解析，但置信降到 0.5 并标「需核对」。
    #     过去日期自动滚到下个月（例：9-28 说「27日」→ 10-27）。
    day_only = list(DAY_ONLY_RE.finditer(text))
    if day_only:
        m = day_only[-1] if is_change else day_only[0]
        day = int(m.group(1))
        if not (1 <= day <= 31):
            return None, m.group(0), 0.2, "日号非法", is_change
        for offset in (0, 1):
            yy = send.year + (send.month - 1 + offset) // 12
            mm = (send.month - 1 + offset) % 12 + 1
            if not (1 <= day <= _month_range(yy, mm)[1]):
                continue
            cand = date(yy, mm, day)
            # 非改期且日期已过去 → 取下个月
            if not is_change and cand < base and offset == 0:
                continue
            conf = 0.6 if is_change else 0.5
            return cand, m.group(0), conf, ("仅日号(改期)" if is_change else "仅日号(需核对)"), is_change
        return None, m.group(0), 0.2, "日号非法", is_change

    return None, "", 0.0, "未识别到日期", is_change


def _resolve_time(text: str, date_part: date, date_matched: str,
                  send: datetime):
    """返回 (hour, minute, matched, conf, reason)。"""
    # 第一节课前 → 早上 08:00 前（保守给 08:00）
    if FIRST_CLASS_RE.search(text):
        return 8, 0, FIRST_CLASS_RE.search(text).group(0), 0.55, "上课前(默认08:00)"

    matches = list(TIME_RE.finditer(text))
    if not matches:
        return None, None, "", 0.0, "无时刻"

    # 若日期原文里本身带了「X点」（如 6月5日9:00），优先取日期之后的时刻
    chosen = matches[0]
    dm = re.search(re.escape(date_matched), text)
    if dm:
        for m in matches:
            if m.start() >= dm.end():
                chosen = m
                break

    period = chosen.group(1) or ""
    hour = _cn_int(chosen.group(2))
    min_raw = chosen.group(3)
    minute = 30 if (min_raw in ("半",) or HALF_RE.search(chosen.group(0))) else (
        _cn_int(min_raw) if min_raw and min_raw not in ("半",) else 0)
    if hour is None or minute is None:
        return None, None, chosen.group(0), 0.2, "时刻数字非法"
    if period in ("下午", "晚上", "傍晚") and hour < 12:
        hour += 12
    if period == "中午" and hour < 11:
        hour += 12
    if period in ("上午", "早上", "早晨") and hour == 12:
        hour = 0
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None, None, chosen.group(0), 0.2, "时刻越界"
    return hour, minute, chosen.group(0), 0.95, "明确时刻"


def parse_time_expr(text: str, when: datetime | None = None) -> ParseResult:
    """把一段中文通知原文解析成结构化时间结果。

    参数
    ----
    text: 通知原文（含时间表达）。
    when: 消息发送时间；相对日期（今天/下周X）以此为基准。默认当前时间。

    返回
    ----
    ParseResult，``due_at`` 为 ISO 串或 None；``confidence`` 便于上层标「需核对」。
    """
    text = (text or "").strip()
    send = _send_dt(when)
    if not text:
        return ParseResult(None, 0.0, "", False, "空文本")

    d, date_matched, date_conf, date_reason, is_change = _resolve_date(text, send)
    if d is None:
        return ParseResult(None, min(date_conf, 0.3), date_matched,
                           is_change, date_reason)

    hh, mm, time_matched, time_conf, time_reason = _resolve_time(
        text, d, date_matched, send)

    if hh is None:
        # 无时刻：截止/提交类给 23:59:59，其余 00:00:00
        end_of_day = any(w in text for w in END_OF_DAY_WORDS) or bool(
            re.search(r"(月底|月末)(前|之前)?", text))
        if end_of_day:
            due = _iso(d.year, d.month, d.day, 23, 59, 59)
            reason = f"{date_reason} + 截止日终"
        else:
            due = _iso(d.year, d.month, d.day)
            reason = f"{date_reason} + 仅日期"
        conf = date_conf * 0.9
    else:
        due = _iso(d.year, d.month, d.day, hh, mm)
        reason = f"{date_reason} + {time_reason}"
        # 日期与时刻都明确才给高置信；任一模糊（相对日/上课前）则取较低者
        conf = min(date_conf, time_conf)

    matched = " ".join(x for x in (date_matched, time_matched) if x).strip()
    # 改期且取到最后日期时置信略降（新旧时间混排容易取错）
    if is_change and len(list(DATE_RE.finditer(text))) > 1:
        conf = min(conf, 0.8)
        reason += "；改期取最后日期"

    return ParseResult(due, max(0.0, min(conf, 1.0)), matched, is_change, reason)


def is_correction(text: str) -> bool:
    """是否含改期/更正语义（供 pipeline 判断是否走事件归并覆盖分支）。"""
    return bool(CHANGE_RE.search(text or ""))


__all__ = ["ParseResult", "parse_time_expr", "is_correction", "CHANGE_RE"]
