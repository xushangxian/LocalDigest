"""【已废弃】本文件是旧版采集管道副本，请勿使用。

现行实现在 ``localdigest/pipeline/collect.py``。本副本的 ``apply_notices``
调用签名已与新实现断裂（第 5 个参数从 ``ledger`` 变为 ``auto_approve``），
误用会绕过人工审批直接写入待办。保留文件仅作历史记录，导入即报错。

--- 以下为原始说明 ---

单轮采集管道：源 → 判重 → LLM → 幂等写待办 → 推送。

设计约束（阶段 4）：
- **纯管道**：不持有互斥锁、不留模块级状态、不启动后台线程、不做密钥重试；
  并发互斥与循环节拍在 ``runtime/collector_loop.py``。
- 入参都是「可替换的能力」：消息源、台账、判定器、待办库、推送器。
  测试可传 Fake，不启动 Frida/SQLCipher。
- 写待办必须经 ``upsert_notice_todo``（不变量 1）；账号前缀由调用方设置
  ``account_context`` 决定（不变量 2）。

用法::

    result = collect_once(source=CtxSource(), ledger=Store(), judge=Backend(),
                          todo_repo=Repo(), push=Push(), now=time.time())
"""

from __future__ import annotations

raise RuntimeError(
    "顶层 pipeline.collect 已废弃：其 apply_notices 签名与新实现断裂，"
    "误用会绕过人工审批。请改用 localdigest.pipeline.collect。"
)

import sqlite3
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Protocol

from localdigest.core.parsers.messages import Message
from localdigest.llm.pipeline import apply_notices
from localdigest.processing.scheduler import scan_once


# ---------------------------------------------------------------- 端口

class MessageSource(Protocol):
    def peers(self) -> Iterable[Message]:
        """当前账号可读的 QQ 消息流（已按监听范围过滤或由管道过滤）。"""

    def wechat_messages(self) -> Iterable[Message] | None:
        """当前账号可读的微信消息流；未解密时返回 None。"""


class Ledger(Protocol):
    def record(self, msg: Message): ...
    def mark_analyzed(self, msg: Message) -> None: ...
    def record_scan(self, last_msg_id: int, total: int, pending: int) -> None: ...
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
    skipped_dedup: int = 0         # 待办级去重跳过数（skipped_dedup）
    failed: int = 0                # LLM/写库失败的条数（下一轮重试）
    created: int = 0               # 新建待办数
    pending_approval: int = 0      # 进入审批队列数
    pushed: int = 0
    push_quiet: bool = False
    msg_db_missing: bool = False
    monitor_none: bool = False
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
                 auto_approve: bool = True,
                 group_names: GroupNames | None = None,
                 on_log: Callable[[str], None] | None = None,
                 on_warn: Callable[[str], None] | None = None,
                 on_error: Callable[[str], None] | None = None) -> CollectResult:
    """执行一轮采集。异常只在本轮内捕获，逐条记入 ``errors`` 后继续下一条。

    参数语义：
    - ``only_peers``：``None`` = 不限（调用方已决定范围）；空集 = 不扫描。
    - ``min_time``：时间下限（unix 秒）。
    - ``auto_approve``：False 时判定为通知只进审批队列。
    """
    log = on_log or (lambda _m: None)
    warn = on_warn or (lambda _m: None)
    error = on_error or (lambda _m: None)

    result = CollectResult()
    if not only_peers:
        warn("监听范围为空，未扫描（请先在设置里勾选会话）" if only_peers is not None
             else "未指定监听范围，跳过扫描")
        result.monitor_none = True
        return result

    # 阶段二.5：每会话独立时间段；未配置会话回退全局 min_time。
    ranges = peer_ranges or {}

    def _in_range(msg) -> bool:
        cfg = ranges.get(msg.peer)
        if cfg is None:
            return min_time is None or msg.time >= min_time
        # 单群时段是对全局的「覆盖」而非「替换」：
        # 起始留空 → 继承全局 min_time；结束留空 → 无上限（从起点一直监听）。
        start = cfg.get("start")
        if start is None:
            start = min_time
        end = cfg.get("end")
        if start is not None and msg.time < start:
            return False
        if end is not None and msg.time > end:
            return False
        return True

    names = group_names.qq_names() if group_names is not None else {}
    wx_names = group_names.wechat_names() if group_names is not None else {}
    if wx_names:
        for k, v in wx_names.items():
            names.setdefault("wx:" + k, v)  # 微信 peer 带 wx: 前缀

    conn = todo_repo.connection()
    try:
        def handler(msg: Message) -> None:
            gname = names.get(msg.peer, msg.peer)
            try:
                notices = judge.analyze(msg, gname)
            except Exception as e:  # noqa: BLE001 —— 留 pending，下轮重试
                result.failed += 1
                error(f"LLM 判定失败，稍后重试：{type(e).__name__}: {e}")
                raise
            try:
                outcomes = apply_notices(conn, msg, notices, gname, ledger,
                                         auto_approve)
            except Exception as e:  # noqa: BLE001
                result.failed += 1
                error(f"写库失败，稍后重试：{type(e).__name__}: {e}")
                raise
            result.created += sum(1 for o in outcomes if o == "created")
            result.skipped_dedup += sum(1 for o in outcomes if o == "skipped_dedup")
            result.pending_approval += sum(1 for o in outcomes if o == "pending_approval")

        # 单条 handler 失败不应中断整轮：scan_once 会继续，我们只统计
        def safe_handler(msg: Message) -> None:
            try:
                handler(msg)
            except Exception:  # noqa: BLE001 —— 已记入 result.failed
                pass

        qq_msgs = (m for m in source.peers()
                   if m.peer in only_peers
                   and _in_range(m))
        qq_scan = scan_once("", ledger, safe_handler, messages=qq_msgs)
        result.found += qq_scan.total
        result.new += qq_scan.pending
        log(f"QQ 扫描：共 {qq_scan.total} 条，需处理 {qq_scan.pending} 条")

        wx_msgs = source.wechat_messages()
        if wx_msgs is not None:
            wx_allowed = {p for p in only_peers if str(p).startswith("wx:")}
            stream = (m for m in wx_msgs
                      if m.peer in wx_allowed
                      and _in_range(m))
            wx_scan = scan_once("", ledger, safe_handler, messages=stream)
            result.found += wx_scan.total
            result.new += wx_scan.pending
            log(f"微信扫描：共 {wx_scan.total} 条，需处理 {wx_scan.pending} 条")
    finally:
        ledger.close()
        todo_repo.close()

    if push is not None:
        try:
            pushed = push.push_once()
        except Exception as e:  # noqa: BLE001
            result.errors.append(f"push: {type(e).__name__}: {e}")
            error(f"推送失败：{type(e).__name__}: {e}")
        else:
            result.push_quiet = bool(pushed.get("quiet"))
            result.pushed = int(pushed.get("sent", 0))
            if result.push_quiet:
                log("当前处于免打扰时段，跳过网络推送")
            elif result.pushed:
                log(f"已推送 {result.pushed} 条到期提醒")
    return result


def source_path_missing(path: str | Path) -> bool:
    return not Path(path).exists()
