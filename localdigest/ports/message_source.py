"""消息源端口：列会话 + 遍历消息（读的是已解密的明文库）。"""

from __future__ import annotations

from typing import Iterable, Protocol

from localdigest.core.parsers.messages import Message


class MessageSource(Protocol):
    def list_peers(self, platform: str) -> list[dict]: ...

    def iter_messages(self, platform: str, only_peers: set[str] | None = None,
                      min_time: int | None = None) -> Iterable[Message]: ...
