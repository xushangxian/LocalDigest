"""单轮采集管道：源 → 判重 → LLM → 幂等写待办 → 推送。

设计约束（阶段 4）：
- **纯管道**：不持有互斥锁、不留模块级状态、不启动后台线程、不做密钥重试；
  并发互斥与循环节拍在 ``runtime/collector_loop.py``。
- 入参都是「可替换的能力」：消息源、台账、判定器、待办库、推送器。
  测试可传 Fake，不启动 Frida/SQLCipher。
- 写待办必须经 ``upsert_notice_todo``（不变量 1）；账号前缀由调用方设置
  ``account_context`` 决定（不变量 2）。
"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import asdict, dataclass, field
from typing import Callable, Iterable, Protocol

from localdigest.core.parsers.messages import Message
from localdigest.llm.pipeline import apply_notices
from localdigest.processing.scheduler import scan_once


def _media_signature(media_config: dict | None) -> str:
    """富化能力指纹：OCR/ASR/附件开关 + ASR 模型任一变化即改变。

    参与媒体消息的判重键。这样「之前 OCR 关闭时被当作占位文本分析过的图片」，
    在用户开启 OCR 后会因指纹变化被重新判定，不再被永久跳过。
    """
    if not media_config:
        return ""
    return "|".join((
        "ocr1" if media_config.get("ocr_enabled") else "ocr0",
        "asr1" if media_config.get("asr_enabled") else "asr0",
        "att1" if media_config.get("attachment_enabled") else "att0",
        "wxm1" if media_config.get("wechat_media_enabled") else "wxm0",
        f"m={media_config.get('asr_model_size') or 'small'}",
    ))


def identity_exempt_from_drop(text: str, identity: dict | None) -> str | None:
    """P4 身份豁免：命中身份信号的消息不得被分类器 drop，必须进判定层。

    分类器只判「是不是通知」，窗口里的身份已脱敏成 ``<PERSON_n>``，看不出
    「跟我有没有关」。而身份的三处消费（名单图 match_name_list、点名放宽
    rule_based_notice、LLM 的 identity_relevance）全在 ``_judge_and_store`` 里——
    分类器一旦 drop，这些判定就被短路。所以带身份信号的消息一律豁免。

    用**富化后的原始 text** 判定（名字/名单标记都还在），不能用 build_window
    的脱敏窗口。识别两类信号：
      1. 名单图标记 ``[名单/图片文字识别]``：必须走名单核对 + 派生活动待办；
      2. 正文出现本群 display / aliases（逗号分隔串，逐个 match）：@我/点名我。

    Args:
        text: 富化后的消息正文（未脱敏）。
        identity: ``identities.get(msg.peer)``，形如 ``{display, aliases, role}``。

    Returns:
        命中的原因字符串，或 None（无身份信号，可正常走分类器）。
    """
    content = str(text or "")
    if "[名单/图片文字识别]" in content:
        return "名单图"
    ident = identity or {}
    names: list[str] = []
    display = str(ident.get("display") or "").strip()
    if display:
        names.append(display)
    aliases = ident.get("aliases") or ""
    # aliases 落盘为逗号分隔串（GUI identity_map），兼容 list 以防手改配置。
    if isinstance(aliases, str):
        names.extend(p.strip() for p in aliases.replace("，", ",").split(","))
    else:
        names.extend(str(a).strip() for a in aliases)
    for name in names:
        # 单字/空串过于常见（如「明」「1」），会误豁免大量消息，放宽过滤器形同虚设。
        if len(name) >= 2 and name in content:
            return f"点名「{name}」"
    return None


def in_time_range(ts: int, cfg: dict | None,
                  global_min_time: int | None = None) -> bool:
    """P0-18：时间范围判定，区间统一左闭右开 ``[start, end)``。

    单群时段是对全局的「覆盖」而非「替换」：起始留空 → 继承全局 min_time；
    结束留空 → 无上限。边界消息（正好等于 end）被排除，避免与仓储层下推的
    ``create_time >= min_time`` 语义冲突导致重复。
    """
    if cfg is None:
        return global_min_time is None or ts >= global_min_time
    start = cfg.get("start")
    if start is None:
        start = global_min_time
    end = cfg.get("end")
    if start is not None and ts < start:
        return False
    if end is not None and ts >= end:
        return False
    return True


# ---------------------------------------------------------------- 端口

class MessageSource(Protocol):
    def peers(self, only_peers: set[str] | None = None) -> Iterable[Message]:
        """当前账号可读的 QQ 消息流。"""

    def wechat_messages(self, only_peers: set[str] | None = None) -> Iterable[Message] | None:
        """当前账号可读的微信消息流；未解密时返回 None。"""

    def dingtalk_messages(self, only_peers: set[str] | None = None) -> Iterable[Message] | None:
        """当前账号可读的钉钉消息流；未解密时返回 None（可选方法）。"""


class Ledger(Protocol):
    def record(self, msg: Message, media_signature: str = ""): ...
    def mark_analyzed(self, msg: Message) -> None: ...
    def record_scan(self, last_msg_id: int, total: int, pending: int) -> None: ...
    # P1 影子落库：可选方法，用 getattr 探测，Fake / 老实现不接也不影响判定链
    def shadow_extract(self, msg: Message, status: str,
                       confidence: float | None = None) -> None: ...
    def shadow_training(self, msg: Message, group_name: str, notices: list[dict],
                        history_titles: list[str] | None = None,
                        identity: dict | None = None,
                        source: str = "llm") -> None: ...
    def close(self) -> None: ...


class Judge(Protocol):
    def analyze(self, msg: Message, group_name: str) -> list[dict]:
        """返回 0..N 条通知（空列表 = 非通知）。失败请直接抛异常。"""


class TodoRepo(Protocol):
    def connection(self) -> sqlite3.Connection: ...
    def close(self) -> None: ...


class PushChannel(Protocol):
    def push_once(self) -> dict: ...


class GroupNames(Protocol):
    def qq_names(self) -> dict[str, str]: ...
    def wechat_names(self) -> dict[str, str]: ...


# ---------------------------------------------------------------- 结果

@dataclass
class CollectResult:
    """单轮采集结果（``as_dict()`` 保留旧 worker 的 dict 契约）。"""

    found: int = 0                 # 扫描到的消息总数（QQ + 微信）
    new: int = 0                   # 需要处理的消息数（new + changed + pending）
    skipped_dedup: int = 0         # 待办级去重跳过数
    failed: int = 0                # LLM/写库失败的条数（下一轮重试）
    created: int = 0               # 新建待办数
    pending_approval: int = 0      # 进入审批队列数
    pushed: int = 0
    push_quiet: bool = False
    msg_db_missing: bool = False
    monitor_none: bool = False
    scope_aborted: bool = False    # 扫描中途监听范围被清空 → 本轮中止（省 token）
    busy: bool = False             # 仅由生命周期层在抢锁失败时置位
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        """兼容旧 ``collect_once`` 返回的键名（scanned/pending）。"""
        data = asdict(self)
        data["scanned"] = data["found"]
        data["pending"] = data["new"]
        return data


# ---------------------------------------------------------------- 管道

def collect_once(source: MessageSource, ledger: Ledger, judge: Judge,
                 todo_repo: TodoRepo, now: float,
                 push: PushChannel | None = None,
                 only_peers: set[str] | None = None,
                 min_time: int | None = None,
                 peer_ranges: dict | None = None,
                 scope_provider: Callable[[], set[str] | None] | None = None,
                 auto_approve: bool = True,
                 group_names: GroupNames | None = None,
                 identities: dict | None = None,
                 qq_account: str = "", wechat_account: str = "",
                 dingtalk_account: str = "",
                 close_resources: bool = True,
                 media_config: dict | None = None,
                 llm_config: dict | None = None,
                 on_log: Callable[[str], None] | None = None,
                 on_warn: Callable[[str], None] | None = None,
                 on_error: Callable[[str], None] | None = None,
                 batch_enabled: bool = False,
                 cluster_window: int = 300,
                 rules_config: dict | None = None,
                 classifier_config: dict | None = None,
                 context_neighbors: int | None = None) -> CollectResult:
    """执行一轮采集。单条失败只记入 ``failed``，不中断整轮。

    ``rules_config``：P2 规则层配置（``settings.get_rules_config()``）；None 时
    内部读取。传 ``{"enabled": False}`` 可关闭规则层做 P0 行为对照。

    ``now`` 预留给调用方传入同一轮的时间基准（推送/相对时间）；
    ``only_peers=None`` 表示不限范围，空集表示不扫描。
    ``peer_ranges`` 为每会话独立时间段 {key:{start,end}}；某会话配置了就用它的
    start/end，未配置沿用全局 ``min_time``。None 时行为与旧版完全一致。

    ``scope_provider``：实时监听范围供给函数（每条消息处理前调用一次）。
    修复「清空/取消监听后进行中的轮次仍把历史消息全部送 LLM」的 token 浪费：
    - 返回空集 → 本轮立即中止（已判定的保留，剩余消息不判定不调 LLM，
      ``result.scope_aborted=True``）；
    - 返回非空但某会话已不在其中 → 跳过该会话的消息（不判定不落台账，
      重新勾选后下轮自然重扫）；
    - None / 异常 → 回退用启动时的 ``only_peers``（旧行为）。

    ``batch_enabled``：开启「事件簇批量判定」——把同一会话、时间邻近、含
    「补充/更正」延续语的消息聚成一簇，一次判定合并成一条待办（修复「通知→
    补充→更正」被拆成三条的问题）。默认 False 保持旧行为；单条簇一律走原
    逐条路径，批量判定失败也回退逐条，绝不丢消息。

    ``classifier_config``：P4 分类器分流配置（``settings.get_classifier_config()``）；
    None 时内部读取。分类器只在「富化后、LLM 前」按置信度分流：低于 drop_below
    的消息直接丢弃不调 LLM；其余走 LLM。权重缺失/异常/逃生开关一律回落 LLM，
    不改变现有判定语义。批量簇模式的代表消息同样先过分类器。
    """
    log = on_log or (lambda _m: None)
    warn = on_warn or (lambda _m: None)
    error = on_error or (lambda _m: None)

    # 判定链路可观测性：逐条记录「过滤 → 二分类 → 路由 → 结论」。
    # 默认开启（写 analysis.log，不刷 GUI 太多），可用 settings.trace_enabled 关。
    # 只写文件、不进 GUI 高噪区：用 runlog.detail(topic="analysis")。
    try:
        from localdigest.settings import get_trace_config
        _trace_cfg = get_trace_config()
    except Exception:  # noqa: BLE001
        _trace_cfg = {"enabled": True}

    def trace(msg: Message, stage: str, detail: str = "") -> None:
        """一条消息一个节点的结构化诊断行，统一落到 logs/analysis.log。

        格式：``[TRACE msg#<id> <stage>] <群> | <正文前40> | <detail>``。
        跨机日志可按 ``grep '[TRACE msg#<id>'`` 串起整条判定链。
        """
        if not _trace_cfg.get("enabled", True):
            return
        try:
            from localdigest import runlog
            gname = names.get(msg.peer, msg.peer)
            head = f"[TRACE msg#{msg.msg_id} {stage}] "
            body = f"{gname} | {(msg.text or '').replace(chr(10), ' ')[:40]}"
            if detail:
                body += f" | {detail}"
            runlog.detail(head + body, topic="analysis")
        except Exception:  # noqa: BLE001 —— 诊断绝不阻断判定
            pass

    def _dedup_trace(msg: Message, state: str) -> None:
        """判重节点：unchanged 的逐条也留痕，解释「判重跳过 N 条」到底是谁。"""
        if state not in ("new", "changed", "pending"):
            trace(msg, "DEDUP", f"判重状态={state}（正文/哈希未变，本轮跳过）")

    # P2-B：规则层配置（None 时读 settings；显式传 {} / {"enabled":False} 做对照）
    if rules_config is None:
        try:
            from localdigest.settings import get_rules_config
            rules_config = get_rules_config()
        except Exception:  # noqa: BLE001 —— 配置读不到则按默认全开
            rules_config = {}

    # P4-C：分类器配置（None 时读 settings）。分类器的任何失败都在分流函数里吞掉，
    # 这里只负责取配置；读不到按「强制全量 LLM」处理，绝不冒进丢弃。
    if classifier_config is None:
        try:
            from localdigest.settings import get_classifier_config
            classifier_config = get_classifier_config()
        except Exception:  # noqa: BLE001
            classifier_config = {"force_all_llm": True}
    classifier_stats = {"drops": 0, "calls": 0, "direct": 0, "exempt": 0}

    # 跨机日志：同群通知常被拆成「@全体成员 → [图片] → 途径：钉钉 → 截止时间27日」，
    # 逐条判定最后一条必然断章取义。每轮维护一个按会话分组的滑动窗口，
    # 把上 N 条作为只读语境交给 LLM；判定/写库对象仍只有本条。
    if context_neighbors is None:
        try:
            from localdigest.settings import get_context_config
            context_neighbors = get_context_config()["neighbors"]
        except Exception:  # noqa: BLE001 —— 配置读不到退回旧行为
            context_neighbors = 0
    context_neighbors = max(0, min(8, int(context_neighbors or 0)))

    def _with_context(stream):
        """给每条消息挂上同会话的前 N 条（不含自己），不改变消息内容/判重键。"""
        if not context_neighbors:
            yield from stream
            return
        from collections import deque
        recent: dict[str, deque] = {}
        for m in stream:
            window = recent.setdefault(m.peer, deque(maxlen=context_neighbors))
            try:
                setattr(m, "_context_neighbors", list(window))
            except Exception:  # noqa: BLE001 —— 不可变消息对象则跳过语境
                pass
            window.append(m)
            yield m

    def _classifier_action(msg: Message, gname: str) -> str | None:
        """返回 'drop'/'llm'/'direct'，分类器不可用或异常时返回 None（=走 LLM）。

        文本用 shadow.build_window 构造，与训练时的 window_text 同格式（脱敏、
        群名/时间/人名占位符），保证训练/预测分布一致。
        """
        if classifier_config.get("force_all_llm") or not classifier_config.get("enabled", True):
            trace(msg, "SKLEARN_SKIP",
                  f"逃生开关：force_all_llm={classifier_config.get('force_all_llm')} "
                  f"enabled={classifier_config.get('enabled', True)} → 全量送 LLM")
            return None
        try:
            from localdigest.ml.classifier import classify_window, is_available
            from localdigest.shadow import build_window
            if not is_available():
                trace(msg, "SKLEARN_SKIP", "权重不可用（缺失/损坏）→ 全量送 LLM")
                return None
            window, raw_text, _ = build_window(msg, gname, None, identities.get(msg.peer))
            # 送入二分类的完整文本（脱敏窗口）+ 概率/阈值留档，跨机可复现。
            trace(msg, "SKLEARN_INPUT",
                  f"窗口字符={len(window)} 原文={raw_text[:60]!r}")
            try:
                from localdigest import runlog as _rl
                _rl.detail(f"===SKLEARN WINDOW msg#{msg.msg_id}===\n{window}", topic="analysis")
            except Exception:  # noqa: BLE001
                pass
            decision = classify_window(
                window,
                drop_below=classifier_config.get("drop_below"),
                direct_above=classifier_config.get("direct_above"))
            if decision is None:
                trace(msg, "SKLEARN_SKIP", "classify_window 返回 None → 全量送 LLM")
                return None
            classifier_stats["calls"] += 1
            trace(msg, "SKLEARN_RESULT",
                  f"p(通知)={decision.prob:.4f} action={decision.action} "
                  f"阈值={decision.used_threshold} 路由={'LLM' if decision.action != 'drop' else '丢弃(候选)'}")
            if decision.action == "drop":
                # P4-D 身份豁免：名单图 / 点名我的消息带身份信号，身份判定在
                # _judge_and_store 里，分类器 drop 会短路它 → 一律改走 LLM。
                exempt = identity_exempt_from_drop(
                    getattr(msg, "text", ""), identities.get(msg.peer))
                if exempt:
                    classifier_stats["exempt"] += 1
                    trace(msg, "ROUTE", f"二分类 drop 但身份豁免（{exempt}）→ 送 LLM")
                    log(f"[分类器豁免 msg#{msg.msg_id}] 命中{exempt}，"
                        f"p(通知)={decision.prob:.3f} 但带身份信号，改送 LLM 判定")
                    return None
                classifier_stats["drops"] += 1
                trace(msg, "ROUTE", "二分类 drop，无豁免 → 丢弃，不送 LLM")
                log(f"[分类器丢弃 msg#{msg.msg_id}] "
                    f"p(通知)={decision.prob:.3f} < {decision.used_threshold}（不送 LLM）")
                return "drop"
            if decision.action == "direct":
                # 直通默认关闭（meta 里 direct_above=None）。若显式开启，这里不真正
                # 跳过 LLM——结构化抽取仍必须由 LLM 完成；仅记录为「高置信」提示，
                # 实际动作同 llm。避免规则兜底拉低待办质量。
                classifier_stats["direct"] += 1
                log(f"[分类器高置信 msg#{msg.msg_id}] "
                    f"p(通知)={decision.prob:.3f} ≥ {decision.used_threshold}（仍送 LLM 抽取）")
                return "llm"
            trace(msg, "ROUTE", "二分类 llm/direct → 送 LLM 结构化抽取")
            return "llm"
        except Exception as e:  # noqa: BLE001 —— 分类器绝不能影响判定链
            trace(msg, "SKLEARN_SKIP", f"分类器异常 {type(e).__name__}: {e} → 全量送 LLM")
            return None

    def _classifier_drop(msg: Message, gname: str) -> None:
        """分类器判丢弃：落负样本 + mark_analyzed，不进富化后的 LLM 判定。"""
        ledger.mark_analyzed(msg)
        try:
            shadow_training = getattr(ledger, "shadow_training", None)
            if callable(shadow_training):
                shadow_training(msg, gname, [], None, identities.get(msg.peer),
                                source="classifier")
        except Exception:  # noqa: BLE001
            pass

    # 富化能力指纹：开关/模型变化时让媒体消息重新走富化 + 判定（见 _media_signature）
    media_sig = _media_signature(media_config)

    result = CollectResult()
    _t0 = time.monotonic()
    _usage: dict = {}

    def _shadow_finish() -> None:
        """P1 旁路：写本轮聚合指标 + 清理过期训练样本。绝不抛异常。"""
        try:
            from localdigest import shadow
            from localdigest.settings import get_ml_config
            if not get_ml_config()["shadow_enabled"]:
                return
            # 从 Judge 持有的 backend 读 _UsageRecorder 的用量
            backend = getattr(judge, "backend", None)
            if backend is not None:
                _usage.update(getattr(backend, "usage", {}) or {})
            # P0-14：读取本轮截断计数（读后清零），写进 metrics 便于对账
            from localdigest.llm.pipeline import take_truncation_stats
            _trunc = take_truncation_stats()
            shadow.record_metric(
                todo_repo.connection(),
                duration_ms=int((time.monotonic() - _t0) * 1000),
                found=result.found, processed=result.new, failed=result.failed,
                created=result.created, pending_approval=result.pending_approval,
                skipped_dedup=result.skipped_dedup, usage=_usage,
                truncated=int(_trunc.get("llm_output", 0) + _trunc.get("todo_ops", 0)),
                classifier_calls=classifier_stats["calls"],
                classifier_drops=classifier_stats["drops"],
            )
            if classifier_stats["calls"]:
                log(f"[分类器本轮] 判定 {classifier_stats['calls']} 条，"
                    f"丢弃 {classifier_stats['drops']} 条不送 LLM，"
                    f"身份豁免 {classifier_stats['exempt']} 条改送 LLM，"
                    f"高置信 {classifier_stats['direct']} 条")
            shadow.purge_expired(todo_repo.connection())
        except Exception:  # noqa: BLE001 —— 影子表失败不影响任何判定/推送
            pass

    def _push() -> None:
        if push is None:
            return
        try:
            pushed = push.push_once()
        except Exception as e:  # noqa: BLE001
            result.errors.append(f"push: {type(e).__name__}: {e}")
            error(f"推送失败：{type(e).__name__}: {e}")
            return
        result.push_quiet = bool(pushed.get("quiet"))
        result.pushed = int(pushed.get("sent", 0))
        if result.push_quiet:
            log("当前处于免打扰时段，跳过网络推送")
        elif result.pushed:
            log(f"已推送 {result.pushed} 条到期提醒")

    if not only_peers:
        if only_peers is not None:
            warn("监听范围为空，未扫描：会话时间段已配置但尚未勾选监听。"
                 "请在设置里勾选要监听的会话（只勾选某平台时不会打开其它平台的本地库）")
            result.monitor_none = True
        _push()  # 即使不扫描也要跑一轮到期推送（与旧行为一致）
        _shadow_finish()
        return result

    # 阶段二.5：每会话独立时间段的过滤判定。未配置该会话时回退全局 min_time。
    ranges = peer_ranges or {}
    # 每群「我的身份」配置（peerKey → {display,aliases,role,note}）
    identities = identities or {}

    # ---- 实时监听范围守卫（scope_provider）----
    # 扫描中途用户清空/取消监听时，本轮剩余消息不再判定、不再调 LLM。
    _scope: dict = {"aborted": False, "skipped_peers": set()}

    def _live_scope() -> set[str] | None:
        """每条消息处理前的实时范围；不可用（None/异常）回退启动时快照。"""
        if scope_provider is None:
            return only_peers
        try:
            live = scope_provider()
        except Exception:  # noqa: BLE001 —— 读设置失败不能拖垮采集
            return only_peers
        return live if live is not None else only_peers

    def _scope_guard(stream):
        """消息流守卫：空范围=中止本轮；会话被移出=跳过该消息。"""
        for m in stream:
            live = _live_scope()
            if live is not None and not live:
                if not _scope["aborted"]:
                    _scope["aborted"] = True
                    result.scope_aborted = True
                    result.monitor_none = True
                    warn("监听范围已被清空，本轮扫描中止：剩余消息不判定、不调 LLM，"
                         "已判定的结果保留")
                return
            if live is not None and m.peer not in live:
                if m.peer not in _scope["skipped_peers"]:
                    _scope["skipped_peers"].add(m.peer)
                    log(f"[监听变更] 会话 {m.peer} 已被移出监听范围，本轮跳过其消息")
                continue
            yield m

    def _scope_stopped() -> bool:
        return _scope["aborted"]

    def _in_range(msg: Message) -> bool:
        return in_time_range(msg.time, ranges.get(msg.peer), min_time)

    names = dict(group_names.qq_names()) if group_names is not None else {}
    wx_names = group_names.wechat_names() if group_names is not None else {}
    if wx_names:
        for k, v in wx_names.items():
            names.setdefault("wx:" + k, v)
    # 钉钉会话名（可选方法，兼容老 GroupNames Fake）
    dt_names = (getattr(group_names, "dingtalk_names", lambda: {})()
                if group_names is not None else {})
    if dt_names:
        for k, v in dt_names.items():
            names.setdefault("dt:" + k, v)

    from localdigest.account_context import get_account, restore_after_pipeline, set_account

    prev_account = get_account()
    # 记录本轮最后一次由采集设置的账号；收尾时只有它仍生效才恢复 prev，
    # 否则说明 GUI 在采集期间切了号，必须保留外部新值。
    _pipeline_account = [qq_account]
    set_account(qq_account)          # 台账/待办连接在 record() 时即绑定账号
    conn = todo_repo.connection()
    try:
        from localdigest.llm.pipeline import (approval_gate, has_approval_record,
                                              mark_needs_review)

        # 批量模式收集器：(msg, gname, account)。逐条模式不使用。
        pending: list[tuple[Message, str, str]] = []

        def _titles_for(msg: Message, gname: str, account: str):
            """改期消息查同群既有事项标题（notice_events 全量），供模型沿用原标题。"""
            try:
                from localdigest.llm.pipeline import recent_notice_titles
                from localdigest.llm.timeparse import is_correction as _is_corr
                if _is_corr(msg.text or ""):
                    return recent_notice_titles(conn, account, gname) or None
            except Exception:  # noqa: BLE001 —— 查不到标题不影响判定
                pass
            return None

        def _judge_and_store(msg: Message, gname: str,
                            notices: list[dict] | None = None,
                            cluster_correction: bool = False,
                            account: str | None = None,
                            context_messages: list | None = None) -> None:
            """判定（可传外部批量结果）+ 写库 + 标记 + 计数。失败走指数退避。"""
            titles: list[str] | None = None  # 影子样本用；批量模式下无标题上下文
            try:
                if notices is None:
                    trace(msg, "ROUTE_LLM",
                          f"送 LLM：result={'analyze' if judge is not None else '?'} "
                          f"上文={len(context_messages or [])}条")
                    titles = _titles_for(msg, gname, account or get_account())
                    ident = identities.get(msg.peer)
                    kwargs: dict = {}
                    if titles:
                        kwargs["history_titles"] = titles
                    if ident:
                        kwargs["my_identity"] = ident
                    if context_messages:
                        kwargs["context_messages"] = context_messages
                    try:
                        notices = judge.analyze(msg, gname, **kwargs)
                    except TypeError:
                        # 自定义/Fake Judge 不认新参数 → 逐级回退，保持旧行为
                        try:
                            notices = (judge.analyze(msg, gname, history_titles=titles)
                                       if titles else judge.analyze(msg, gname))
                        except TypeError:
                            notices = judge.analyze(msg, gname)
                if cluster_correction and notices:
                    # 批量合并结果带修正信号 → 强制 is_correction 触发写库归并
                    for n in notices:
                        n["is_correction"] = True
                # 名单类消息：用本群身份与 OCR 名单文本做程序化比对（不依赖 LLM）。
                # 与「是否通知」解耦：纯名单图常被 LLM 判为 ignored（notices 为空），
                # 但核对结果仍须留痕 —— 有通知则并入各通知，无通知则作为 ignored 行的附加字段。
                name_extra: dict = {}
                # 名单图「没我名字」是确定的程序化结论：优先级高于 LLM 的身份对错判断。
                # 打通到 identity_relevance，使审批详情显示「与我无关」而不是「不确定」；
                # 并强制该名单图消息本身不建审批（只留痕 ignored）。
                name_not_mine = False
                if "[名单/图片文字识别]" in (msg.text or ""):
                    try:
                        from localdigest.media.name_list import match_name_list
                        nl = match_name_list(msg.text, identities.get(msg.peer),
                                             snapshot_path=msg.media_path or "")
                        name_extra = dict(nl)
                        for n in notices:
                            n.update(nl)
                        log(f"[名单核对 msg#{msg.msg_id}] {nl.get('name_list_summary')}")
                        if nl.get("name_list_result") == "not_found":
                            name_not_mine = True
                            reason = (nl.get("name_list_summary")
                                      or "名单图中未找到你的名字")
                            name_extra["identity_relevance"] = "unrelated"
                            name_extra["relevance_reason"] = reason + "，判定与我无关"
                            name_extra["suggest_action"] = "ignore"
                            for n in notices:
                                n["identity_relevance"] = "unrelated"
                                n["relevance_reason"] = name_extra["relevance_reason"]
                                n["suggest_action"] = "ignore"
                            log(f"[名单无我 msg#{msg.msg_id}] 判定与我无关，不送审批")
                    except Exception as e:  # noqa: BLE001 —— 名单匹配失败不影响判定
                        error(f"[名单核对失败 msg#{msg.msg_id}] {type(e).__name__}: {e}")
                # 名单图确认没我 → 清空其自身通知，不建审批；名单结论仍随 extra_analysis 留痕。
                if name_not_mine:
                    notices = []
                # P1 影子落库：记录本次判定的脱敏窗口 + 输出（含非通知负样本）。
                # 严格旁路：getattr 探测 + 内部吞异常，Fake Judge/Ledger 与判定链均不受影响。
                try:
                    shadow_training = getattr(ledger, "shadow_training", None)
                    if callable(shadow_training):
                        ident = identities.get(msg.peer)
                        shadow_training(msg, gname, notices, titles, ident)
                except Exception:  # noqa: BLE001 —— 影子表失败不影响判定
                    pass
                _verdict = "；".join(
                    f"{n.get('title', '?')}(due={n.get('due_at') or '-'})"
                    for n in (notices or [])[:6]) or "非通知/无待办"
                trace(msg, "VERDICT",
                      f"判定结论 {len(notices or [])} 条：{_verdict[:200]}")
                outcomes = apply_notices(conn, msg, notices, gname, auto_approve,
                                         extra_analysis=name_extra or None)
                # 反向去重：报名通知晚于名单命中处理时，同会话已有「参加：活动」
                # 派生记录 → 本条报名提醒不再保留，避免两条重复待办并存。
                if any((n or {}).get("is_signup") for n in (notices or [])):
                    try:
                        from localdigest.media.signup import (
                            has_selected_event, archive_superseded_signup)
                        if has_selected_event(conn, msg.peer):
                            for _n in (notices or []):
                                if not (_n or {}).get("is_signup"):
                                    continue
                                _archived = archive_superseded_signup(
                                    conn, peer=msg.peer, group_name=gname,
                                    account=account or get_account(),
                                    event_day=str(_n.get("event_day") or ""),
                                    source_title=str(_n.get("title") or ""))
                                if _archived:
                                    log(f"[报名提醒归并 msg#{msg.msg_id}] "
                                        f"名单已命中，归档同名报名提醒 {_archived} 条")
                    except Exception as _e:  # noqa: BLE001 —— 旁路归档绝不阻断判定
                        error(f"[报名提醒归并失败 msg#{msg.msg_id}] "
                              f"{type(_e).__name__}: {_e}")
                # 名单命中我 → 派生一条「活动日待办」审批（due_at=报名时的活动举办日）。
                # 放在 apply_notices 之后，确保同群报名记录已入库可供关联。
                if name_extra.get("name_list_result") == "selected":
                    try:
                        from localdigest.media.signup import derive_event_todo
                        evt_key = derive_event_todo(conn, msg, name_extra,
                                                    account=account or get_account())
                        if evt_key:
                            log(f"[名单命中→活动待办 msg#{msg.msg_id}] 已派生审批 {evt_key[:16]}")
                    except Exception as e:  # noqa: BLE001
                        error(f"[派生活动待办失败 msg#{msg.msg_id}] {type(e).__name__}: {e}")
                ledger.mark_analyzed(msg)   # 失败不标记 → 下一轮 pending 重试
            except Exception as e:  # noqa: BLE001 —— 留 pending，下轮重试（指数退避）
                result.failed += 1
                error(f"判定/写库失败，稍后重试：{type(e).__name__}: {e}")
                mark_failed = getattr(ledger, "mark_failed", None)
                if callable(mark_failed):
                    mark_failed(msg)
                raise
            result.created += sum(1 for o in outcomes if o == "created")
            result.skipped_dedup += sum(1 for o in outcomes if o == "skipped_dedup")
            result.pending_approval += sum(1 for o in outcomes if o == "pending_approval")

        def _enrich(msg: Message) -> tuple[Message, dict]:
            # 阶段 13：媒体富化在 LLM 判定之前完成，失败降级为原 msg。
            # P0-16：status_box 精确回填 done/skipped/failed，供影子表与 pending 决策。
            status_box: dict = {"status": "none", "reason": ""}
            if media_config:
                from localdigest.media.enrich import enrich_message
                before = msg.text
                msg = enrich_message(msg, media_config, llm_cfg=llm_config,
                                     on_log=log, status_box=status_box,
                                     cache_conn=conn)  # P2-D：按 md5 复用 OCR/ASR 结果
                if msg.text != before:
                    log(f"[富化 msg#{msg.msg_id}] 送入判定的文本已富化：{msg.text[:200]}")
            return msg, status_box

        _MEDIA_PLACEHOLDERS = ("[图片]", "[语音]", "[文件]", "[视频]", "[非文本]")

        def handler(msg: Message, account: str) -> None:
            gname = names.get(msg.peer, msg.peer)
            # 滑动窗口在富化 replace(msg) 之前取，避免上下文丢失。
            context = list(getattr(msg, "_context_neighbors", None) or [])
            trace(msg, "RECV", f"平台={msg.table} 发送者={msg.sender_nick or msg.sender_uid or '?'} "
                               f"上文={len(context)}条")
            # 修复 A + P0-6：审批态短路；rejected/blocked 且正文变化只写提示不自动恢复。
            try:
                _gate = approval_gate(conn, msg)
            except Exception:  # noqa: BLE001 —— gate 失败退回原保守短路
                _gate = "skip" if has_approval_record(conn, msg) else "pass"
            if _gate in ("skip", "needs_review"):
                trace(msg, "GATE", f"审批态={_gate}，本轮不重复判定")
                if _gate == "needs_review":
                    try:
                        mark_needs_review(conn, msg)
                        log(f"[变更待恢复 msg#{msg.msg_id}] 曾被拒绝/屏蔽且正文已改，已写提示，不自动恢复审批")
                    except Exception:  # noqa: BLE001
                        pass
                else:
                    log(f"[跳过重判 msg#{msg.msg_id}] 已在审批流程，保留原审批项不重复判定")
                ledger.mark_analyzed(msg)
                return

            # P2-B：规则层前置——在富化(昂贵)与 LLM 之前拦截确定非通知的消息。
            # 命中 drop：写 runlog + record_rule_drop 计数 + mark_analyzed（避免下轮重扫），
            # 不进富化/判定。总开关关闭（rules_config.enabled=False）时 evaluate 恒不丢，
            # 行为回到 P0（pipeline 内的 is_ack_only 对照门仍在）。
            try:
                from localdigest.llm.rules import evaluate as _rule_evaluate
                _decision = _rule_evaluate(msg.text or "", rules_config)
                if _decision.drop:
                    trace(msg, "RULE_DROP", f"规则={_decision.rule} 原因={_decision.reason}")
                    log(f"[规则丢弃 msg#{msg.msg_id}] {_decision.rule}（{_decision.reason}）："
                        f"{(msg.text or '')[:40]}")
                    _rule_drop = getattr(getattr(judge, "backend", None),
                                         "record_rule_drop", None)
                    if callable(_rule_drop):
                        _rule_drop()
                    # P3 样本链路：规则丢弃是确定负样本，必须落库；否则分类器
                    # 永远学不到「接龙/URL/表情不是待办」。旁路吞异常，不影响判定。
                    try:
                        _shadow_training = getattr(ledger, "shadow_training", None)
                        if callable(_shadow_training):
                            _shadow_training(msg, gname, [], None,
                                             identities.get(msg.peer), source="rule")
                    except Exception:  # noqa: BLE001
                        pass
                    # 规则丢弃也留一条可追溯记录（FakeLedger 可不支持，探测调用）。
                    try:
                        _record_drop = getattr(ledger, "record_rule_drop", None)
                        if callable(_record_drop):
                            _record_drop(msg, gname, _decision.rule, _decision.reason)
                    except Exception:  # noqa: BLE001
                        pass
                    ledger.mark_analyzed(msg)
                    return
            except Exception:  # noqa: BLE001 —— 规则层异常绝不影响判定链
                pass
            else:
                trace(msg, "RULE_PASS", "规则层放行（非应答/非纯符号/长度达标）")

            had_media = bool(getattr(msg, "media_kind", ""))
            msg, _enrich_status = _enrich(msg)
            # P1 影子落库：回填富化结果状态（旁路，getattr 探测，失败不影响判定）
            if had_media:
                try:
                    shadow_extract = getattr(ledger, "shadow_extract", None)
                    if callable(shadow_extract):
                        # P0-16：用富化层的精确状态；老 Fake 无 status_box 时
                        # 退回按占位符文本推测（保持旧行为）。
                        _st = _enrich_status.get("status")
                        if not _st:
                            text = (msg.text or "").strip()
                            _st = ("skipped" if text.startswith(_MEDIA_PLACEHOLDERS)
                                   else "done")
                        shadow_extract(msg, _st)
                except Exception:  # noqa: BLE001
                    pass
                # P0-16：富化失败（开关已开但缓存未命中/模型异常）→ 消息保持
                # pending 不判定，避免占位文本被判 ignored 后永久 analyzed。
                # 用 mark_failed 加指数退避，防止每轮都跑昂贵 OCR/ASR。
                if _enrich_status.get("status") == "failed":
                    log(f"[富化失败保持待处理 msg#{msg.msg_id}] "
                        f"原因={_enrich_status.get('reason')}，本轮不送 LLM，退避后重试")
                    mark_failed = getattr(ledger, "mark_failed", None)
                    if callable(mark_failed):
                        mark_failed(msg)
                    return
            # P4-C：分类器分流（富化后，文本已完整；失败检查后，不绕过退避）。
            # 富化成功的媒体消息才进分类器，文本与训练窗口一致。
            if not batch_enabled and _classifier_action(msg, gname) == "drop":
                _classifier_drop(msg, gname)
                return
            if batch_enabled:
                pending.append((msg, gname, account))
            else:
                _judge_and_store(msg, gname, context_messages=context)

        def flush_pending() -> None:
            """批量模式：按账号+会话分簇，逐簇一次判定；失败回退逐条，绝不丢消息。"""
            if not pending:
                return
            from localdigest.llm.cluster import group_messages, has_correction
            # 探测 Judge 是否支持批量判定（与 mark_failed 探测同一惯例）
            analyze_cluster = getattr(judge, "analyze_cluster", None)
            by_account: dict[str, list[tuple[Message, str]]] = {}
            for msg, gname, account in pending:
                by_account.setdefault(account, []).append((msg, gname))
            for account, items in by_account.items():
                _pipeline_account[0] = account
                set_account(account)  # 不变量 2：写库/台账绑定正确账号
                msgs = [m for m, _ in items]
                gmap = {m.msg_id: g for m, g in items}
                clusters = group_messages(msgs, window=cluster_window)
                log(f"[批量判定] 账号 {account or '(默认)'}：{len(msgs)} 条 → {len(clusters)} 簇")
                for cluster in clusters:
                    primary = cluster.primary
                    gname = gmap.get(primary.msg_id, primary.peer)
                    # 改期消息查既有事项标题，注入提示词让模型沿用原标题
                    titles = _titles_for(primary, gname, account)
                    if len(cluster) == 1:
                        # P4-C：批量模式的单条簇同样过分类器（多消息簇保持 LLM 合并语义）。
                        if _classifier_action(primary, gname) == "drop":
                            _classifier_drop(primary, gname)
                            continue
                        _judge_and_store(primary, gname, account=account)
                        continue
                    try:
                        if not callable(analyze_cluster):
                            raise RuntimeError("judge 不支持批量判定，回退逐条")
                        try:
                            ckwargs: dict = {}
                            if titles:
                                ckwargs["history_titles"] = titles
                            cident = identities.get(primary.peer)
                            if cident:
                                ckwargs["my_identity"] = cident
                            notices = analyze_cluster(cluster.messages, gname,
                                                      **ckwargs)
                        except TypeError:
                            notices = analyze_cluster(cluster.messages, gname)
                        log(f"[批量合并] msg#{primary.msg_id} 簇内 {len(cluster)} 条"
                            f"（跨度 {cluster.span}s）→ {len(notices or [])} 条通知")
                        # P0-10：簇判定成功时，代表消息承载了合并结果（会被 mark_analyzed）。
                        # 非代表消息分两类：
                        #   - 延续语（补充/更正/改到...）：必然是对上文同一事件的增量描述，
                        #     已被合并结果覆盖 → mark_analyzed；
                        #   - 规则 b 并入的短消息（无延续词）：虽共享信号，但模型可能只
                        #     输出了其中一条，另一条被吞 → 保持 pending，下一轮逐条兜底，
                        #     绝不无条件 analyzed（台账去重会挡住正常的重复）。
                        from localdigest.llm.cluster import is_continuation
                        _judge_and_store(primary, gname, notices=notices,
                                         cluster_correction=has_correction(cluster.messages),
                                         account=account)
                        for m in cluster.messages[1:]:
                            if is_continuation(m) or not notices:
                                # 延续语必被覆盖；或整簇判非通知（notices 为空）→ 一起 analyzed
                                ledger.mark_analyzed(m)
                            else:
                                log(f"[簇内保留 msg#{m.msg_id}] 非延续语且簇判定有 {len(notices)} 条通知，"
                                    f"保持 pending 由下一轮逐条判定兜底，避免误并吞消息")
                    except Exception as e:  # noqa: BLE001 —— 回退逐条
                        error(f"[批量判定失败，回退逐条] {type(e).__name__}: {e}")
                        for m in cluster.messages:
                            try:
                                _judge_and_store(m, gmap.get(m.msg_id, m.peer),
                                                 account=account)
                            except Exception:  # noqa: BLE001
                                pass

        def safe_handler(msg: Message, account: str) -> None:
            try:
                handler(msg, account)
            except Exception:  # noqa: BLE001 —— 已记入 result.failed，继续下一条
                pass

        def _call_source(method_name: str, default=None, **extra):
            """调用 source 的取流方法，优先下推监听范围；兼容旧签名/无此方法。

            把「只扫描监听会话」下推到仓储层，避免每轮全量解析十几万条无关消息
            （实测单轮 2.6s 中 1.9s 耗在此处）。时间范围仍由 Python 层 _in_range
            二次过滤，保证失败重试/签名变化重扫等语义不变。

            P0-18：``extra`` 用于向微信下推 min_time；老 Fake source 不接这些
            关键字参数时逐级回退，保证兼容。
            """
            fn = getattr(source, method_name, None)
            if fn is None:
                return default
            try:
                return fn(only_peers=only_peers, **extra)
            except TypeError:
                try:
                    return fn(only_peers=only_peers)
                except TypeError:
                    return fn()  # 更老的 Fake source 连 only_peers 都不接

        # P1 平台隔离：只勾选某平台会话时，其它平台方法一律不调用，
        # 从根本上避免打开未勾选/未解密平台的库。None = 不限范围，三平台全扫。
        platform_allowed: dict[str, set[str]] | None = None
        if only_peers is not None:
            platform_allowed = {
                "qq": {p for p in only_peers if not str(p).startswith(("wx:", "dt:"))},
                "wechat": {p for p in only_peers if str(p).startswith("wx:")},
                "dingtalk": {p for p in only_peers if str(p).startswith("dt:")},
            }

        qq_filter = {"peer": 0, "time": 0}

        def _qq_keep(m: Message) -> bool:
            if m.peer not in only_peers:
                qq_filter["peer"] += 1
                return False
            if not _in_range(m):
                qq_filter["time"] += 1
                return False
            return True

        if platform_allowed is None or platform_allowed["qq"]:
            qq_msgs = _scope_guard(_with_context(
                m for m in (_call_source("peers", iter(())) or ()) if _qq_keep(m)))
        else:
            qq_msgs = iter(())
        qq_scan = scan_once("", ledger, lambda m: safe_handler(m, qq_account),
                            messages=qq_msgs, media_signature=media_sig,
                            on_state=_dedup_trace)
        result.found += qq_scan.total
        result.new += qq_scan.pending
        log(f"QQ 过滤：不在监听范围 {qq_filter['peer']} 条、时间范围外 {qq_filter['time']} 条"
            f" → 进入判重 {qq_scan.total} 条，判重跳过 {qq_scan.total - qq_scan.pending} 条，需处理 {qq_scan.pending} 条")

        # P0-18：min_time 下推到微信仓储层，减少无关行解析；Python 层 _in_range
        # 仍做左闭右开二次过滤，二者用同一个 min_time，边界一致。
        wx_msgs = None
        if not _scope_stopped() and (
                platform_allowed is None or platform_allowed["wechat"]):
            wx_msgs = _call_source("wechat_messages", min_time=min_time)
        if wx_msgs is not None:
            _pipeline_account[0] = wechat_account
            set_account(wechat_account)
            wx_allowed = {p for p in only_peers if str(p).startswith("wx:")}
            wx_filter = {"peer": 0, "time": 0}

            def _wx_keep(m: Message) -> bool:
                if m.peer not in wx_allowed:
                    wx_filter["peer"] += 1
                    return False
                if not _in_range(m):
                    wx_filter["time"] += 1
                    return False
                return True

            stream = _scope_guard(_with_context(m for m in wx_msgs if _wx_keep(m)))
            wx_scan = scan_once("", ledger, lambda m: safe_handler(m, wechat_account),
                                messages=stream, media_signature=media_sig,
                                on_state=_dedup_trace)
            result.found += wx_scan.total
            result.new += wx_scan.pending
            log(f"微信过滤：不在监听范围 {wx_filter['peer']} 条、时间范围外 {wx_filter['time']} 条"
                f" → 进入判重 {wx_scan.total} 条，判重跳过 {wx_scan.total - wx_scan.pending} 条，需处理 {wx_scan.pending} 条")

        # ---- 钉钉（可选方法，老 Fake source 没有则跳过）----
        dt_msgs = None
        if not _scope_stopped() and (
                platform_allowed is None or platform_allowed["dingtalk"]):
            dt_msgs = _call_source("dingtalk_messages")
        if dt_msgs is not None:
            _pipeline_account[0] = dingtalk_account
            set_account(dingtalk_account)
            dt_allowed = {p for p in only_peers if str(p).startswith("dt:")}
            dt_filter = {"peer": 0, "time": 0}

            def _dt_keep(m: Message) -> bool:
                if m.peer not in dt_allowed:
                    dt_filter["peer"] += 1
                    return False
                if not _in_range(m):
                    dt_filter["time"] += 1
                    return False
                return True

            stream = _scope_guard(_with_context(m for m in dt_msgs if _dt_keep(m)))
            dt_scan = scan_once("", ledger, lambda m: safe_handler(m, dingtalk_account),
                                messages=stream, media_signature=media_sig,
                                on_state=_dedup_trace)
            result.found += dt_scan.total
            result.new += dt_scan.pending
            log(f"钉钉过滤：不在监听范围 {dt_filter['peer']} 条、时间范围外 {dt_filter['time']} 条"
                f" → 进入判重 {dt_scan.total} 条，判重跳过 {dt_scan.total - dt_scan.pending} 条，需处理 {dt_scan.pending} 条")

        # 批量模式：三段扫描收集完毕后统一分簇判定（逐条模式 pending 为空，无副作用）
        if _scope_stopped() and pending:
            log(f"[监听变更] 监听范围已被清空，跳过 {len(pending)} 条消息的批量判定"
                "（保持 pending，重新勾选后下轮重试）")
            pending.clear()
        flush_pending()
    finally:
        restore_after_pipeline(prev_account, _pipeline_account[0])
        # 不在这里关闭台账/待办库：调用方可能复用同一对象（旧实现里 store 由
        # worker 关闭、todo 连接由 run_pipeline 关闭）。生命周期归调用方。
        if close_resources:
            ledger.close()
            todo_repo.close()

    _push()
    _shadow_finish()
    return result
