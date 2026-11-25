"""推送渠道端口。"""

from __future__ import annotations

from typing import Protocol


class PushChannel(Protocol):
    def push(self, title: str, body: str) -> dict: ...

    def test(self) -> dict: ...
