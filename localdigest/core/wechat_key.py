"""兼容层：实现已迁到 :mod:`localdigest.core.adapters.wechat_key`。"""

from __future__ import annotations

from localdigest.core.adapters.wechat_key import (
    AES_BLOCK_SIZE, HMAC_SHA512_SIZE, IV_SIZE, KEY_SIZE, PAGE_SIZE,
    PROCESS_QUERY_INFORMATION, PROCESS_VM_READ, ROUND_COUNT, SALT_SIZE,
    _MBI, _find_anchor_offsets, _get_memory_regions, _is_ok,
    _is_potential_key, _read_mem, _scan_region, _xor_raw_key,
    extract_internal_key, extract_wechat_key,
)

__all__ = ["extract_internal_key", "extract_wechat_key", "_is_potential_key"]
