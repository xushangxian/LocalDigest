"""兼容层：实现已迁到 :mod:`localdigest.core.adapters.qq_key`。"""

from __future__ import annotations

from localdigest.core.adapters.qq_key import (
    _on_msg, _report_candidates, capture_qq_key,
)

__all__ = ["capture_qq_key"]
