"""事件簇：把「通知 → 补充 → 更正」这类连续消息合成一次判定。

背景（2026-11-21 发现的真实 bug）：
  群「测试毕设」19:05 连发三条：
    ① 下周有个教学研讨会
    ② 补充：研讨会 11月25日14:00，学院会议室
    ③ 再更正，地点改到海洋楼B305，时间不变
  逐条判定时被拆成三个待办。它们其实是同一事件的三次增量描述。

本模块提供两层能力：
  1. group_messages()  —— 确定性规则把消息聚成「事件簇」（可解释、可回退）；
  2. judge_cluster()   —— 把整簇一次性喂给 LLM，用专门提示词合并成一条
                          （时间/地点取最新、标题取主事件）。

设计约束：
- 纯函数为主，不持有全局状态，便于测试；
- 分簇只依据「同会话 + 时间邻近 + 延续词链」，不做语义猜测；
- 判定失败时调用方回退到逐条路径（不丢消息）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from localdigest.core.parsers.messages import Message

# 默认分簇时间窗口（秒）：同一会话内，相邻消息间隔不超过此值才可能同簇。
DEFAULT_WINDOW_SECONDS = 300  # 5 分钟

# 延续词：命中则「依附」到前一条消息所在簇（补充/更正上文）。
# 注意「补充」「更正」单独成句也算；开头出现即可。
_CONTINUATION_RE = re.compile(
    r"^\s*(补充|再补充|另外|还有|对了|更正|再更正|修改|改一下|"
    r"改到|改为|调整到|时间不变|地点不变|同上|同上一条|接上条|PS|ps)"
)
# 修正/改期信号（用于给合并结果打 is_correction，触发写库归并）
_CORRECTION_RE = re.compile(r"更正|改为|改到|调整到|改期|延期|推迟|提前|时间不变|地点不变|原定")

# P0-11：共享事项词/时间词/链接之一。规则 b（短时间 + 双方短文本）并簇前必须
# 校验两条消息至少共享一个有意义的信号，避免「周五开会」+「交电费」这类
# 60 秒内的独立短消息被误并成一簇、第二条被代表消息吞掉。
_URL_RE = re.compile(r"https?://|www\.|bit\.ly/|t\.cn/", re.I)
# 事项词复用规则层的事件词表；这里只取数字/日期/时刻与常见事项后缀做粗提取，
# 不 import fallback 以免形成 llm 内部循环依赖（fallback 不引用 cluster，其实安全，
# 但保持 cluster 自含更利于单测）。
_TOPIC_WORDS = (
    "会议", "开会", "培训", "讲座", "考试", "作业", "报名", "缴费", "截止",
    "活动", "比赛", "答辩", "班会", "团建", "论文", "报告", "材料", "提交",
    "选举", "评教", "志愿", "面试", "体检", "请假", "值日", "值周",
)


def _signals(text: str) -> set[str]:
    """从文本抽取可共享的信号集合：事项词 / 日期 / 时刻 / 链接 / 事件编号。"""
    t = (text or "").strip()
    out: set[str] = set()
    for w in _TOPIC_WORDS:
        if w in t:
            out.add("w:" + w)
    for m in re.finditer(r"\d{1,2}\s*[月/.\-]\s*\d{1,2}|\d{1,2}\s*[日号]", t):
        out.add("d:" + m.group(0).replace(" ", ""))
    for m in re.finditer(r"\d{1,2}\s*[:：点时]\s*\d{0,2}", t):
        out.add("t:" + m.group(0).replace(" ", ""))
    for m in _URL_RE.finditer(t):
        out.add("u:" + m.group(0).lower())
    # 「周X / 下周X / 今天明天」等相对时间词
    for m in re.finditer(r"(本周|下周|周|星期)[一二三四五六日天]|今天|明天|后天|大后天", t):
        out.add("r:" + m.group(0))
    return out


def _share_signal(a: str, b: str) -> bool:
    """两条消息是否共享至少一个事项词/时间词/链接（P0-11 并簇约束）。"""
    sa, sb = _signals(a), _signals(b)
    if not sa or not sb:
        return False
    return bool(sa & sb)


@dataclass
class MessageCluster:
    """一组属于同一事件的消息（按时间正序）。"""

    messages: list[Message] = field(default_factory=list)
    peer: str = ""

    @property
    def primary(self) -> Message:
        """簇首消息：作为落库时的「代表消息」。"""
        return self.messages[0]

    @property
    def span(self) -> int:
        """簇的时间跨度（秒）。"""
        if len(self.messages) < 2:
            return 0
        return self.messages[-1].time - self.messages[0].time

    def __len__(self) -> int:
        return len(self.messages)


def _text_of(msg: Message) -> str:
    return (msg.text or "").strip()


def is_continuation(msg: Message) -> bool:
    """这条消息是否是「补充/更正上一条」的延续语。"""
    return bool(_CONTINUATION_RE.match(_text_of(msg)))


def has_correction(messages: list[Message]) -> bool:
    """簇内是否出现修正/改期信号。"""
    return any(_CORRECTION_RE.search(_text_of(m)) for m in messages)


def group_messages(messages: list[Message],
                   window: int = DEFAULT_WINDOW_SECONDS) -> list[MessageCluster]:
    """把消息按「同会话 + 时间邻近 + 延续词链」聚成事件簇。

    规则（保守，宁可少合不可错合）：
    - 只有同一会话（peer 相同）才可能同簇；
    - 相邻两条间隔 <= window 秒才可能同簇；
    - 满足以下任一条件才真正合并：
        a) 后一条命中延续词（补充/更正/改到...），明确依附上文；
        b) 两条都在 60 秒内、都是短文本，且**共享事项词/时间词/链接之一**。
           P0-11：仅凭「时间近 + 都短」会把「周五开会」+「交电费」这类
           独立事项误并成一簇，第二条随后被代表消息吞掉 —— 必须加共享信号约束。
      否则即使时间接近也保持独立，避免把无关通知错误合并。

    返回按首条消息时间正序排列的簇列表。
    """
    ordered = sorted(messages, key=lambda m: (m.time, m.msg_id))
    clusters: list[MessageCluster] = []

    for msg in ordered:
        placed = False
        # 只尝试并入最近的一个簇（且必须同会话）
        if clusters:
            last = clusters[-1]
            tail = last.messages[-1]
            same_peer = (msg.peer == last.peer == tail.peer)
            near = (msg.time - tail.time) <= window
            if same_peer and near:
                # 规则 a：明确的延续词 → 一定并入
                if is_continuation(msg):
                    last.messages.append(msg)
                    placed = True
                # 规则 b：极短时间内（<=60s）的多条短文本 → 可能是同一事件碎片。
                # P0-11：额外要求共享事项词/时间词/链接，防止独立事项被误并吞掉。
                elif (msg.time - tail.time) <= 60 and len(_text_of(msg)) <= 60 \
                        and len(_text_of(tail)) <= 60 \
                        and _share_signal(_text_of(msg), _text_of(tail)):
                    last.messages.append(msg)
                    placed = True
        if not placed:
            clusters.append(MessageCluster(messages=[msg], peer=msg.peer))

    return clusters


# ---------------------------------------------------------------- 合并提示词

MERGE_PROMPT = """你是通知识别助手。下面给出的是**同一会话里时间相近的一组连续消息**，
它们可能是对同一件事的「通知 → 补充 → 更正」，也可能是几件独立的事。

群名/会话：{group_name}
消息组（方括号为发送时间，按时间正序）：
{context}

【你的任务】
1. 通读整组消息，判断哪些消息在描述同一件事（尤其是出现「补充/更正/改到/时间不变/
   地点不变」等延续语时，一定是在更新上文那件事）。
2. 同一件事 → **只输出一条**通知：标题取最初那条主事件的标题；时间、地点、要求取
   **整组里最新/最完整**的说法（后面的更正覆盖前面的）。
3. 确实是不同事项 → 各输出一条，不要强行合并。
4. 整组都不是通知 → 输出 []。

【判定标准】
是通知：包含具体事项（会议/课程/讲座/培训/考试/作业/缴费/活动等）且有明确时间或行动要求。
不是通知：纯闲聊、表情、接龙、无时效公告、意见建议等。

【category 英文值】homework / exam / activity / other
【importance】high：明确截止且 24h 内或考试缴费等；mid：有截止但较远；low：仅告知。

【时间字段】
- time_expr：从原文**原样摘录**表示时间的片段，不要改写推算；无则 null。
- due_at：ISO 日期 YYYY-MM-DDTHH:MM:SS 仅作参考，程序会以 time_expr 精确解析为准。
- is_correction：这件事在本组里是否被补充/更正过 → true，否则 false。

【输出要求】
只输出 JSON 数组，不要 markdown、不要解释。元素是：
{{"is_notice": true, "category": "activity", "importance": "mid", "title": "简短标题", "time_expr": "11月25日14:00", "due_at": "2026-11-25T14:00:00", "is_correction": true, "note": "时间；地点；要求（取最新）"}}
title 不超过 20 字；note 用「；」分隔要点。"""


def build_cluster_context(messages: list[Message]) -> str:
    """把簇内消息拼成提示词上下文（时间正序）。"""
    from localdigest.llm.prompts import _row

    rows = []
    for m in messages:
        d = {
            "sender_name": m.sender_nick or m.sender_uid or "?",
            "content": m.text or "[非文本]",
            "time": _fmt_msg_time(m),
        }
        rows.append(_row(d))
    return "\n".join(rows)


def _fmt_msg_time(msg: Message) -> str:
    try:
        from datetime import datetime
        return datetime.fromtimestamp(msg.time).strftime("%Y-%m-%d %H:%M")
    except Exception:  # noqa: BLE001
        return str(msg.time)


def judge_cluster(backend, messages: list[Message], group_name: str,
                  history_titles: list[str] | None = None,
                  my_identity: dict | None = None):
    """对一簇消息做一次合并判定，返回通知数组（dict 列表）。

    复用 pipeline 的 extract_json_array / 时间融合，保证输出格式与逐条路径一致。
    ``history_titles`` 为改期消息从 notice_events 查到的既有事项标题，
    注入提示词让模型沿用原标题，确保写库层 event_key 能命中。
    """
    from localdigest.llm.pipeline import extract_json_array, fuse_rule_time
    from localdigest.llm.prompts import (append_identity_block, identity_summary,
                                         render_prompt)

    if len(messages) == 1:
        # 单条簇没必要走合并提示词，交给调用方走逐条路径
        return None

    context = build_cluster_context(messages)
    if history_titles:
        hist = "\n".join(f"- {t}" for t in history_titles[:5])
        context += ("\n【本群已有事项标题（本簇若为改期/更正，请沿用被改那条标题，不要另起新标题）】\n"
                    + hist)
    prompt = render_prompt(
        MERGE_PROMPT,
        group_name=group_name,
        context=context,
    )
    identity_text = identity_summary(my_identity)
    if identity_text:
        prompt = append_identity_block(prompt, identity_text)
    raw = backend.complete(prompt)
    items = extract_json_array(raw)
    if identity_text:
        for it in items:
            it["identity_snapshot"] = identity_text

    # 只有一条且簇内有修正信号 → 强制 is_correction，确保写库走归并
    corrected = has_correction(messages)
    if len(items) == 1 and corrected:
        items[0]["is_correction"] = True

    # 时间融合：用确定性解析器校验 due_at（与逐条路径一致）
    if items:
        try:
            when_dt = __import__("datetime").datetime.fromtimestamp(messages[-1].time)
            items = fuse_rule_time(items, " ".join((m.text or "") for m in messages), when_dt)
        except Exception:  # noqa: BLE001
            pass
    return items
