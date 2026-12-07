"""增量扫描引擎：遍历消息，只把「新 / 内容变化」的消息交给 handler。

迭代 7 会把 ``handler`` 接成 LLM 分析管道；本迭代只负责「不重复处理」，并落
scan_progress 供观测。
"""

from __future__ import annotations

import inspect
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable


def _record_accepts_signature(store: ProcessingStore) -> bool:
    """探测台账 record 是否接受 media_signature 第二个参数。

    兼容旧的/测试用的 Ledger 实现（只接 ``record(msg)``）：它们不因协议新增
    可选参数而报错。
    """
    try:
        params = inspect.signature(store.record).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(p.kind is inspect.Parameter.VAR_KEYWORD or p.name == "media_signature"
               for p in params)

from localdigest.core.messages import Message, iter_messages
from localdigest.processing.store import ProcessingStore


@dataclass
class ScanResult:
    total: int          # 本次扫描到的消息总数
    pending: int        # 本次需要处理（new + changed）的消息数
    last_msg_id: int    # 本次扫到的最大 msg_id


def scan_once(msg_db_path: str | Path,
              store: ProcessingStore,
              handler: Callable[[Message], None] | None = None,
              only_peers: set[str] | None = None,
              min_time: int | None = None,
              messages: Iterable[Message] | None = None,
              media_signature: str = "",
              on_state: Callable[[Message, str], None] | None = None) -> ScanResult:
    """扫描一遍明文消息库，对新/变化的消息调用 ``handler``（幂等，可反复调用）。

    ``handler`` 内部无需关心去重；扫描完后由自身调用 ``store.mark_analyzed`` 落状态。
    ``only_peers`` / ``min_time`` 直接透传给 ``iter_messages`` 做范围过滤；
    也可通过 ``messages`` 直接传入任意消息流（如微信），此时忽略 msg_db_path。
    ``media_signature`` 为富化能力指纹，透传给台账参与媒体消息判重：开关/模型
    变化时媒体消息重新处理；默认空字符串时行为与旧版完全一致。
    """
    total = 0
    pending = 0
    last_msg_id = 0
    accepts_sig = bool(media_signature) and _record_accepts_signature(store)
    if messages is None:
        messages = iter_messages(msg_db_path, only_peers=only_peers, min_time=min_time)
    for msg in messages:
        total += 1
        last_msg_id = max(last_msg_id, msg.msg_id)
        state = (store.record(msg, media_signature) if accepts_sig
                 else store.record(msg))
        if on_state is not None:
            try:
                on_state(msg, state)
            except Exception:  # noqa: BLE001 —— 诊断回调绝不影响判定
                pass
        if state in ("new", "changed", "pending"):
            pending += 1
            if handler is not None:
                handler(msg)
    store.record_scan(last_msg_id, total, pending)
    return ScanResult(total=total, pending=pending, last_msg_id=last_msg_id)