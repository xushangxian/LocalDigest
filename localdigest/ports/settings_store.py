"""设置与账号上下文端口。

与 :mod:`localdigest.settings_store` 的区别：这里是「GUI 需要的设置读取能力」，
不暴露 JSON 落盘细节；实现由 LocalFacade 组装。
"""

from __future__ import annotations

from typing import Protocol


class SettingsPort(Protocol):
    def load(self) -> dict: ...

    def update(self, partial: dict) -> dict: ...

    def get(self, key: str, default=None): ...

    def section(self, name: str) -> dict: ...


class AccountContextPort(Protocol):
    def active_key(self, platform: str) -> str | None: ...

    def known_accounts(self, platform: str | None = None) -> list[dict]: ...

    def account_label(self, key: str | None) -> str: ...

    def refresh_registry(self) -> dict: ...
