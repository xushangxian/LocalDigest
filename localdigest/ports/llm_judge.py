"""LLM 判定/对话端口。"""

from __future__ import annotations

from typing import Protocol


class LLMJudge(Protocol):
    def default_prompt(self) -> str: ...

    def build_prompt(self, prompt: str, group: str, sender: str,
                     content: str, when: str) -> str: ...

    def analyze(self, prompt: str, content: str, group: str,
                sender: str, when: str, when_dt) -> tuple[list[dict], str]: ...

    def chat(self, prompt: str) -> str: ...

    def test(self, **config) -> tuple[bool, str]: ...
