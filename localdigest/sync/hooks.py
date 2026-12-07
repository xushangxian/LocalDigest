"""待办变更钩子：业务层只发通知，同步层注册回调（避免循环依赖）。"""
from __future__ import annotations

from typing import Callable

_callbacks: list[Callable[[str, str], None]] = []


def register(callback: Callable[[str, str], None]) -> None:
    if callback not in _callbacks:
        _callbacks.append(callback)


def unregister(callback: Callable[[str, str], None]) -> None:
    if callback in _callbacks:
        _callbacks.remove(callback)


def notify(todo_id: str, action: str = "upsert") -> None:
    """action ∈ upsert | delete；单个回调失败不影响业务写库。"""
    for cb in list(_callbacks):
        try:
            cb(todo_id, action)
        except Exception:  # noqa: BLE001
            pass
