"""兼容层：实现已迁到 :mod:`localdigest.core.adapters.memory_reader`。"""

from __future__ import annotations

from localdigest.core.adapters.memory_reader import (
    ALLOWED_NAMES, CHUNK_SIZE, DATA_BLOB, MAX_BYTES, MAX_HITS,
    MEMORY_BASIC_INFORMATION, MEM_COMMIT, PAGE_GUARD, PAGE_NOACCESS,
    PROCESS_QUERY_INFORMATION, PROCESS_VM_READ, TIMEOUT_S,
    DPAPICache, KeyScanner, MemoryRegion, ReadOnlyProcess,
    _crypt32, _dpapi, _kernel32, _name_allowed,
)

__all__ = ["DPAPICache", "ReadOnlyProcess", "KeyScanner", "MemoryRegion"]
