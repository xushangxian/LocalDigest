"""独立规则层（P2）：前置、可逐条开关、可观测。

设计原则
- **迁移非复制**：接龙/纯符号/过短/时间+事项词等判定从 ``fallback.py``
  移到这里；``fallback.py`` 改为 re-export shim，避免两处定义漂移。
- **总开关可关**：``settings.rules.enabled=False`` 时 :func:`evaluate`
  永不 drop，判定链回到 P0 行为（pipeline 内仍保留 is_ack_only 门作对照基线）。
- **只做前置丢弃决策**：不负责抽取待办；LLM 空结果后的兜底提取仍在 fallback。

被丢弃的消息由调用方记 ``record_rule_drop()`` 到 pipeline_metrics.rule_drops。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# ---------------------------------------------------------------- 共享词表/正则
# 这些原先在 fallback.py；迁移至此，fallback 从本模块 re-export。

EVENT_WORDS = (
    "会议", "例会", "开会", "培训", "讲座", "考试", "测验", "活动", "作业",
    "报告", "论文", "材料", "提交", "报名", "缴费", "截止", "班会", "团建",
    "比赛", "志愿", "地点", "调整", "改为", "延期", "提前", "取消",
    "评教", "评优", "评奖", "测评", "登录", "领取", "安排",
)
ANNOUNCE_WORDS = ("通知", "公告", "请相互转告", "请各位", "请大家", "务必", "安排", "地点", "领取")
DATE_RE = re.compile(r"(\d{1,2})\s*[月/]\s*(\d{1,2})\s*[日号]?")
REL_RE = re.compile(r"今天|明天|后天|大后天|本周[一二三四五六日天]|下周[一二三四五六日天]|下个月")
TIME_RE = re.compile(
    r"(上午|早上|中午|下午|晚上|傍晚)?\s*"
    r"(\d{1,2}|[零一二两三四五六七八九十]{1,3})\s*[:：点时]\s*(\d{1,2})?")
CHANGE_RE = re.compile(r"调整为|改为|改到|延期到|推迟到|提前到|变更到")

ACK_RE = re.compile(
    r"^(收到|收到啦|收到咯|好的?|好嘞|好哒|了解|知道了|明白|明白了|已阅|"
    r"ok|OK|Ok|谢谢|感谢|1|2|\+1|收到谢谢|收到收到)[!！。.~～\s]*$")
_NON_TEXT_RE = re.compile(r"^[\d\+\-\*\.\,\!\?\!\~\?\s/\\|·、,，。!！?？~～:：;；()（）]+$")

# P2 新增：纯链接、纯表情——LLM 常把这类消息幻想成通知，前置直接丢。
_URL_RE = re.compile(r"^\s*(?:https?://|www\.)\S+\s*$", re.I)
_EMOJI_RE = re.compile(r"^[\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F\u200D\s]+$")

# 卡片/媒体占位：链接、小程序、视频等占位文本永远不是可分派的通知。
# 富化目标（[图片][文件][语音]、名单标记）刻意不在列表里，避免误伤富化链。
_PLACEHOLDER_RE = re.compile(
    r"^\[(?:微信卡片|微信媒体消息|小程序|互动卡片|卡片|链接|文件夹|名片|位置|"
    r"分享链接|日程|投票|机器人|视频|短视频|音频)\]")

# 模糊讨论/建议语气：跨机案例「溢出看学校安排吧，要么再开一节课要么踢掉
# 多余的重选」被 LLM 误判成通知。这类消息的特征是商量口吻 + 无明确时间 + 无
# 实义事项词（"安排/开课/重选"是泛词，不是可分派的动作）。
_DISCUSSION_RE = re.compile(
    r"要么.{1,30}要么|看.{0,10}安排吧|要不(?:是|就)?|"
    r"建议(?:学校|老师|学院|大家)?|能不能|可不可以|"
    r"感觉(?:应该|可以)|不如(?:就)?|干脆|是不是可以")
# 强事项词：出现这些说明是真实通知，模糊讨论规则一律放行。
_STRONG_EVENT_WORDS = (
    "会议", "例会", "开会", "培训", "讲座", "考试", "测验", "作业", "报告",
    "论文", "提交", "报名", "缴费", "截止", "班会", "团建", "比赛", "志愿",
    "领取", "评教", "评优", "评奖", "放假", "停课", "调课",)


# ---------------------------------------------------------------- P0 兼容判定函数
# 保留原函数签名，供 fallback shim / pipeline 对照门 / 旧调用方使用。

def _is_empty(t: str) -> bool:
    return not t


def _is_non_text(t: str) -> bool:
    """纯数字/纯符号且不含任何中日韩文字或拉丁字母。"""
    return not re.search(r"[\u4e00-\u9fffA-Za-z]", t) and bool(_NON_TEXT_RE.match(t))


def _is_ack(t: str) -> bool:
    return bool(ACK_RE.match(t))


def is_ack_only(text: str) -> bool:
    """纯应答/接龙消息（空串、纯数字符号、ACK 正则命中）。

    P0-9：取消旧实现 ``len<=2`` 一票否决——那会把「对」「嗯」「好」这类
    单字有效内容误杀。现在只有三类才判接龙。
    """
    t = " ".join((text or "").split())
    return _is_empty(t) or _is_non_text(t) or _is_ack(t)


def should_drop_short_result(text: str) -> bool:
    """过短且无事项/时间词 → 丢弃。

    P0-8：复用 EVENT_WORDS 全量事项词白名单，「周六开会」「周四培训」
    这类真实短通知不误杀。
    """
    t = (text or "").strip()
    if not t:
        return True
    if len(t) > 4:
        return False
    if any(w in t for w in EVENT_WORDS):
        return False
    if DATE_RE.search(t) or REL_RE.search(t) or TIME_RE.search(t):
        return False
    return True


def is_vague_discussion(text: str) -> bool:
    """模糊讨论/建议（无时间、无实义事项、商量口吻）→ 不是通知。

    只有三条同时成立才丢弃，尽量不误杀：
    1. 出现商量/建议语气词（要么…要么 / 要不 / 建议 / 能不能 等）；
    2. 没有明确时间（日期/相对日/时刻）；
    3. 没有强事项词（会议/考试/报名/截止 等可分派动作）。
    """
    t = (text or "").strip()
    if not _DISCUSSION_RE.search(t):
        return False
    if DATE_RE.search(t) or REL_RE.search(t) or TIME_RE.search(t):
        return False
    if any(w in t for w in _STRONG_EVENT_WORDS):
        return False
    return True


def key_sentences(text: str, limit: int = 500) -> str:
    """P0-15：从超长文本里截取含时间/事项词的关键句。"""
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
    """保守正向判定：是否「明显是通知」（供兜底提取，不作前置 drop）。"""
    raw = (text or "").strip()
    if not raw:
        return False
    text = key_sentences(raw)
    if is_ack_only(raw):
        return False
    has_time = bool(DATE_RE.search(text) or REL_RE.search(text)
                    or re.search(r"\d{1,2}\s*[:：]\s*\d{2}", text))
    has_event = any(w in text for w in EVENT_WORDS)
    if has_time and has_event:
        return True
    return has_event and any(w in text for w in ANNOUNCE_WORDS) and len(text) >= 12


# ---------------------------------------------------------------- 规则层注册表

@dataclass(frozen=True)
class RuleDecision:
    """单条消息的规则判定结果。``drop=True`` 表示不送 LLM。"""
    drop: bool
    rule: str = ""       # 命中的规则名（写 runlog / 指标）
    reason: str = ""     # 人类可读原因

    def __bool__(self) -> bool:
        return self.drop


# 有序规则表：(名字, 谓词, 原因)。顺序即优先级，命中即短路。
_RULES: tuple[tuple[str, callable, str], ...] = (
    ("ack", _is_ack, "纯应答/接龙"),
    ("non_text", _is_non_text, "纯数字/符号无文字"),
    ("empty", _is_empty, "空消息"),
    ("url_only", lambda t: bool(_URL_RE.match(t)), "纯链接"),
    ("emoji_only", lambda t: bool(_EMOJI_RE.match(t)) and bool(t.strip()), "纯表情"),
    ("placeholder", lambda t: bool(_PLACEHOLDER_RE.match(t)), "卡片/媒体占位文本"),
    ("too_short", should_drop_short_result, "过短且无事项目标/时间词"),
    ("vague_discussion", is_vague_discussion, "模糊讨论/建议，无明确事项和时间"),
)

# 全部规则名（配置里可逐条开关）
RULE_NAMES: tuple[str, ...] = tuple(name for name, _, _ in _RULES)


def evaluate(text: str, cfg: dict | None = None) -> RuleDecision:
    """对一条消息运行规则层。

    ``cfg`` 形如 ``{"enabled": True, "rules": {"ack": True, ...}}``；
    ``enabled=False`` 或某条规则为 False 时跳过该判定，回到 P0 行为。
    缺省（cfg=None）按全开处理。
    """
    cfg = cfg or {}
    if cfg.get("enabled", True) is False:
        return RuleDecision(False)
    switches = cfg.get("rules") or {}
    normalized = " ".join((text or "").split())
    for name, pred, reason in _RULES:
        if switches.get(name, True) is False:
            continue
        try:
            hit = pred(normalized)
        except Exception:  # noqa: BLE001 —— 单条规则异常不能中断判定链
            continue
        if hit:
            return RuleDecision(True, name, reason)
    return RuleDecision(False)
