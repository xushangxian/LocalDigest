"""兼容层：实现已迁到 :mod:`localdigest.core.adapters.legacy.database_reader`。"""

from __future__ import annotations

from localdigest.core.adapters.legacy.database_reader import (
    QQNT_HEADER_MAGIC, capture_stable, decrypt_database,
    detect_header_offset, open_database, sha256_file,
)

__all__ = [
    "detect_header_offset", "decrypt_database", "open_database", "sha256_file",
]
