"""兼容层：实现已迁到 :mod:`localdigest.core.adapters.dingtalk_decrypt`。"""

from __future__ import annotations

from localdigest.core.adapters.dingtalk_decrypt import decrypt_and_merge

__all__ = ["decrypt_and_merge"]
