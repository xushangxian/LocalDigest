"""一条消息含多个「事项 + 各自截止日期」时的确定性拆分。

典型输入（用户在群里发的清单式消息）：:

    事项一：提交实习报告，截止11月23日
    事项二：完成网上评教，截止11月27日
    事项三：核对档案，截止12月2日

小模型常被 prompt 里「只输出一个对象」带偏，把三条压成一条、只留一个日期，
导致日历只能在某一天显示。本模块在 LLM 结果不足时用纯规则把这类**结构化清单**
拆成多条，每条带自己的 time_expr / due_at，交给既有的 fuse_rule_time + 写库链路。

保守原则（不误伤单条消息）：
- 必须至少识别出 **2 个** 独立「事项 + 截止日期」段才启用；
- 每段必须有明确的日期表达（X月X日/X月X号/X-X/周X/今天明天等）；
- 只处理清单式文本（分行、或「事项一/二/三」「1./2./3.」等序号），
  普通单事项通知一律返回 []，由调用方保持原结果。
"""
from __future__ import annotations

import re
from datetime import datetime

from localdigest.llm.timeparse import parse_time_expr

# 一行里的序号前缀：「事项一：」「1.」「（2）」「二、」等
_ORDINAL_RE = re.compile(
    r"^\s*(?:事项\s*)?[（(]?([一二三四五六七八九十\d]+)[)）、.．:：]\s*")
# 分隔事项与日期的词
_DUE_MARK_RE = re.compile(r"(?:截止|截至|deadline|之前|前|于)\s*")
# 常见事项动词（用于确认这一段确实是「要做的事」而非纯日期罗列）
_ACTION_RE = re.compile(
    r"提交|上交|完成|核对|填写|填报|报名|缴费|参加|领取|评教|考试|测验|"
    r"报告|作业|论文|材料|档案|申请|确认|预约|返还|签署")


def _clean_title(seg: str) -> str:
    """从一段里提炼事项标题（去掉序号、日期、截止词）。"""
    seg = _ORDINAL_RE.sub("", seg.strip())
    # 截到第一个日期/截止标记之前
    cut = len(seg)
    for m in list(_DUE_MARK_RE.finditer(seg)) + list(re.finditer(
            r"\d{1,2}\s*[月/\-]\s*\d{1,2}|今天|明天|后天|本周[一二三四五六日天]|下周[一二三四五六日天]", seg)):
        cut = min(cut, m.start())
    title = seg[:cut].strip(" ，,。；;：:、")
    return title[:20]


def _split_lines(text: str) -> list[str]:
    """按换行切；若没有换行，则按「序号+事项」连写的边界切。"""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    if len(lines) >= 2:
        return lines
    # 单行连写：在每个序号前缀处断开。序号前需是行首/空白/标点（避免拆到
    # 「11月23日」这类数字中间的「.」）。
    inline = re.compile(
        r"(?:(?<=^)|(?<=[\s，,；;]))(?:事项\s*)?[（(]?([一二三四五六七八九十\d]+)[)）、.．:：]\s*")
    parts = list(inline.finditer(text or ""))
    if len(parts) >= 2:
        out = []
        if parts[0].start() > 0:
            out.append(text[:parts[0].start()].strip())
        for i, m in enumerate(parts):
            end = parts[i + 1].start() if i + 1 < len(parts) else len(text)
            out.append(text[m.start():end].strip())
        return [p for p in out if p]
    return lines


def split_multi_items(text: str, when: datetime | None = None) -> list[dict]:
    """返回拆分出的多条通知 dict（含 time_expr/due_at）；不足 2 段返回 []。

    每条 dict 的字段与 LLM item 一致，可直接进 fuse_rule_time / notice_to_todo_ops。
    """
    segments = _split_lines(text or "")
    if len(segments) < 2:
        return []

    items: list[dict] = []
    for seg in segments:
        title = _clean_title(seg)
        if not title or not _ACTION_RE.search(seg):
            continue
        # 抽日期候选：优先「截止/截至/于」后面的片段，其次整段里的第一个日期
        expr = ""
        dm = _DUE_MARK_RE.search(seg)
        if dm:
            tail = seg[dm.end():]
            m = re.search(r"\d{1,2}\s*[月/\-]\s*\d{1,2}\s*[日号]?|"
                          r"今天|明天|后天|本周[一二三四五六日天]|下周[一二三四五六日天]", tail)
            if m:
                expr = m.group(0)
        if not expr:
            m = re.search(r"\d{1,2}\s*[月/\-]\s*\d{1,2}\s*[日号]?|"
                          r"今天|明天|后天|本周[一二三四五六日天]|下周[一二三四五六日天]", seg)
            if m:
                expr = m.group(0)
        if not expr:
            continue
        parsed = parse_time_expr(expr, when)
        if not parsed.due_at:
            continue
        # 截止类：确保是当天 23:59:59（parse_time_expr 对纯 X月X日给 00:00:00）
        due = parsed.due_at
        if "截止" in seg or "截至" in seg:
            due = due[:10] + "T23:59:59"
        items.append({
            "is_notice": True,
            "category": "homework" if any(w in seg for w in ("作业", "报告", "论文", "材料", "实习")) else "other",
            "importance": "mid",
            "title": title,
            "time_expr": parsed.matched_text or expr,
            "due_at": due,
            "is_correction": False,
            "note": seg[:200],
        })

    # 至少 2 段都解析出独立事项+日期才认，避免误伤单条消息
    distinct_days = {it["due_at"][:10] for it in items}
    if len(items) < 2 or len(distinct_days) < 2:
        return []
    return items
