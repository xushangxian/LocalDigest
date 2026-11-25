"""兼容层：解析在 :mod:`localdigest.core.parsers.messages`，
读库在 :mod:`localdigest.core.adapters.qq_repo`。

保留旧导入路径，worker / gui / processing / tools / tests 不需要一次性改完。
账号上下文已独立到 :mod:`localdigest.account_context`，这里只做转发。
"""

from __future__ import annotations

from localdigest.account_context import get_account, set_account
from localdigest.core.adapters.qq_repo import (
    iter_messages, list_peers, load_peer_names,
)
from localdigest.core.parsers.messages import (
    ELEM_IMAGE, ELEM_TEXT,
    F_BODY, F_ELEM_TYPE, F_IMAGE_NAME, F_MSG_ID, F_PEER, F_SENDER_NICK,
    F_SENDER_UID, F_SENDER_UID_IN_BODY, F_TEXT, F_TIME,
    Message, _clean_text, _fields, _read_varint, body_of, fmt_time,
    parse_message,
)

__all__ = [
    "Message", "body_of", "parse_message", "iter_messages",
    "load_peer_names", "list_peers", "fmt_time",
    "set_account", "get_account",
]


def __getattr__(name: str):
    """``ACCOUNT`` 动态转发：避免 ``from ... import ACCOUNT`` 绑定到导入时的旧值。"""
    if name == "ACCOUNT":
        return get_account()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
