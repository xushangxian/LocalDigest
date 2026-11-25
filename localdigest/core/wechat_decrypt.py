"""兼容层：实现已迁到 :mod:`localdigest.core.adapters.wechat_decrypt`。"""

from __future__ import annotations

from localdigest.core.adapters.wechat_decrypt import (
    HMAC_SIZE, IV_SIZE, KEY_SIZE, PAGE_SIZE, RESERVE, ROUND_COUNT,
    SALT_SIZE, SQLITE_MAGIC, _derive_keys, decrypt_wechat, key_matches_wechat,
)

__all__ = ["decrypt_wechat", "key_matches_wechat"]
