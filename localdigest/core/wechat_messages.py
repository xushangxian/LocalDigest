"""兼容层：文本解码/单行解析在 :mod:`localdigest.core.parsers.wechat_messages`，
读库/遍历在 :mod:`localdigest.core.adapters.wechat_repo`。"""

from __future__ import annotations

from localdigest.core.adapters.wechat_repo import (
    _plain_files, iter_wechat_messages, list_wechat_peers, load_wechat_names,
)
from localdigest.core.parsers.wechat_messages import (
    WX_PREFIX, _content_text, _md5, parse_wechat_message,
)

__all__ = [
    "WX_PREFIX", "load_wechat_names", "list_wechat_peers",
    "iter_wechat_messages", "_content_text", "parse_wechat_message",
]
