"""兼容层：实现已迁到 :mod:`localdigest.core.adapters.dingtalk_key`。"""

from __future__ import annotations

from localdigest.core.adapters.dingtalk_key import (
    DB_REL, META_NAME, PAGE, capture_dingtalk_key, derive_key,
    find_dingtalk_dir, find_uid, get_salt, iter_dingtalk_bases,
    meta_path, read_meta, read_user_config, verify_key, write_meta,
)

__all__ = [
    "capture_dingtalk_key", "derive_key", "verify_key", "find_uid", "get_salt",
    "find_dingtalk_dir", "iter_dingtalk_bases", "read_meta", "write_meta",
]
