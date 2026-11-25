"""进程级「当前账号」前缀。

消息身份哈希（``message_key`` / ``content_hash`` / ``content_key``）必须带账号前缀
（不可破坏的不变量 2）。这个上下文原先放在 ``core/messages.py`` 里，和纯解析
混在一起；现在独立出来，解析模块不依赖任何全局状态。

阶段 3 会由 AppFacade 接管账号切换的生命周期；本模块只保留最小的读写原语。
"""

from __future__ import annotations

_account: str = ""


def set_account(key: str | None) -> None:
    global _account
    _account = key or ""


def get_account() -> str:
    return _account


def account_prefix(separator: str = "|") -> str:
    """哈希输入的前缀；空账号时返回空串（单账号旧行为）。"""
    return f"{_account}{separator}" if _account else ""
