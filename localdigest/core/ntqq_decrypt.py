"""兼容层：实现已迁到 :mod:`localdigest.core.adapters.ntqq_decrypt`。"""

from __future__ import annotations

from localdigest.core.adapters.ntqq_decrypt import (
    BATCH_SIZE, NTQQ_HEADER_MAGIC, NTQQ_HEADER_SIZE, _INTERNAL_TABLES,
    _key_literal, _stage_with_wal, decrypt_ntqq, detect_header_size,
    export_plain, list_tables, open_encrypted, strip_header,
)

__all__ = [
    "NTQQ_HEADER_MAGIC", "NTQQ_HEADER_SIZE", "detect_header_size",
    "strip_header", "open_encrypted", "list_tables", "export_plain",
    "decrypt_ntqq",
]
