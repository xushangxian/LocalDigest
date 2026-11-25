"""审批队列端口。"""

from __future__ import annotations

from typing import Protocol


class ApprovalRepository(Protocol):
    def pending_queue(self, limit: int = 200) -> list[dict]: ...

    def pending_count(self) -> int: ...

    def approve(self, message_key: str, title: str | None = None) -> dict: ...

    def reject(self, message_key: str) -> dict: ...

    def submit_manual_review(self, content: str, group_name: str = "",
                             sender: str = "", analysis: dict | None = None,
                             sub_index: int = 0) -> dict: ...
