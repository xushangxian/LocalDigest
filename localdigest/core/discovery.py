"""兼容层：实现已迁到 :mod:`localdigest.core.adapters.discovery`。"""

from __future__ import annotations

from localdigest.core.adapters.discovery import (
    QQ_PROCESS_NAMES, WECHAT_PROCESS_NAMES, _home,
    discover_qq_db, discover_wechat_contact_db, discover_wechat_db,
    discover_wechat_message_db, discover_weixin_dll,
    find_pids, find_wechat_pids,
)

__all__ = [
    "discover_qq_db", "discover_weixin_dll", "discover_wechat_message_db",
    "discover_wechat_contact_db", "discover_wechat_db",
    "find_pids", "find_wechat_pids",
]
