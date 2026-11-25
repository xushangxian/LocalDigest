"""解密/取钥端口：业务层触发、GUI 不关心 Frida/DPAPI 细节。"""

from __future__ import annotations

from typing import Callable, Protocol


class Decryptor(Protocol):
    def refresh_current_account(self,
                                progress: Callable[[str], None] | None = None
                                ) -> dict: ...

    def has_cached_key(self, platform: str) -> bool: ...
