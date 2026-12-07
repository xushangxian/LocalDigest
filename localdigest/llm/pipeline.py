"""LLM 分析编排：JSON 容错解析 → 通知判定 → 幂等写待办 → 集成扫描。

与迭代 6 的 ``scan_once`` 协作：scan_once 把「新消息」交给 handler，本模块的
``run_pipeline`` 即是一个 handler，分析后把通知写入 todos（按 operation_id 幂等）。
"""

from __future__ import annotations

import difflib
import hashlib
import json
import re
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

from localdigest.core.messages import Message
from localdigest.llm import prompts
from localdigest.llm.backends import LLMBackend
from localdigest.processing.scheduler import ScanResult, scan_once
from localdigest.processing.store import (
    ProcessingStore, content_hash, is_dedup_exempt, message_key,
)


# ---------------------------------------------------------------- 消息发送日（时间回退基准）
_MIN_VALID_TS = 946684800  # 2000-01-01 00:00:00 UTC；早于此视为坏时间戳（1970 等）

def msg_send_day(msg: Message) -> str:
    """消息发送日 YYYY-MM-DD，作为「规则/模型都没给出时间」时的回退基准。

    旧实现直接 ``datetime.fromtimestamp(msg.time)``：坏时间戳（QQ 40050 为 0
    或极小值 → 1970-01-01）会被当成合法日期，导致所有相对时间算错。这里统一
    拦一道：时间戳必须是合理秒级值，否则回退到「今天」，绝不用 1970。
    """
    ts = getattr(msg, "time", 0) or 0
    if _MIN_VALID_TS < ts < 4102444800:  # 2000-01-01 ~ 2100-01-01
        try:
            return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
        except (ValueError, OSError, OverflowError):
            pass
    return datetime.now().strftime("%Y-%m-%d")


def msg_send_dt(msg: Message) -> datetime | None:
    """消息发送时刻；坏时间戳返回 None（调用方按「当前时间」处理）。"""
    ts = getattr(msg, "time", 0) or 0
    if _MIN_VALID_TS < ts < 4102444800:
        try:
            return datetime.fromtimestamp(ts)
        except (ValueError, OSError, OverflowError):
            return None
    return None


# ---------------------------------------------------------------- P0-14 截断可观测
MAX_NOTICES = 12  # 单条消息最多落库的通知数（模型偶发吐出十几条时的保护上限）

_trunc_lock = threading.Lock()
_trunc_stats = {"llm_output": 0, "todo_ops": 0}


def report_truncation(kind: str, total: int, kept: int,
                      titles: list[str] | None = None) -> None:
    """一处截断发生时的可观测入口：写 runlog（明确"截断 N 条"）+ 累加计数。

    ``kind`` 取 ``llm_output``（模型原始输出被截）或 ``todo_ops``（转待办时被截）。
    计数由 collect 每轮读取并写入 pipeline_metrics，不参与任何判定。
    """
    dropped = max(0, total - kept)
    if dropped <= 0:
        return
    try:
        from localdigest import runlog
        sample = "；".join((titles or [])[:3])
        runlog.warn(
            f"通知数截断（{kind}）：模型/消息含 {total} 条，仅保留 {kept} 条，"
            f"丢弃 {dropped} 条" + (f"；被丢弃示例：{sample}" if sample else ""))
        runlog.detail(
            f"===TRUNCATION {kind} total={total} kept={kept} dropped={dropped}===\n"
            + "\n".join(titles or []), topic="analysis")
    except Exception:  # noqa: BLE001 —— 日志不影响判定
        pass
    with _trunc_lock:
        _trunc_stats[kind] = _trunc_stats.get(kind, 0) + dropped


def take_truncation_stats() -> dict:
    """读取并清零本轮截断计数（collect 在写 metrics 时调用）。

    单线程扫描 + 锁保护；多次读取幂等（读完清零），不重复计入下一轮。
    """
    with _trunc_lock:
        snapshot = dict(_trunc_stats)
        _trunc_stats["llm_output"] = 0
        _trunc_stats["todo_ops"] = 0
    return snapshot


def extract_json(text: str) -> dict:
    """从模型输出里抠出首个 JSON 对象（容错：剥 ``` 代码块 / 正则兜底）。"""
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.DOTALL)
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                pass
    return {"is_notice": False}


def _strip_fences(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


def extract_json_array(text: str) -> list[dict]:
    """模型输出 → 通知数组（容错：数组 / 单个对象 / 代码块 / 多余文字）。

    兼容旧格式：``{"is_notice": true, ...}`` 视为单条通知；``is_notice=false`` 视为空。
    无通知返回 ``[]``。
    """
    text = _strip_fences(text or "")
    if not text:
        return []

    candidates: list[str] = [text]
    m_arr = re.search(r"\[.*\]", text, re.DOTALL)
    if m_arr:
        candidates.append(m_arr.group(0))
    m_obj = re.search(r"\{.*\}", text, re.DOTALL)
    if m_obj:
        candidates.append(m_obj.group(0))

    obj = None
    for cand in candidates:
        try:
            obj = json.loads(cand)
            break
        except json.JSONDecodeError:
            continue
    if obj is None:
        return []

    if isinstance(obj, list):
        items = [x for x in obj if isinstance(x, dict)]
    elif isinstance(obj, dict):
        if obj.get("is_notice") is False:
            items = []
        elif obj.get("is_notice") is True or obj.get("title"):
            items = [obj]
        else:
            items = []
    else:
        items = []

    # P0-14：截断改可观测——超限条数写 runlog + metrics，不再静默丢弃。
    if len(items) > MAX_NOTICES:
        report_truncation("llm_output", len(items), MAX_NOTICES,
                          [str(it.get("title") or "") for it in items[MAX_NOTICES:]])
    cleaned: list[dict] = []
    for it in items[:MAX_NOTICES]:
        if not any(it.get(k) for k in ("title", "category", "due_at", "note")):
            continue
        cleaned.append({
            "category": it.get("category") or "other",
            "importance": it.get("importance") or "mid",
            "title": (it.get("title") or "").strip(),
            "time_expr": (it.get("time_expr") or "").strip() or None,
            "due_at": it.get("due_at") or None,
            "is_correction": bool(it.get("is_correction")),
            "note": it.get("note") or "",
            **_identity_fields(it),
        })
    return cleaned


def _identity_points(value) -> list[str]:
    """身份证据白名单清洗：最多 3 条、每条 60 字、必须字符串。"""
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for v in value[:3]:
        if not isinstance(v, str):
            continue
        text = v.strip()[:60]
        if text:
            out.append(text)
    return out


def _identity_fields(it: dict) -> dict:
    """从模型输出里挑出身份关联字段，非法值降级为 uncertain / None。"""
    rel = it.get("identity_relevance")
    rel = str(rel).strip().lower() if rel is not None else None
    if rel not in (None, "related", "unrelated", "uncertain"):
        rel = "uncertain"
    act = it.get("suggest_action")
    act = str(act).strip().lower() if act is not None else None
    if act not in (None, "keep", "review", "ignore"):
        act = "review"
    reason = it.get("relevance_reason")
    return {
        "identity_relevance": rel,
        "related_points": _identity_points(it.get("related_points")),
        "unrelated_points": _identity_points(it.get("unrelated_points")),
        "relevance_reason": str(reason).strip()[:120] if reason else "",
        "suggest_action": act,
        "identity_snapshot": "",
    }


def _same_calendar_day(a: str | None, b: str | None) -> bool:
    """两个 ISO 串日期部分是否同一天（时刻可不同）。"""
    if not a or not b:
        return False
    return a[:10] == b[:10]


def fuse_rule_time(items: list[dict], msg_text: str,
                   when: datetime | None = None) -> list[dict]:
    """用确定性规则解析结果覆盖/校验模型给出的 due_at。

    小模型算日期不可靠（「下周X一节课前」常算错），规则解析器才是对的。
    策略：
      * 每条子通知用模型摘录的 ``time_expr`` 走规则；没有则用整条原文兜底。
      * 规则算出 due_at → 覆盖模型值（规则优先）；模型值与规则冲突 → 降置信。
      * 规则没算出、模型有值 → 保留模型值但标低置信。
      * ``is_change`` 取「规则改期语义 OR 模型 is_correction」。
    结果写回每条 item 的 ``due_at`` / ``time_expr`` / ``time_confidence`` /
    ``is_correction`` / ``time_reason``，供上层展示与改期归并使用。
    """
    from localdigest.llm.timeparse import parse_time_expr, is_correction as rule_is_change

    msg_change = rule_is_change(msg_text)
    for it in items:
        expr = (it.get("time_expr") or "").strip()
        model_due = it.get("due_at") or None

        if expr:
            # 模型摘录了原文时间串 → 规则解析它并覆盖 due_at（这是主路径）
            parsed = parse_time_expr(expr, when)
            if parsed.due_at:
                it["due_at"] = parsed.due_at
                it["time_expr"] = parsed.matched_text or expr
                if model_due and not _same_calendar_day(model_due, parsed.due_at):
                    # 模型与规则对同一件事算出不同日期 → 降置信，提示需核对
                    it["time_confidence"] = min(parsed.confidence, 0.45)
                    it["time_reason"] = "规则与模型日期不一致，需核对"
                else:
                    it["time_confidence"] = parsed.confidence
                    it["time_reason"] = parsed.reason
            else:
                # 摘录了但规则没算出：保留模型值，压低置信
                it["time_confidence"] = 0.4 if model_due else 0.0
                it["time_reason"] = "规则未解析到时间，沿用模型结果"
        else:
            # 无 time_expr（旧模型输出 / 多通知拆分 / 规则兜底）：
            # 一律尊重模型已有值，不用整条原文解析去覆盖。
            # 否则一条消息拆出的多条通知会被算成同一时刻、且 due_at=None（时间未明确）
            # 会被错误填上日期，破坏既有语义。规则覆盖只在模型明确给出 time_expr 时发生。
            it["time_confidence"] = 0.6 if model_due else 0.0
            it["time_reason"] = "模型结果，无原文时间串可校验"

        # 改期语义：整条消息或模型判定任一命中即为改期
        it["is_correction"] = bool(it.get("is_correction")) or msg_change
    return items


def _fmt_time(ts: int) -> str:
    """把消息时间戳格式化成「YYYY-MM-DD HH:MM 周X」，供 prompt 推算相对日期。

    坏时间戳（0 / 1970 附近 / 未来值）返回空串，不把 epoch 喂给模型——
    否则模型会基于 1970 年算出错误的相对日期。
    """
    if not ts or not (_MIN_VALID_TS < ts < 4102444800):
        return ""
    try:
        dt = datetime.fromtimestamp(ts)
    except (ValueError, OSError, OverflowError):
        return ""
    return dt.strftime("%Y-%m-%d %H:%M") + " 周" + "一二三四五六日"[dt.weekday()]


def _msg_ctx(m: Message) -> dict:
    return {
        "sender_name": m.sender_nick,
        "sender_uid": m.sender_uid,
        "content": m.text,
        "time": _fmt_time(m.time),
    }


def _retry_needed(raw: str, items: list[dict]) -> bool:
    """模型没按 JSON 输出（例如只回了 "-"）且没解析出通知 → 需要重试。"""
    if items:
        return False
    compact = (raw or "").strip()
    # 合法的空数组不重试；其余非数组/非对象的输出都值得用短提示词再问一次
    return compact not in ("[]", "[ ]", "[\n]", "")


# ---------------------------------------------------------------- 原文链接保留
# 报名链接（问卷星/腾讯文档/钉钉表单等）是待办里最关键的可行动信息，但小模型
# 常把它当作「噪音」从 note 里删掉。这里做确定性兜底：从原文抽取 URL，凡是模型
# 结果没带上的，统一补进 note。不改动 title/time/分类，不参与任何判定。
_URL_RE = re.compile(r"https?://[^\s\u4e00-\u9fff“”\"'<>（）()，,；;。]+")
# 结尾常见标点/碎片（URL 里的 # 是合法片段标识，必须保留）
_URL_TRAILING = "。，、；：！？）)]】》\"'”’"


def _extract_urls(text: str) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for m in _URL_RE.finditer(text or ""):
        url = m.group(0).rstrip(_URL_TRAILING)
        if url and url not in seen:
            seen.add(url)
            out.append(url)
    return out


def restore_links_from_source(items: list[dict], source_text: str) -> list[dict]:
    """把原文里的 URL 补进每条通知的 note（模型已带上的不重复添加）。

    note 用「；」分隔要点；链接追加为「报名/详情链接：URL」，前端据此渲染成
    可点击超链接。纯文本抽取，绝不改判定链其它字段。
    """
    urls = _extract_urls(source_text)
    if not urls or not items:
        return items
    for it in items:
        if not isinstance(it, dict):
            continue
        note = str(it.get("note") or "")
        missing = [u for u in urls if u not in note]
        if not missing:
            continue
        suffix = "；".join(f"报名/详情链接：{u}" for u in missing)
        it["note"] = (note + "；" + suffix).lstrip("；") if note else suffix
    return items


def analyze_prompt(backend: LLMBackend, prompt: str,
                   retry_prompt: str | None = None,
                   source_text: str = "", when: datetime | None = None,
                   my_names: tuple[str, ...] | None = None) -> tuple[list[dict], str]:
    """跑一次分析，返回 (通知数组, 实际原始输出)。

    - 输出不是 JSON → 用短提示词重试一次；
    - 仍没有结果 → 用规则兜底（只认「有时间 + 有事项词」的消息），
      避免小模型偶发返回 [] 把明显通知漏掉。
    - 原文里的 URL 一律补进 note（模型常把报名链接当噪音删掉）。
    """
    from localdigest.llm.fallback import rule_based_notice

    raw = backend.complete(prompt)
    items = extract_json_array(raw)
    if retry_prompt and _retry_needed(raw, items):
        raw2 = backend.complete(retry_prompt)
        items2 = extract_json_array(raw2)
        if items2:
            return restore_links_from_source(items2, source_text), raw2
        if (raw2 or "").strip() not in ("[]", "[ ]", ""):
            raw = raw2   # 保留真正失败的输出，便于界面排查
    if not items and source_text:
        fb = rule_based_notice(source_text, when, my_names=my_names)
        if fb:
            return restore_links_from_source(fb, source_text), raw + "\n[规则兜底]"
    return restore_links_from_source(items, source_text), raw


# 碎片补充句：这些是同群通知被拆条后的「尾巴」，单独看没有实义事项，
# 模型常把「截止时间27日」当成标题凭空建待办。
_FRAGMENT_RE = re.compile(
    r"^(截止时间?|截止日期?|时间|地点|途径|方式|报名方式|链接)[：:是为]?\s*\S{0,12}$"
    r"|^@全体成员\s*$"
    r"|^\d{1,2}\s*[日号]前?$")


def _is_fragment(text: str) -> bool:
    t = (text or "").strip()
    if not t or len(t) > 20:
        return False
    if _FRAGMENT_RE.match(t):
        return True
    # 「截止时间27日」「途径：钉钉」这类：去掉时间/前缀后没有实义事项词
    from localdigest.llm.rules import EVENT_WORDS
    core = re.sub(r"(截止|时间|地点|途径|方式|报名)[：:是为]?\s*", "", t)
    core = re.sub(r"\d{1,2}\s*[月日号/-]?\s*\d{0,2}\s*[日号]?", "", core)
    core = re.sub(r"[，。；！!\s]", "", core)
    return len(core) <= 4 and not any(w in core for w in EVENT_WORDS)


def _repair_fragment_title(items: list[dict], msg: Message,
                           context_messages: list | None) -> list[dict]:
    """碎片消息（截止时间27日/途径：钉钉）产出的待办：从同会话上文补标题。

    通知正文往往在图里，OCR 拿不到时只剩「截止时间27日」这条尾巴。此时模型
    会把它当独立事项建一条标题为「截止时间27日」的错误待办。这里尝试从上文
    里找含实义事项的消息，用它的标题/首句重写本条标题，并降级为 low +
    提示核对，绝不静默产出断章取义的标题。
    """
    if not items or not _is_fragment(msg.text or ""):
        return items
    from localdigest.llm.rules import EVENT_WORDS
    candidate = ""
    fallback_candidate = ""
    for m in reversed(list(context_messages or [])):
        t = (m.text or "").strip()
        if not t or t.startswith("["):  # 跳过 [图片]/[语音] 占位
            continue
        if _is_fragment(t) or len(t) < 8:
            continue
        if any(w in t for w in EVENT_WORDS):
            candidate = t
            break
        # 没有事项词但确是实义句（如「按照学院要求联系本科生指导教师」）→ 记下兜底
        if not fallback_candidate:
            fallback_candidate = t
    candidate = candidate or fallback_candidate
    for it in items:
        old = (it.get("title") or "").strip()
        if candidate:
            # 用上文实义句浓缩成 ≤20 字标题（去掉开头 @全体成员/@某人 前缀）
            first_clause = re.split(r"[，。；;\n]", candidate)[0].strip()
            first_clause = re.sub(r"^(@[^\s　]+[\s　]*)+", "", first_clause).strip()
            new_title = first_clause[:20] or old
            from localdigest import runlog as _rl
            _rl.log(f"[碎片标题修正 msg#{msg.msg_id}] 「{old}」→「{new_title}」（取自同会话上文）")
            it["title"] = new_title
        it["importance"] = "low"
        it["time_confidence"] = min(float(it.get("time_confidence") or 0.5), 0.4)
        it["time_reason"] = (it.get("time_reason") or "") + "；原文为续接碎片，请对照群消息核对"
        it["note"] = ((it.get("note") or "") + "；" if it.get("note") else "") + "来源为续接碎片，标题据上文推断，请人工核对"
    return items


_WEAK_TITLE_PREFIX_RE = re.compile(
    r"^(?:报名|招募|通知|关于|提醒|参加|填写|提交)[：:]\s*")
_WEAK_TITLE_LEAD_RE = re.compile(r"^(?:现|正在|请|现将)+")


def _is_weak_title(title: str) -> bool:
    """是否是「报名：现招募」这类丢掉活动主体的标题。

    只拦泛化标题，不按字数一刀切：「钉钉报名」「提交实验报告」虽然短，
    但已经带具体主体，不能改写。
    """
    raw = str(title or "").strip()
    if not raw:
        return True
    prefixed = bool(_WEAK_TITLE_PREFIX_RE.match(raw))
    t = _WEAK_TITLE_PREFIX_RE.sub("", raw)
    t = _WEAK_TITLE_LEAD_RE.sub("", t)
    t = re.sub(r"[\s，,。；;：:]", "", t)
    if t in {"报名", "招募", "现招募", "通知", "关于", "请", "报名通知", "招募通知"}:
        return True
    # 带「报名：/招募：」这类前缀时，剩余主体太短同样是泛化标题。
    return prefixed and len(t) <= 3


def _repair_generic_title(items: list[dict], msg: Message,
                          history_titles: list[str] | None = None) -> list[dict]:
    """标题质量闸门：模型给出泛化标题时，改用原文里的具体事项名。

    只改展示用的 title，不动 due_at / 判定 / 去重哈希之外的任何语义；
    原文是招募/报名类时由 fallback.extract_event_title 保留活动主体。
    """
    from localdigest.llm.fallback import extract_event_title
    from localdigest import runlog as _rl

    preferred = next((str(t).strip() for t in (history_titles or [])
                      if not _is_weak_title(t)), "")
    fallback_title = ""
    for it in items:
        old = str(it.get("title") or "").strip()
        if not _is_weak_title(old):
            continue
        if not fallback_title:
            fallback_title = extract_event_title(msg.text)
        new = (preferred or fallback_title)[:20]
        if not new or new == old:
            continue
        it["title"] = new
        _rl.log(f"[标题修正 msg#{msg.msg_id}] 「{old}」→「{new}」（标题过泛，改用原文事项名）")
    return items


class AnalysisError(Exception):
    """LLM 调用失败（与「判定为非通知」不同，必须让消息保持 pending 以便重试）。"""


def _analyze_once(backend: LLMBackend, msg: Message, group_name: str,
                  prompt_tpl: str,
                  history_titles: list[str] | None = None,
                  my_identity: dict | None = None,
                  context_messages: list | None = None) -> list[dict]:
    from localdigest import runlog
    from localdigest.llm.fallback import is_ack_only, should_drop_short_result

    # 「1」「收到」「OK」这类接龙：直接判非通知，不调模型。
    # P2：规则层已前置到 collect.handler，开启时 ack 消息在那里就被拦、到不了这里；
    # 本门保留作为「规则层关闭时回到 P0 行为」的对照基线，且 is_ack_only 现在
    # re-export 自 llm.rules，与规则层共用同一实现，不会定义漂移。
    if is_ack_only(msg.text):
        runlog.log(f"AI 跳过 [{group_name}]：接龙/应答消息（{msg.text[:20]}）")
        # P1 指标：统计规则前置拦截数（旁路，Fake 后端无此方法时跳过）
        _rule_drop = getattr(backend, "record_rule_drop", None)
        if callable(_rule_drop):
            _rule_drop()
        return []

    ctx = ""
    if context_messages:
        # 跨机日志：「截止时间27日」是同群上文的续接消息，单看必然断章取义。
        # 只把相邻消息作为**只读语境**附上，判定对象仍是本条 msg —— 规则兜底、
        # 训练样本、写库都只看本条，上文消息不会被误转成待办。
        ctx += ("【同会话上文（仅供理解语境，不要当作本条通知）】\n"
                + prompts.build_context([_msg_ctx(m) for m in context_messages])
                + "\n\n【本条待判定消息】\n")
    ctx += prompts.build_context([_msg_ctx(msg)])
    if history_titles:
        # 改期消息单独看不知改的是谁 → 附上同群近期通知标题，让模型沿用正确标题
        hist = "\n".join(f"- {t}" for t in history_titles[:5])
        ctx += ("\n【本群近期通知标题（本条若为改期，请沿用被改那条通知的标题）】\n"
                + hist)
    prompt = prompts.render_prompt(
        prompt_tpl,
        group_name=group_name,
        context=ctx,
    )
    retry = prompts.build_retry_prompt(msg.text, group_name, _fmt_time(msg.time))
    # 身份块在渲染后追加：用户保存的自定义 prompt 不含占位符也不会失效。
    identity_text = prompts.identity_summary(my_identity)
    if identity_text:
        prompt = prompts.append_identity_block(prompt, identity_text)
        retry = prompts.append_identity_block(retry, identity_text)
    # 送入 LLM 前的完整 prompt 另写一份 analysis.log，GUI 日志只留摘要，
    # 避免每条消息刷屏；调试时可对照 logs/analysis.log 逐步核对喂给模型的内容。
    runlog.log(f"AI 送入模型 [msg#{msg.msg_id} {group_name}]：上下文 {len(ctx)} 字，prompt {len(prompt)} 字（完整内容见 logs/analysis.log）")
    runlog.detail(f"===PROMPT msg#{msg.msg_id}===\n{prompt}", topic="analysis")
    # P0-15：把我的身份别名传给规则兜底，支持「@我 + 事项词」也算通知
    _my_names: tuple[str, ...] = ()
    if my_identity:
        _my_names = tuple(
            str(x).strip() for x in
            ([my_identity.get("display")] + list(my_identity.get("aliases") or []))
            if x and str(x).strip())
    items, raw = analyze_prompt(
        backend, prompt, retry, source_text=msg.text,
        when=msg_send_dt(msg), my_names=_my_names)
    if identity_text:
        for it in items:
            it["identity_snapshot"] = identity_text
    when_dt = msg_send_dt(msg)
    # 多事项保险：模型把清单式消息压成 ≤1 条时，用规则拆成多条（各自截止日期）。
    # 只在原文确有多个「事项+日期」时生效；单条消息完全不受影响。
    if len(items) <= 1:
        from localdigest.llm.multi_item import split_multi_items
        split = split_multi_items(msg.text, when_dt)
        if len(split) > len(items):
            runlog.log(
                f"AI 多事项拆分 [msg#{msg.msg_id} {group_name}]："
                f"模型给 {len(items)} 条 → 规则拆出 {len(split)} 条，"
                + "；".join(f"{x['title']}({x['due_at'][:10]})" for x in split))
            items = split
    # 规则时间融合：用确定性解析器覆盖/校验模型算出的 due_at
    if items:
        items = fuse_rule_time(items, msg.text, when_dt)
        # 碎片续接消息：标题从同会话上文补，标低置信待核对（合并判定关闭时的兜底）。
        # batch 开启时由 cluster 合并语义处理，这里不重复干预。
        items = _repair_fragment_title(items, msg, context_messages)
        # 标题质量闸门：模型爱把招募类压成「报名：现招募」，这里用确定性规则补回活动主体。
        items = _repair_generic_title(items, msg, history_titles)
    # P0-8：过短消息（≤4 字）模型容易凭空补出内容 → 但白名单过大漏杀真通知。
    # 改用 fallback.should_drop_short_result（复用 EVENT_WORDS + 时间词），
    # 「周六开会」「周四培训」等短通知可进审批，纯闲聊「去哪玩」仍丢弃。
    if items and should_drop_short_result(msg.text):
        runlog.log(f"AI 丢弃 [msg#{msg.msg_id} {group_name}]：消息过短且无事项/时间词（{msg.text[:20]}）")
        items = []
    sender = msg.sender_nick or msg.sender_uid or "?"
    titles = "；".join((it.get("title") or "（无标题）") for it in items) or "无通知"
    runlog.log(f"AI 判定 [msg#{msg.msg_id} {group_name}] {sender}：{msg.text[:160]}")
    runlog.log(f"AI 结果 [msg#{msg.msg_id} {group_name}] {len(items)} 条：{titles}")
    # LLM 原始返回：成功也记录（此前只在空结果时记录，无法核对模型的真实答复）。
    if (raw or "").strip():
        runlog.log(f"AI 原始输出 [msg#{msg.msg_id} {group_name}] {(raw or '')[:200]}")
        runlog.detail(f"===RAW msg#{msg.msg_id}===\n{raw}", topic="analysis")
    return items


def title_similarity_threshold() -> float:
    """P0-12：标题相似度唯一权威阈值，统一读 settings.batch.title_similarity。

    此前三处硬编码/动态读取不一致（0.6 / 0.75 / 0.60），改配置只影响一处。
    配置读不到时退回保守默认 0.60，限幅仍由 settings.get_batch_config 负责。
    """
    try:
        from localdigest import settings as _settings
        return float(_settings.get_batch_config().get("title_similarity", 0.60))
    except Exception:  # noqa: BLE001 —— 配置异常退回保守默认
        return 0.60


def _same_event(a: dict, b: dict) -> bool:
    """两条子通知是否指同一件事：截止时间相同，且标题足够相似。

    小模型每轮给出的标题措辞会变（「毕业答辩」/「毕业论文答辩」/
    「参加毕业论文答辩」），单纯按标题相等去重挡不住。
    阈值统一走 :func:`title_similarity_threshold`（P0-12）。
    """
    if (a.get("due_at") or "") != (b.get("due_at") or ""):
        return False
    ta, tb = (a.get("title") or ""), (b.get("title") or "")
    if not ta or not tb:
        return False
    if ta == tb:
        return True
    # 互相包含（「毕业论文答辩」⊂「参加毕业论文答辩」）视为同一件事
    if ta in tb or tb in ta:
        return True
    return difflib.SequenceMatcher(None, ta, tb).ratio() >= title_similarity_threshold()


def _merge_variants(primary: list[dict], other: list[dict]) -> list[dict]:
    """合并多次判定的结果：同截止 + 标题相似 → 合为一条，保留信息最多的版本。"""
    merged: list[dict] = []
    for it in list(primary) + list(other):
        it = dict(it, title=(it.get("title") or "").strip() or "未命名通知")
        for cur in merged:
            if _same_event(cur, it):
                if len(it.get("note") or "") > len(cur.get("note") or ""):
                    cur["note"] = it["note"]
                if not cur.get("due_at") and it.get("due_at"):
                    cur["due_at"] = it["due_at"]
                break
        else:
            merged.append(it)
    return merged


def analyze_message(backend: LLMBackend, msg: Message, group_name: str,
                    prompt_tpl: str | None = None,
                    history_titles: list[str] | None = None,
                    my_identity: dict | None = None,
                    context_messages: list | None = None) -> list[dict]:
    """单条消息 → 通知数组（可能为空、可能多条）。

    只调用一次模型。重复消息/重复分析由两层挡住：
    - scan 层：同账号同正文已处理过 → 不要进 LLM（content_key）；
    - 写库层：同一源消息 + 同标题 + 同截止 → 不重复建待办。
    history_titles：改期消息的同群近期通知标题，供模型沿用正确标题。
    context_messages：同会话相邻上文（只读语境），见 get_context_config。
    """
    tpl = prompt_tpl or prompts.effective_prompt()
    return _analyze_once(backend, msg, group_name, tpl, history_titles,
                         my_identity, context_messages)


def analyze_batch(backend: LLMBackend, messages: list[Message], group_name: str,
                  prompt_tpl: str | None = None) -> list[dict]:
    """同一会话的多条消息一次喂，返回拆分后的通知数组。

    ``prompt_tpl`` 缺省时走 :func:`prompts.effective_prompt`，与单条路径
    :func:`analyze_message` 一致——这样设置页保存的自定义 prompt 对批量
    判定同样生效。此前硬编码 ``NOTICE_PROMPT`` 会让自定义 prompt 失效。
    """
    # 用安全渲染而非 str.format：用户自定义 prompt 常含 JSON 花括号，
    # format 会把它当字段名抛 KeyError（见 prompts.render_prompt 的说明）。
    tpl = prompt_tpl or prompts.effective_prompt()
    prompt = prompts.render_prompt(
        tpl,
        group_name=group_name,
        context=prompts.build_context([_msg_ctx(m) for m in messages]),
    )
    return extract_json_array(backend.complete(prompt))


# ---- 事件身份（改期归并的核心）---------------------------------------------
# 关键约束：event_key 绝不能包含 due_at，否则「改期」就会变成「新事件」，
# 这正是「更正通知只能新增一条时间不同的通知」的根因。
_EVENT_TITLE_NOISE = re.compile(
    r"参加|关于|通知|公告|紧急|请注意|各位|老师|同学|请大家|请各位|"
    r"时间|改为|调整为|改到|延期到|推迟到|提前到|变更到|更正|改期|"
    r"原定|原计划|现定|现改为|今天|明天|后天|本周[一二三四五六日天]|"
    r"下周[一二三四五六日天]|\d{1,2}\s*[月/]\s*\d{1,2}\s*[日号]?|"
    r"\d{1,2}\s*[:：]\s*\d{1,2}")
_EVENT_TITLE_PUNCT = re.compile(r"[\s，,。；;：:！!？?、（）()\[\]【】\-—_…·\"'“”‘’]+")


def _normalized_event_title(title: str) -> str:
    """归一化标题用于事件身份：去前缀/日期/改期词/标点，保留事项核心。

    「毕业论文答辩」「参加毕业论文答辩」「毕业论文答辩时间改为6月8日」
    都应归一到「毕业论文答辩」；但「五月答辩」「十一月答辩」保持区分。
    """
    t = (title or "").strip()
    t = _EVENT_TITLE_NOISE.sub("", t)
    t = _EVENT_TITLE_PUNCT.sub("", t)
    return t.lower()


def _event_key(acct: str, group: str, title: str) -> str:
    norm = _normalized_event_title(title)
    payload = f"{acct}|{group}|{norm}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _find_event_todo(conn: sqlite3.Connection, event_key: str, acct: str,
                     group: str, normalized_title: str) -> tuple[str, str] | None:
    """查已有事件对应的待办，返回 (todo_id, old_due_at)。

    两路查找：
      1) notice_events 索引（新数据）；
      2) 同群未删除 agent 待办里按归一化标题相似匹配（兼容旧数据 / 索引缺失）。
    """
    # 路径 1：事件索引表（老库可能没有这张表 → 容错跳过）
    try:
        row = conn.execute(
            "SELECT current_todo_id FROM notice_events WHERE event_key=? AND account=?",
            (event_key, acct)).fetchone()
        if row and row[0]:
            todo = conn.execute(
                "SELECT id, due_at FROM todos WHERE id=? AND removed=0",
                (row[0],)).fetchone()
            if todo:
                return todo[0], todo[1]
    except sqlite3.Error:
        pass

    # 路径 2：同群待办按归一化标题匹配（兼容没有索引的旧数据）
    if not normalized_title:
        return None
    rows = conn.execute(
        "SELECT id, title, due_at FROM todos WHERE removed=0 AND id LIKE 'agent:%' "
        "AND account=? AND source_group=?",
        (acct, group)).fetchall()
    best: tuple[str, str] | None = None
    best_ratio = 0.0
    for tid, title, due in rows:
        nt = _normalized_event_title(title or "")
        if not nt:
            continue
        if nt == normalized_title:
            return tid, due
        # 短标题（归一化后 <3 字）不参与模糊匹配，只用上面的精确相等：
        # 「会议」vs「会议安排」相似度 0.67 会被 0.6 阈值误并，必须挡住。
        # P0-12：跳过时写日志，便于排查「改期为什么没归并到旧待办」。
        if len(nt) < 3 or len(normalized_title) < 3:
            try:
                from localdigest import runlog
                runlog.log(f"标题过短跳过模糊匹配：候选「{title}」归一化为「{nt}」，"
                           f"新事项归一化为「{normalized_title}」（<3 字只用精确相等）")
            except Exception:  # noqa: BLE001 —— 日志不影响判定
                pass
            continue
        ratio = difflib.SequenceMatcher(None, nt, normalized_title).ratio()
        # P0-12：三处阈值统一读 settings.batch.title_similarity
        threshold = title_similarity_threshold()
        if ratio >= threshold and ratio > best_ratio:
            best, best_ratio = (tid, due), ratio
    return best


def recent_notice_titles(conn: sqlite3.Connection, acct: str,
                         group: str, limit: int = 5) -> list[str]:
    """改期判定时喂给模型的「本群已有事项标题」。

    优先取事件索引表 ``notice_events`` 里该群**全部**未完结事件的标题：
    - 不受「最近 N 条」限制，隔很久的延期也能拿到原通知标题；
    - 不受 analysis_log 里后续无关通知的挤压。

    老库没有 notice_events 表 / 表为空时，回退到旧逻辑（analysis_log 最近 N 条）。
    """
    titles: list[str] = []
    try:
        rows = conn.execute(
            "SELECT t.title FROM notice_events ne "
            "JOIN todos t ON t.id = ne.current_todo_id "
            "WHERE ne.account=? AND ne.source_group=? AND t.removed=0 "
            "AND t.title IS NOT NULL AND t.title!='' "
            "ORDER BY ne.updated_at DESC LIMIT ?",
            (acct, group, limit)).fetchall()
        titles = [r[0] for r in rows if r[0]]
    except sqlite3.Error:
        pass  # 老库无 notice_events → 回退
    if not titles:
        try:
            rows = conn.execute(
                "SELECT title FROM analysis_log WHERE group_name=? AND account=? "
                "AND is_notice=1 AND title IS NOT NULL AND title!='' "
                "ORDER BY analyzed_at DESC LIMIT ?",
                (group, acct, limit)).fetchall()
            titles = [r[0] for r in rows if r[0]]
        except sqlite3.Error:
            pass
    return titles


def _append_change_note(old_note: str, old_due: str | None,
                        new_due: str | None, source_text: str = "",
                        msg_time: float | None = None) -> str:
    """把「旧时间→新时间 + 改期原文」写进 note，多次改期累积不重复。

    格式：``原定2026-12-25，改至2026-12-28；[12-20 09:00 改期原文] 完整原文；<旧note>``
    - 时间标注用消息发送时间（无则用当前时间），与原文一起构成「有理有据」的证据链；
    - 用完整原文做去重标记，重复分析同一条改期不会重复追加。
    """
    base = old_note or ""
    parts: list[str] = []
    if old_due:
        old_s = old_due[:10]
        new_s = (new_due or "待定")[:10]
        change = f"原定{old_s}，改至{new_s}"
        # 旧版本只用 change 去重；若 note 已有 change 就不再加时间前缀
        if change not in base:
            parts.append(change)
    text = (source_text or "").strip()
    if text:
        try:
            from datetime import datetime
            stamp = (datetime.fromtimestamp(msg_time).strftime("%m-%d %H:%M")
                     if msg_time and _MIN_VALID_TS < msg_time < 4102444800
                     else datetime.now().strftime("%m-%d %H:%M"))
        except Exception:  # noqa: BLE001
            stamp = ""
        evidence = f"[{stamp} 改期原文] {text}" if stamp else f"[改期原文] {text}"
        if evidence not in base:
            parts.append(evidence)
    if not parts:
        return base
    return "；".join(parts + [base]).strip("；")


def _sub_hash(title: str, due_at: str | None, note: str, category: str,
              importance: str) -> str:
    payload = f"{_account()}|{title}|{due_at or ''}|{note}|{category}|{importance}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


# 报名子项归并：LLM 常把一条报名通知拆成「XX报名」「XX开展」「XX赛事」多条，
# 这些是同一场活动的不同侧面，不该各自进审批。归并到「报名」那一条即可。
# 去掉这些阶段词后的核心标题相同 → 视为同一场活动。
_SIGNUP_STAGE_WORDS = ("报名", "招募", "开展", "举办", "举行", "赛事", "活动",
                       "开始", "截止", "截至")

# 标题里常见的「年份 + 地点/冠名」噪声：LLM 拆子项时有的带、有的不带，
# 若不去掉会让同一场活动的两个子项核心名不同（实测 2026海上古城城市探索挑战赛）。
_SIGNUP_TITLE_NOISE = re.compile(
    r"(20\d{2}年?)|([\"“”'‘’][^\"“”'‘’]*[\"“”'‘’])|(第[一二三四五六七八九十\d]+届)"
)


def _signup_core_title(title: str) -> str:
    """去掉年份/冠名/届次/阶段词与修饰符号，取活动核心名。

    例：``2026海上古城城市探索挑战赛`` → ``海上古城城市探索挑战``；
    ``城市探索挑战赛报名截止`` → ``城市探索挑战``。两者再靠最长公共子串
    判定同源（见 :func:`_same_signup_core`），不再要求完全相等。
    """
    t = _SIGNUP_TITLE_NOISE.sub("", (title or "").strip())
    t = re.sub(r"^(参加|参与|关于|本次)+", "", t)
    for w in _SIGNUP_STAGE_WORDS:
        t = t.replace(w, "")
    return re.sub(r"[\s:：·、（）()\-—]", "", t).lower()


def _longest_common_run(a: str, b: str) -> str:
    """最长公共连续子串（用于识别同源活动的核心词），中文按字比较。"""
    if not a or not b:
        return ""
    prev = [0] * (len(b) + 1)
    best, end = 0, 0
    for i, ca in enumerate(a, 1):
        cur = [0]
        for j, cb in enumerate(b, 1):
            if ca == cb:
                cur.append(prev[j - 1] + 1)
                if prev[j - 1] + 1 > best:
                    best, end = prev[j - 1] + 1, i
            else:
                cur.append(0)
        prev = cur
    return a[end - best:end] if best else ""


def _same_signup_core(a: str, b: str) -> bool:
    """两个核心标题是否同一场活动：包含关系，或共享足够长的核心词。"""
    if not a or not b:
        return False
    if a == b or a in b or b in a:
        return True
    run = _longest_common_run(a, b)
    # 需要较长公共片段（「城市探索挑战」6 字），避免「观众招募」这类通用词误并。
    return len(run) >= 5 and difflib.SequenceMatcher(None, a, b).ratio() >= 0.45


def _merge_signup_siblings(ops: list[dict]) -> list[dict]:
    """同一消息拆出的报名类子项：核心标题相同 → 只保留「报名」那一条。

    - 保留项的选择：priority 给含「报名/招募」的标题；没有则取第一条。
    - 归并只作用于本条消息内部（调用方按 msg 维度调用），不会误跨消息合并。
    - 保留项的 event_day 取各子项里「最晚」的赛事日（报名截止日常早于赛事日），
      note 合并各子项，确保名单命中派生的活动待办用正确日期、信息不丢。
    """
    idx = [i for i, op in enumerate(ops) if op.get("is_signup") and not op.get("is_correction")]
    if len(idx) < 2:
        return ops
    # 聚类：不再按 core 精确相等分桶（年份/冠名前缀曾导致同源拆成两组），
    # 改为与已有组比「同源」——只要和组内任一成员同源就并入。
    cores = {i: _signup_core_title(ops[i].get("title", "")) for i in idx}
    groups: list[list[int]] = []
    for i in idx:
        if not cores[i]:
            continue
        target = None
        for g in groups:
            if any(_same_signup_core(cores[i], cores[j]) for j in g):
                target = g
                break
        if target is None:
            groups.append([i])
        else:
            target.append(i)
    drop: set[int] = set()
    for members in groups:
        if len(members) < 2:
            continue
        # 优先保留标题含「报名/招募」的那条，其次信息最全（note 最长）的。
        keep = max(members, key=lambda i: (
            1 if re.search(r"报名|招募", ops[i].get("title", "")) else 0,
            len(ops[i].get("note", "") or ""),
            -i,
        ))
        # event_day 取最晚赛事日；note 合并去重，保留「报到地点」等分散信息。
        days = [str(ops[i].get("event_day") or "")[:10] for i in members]
        days = [d for d in days if d]
        if days:
            ops[keep]["event_day"] = max(days)
        notes: list[str] = []
        for i in members:
            for part in (ops[i].get("note", "") or "").split("；"):
                part = part.strip()
                if part and part not in notes:
                    notes.append(part)
        if notes:
            ops[keep]["note"] = "；".join(notes)
        for i in members:
            if i != keep:
                drop.add(i)
    return [op for i, op in enumerate(ops) if i not in drop]


def notice_to_todo_ops(msg: Message, notices: list[dict], group_name: str) -> list[dict]:
    """通知数组 → 待办写入参数列表。

    每条子通知有独立 ``operation_id``（消息身份 + 子项内容哈希），所以：
    - 同一条消息重复分析不会重复建；
    - 一条消息拆出的多条通知各自成待办；
    - 重复/转发消息里相同子通知按 ``request_hash`` 去重。
    """
    base = message_key(msg)
    ops: list[dict] = []
    seen: set[str] = set()
    # 定时通知白名单必须一路传到写库/审批层：只跳过扫描判重还不够，
    # 否则「晚自习请假」这种每天同文消息仍会被当成改期覆盖旧待办。
    # is_dedup_exempt 内部吞掉配置异常，不会让判定链崩。
    repeat_exempt = is_dedup_exempt(msg)
    _notices = list(notices or [])
    # P0-14：超限截断可观测（在去重前按原始条数上报，与 LLM 输出侧对照）
    if len(_notices) > MAX_NOTICES:
        report_truncation("todo_ops", len(_notices), MAX_NOTICES,
                          [str(a.get("title") or "") for a in _notices[MAX_NOTICES:]])
    for raw_a in _notices[:MAX_NOTICES]:
        # 报名两阶段：报名类的 due_at 改为发布日（今天去报名），
        # 活动举办日存 event_day，供名单命中后派生活动待办。不进去重键。
        try:
            from localdigest.media.signup import apply_signup_timing
            a = apply_signup_timing(msg, raw_a)
        except Exception:  # noqa: BLE001 —— 报名识别失败不影响原判定
            a = raw_a
        title = (a.get("title") or "").strip() or msg.text[:20] or "未命名通知"
        # 规则/模型都没给出时间 → 按消息发送当天（旧行为），不再留空。
        due_at = a.get("due_at") or None
        if not due_at:
            due_at = msg_send_day(msg)
            from localdigest import runlog as _rl
            _rl.log(f"[时间回退 msg#{msg.msg_id}] 原文无时间，截止日按消息发送日 {due_at}")
        note = a.get("note") or ""
        category = a.get("category") or "other"
        importance = a.get("importance") or "mid"
        rh = _sub_hash(title, due_at, note, category, importance)
        if rh in seen:
            continue
        seen.add(rh)
        ops.append({
            "operation_id": f"{base}#{rh[:12]}",
            "request_hash": rh,
            "title": title,
            "due_at": due_at,
            "note": note,
            "category": category,
            "importance": importance,
            "time_expr": a.get("time_expr"),
            "time_confidence": a.get("time_confidence"),
            "time_reason": a.get("time_reason"),
            "is_correction": bool(a.get("is_correction")),
            "is_repeat_exempt": repeat_exempt,
            "source_group": group_name,
            "source_message_key": base,
            "source_sender": msg.sender_nick or msg.sender_uid or "",
            "source_text": msg.text,
            "source_time": msg.time,
            # 动作日 = 消息发布日：报名类事项据此在「今日日程」提醒，
            # due_at 仍是活动日，二者不冲突。
            "action_date": msg_send_day(msg),
            "identity_relevance": a.get("identity_relevance"),
            "related_points": a.get("related_points") or [],
            "unrelated_points": a.get("unrelated_points") or [],
            "relevance_reason": a.get("relevance_reason") or "",
            "suggest_action": a.get("suggest_action"),
            "identity_snapshot": a.get("identity_snapshot") or "",
            "event_day": a.get("event_day") or "",
            "is_signup": bool(a.get("is_signup")),
        })
    # 同消息报名子项归并：报名/开展/赛事只留一条报名审批，避免重复审批。
    return _merge_signup_siblings(ops)


def notice_to_todo_op(msg: Message, analysis: dict, group_name: str) -> dict | None:
    """兼容旧接口：单个判定 dict → 单条待办参数；非通知返回 None。

    ``due_at`` 为空时仍归到消息发送当天（老行为，测试覆盖）。
    """
    if not analysis.get("is_notice"):
        return None
    ops = notice_to_todo_ops(msg, [analysis], group_name)
    if not ops:
        return None
    op = ops[0]
    if not op["due_at"]:
        op["due_at"] = msg_send_day(msg)
    op["operation_id"] = message_key(msg)
    op["request_hash"] = content_hash(msg)
    return op


def _account() -> str:
    from localdigest.account_context import get_account
    return get_account()


def _is_blocked(conn: sqlite3.Connection, rh: str | None,
                source_message_key: str | None) -> bool:
    """P0-7：屏蔽双读——精确 request_hash 或稳定的 source_message_key。

    老库记录没有 source_message_key 列值时退回精确 hash，保证兼容。
    """
    if not rh and not source_message_key:
        return False
    clauses = []
    params: list[str] = []
    if rh:
        clauses.append("request_hash=?")
        params.append(rh)
    if source_message_key:
        clauses.append("source_message_key=?")
        params.append(source_message_key)
    try:
        return conn.execute(
            f"SELECT 1 FROM blocked_hashes WHERE {' OR '.join(clauses)} LIMIT 1",
            params).fetchone() is not None
    except sqlite3.OperationalError:
        # 极简老库缺列：退回只有 request_hash 的查询
        if not rh:
            return False
        return conn.execute(
            "SELECT 1 FROM blocked_hashes WHERE request_hash=? LIMIT 1",
            (rh,)).fetchone() is not None


def is_blocked_op(conn: sqlite3.Connection, op: dict) -> bool:
    """P0-7 公开入口：按待办 op 的 request_hash + 消息身份双读屏蔽表。"""
    return _is_blocked(conn, op.get("request_hash"),
                       op.get("source_message_key"))


def feedback_for_op(conn: sqlite3.Connection, op: dict) -> sqlite3.Row | None:
    """P0-7：反馈双读——优先精确 request_hash，其次同消息的反馈。

    精确 hash 命中优先（ORDER BY 保证）避免一条消息拆多条时子项串味。
    老库缺 source_message_key 列时自动退回仅 hash 匹配。
    """
    rh = op.get("request_hash")
    base = op.get("source_message_key")
    if not rh and not base:
        return None
    try:
        if rh and base:
            return conn.execute(
                "SELECT title, note, category, importance, due_at FROM feedback "
                "WHERE request_hash=? OR source_message_key=? "
                "ORDER BY (request_hash=?) DESC LIMIT 1",
                (rh, base, rh)).fetchone()
        if rh:
            return conn.execute(
                "SELECT title, note, category, importance, due_at FROM feedback "
                "WHERE request_hash=? LIMIT 1", (rh,)).fetchone()
        return conn.execute(
            "SELECT title, note, category, importance, due_at FROM feedback "
            "WHERE source_message_key=? LIMIT 1", (base,)).fetchone()
    except sqlite3.OperationalError:
        # 极简老库缺列
        if not rh:
            return None
        return conn.execute(
            "SELECT title, note, category, importance, due_at FROM feedback "
            "WHERE request_hash=? LIMIT 1", (rh,)).fetchone()


_APPROVAL_RESULTS = ("pending_approval", "approved", "rejected", "blocked")


def has_approval_record(conn: sqlite3.Connection, msg: Message) -> bool:
    """该消息是否已进入审批流程（待决 / 已批准 / 已拒绝 / 已屏蔽）。

    一旦进入审批流程，其审批行就是用户可见的工作产物：重判不得覆盖 result、
    不得因子项哈希变化换新 key，否则表现为「审批项消失 → 重判 → 再送入」循环。
    判定按消息级 base key 做，覆盖一条消息拆出的所有子项（``base#子哈希``）。

    注意：判为非通知写入的 ``ignored`` 不属于审批态——这样「OCR 开启后让此前
    被当作占位文本忽略的媒体消息重新判定」仍然有效。
    """
    base = message_key(msg)
    row = conn.execute(
        "SELECT 1 FROM analysis_log "
        "WHERE (message_key=? OR message_key LIKE ?) "
        "AND result IN ('pending_approval','approved','rejected','blocked') LIMIT 1",
        (base, base + "#%"),
    ).fetchone()
    return row is not None


# --- P0-6：拒绝/屏蔽后对方改正文 → 仅提示待人工恢复 -------------------------
_NEEDS_REVIEW_SUFFIX = "#needs_review"


def approval_gate(conn: sqlite3.Connection, msg: Message) -> str:
    """判定 Short-circuit 策略，返回 ``pass`` / ``skip`` / ``needs_review``。

    - ``pass``：无审批记录，正常判定；
    - ``skip``：approved / pending_approval，或 rejected/blocked 且正文未变；
    - ``needs_review``：rejected/blocked 但正文已变 —— 用户已表明不要这条，
      不擅自恢复审批，只写一条提示由人工决定（见 :func:`mark_needs_review`）。

    正文比对用 analysis_log.content（原文），因为子通知的 request_hash 是
    措辞哈希、改个标点就变，不适合判断「正文是否真的变了」。
    """
    base = message_key(msg)
    rows = conn.execute(
        "SELECT result, content FROM analysis_log "
        "WHERE (message_key=? OR message_key LIKE ?) "
        "AND result IN ('pending_approval','approved','rejected','blocked')",
        (base, base + "#%"),
    ).fetchall()
    if not rows:
        return "pass"
    current = (msg.text or "").strip()
    for row in rows:
        result = row["result"]
        if result in ("pending_approval", "approved"):
            return "skip"  # 已在工作流中，永远短路
        # rejected / blocked：正文变了才提示恢复，否则尊重用户意图保持短路
        if result in ("rejected", "blocked"):
            old = (row["content"] or "").strip()
            if old and old != current:
                return "needs_review"
    return "skip"


def mark_needs_review(conn: sqlite3.Connection, msg: Message) -> None:
    """写一条 ``needs_review`` 提示（独立 key，绝不覆盖原审批行）。

    幂等：同一 key 已存在则不重复写。该记录 result 不在审批态集合里，
    因此 has_approval_record / approval_gate 都不会把它当成审批。
    """
    base = message_key(msg)
    key = base + _NEEDS_REVIEW_SUFFIX
    if conn.execute(
            "SELECT 1 FROM analysis_log WHERE message_key=?", (key,)).fetchone():
        return
    # 优先用完整列（含 migration 列），缺列时退回最小列集
    try:
        conn.execute(
            "INSERT INTO analysis_log"
            "(message_key, account, table_name, peer, group_name, sender, content, "
            " request_hash, is_notice, title, note, result, analyzed_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (key, _account(), msg.table, msg.peer, "",
             msg.sender_nick or msg.sender_uid or "", msg.text,
             content_hash(msg), 1, "变更待人工恢复",
             "用户曾拒绝/屏蔽此通知，对方随后修改了正文。未自动恢复审批，请人工确认。",
             "needs_review", datetime.now(timezone.utc).isoformat()))
    except sqlite3.OperationalError:
        conn.execute(
            "INSERT INTO analysis_log"
            "(message_key, account, table_name, peer, group_name, sender, content, "
            " request_hash, is_notice, title, result, analyzed_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (key, _account(), msg.table, msg.peer, "",
             msg.sender_nick or msg.sender_uid or "", msg.text,
             content_hash(msg), 1, "变更待人工恢复",
             "needs_review", datetime.now(timezone.utc).isoformat()))
    conn.commit()


def find_related_existing(conn: sqlite3.Connection, acct: str, group: str,
                          title: str) -> dict | None:
    """找同事件已存在的项（已审批待办 / 未审批判定），供修改分流用。

    返回 ``{"kind": "todo"|"pending", "key": str, "similarity": float}``，
    找不到返回 None。已审批优先（notice_events 索引 + 同群待办标题相似），
    其次待审批队列（同群 pending_approval）。相似度用全局阈值二次校验；
    归一后不足 3 字直接放弃，避免「通知」「参会」这类泛词误并不同事项。
    """
    norm = _normalized_event_title(title)
    if len(norm) < 3:
        return None
    threshold = title_similarity_threshold()

    # 1) 已审批：先走 notice_events 索引，再退回同群 agent 待办标题相似
    try:
        ekey = _event_key(acct, group, title)
        row = conn.execute(
            "SELECT current_todo_id FROM notice_events WHERE event_key=? AND account=?",
            (ekey, acct)).fetchone()
        if row and row[0]:
            todo = conn.execute(
                "SELECT id FROM todos WHERE id=? AND removed=0", (row[0],)).fetchone()
            if todo:
                return {"kind": "todo", "key": todo["id"], "similarity": 1.0}
    except sqlite3.OperationalError:
        pass
    try:
        rows = conn.execute(
            "SELECT id, title FROM todos WHERE removed=0 AND account=? "
            "AND source_group=? ORDER BY rowid DESC LIMIT 60",
            (acct, group)).fetchall()
    except sqlite3.OperationalError:
        rows = []
    for r in rows:
        t = _normalized_event_title(r["title"] or "")
        if len(t) < 3:
            continue
        ratio = difflib.SequenceMatcher(None, norm, t).ratio()
        if ratio >= threshold:
            return {"kind": "todo", "key": r["id"], "similarity": ratio}

    # 2) 未审批：同群 pending_approval 行标题相似
    try:
        rows = conn.execute(
            "SELECT message_key, title FROM analysis_log "
            "WHERE result='pending_approval' AND group_name=? AND account=? "
            "ORDER BY analyzed_at DESC LIMIT 60",
            (group, acct)).fetchall()
    except sqlite3.OperationalError:
        return None
    for r in rows:
        t = _normalized_event_title(r["title"] or "")
        if len(t) < 3:
            continue
        ratio = difflib.SequenceMatcher(None, norm, t).ratio()
        if ratio >= threshold:
            return {"kind": "pending", "key": r["message_key"], "similarity": ratio}
    return None


def _merge_pending_analysis(conn: sqlite3.Connection, message_key: str,
                            op: dict, msg: Message) -> bool:
    """把新通知并进已有审批消息，不新增一条审批项。

    原审批行的身份（message_key）保持不变，只更新标题/要点/截止时间；
    新消息原文以「—— 修改 <时间> ——」分隔追加到 content，审批时能看到
    完整证据链。返回 False 表示原行已消失，调用方应退回普通新建路径。
    """
    row = conn.execute(
        "SELECT content, note, message_key FROM analysis_log WHERE message_key=?",
        (message_key,)).fetchone()
    if row is None:
        return False
    # 来源护栏：只合并「同一条源消息」的措辞变体。跨天同标题消息必须
    # 留下独立审批项，不能悄悄改掉旧审批行的截止时间。
    old_base = (row["message_key"] or "").split("#", 1)[0]
    new_base = str(op.get("source_message_key") or "")
    # 只对生产环境的 sha256 消息身份做来源隔离；老库/测试里的自定义 key
    # 不是 hash，保持原有归并行为，避免误伤历史数据。
    if (re.fullmatch(r"[0-9a-f]{64}", old_base)
            and re.fullmatch(r"[0-9a-f]{64}", new_base)
            and old_base != new_base):
        return False
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    fresh = (msg.text or "").strip()
    old = (row["content"] or "").strip()
    if fresh and fresh not in old:
        merged = f"{old}\n—— 修改 {stamp} ——\n{fresh}" if old else fresh
    else:
        merged = old
    note = str(op.get("note") or "").strip() or str(row["note"] or "")
    conn.execute(
        "UPDATE analysis_log SET title=?, note=?, due_at=?, content=?, "
        "request_hash=?, analyzed_at=? WHERE message_key=?",
        (op.get("title") or "", note, op.get("due_at") or None, merged,
         op.get("request_hash") or "", datetime.now(timezone.utc).isoformat(),
         message_key))
    conn.commit()
    return True


def _record_analysis(conn: sqlite3.Connection, msg: Message, group_name: str,
                     analysis: dict, result: str, todo_id: str | None,
                     key: str | None = None, request_hash: str | None = None,
                     correction_target_id: str | None = None) -> None:
    """把一次 LLM 判定落进 analysis_log（收件箱 / 审批队列数据源）。

    多通知拆分时，每条子通知用独立的 ``key``（消息身份 + 子项哈希）各记一行，
    审批队列才能逐条批准/拒绝。
    ``correction_target_id`` 非空时标记该行是改期项，approve() 据此更新原待办。
    """
    key = key or message_key(msg)
    rh = request_hash if request_hash is not None else content_hash(msg)
    is_corr = bool(analysis.get("is_correction"))
    base = (key, _account(), msg.table, msg.peer, group_name,
            msg.sender_nick or msg.sender_uid or "", msg.text, rh,
            1 if analysis.get("is_notice") else 0,
            analysis.get("title"), analysis.get("note") or "",
            analysis.get("category"), analysis.get("importance"),
            analysis.get("due_at"), result, todo_id,
            datetime.now(timezone.utc).isoformat())
    corr = (1 if is_corr else 0, correction_target_id)
    # 身份关联字段：证据用 JSON 文本入库；不参与 request_hash / _sub_hash。
    identity = (
        analysis.get("identity_relevance"),
        json.dumps(_identity_points(analysis.get("related_points")), ensure_ascii=False),
        json.dumps(_identity_points(analysis.get("unrelated_points")), ensure_ascii=False),
        analysis.get("relevance_reason") or "",
        analysis.get("suggest_action"),
        analysis.get("identity_snapshot") or "",
    )
    # 报名两阶段（不进 request_hash / _sub_hash）：activity 举办日 + 是否报名类
    signup = (
        analysis.get("event_day") or "",
        1 if analysis.get("is_signup") else 0,
    )
    # 名单核对三列（不进 request_hash / _sub_hash）
    name_list = (
        analysis.get("name_list_result"),
        json.dumps(analysis.get("name_list_matches") or [], ensure_ascii=False)
        if isinstance(analysis.get("name_list_matches"), list)
        else (analysis.get("name_list_matches") or "[]"),
        analysis.get("name_list_summary") or "",
    )
    # 重新判定保护：同一消息再次进入判定链（富化失败重试成功、媒体开关变化、
    # 派生重算等）时，ON CONFLICT 会整行覆盖。若旧行还在审批队列（pending_approval）
    # 而新判定想把它降级成非通知/低相关，用户「未看待办」会凭空消失且无法找回；
    # 已批准/已屏蔽等终态行同理不能被重判改写。判定升级（ignored → pending）仍允许。
    try:
        _old = conn.execute(
            "SELECT result FROM analysis_log WHERE message_key=?", (key,)).fetchone()
    except sqlite3.OperationalError:
        _old = None
    if _old is not None:
        _prev = str(_old[0] or "")
        if _prev in ("approved", "blocked", "rejected", "needs_review"):
            return  # 终态行不动（对应待办已存在，重判无新信息）
        if _prev == "pending_approval" and result != "pending_approval":
            return  # 待审批项不降级：保留原审批，等用户批准/拒绝
    try:
        # 最新库：改期两列 + 身份关联六列 + 名单核对三列 + 报名两阶段两列
        conn.execute(
            "INSERT INTO analysis_log"
            "(message_key, account, table_name, peer, group_name, sender, content, request_hash, "
            "is_notice, title, note, category, importance, due_at, result, todo_id, analyzed_at, "
            "is_correction, correction_target_id, identity_relevance, related_points, "
            "unrelated_points, relevance_reason, suggest_action, identity_snapshot, "
            "name_list_result, name_list_matches, name_list_summary, event_day, is_signup) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(message_key) DO UPDATE SET "
            "group_name=excluded.group_name, sender=excluded.sender, content=excluded.content, "
            "request_hash=excluded.request_hash, is_notice=excluded.is_notice, "
            "title=excluded.title, note=excluded.note, category=excluded.category, "
            "importance=excluded.importance, due_at=excluded.due_at, result=excluded.result, "
            "todo_id=excluded.todo_id, analyzed_at=excluded.analyzed_at, "
            "is_correction=excluded.is_correction, "
            "correction_target_id=excluded.correction_target_id, "
            "identity_relevance=excluded.identity_relevance, "
            "related_points=excluded.related_points, "
            "unrelated_points=excluded.unrelated_points, "
            "relevance_reason=excluded.relevance_reason, "
            "suggest_action=excluded.suggest_action, "
            "identity_snapshot=excluded.identity_snapshot, "
            "name_list_result=excluded.name_list_result, "
            "name_list_matches=excluded.name_list_matches, "
            "name_list_summary=excluded.name_list_summary, "
            "event_day=excluded.event_day, is_signup=excluded.is_signup",
            base + corr + identity + name_list + signup)
    except sqlite3.OperationalError:
        try:
            # 中间态库：改期两列 + 身份关联六列，无名单列
            conn.execute(
                "INSERT INTO analysis_log"
                "(message_key, account, table_name, peer, group_name, sender, content, request_hash, "
                "is_notice, title, note, category, importance, due_at, result, todo_id, analyzed_at, "
                "is_correction, correction_target_id, identity_relevance, related_points, "
                "unrelated_points, relevance_reason, suggest_action, identity_snapshot) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(message_key) DO UPDATE SET "
                "group_name=excluded.group_name, sender=excluded.sender, content=excluded.content, "
                "request_hash=excluded.request_hash, is_notice=excluded.is_notice, "
                "title=excluded.title, note=excluded.note, category=excluded.category, "
                "importance=excluded.importance, due_at=excluded.due_at, result=excluded.result, "
                "todo_id=excluded.todo_id, analyzed_at=excluded.analyzed_at, "
                "is_correction=excluded.is_correction, "
                "correction_target_id=excluded.correction_target_id, "
                "identity_relevance=excluded.identity_relevance, "
                "related_points=excluded.related_points, "
                "unrelated_points=excluded.unrelated_points, "
                "relevance_reason=excluded.relevance_reason, "
                "suggest_action=excluded.suggest_action, "
                "identity_snapshot=excluded.identity_snapshot",
                base + corr + identity)
        except sqlite3.OperationalError:
            # 中间态库：有改期列、无身份列
            conn.execute(
                "INSERT INTO analysis_log"
                "(message_key, account, table_name, peer, group_name, sender, content, request_hash, "
                "is_notice, title, note, category, importance, due_at, result, todo_id, analyzed_at, "
                "is_correction, correction_target_id) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(message_key) DO UPDATE SET "
                "group_name=excluded.group_name, sender=excluded.sender, content=excluded.content, "
                "request_hash=excluded.request_hash, is_notice=excluded.is_notice, "
                "title=excluded.title, note=excluded.note, category=excluded.category, "
                "importance=excluded.importance, due_at=excluded.due_at, result=excluded.result, "
                "todo_id=excluded.todo_id, analyzed_at=excluded.analyzed_at, "
                "is_correction=excluded.is_correction, "
                "correction_target_id=excluded.correction_target_id",
                base + corr)
        except sqlite3.OperationalError:
            # 老库/测试极简库：退回原 17 列写法（功能不受影响）
            conn.execute(
                "INSERT INTO analysis_log"
                "(message_key, account, table_name, peer, group_name, sender, content, request_hash, "
                "is_notice, title, note, category, importance, due_at, result, todo_id, analyzed_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(message_key) DO UPDATE SET "
                "group_name=excluded.group_name, sender=excluded.sender, content=excluded.content, "
                "request_hash=excluded.request_hash, is_notice=excluded.is_notice, "
                "title=excluded.title, note=excluded.note, category=excluded.category, "
                "importance=excluded.importance, due_at=excluded.due_at, result=excluded.result, "
                "todo_id=excluded.todo_id, analyzed_at=excluded.analyzed_at",
                base)
    conn.commit()


def upsert_notice_todo(conn: sqlite3.Connection, op: dict,
                       require_approval: bool = False) -> str:
    """幂等写入一条待办。

    返回 'created' / 'skipped' / 'skipped_dedup' / 'blocked' / 'updated' /
    'needs_time_approval'：
      - updated：直接调用（如校验工具）时改期覆盖旧待办时间；
      - needs_time_approval：生产链路 require_approval=True 时，改期先落审批，
        批准后由 approval._approve_correction 更新旧待办；
      - operation_id：同一条消息重复分析不重复建 → skipped；
      - blocked_hashes：用户删过的内容 → blocked；
      - request_hash / 同群同事件同截止：重复转发 → skipped_dedup。

    定时白名单消息（is_repeat_exempt）永远不走改期归并，避免跨天同文通知
    被覆盖成同一条待办。
    """
    oid = op["operation_id"]
    acct = _account()
    if conn.execute("SELECT 1 FROM todos WHERE operation_id=?", (oid,)).fetchone():
        return "skipped"

    # P0-7：双读——措辞漂移后 request_hash 会变，靠消息身份也能命中屏蔽
    if is_blocked_op(conn, op):
        return "blocked"

    # ---- 改期归并：找到同一事件的旧待办 → 覆盖时间，不新建 ------------------
    # 定时白名单消息例外：每天同文通知即使被误标 is_correction 也要各建一份。
    if op.get("is_correction") and not op.get("is_repeat_exempt"):
        norm = _normalized_event_title(op.get("title", ""))
        ekey = _event_key(acct, op.get("source_group", ""), op.get("title", ""))
        found = _find_event_todo(conn, ekey, acct, op.get("source_group", ""), norm)
        if found:
            todo_id, old_due = found
            new_due = op.get("due_at") or None
            old_due_s, new_due_s = (old_due or "")[:10], (new_due or "")[:10]
            if old_due_s != new_due_s:
                # 用户约定：修改时间必须审批。生产链路先落审批行，不直接改旧待办；
                # 直接调用（工具/测试）保留旧行为，传参即可显式选择。
                if require_approval:
                    op["correction_target_id"] = todo_id
                    return "needs_time_approval"
                # 时间真的变了 → 覆盖 + 记历史
                # 以「待办已有 note」为累积基底（含前几次改期的原文证据链），
                # 再追加本次的 change + 改期原文；LLM 新 note 附在最后作为最新描述。
                try:
                    existing_note = conn.execute(
                        "SELECT note FROM todos WHERE id=?", (todo_id,)).fetchone()[0] or ""
                except Exception:  # noqa: BLE001
                    existing_note = ""
                fresh = (op.get("note") or "").strip()
                base = existing_note
                if fresh and fresh not in base:
                    base = f"{fresh}；{base}".strip("；")
                new_note = _append_change_note(
                    base, old_due, new_due,
                    source_text=op.get("source_text", ""),
                    msg_time=op.get("source_time"))
                try:
                    conn.execute(
                        "UPDATE todos SET due_at=?, note=?, time_expr=?, "
                        "time_confidence=?, time_reason=?, updated_at=datetime('now') "
                        "WHERE id=?",
                        (new_due, new_note, op.get("time_expr"),
                         op.get("time_confidence"), op.get("time_reason"), todo_id))
                except sqlite3.OperationalError:
                    # 老库/简化库无新列：退化为只更新必要字段
                    try:
                        conn.execute(
                            "UPDATE todos SET due_at=?, note=?, updated_at=datetime('now') "
                            "WHERE id=?",
                            (new_due, new_note, todo_id))
                    except sqlite3.OperationalError:
                        conn.execute(
                            "UPDATE todos SET due_at=?, note=? WHERE id=?",
                            (new_due, new_note, todo_id))
                try:
                    conn.execute(
                        "INSERT INTO notice_event_history"
                        "(event_key, old_due, new_due, source_message_key, source_text, changed_at) "
                        "VALUES (?,?,?,?,?,datetime('now'))",
                        (ekey, old_due, new_due, op.get("source_message_key"),
                         (op.get("source_text") or "")[:300]))
                    conn.execute(
                        "INSERT INTO notice_events"
                        "(event_key, current_todo_id, account, source_group, "
                        " normalized_title, updated_at) VALUES (?,?,?,?,?,datetime('now')) "
                        "ON CONFLICT(event_key) DO UPDATE SET "
                        "current_todo_id=excluded.current_todo_id, "
                        "normalized_title=excluded.normalized_title, "
                        "updated_at=excluded.updated_at",
                        (ekey, todo_id, acct, op.get("source_group", ""), norm))
                except sqlite3.Error:
                    pass  # 老库无事件表：覆盖主记录仍生效，仅历史/索引缺失
                # P2-E：改期消息也关联到同一待办（一条待办↔多条来源消息）
                try:
                    from localdigest.todos.store import link_todo_message
                    link_todo_message(conn, todo_id, op.get("source_message_key"),
                                      acct, "correction")
                except Exception:  # noqa: BLE001
                    pass
                conn.commit()
                op["updated_todo_id"] = todo_id
                return "updated"
            # 时间没变（同事件同截止）→ 当作重复
            return "skipped_dedup"
    # 近似重复：只在「同一条源消息」内合并措辞变体。
    # 小模型不同轮次会给同一条消息起不同标题，需要相似度兜住；
    # 但不同消息（例如每天定时发的一模一样的通知）必须各建一份待办，
    # 否则「同群 + 同截止 + 相似标题」会把跨天的重复通知全并成一条。
    src_key = op.get("source_message_key") or ""
    rows = conn.execute(
        "SELECT title, due_at, source_message_key FROM todos "
        "WHERE removed=0 AND id LIKE 'agent:%' "
        "AND account=? AND source_group=? AND IFNULL(due_at,'')=IFNULL(?,'')",
        (acct, op.get("source_group", ""), op["due_at"]),
    ).fetchall()
    new_item = {"title": op["title"], "due_at": op["due_at"]}
    for row in rows:
        other_key = row["source_message_key"] or ""
        # 来源不同 → 不是同一条消息的措辞变体，各自保留。
        if src_key and other_key and src_key != other_key:
            continue
        title, due = row["title"], row["due_at"]
        if _same_event({"title": title, "due_at": due}, new_item):
            return "skipped_dedup"

    # P0-7 重构时把上面的 rh 定义一并删掉，而这里仍在用 → NameError 直接吞掉
    # 所有正常写库（日志里的「判定/写库失败：name 'rh' is not defined」）。
    rh = op.get("request_hash")
    if rh and conn.execute(
            "SELECT 1 FROM todos WHERE request_hash=? AND removed=0 AND account=? "
            "AND (source_message_key=? OR IFNULL(source_message_key,'')='')",
            (rh, acct, src_key)).fetchone():
        return "skipped_dedup"

    # operation_id 末尾是子通知哈希；必须整段参与 id，否则同消息的多条子通知会撞主键
    tid = "agent:" + oid
    # 名单核对结论追加到备注（与审批路径一致）
    final_note = op["note"]
    if op.get("name_list_summary"):
        try:
            from localdigest.media.name_list import append_to_note
            final_note = append_to_note(final_note, {
                "name_list_summary": op["name_list_summary"]})
        except Exception:  # noqa: BLE001
            pass
    _base_cols = ("id, operation_id, request_hash, title, due_at, note, source_group, "
                  "source_message_key, source_sender, source_text, category, importance, account")
    _base_vals = (tid, oid, op["request_hash"], op["title"], op["due_at"],
                  final_note, op["source_group"], op["source_message_key"],
                  op.get("source_sender", ""), op.get("source_text", ""),
                  op["category"], op["importance"], acct)
    try:
        # 优先连时间溯源 + 动作日 + 活动举办日一起写（生产库已迁移这些列）
        conn.execute(
            f"INSERT INTO todos ({_base_cols}, time_expr, time_confidence, time_reason, action_date, event_day) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(operation_id) DO NOTHING",
            _base_vals + (op.get("time_expr"), op.get("time_confidence"),
                          op.get("time_reason"), op.get("action_date"),
                          op.get("event_day") or ""))
    except sqlite3.OperationalError:
        try:
            # 中间态库：有时间溯源/动作日列，无 event_day
            conn.execute(
                f"INSERT INTO todos ({_base_cols}, time_expr, time_confidence, time_reason, action_date) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(operation_id) DO NOTHING",
                _base_vals + (op.get("time_expr"), op.get("time_confidence"),
                              op.get("time_reason"), op.get("action_date")))
        except sqlite3.OperationalError:
            # 老库/简化库无时间溯源列 → 退回基础列
            conn.execute(
                f"INSERT INTO todos ({_base_cols}) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(operation_id) DO NOTHING",
                _base_vals)
    conn.commit()
    # 手机日历/实时推送钩子（无回调时零副作用）
    try:
        from localdigest.sync.hooks import notify as _notify_todo_change
        _notify_todo_change(tid, "upsert")
    except Exception:  # noqa: BLE001
        pass

    # P2-E：多对多溯源——主消息 + 可能的改期消息都关联到该待办（旁路，异常全吞）
    try:
        from localdigest.todos.store import link_todo_message
        link_todo_message(conn, tid, op.get("source_message_key"), acct, "source")
        for _mk in (op.get("source_message_keys") or []):
            link_todo_message(conn, tid, _mk, acct, "source")
    except Exception:  # noqa: BLE001
        pass

    # 新建成功后登记事件身份，供后续改期消息命中（老库无表则忽略）
    try:
        norm = _normalized_event_title(op.get("title", ""))
        ekey = _event_key(acct, op.get("source_group", ""), op.get("title", ""))
        conn.execute(
            "INSERT INTO notice_events"
            "(event_key, current_todo_id, account, source_group, normalized_title, updated_at) "
            "VALUES (?,?,?,?,?,datetime('now')) "
            "ON CONFLICT(event_key) DO UPDATE SET "
            "current_todo_id=excluded.current_todo_id, updated_at=excluded.updated_at",
            (ekey, tid, acct, op.get("source_group", ""), norm))
        conn.commit()
    except sqlite3.Error:
        pass
    return "created"


def apply_notices(conn: sqlite3.Connection, msg: Message, notices: list[dict],
                  group_name: str, auto_approve: bool,
                  extra_analysis: dict | None = None) -> list[str]:
    """把一次 LLM 判定结果落库（反馈修正 → 去重写待办/审批 → 判定日志）。

    从 ``run_pipeline`` 的 handler 里抽出：采集管道（pipeline/collect.py）与
    旧入口共用同一份写库语义，避免两套实现漂移。
    调用方负责随后 ``store.mark_analyzed(msg)``。

    ``extra_analysis``：非通知消息（如名单图被判 ignored）也要留痕的附加
    字段（名单核对结果等），仅合并进 ignored 记录，不参与去重/待办。
    """
    # 修复 A（最后一道防线）：已进入审批流程的消息不再覆盖其审批行。
    # P0-6：rejected/blocked 且正文变化 → 只写 needs_review 提示，不擅自恢复。
    _gate = approval_gate(conn, msg)
    if _gate == "skip":
        return []
    if _gate == "needs_review":
        mark_needs_review(conn, msg)
        return []

    ops = notice_to_todo_ops(msg, notices, group_name)

    # P0-7 反向学习：优先精确 request_hash，措辞漂移后退回消息身份匹配
    for op in ops:
        fb = feedback_for_op(conn, op)
        if fb:
            if fb["title"]:
                op["title"] = fb["title"]
            if fb["note"]:
                op["note"] = fb["note"]
            if fb["category"]:
                op["category"] = fb["category"]
            if fb["importance"]:
                op["importance"] = fb["importance"]
            if fb["due_at"] is not None:
                op["due_at"] = fb["due_at"]

    if not ops:
        ignored = {"is_notice": False}
        if extra_analysis:
            ignored.update(extra_analysis)
        _record_analysis(conn, msg, group_name, ignored,
                         "ignored", None)
        return []

    results: list[str] = []
    for op in ops:
        result = "ignored"
        todo_id = None
        correction_target_id: str | None = None
        change_type = ""
        target_key: str | None = None
        if auto_approve:
            # 生产链路一律要求改期先审批：即使开自动审批，也不静默改截止时间。
            result = upsert_notice_todo(conn, op, require_approval=True)
            if result == "needs_time_approval":
                result = "pending_approval"
                correction_target_id = op.get("correction_target_id")
            elif result == "created":
                todo_id = "agent:" + op["operation_id"]
            elif result == "updated":
                # 兼容直接调用（工具/测试）的旧返回值
                todo_id = op.get("updated_todo_id")
            elif result == "skipped_dedup":
                row = conn.execute(
                    "SELECT id FROM todos WHERE request_hash=? AND removed=0 "
                    "AND account=? LIMIT 1",
                    (op["request_hash"], _account()),
                ).fetchone()
                todo_id = row[0] if row else None
        else:
            result = "pending_approval"
            acct = _account()
            group = op.get("source_group", "")
            norm = _normalized_event_title(op.get("title", ""))

            if op.get("is_repeat_exempt"):
                # 定时白名单消息：不并进旧审批行、也不标成改期，
                # 每天各生成一条独立待审批项。
                pass
            elif op.get("is_correction"):
                # 改期链路：保持原行为，approve() 走归并更新原待办。
                try:
                    ekey = _event_key(acct, group, op.get("title", ""))
                    found = _find_event_todo(conn, ekey, acct, group, norm)
                    if found:
                        correction_target_id = found[0]
                except Exception:  # noqa: BLE001 —— 查不到就当普通审批项处理
                    pass
            else:
                # 修改分流：排除 is_correction，避免与改期语义冲突。
                rel = find_related_existing(conn, acct, group, op.get("title", ""))
                if rel and rel["kind"] == "pending":
                    # 原项未审批 → 直接改原审批消息，本条不再写 analysis_log
                    if _merge_pending_analysis(conn, rel["key"], op, msg):
                        results.append("merged_into_pending")
                        continue
                elif rel and rel["kind"] == "todo":
                    # 原项已审批成待办 → 生成标注「修改」的审批项，批准时更新原待办
                    change_type = "modification"
                    target_key = rel["key"]

        _record_analysis(
            conn, msg, group_name,
            {
                "is_notice": True,
                "title": op["title"],
                "note": op["note"],
                "category": op["category"],
                "importance": op["importance"],
                "due_at": op["due_at"],
                "is_correction": bool(op.get("is_correction")),
                "identity_relevance": op.get("identity_relevance"),
                "related_points": op.get("related_points") or [],
                "unrelated_points": op.get("unrelated_points") or [],
                "relevance_reason": op.get("relevance_reason") or "",
                "suggest_action": op.get("suggest_action"),
                "identity_snapshot": op.get("identity_snapshot") or "",
                "event_day": op.get("event_day") or "",
                "is_signup": bool(op.get("is_signup")),
            },
            result, todo_id,
            key=op["operation_id"], request_hash=op["request_hash"],
            correction_target_id=correction_target_id)
        if change_type and target_key:
            # 标记「修改」审批项：批准后更新原待办而非新建（老库缺列则降级为普通项）
            try:
                conn.execute(
                    "UPDATE analysis_log SET change_type=?, target_key=? WHERE message_key=?",
                    (change_type, target_key, op["operation_id"]))
                conn.commit()
            except sqlite3.OperationalError:
                pass
        results.append(result)
    return results


def run_pipeline(msg_db_path: str | Path,
                 store: ProcessingStore,
                 backend: LLMBackend,
                 group_names: dict[str, str] | None = None,
                 todo_db: str = "data/digest.sqlite3",
                 only_peers: set[str] | None = None,
                 min_time: int | None = None,
                 auto_approve: bool = True,
                 wechat_msg_db: str | None = None,
                 wechat_names: dict[str, str] | None = None,
                 qq_account: str = "", wechat_account: str = "",
                 backend_factory=None) -> ScanResult:
    """增量扫描 + LLM 分析 + 幂等写待办，一气呵成（QQ + 可选微信）。

    group_names: 群号/好友 → 显示名（用于 prompt 上下文，缺省用 peer 原值）。
    only_peers / min_time：监听范围（QQ 扫描透传；微信按 ``wx:`` 前缀过滤）。
    wechat_msg_db / wechat_names：可选微信明文库 + 显示名，一并扫描。
    auto_approve：True 时判定为通知立即写待办；False 时进审批队列。
    返回 scan_once 的结果（total / pending）。
    """
    group_names = group_names or {}
    if wechat_names:
        for k, v in wechat_names.items():
            group_names.setdefault("wx:" + k, v)  # 微信 peer 带 wx: 前缀
    from localdigest.core.messages import get_account, set_account
    from localdigest.account_context import restore_after_pipeline
    from localdigest import runlog

    prompt_tpl = prompts.effective_prompt()
    prev_account = get_account()
    todo_conn = sqlite3.connect(todo_db)
    todo_conn.row_factory = sqlite3.Row
    try:
        def handler(msg: Message) -> None:
            gname = group_names.get(msg.peer, msg.peer)
            # 修复 A + P0-6：审批态短路；rejected/blocked 且正文变化只写提示
            _gate = approval_gate(todo_conn, msg)
            if _gate == "skip":
                store.mark_analyzed(msg)
                return
            if _gate == "needs_review":
                mark_needs_review(todo_conn, msg)
                store.mark_analyzed(msg)
                return
            b = backend
            if backend_factory is not None:
                b = backend_factory()
            # 改期消息：查同群已有事项标题喂给模型，让它沿用被改通知的标题，
            # 否则「更正：时间改为下周三」模型会瞎编标题，写库层事件归并就匹配不上。
            # 标题来源是 notice_events 全量未完结事件（不受最近5条/时间限制）。
            history_titles: list[str] | None = None
            try:
                from localdigest.llm.timeparse import is_correction as _is_corr
                if _is_corr(msg.text):
                    history_titles = recent_notice_titles(
                        todo_conn, get_account(), gname) or None
            except sqlite3.Error:
                pass
            try:
                notices = analyze_message(b, msg, gname, prompt_tpl,
                                          history_titles=history_titles)
            except Exception as e:  # noqa: BLE001 —— LLM 失败：消息留 pending，退避后重试
                from localdigest import runlog
                runlog.error(f"LLM 判定失败，稍后重试：{type(e).__name__}: {e}")
                mark_failed = getattr(store, "mark_failed", None)
                if callable(mark_failed):
                    mark_failed(msg)
                raise
            apply_notices(todo_conn, msg, notices, gname, auto_approve)
            store.mark_analyzed(msg)

        _pipeline_account = [qq_account]
        set_account(qq_account)
        result = scan_once(msg_db_path, store, handler,
                           only_peers=only_peers, min_time=min_time)
        from localdigest import runlog
        runlog.log(f"QQ 扫描：共 {result.total} 条，需处理 {result.pending} 条")

        # 微信扫描：从明文库遍历文本消息，同一 handler 判定
        if wechat_msg_db and Path(wechat_msg_db).exists():
            from localdigest.core.wechat_messages import iter_wechat_messages
            _pipeline_account[0] = wechat_account
            set_account(wechat_account)
            # P0-18：min_time 下推到仓储层；Python 层再过滤一次保证兼容/幂等。
            wm = iter_wechat_messages(wechat_msg_db, min_time=min_time)
            if min_time is not None:
                wm = (m for m in wm if m.time >= min_time)
            if only_peers is not None:
                wx_allowed = {p for p in only_peers if p.startswith("wx:")}
                wm = (m for m in wm if m.peer in wx_allowed)
            r2 = scan_once(wechat_msg_db, store, handler, messages=wm)
            from localdigest import runlog
            runlog.log(f"微信扫描：共 {r2.total} 条，需处理 {r2.pending} 条")
            result = ScanResult(
                total=result.total + r2.total,
                pending=result.pending + r2.pending,
                last_msg_id=max(result.last_msg_id, r2.last_msg_id))
        return result
    finally:
        restore_after_pipeline(prev_account, _pipeline_account[0])
        todo_conn.close()