"""改聊天记录路径后必须让快照签名缓存失效，否则「保存并重新识别」没反应。"""
from __future__ import annotations

from localdigest.runtime import snapshots


def test_invalidate_source_signatures_clears_all_platforms():
    snapshots._last_src_sig = ("qq", 1)
    snapshots._wechat_last_sig = ("wx", 2)
    snapshots._dingtalk_last_sig = ("dt", 3)
    snapshots.invalidate_source_signatures()
    assert snapshots._last_src_sig is None
    assert snapshots._wechat_last_sig is None
    assert snapshots._dingtalk_last_sig is None
