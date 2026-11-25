"""兼容层：旧手写 QQ 加密实现已迁到 :mod:`localdigest.core.adapters.legacy.cipher`。

仅历史测试与旧工具使用；真机解密走 ``ntqq_decrypt``（SQLCipher）。
"""

from __future__ import annotations

from localdigest.core.adapters.legacy.cipher import (
    SQLITE_MAGIC, CipherParams, _hmac_fn, _payload_range, _tail_fields,
    decrypt_page, derive_qq_keys, mac_input, verify_page,
)

__all__ = [
    "CipherParams", "derive_qq_keys", "mac_input", "verify_page", "decrypt_page",
]
