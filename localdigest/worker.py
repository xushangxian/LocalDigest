"""后台采集入口（兼容层）。

实现已拆分（阶段 4）：
- ``pipeline/collect.py``      纯管道：源 → 判重 → LLM → 写待办 → 推送
- ``runtime/collector_loop.py`` 生命周期：互斥锁、定时循环、单轮容错
- ``runtime/snapshots.py``      快照刷新与取钥

本模块只保留旧名字转发，保证 GUI / 服务端 / 既有测试零改动。
新代码请直接从 ``runtime.collector_loop`` / ``pipeline.collect`` 导入。
"""

from __future__ import annotations

from localdigest.runtime.collector_loop import (
    COLLECT_LOCK, CollectorLock, auto_capture_qq_key, build_pipeline_ports,
    collect_loop, ensure_todo_schema, load_group_names, make_backend,
    refresh_all_and_scan, refresh_dingtalk_snapshot, refresh_snapshot,
    refresh_wechat_snapshot, run_round,
)
from localdigest.pipeline.collect import CollectResult


def collect_once(backend=None) -> dict:
    """兼容旧签名：返回 dict（``scanned``/``pending``/``busy``…）。"""
    return run_round(backend).as_dict()


__all__ = [
    "COLLECT_LOCK", "CollectResult", "CollectorLock", "auto_capture_qq_key",
    "build_pipeline_ports", "collect_loop", "collect_once", "ensure_todo_schema",
    "load_group_names", "make_backend", "refresh_all_and_scan",
    "refresh_dingtalk_snapshot", "refresh_snapshot", "refresh_wechat_snapshot",
    "run_round",
]
