"""监听页切换减负：会话枚举缓存 + refreshPeers 内容签名去重。"""
from __future__ import annotations

from pathlib import Path

from localdigest import peers_service


def test_current_peers_uses_cache_until_invalidated(monkeypatch) -> None:
    peers_service.invalidate_peers_cache()
    calls = {"n": 0}

    def fake_scan():
        calls["n"] += 1
        return [{"peer": "p1", "name": "群A", "source": "qq"}]

    monkeypatch.setattr(peers_service, "_scan_peers", fake_scan)
    monkeypatch.setattr(peers_service, "_source_signature", lambda: ("sig-v1",))

    row = {"peer": "p1", "name": "群A", "source": "qq"}
    assert peers_service.current_peers() == [row]
    assert peers_service.current_peers() == [row]
    assert calls["n"] == 1, "签名未变不应重复读库"
    got = peers_service.current_peers()
    got[0]["name"] = "被改坏"
    assert peers_service.current_peers()[0]["name"] == "群A"
    peers_service.invalidate_peers_cache()
    peers_service.current_peers()
    assert calls["n"] == 2, "失效后必须重新读库"


def test_source_signature_changes_when_db_file_changes(monkeypatch, tmp_path: Path) -> None:
    db = tmp_path / "msg.db"
    db.write_bytes(b"old")
    monkeypatch.setattr("localdigest.accounts.qq_plain_for_reading", lambda: str(db), raising=False)
    monkeypatch.setattr("localdigest.accounts.wechat_plain_for_reading", lambda: "", raising=False)
    monkeypatch.setattr("localdigest.accounts.dingtalk_plain_for_reading", lambda: "", raising=False)
    sig1 = peers_service._source_signature()
    db.write_bytes(b"new-content-longer")
    sig2 = peers_service._source_signature()
    assert sig1 != sig2


def test_decrypt_clear_label_cache_invalidates_peers(monkeypatch) -> None:
    from localdigest import decrypt_service
    peers_service.invalidate_peers_cache()
    peers_service._PEERS_CACHE["sig"] = ("stale",)
    peers_service._PEERS_CACHE["rows"] = [{"peer": "stale"}]
    monkeypatch.setattr("localdigest.accounts._label_cache", {}, raising=False)
    decrypt_service.clear_label_cache()
    assert peers_service._PEERS_CACHE["sig"] is None
    assert peers_service._PEERS_CACHE["rows"] is None


class _Facade:
    def __init__(self) -> None:
        self.peers = [{"peer": "p1", "name": "群A", "kind": "群聊", "source": "qq"}]
        self.monitored = {"p1"}

    def list_peers(self):
        return [dict(p) for p in self.peers]

    def monitor_peer_ranges(self):
        return {}

    def peer_identities(self):
        return {}

    def monitor_peers(self):
        return set(self.monitored)


def test_refresh_peers_skips_model_reset_when_unchanged() -> None:
    from localdigest.gui.qml_bridge import Backend
    facade = _Facade()
    b = Backend(facade)  # type: ignore[arg-type]
    resets = {"n": 0}
    emits = {"n": 0}
    b._peers.beginResetModel = lambda: resets.__setitem__("n", resets["n"] + 1)
    b.peersChanged.connect(lambda: emits.__setitem__("n", emits["n"] + 1))
    b.refreshPeers()
    assert resets["n"] == 1
    b.refreshPeers()
    assert resets["n"] == 1, "内容未变不应再次 beginResetModel"
    assert emits["n"] == 1
    facade.monitored = set()
    b.refreshPeers()
    assert resets["n"] == 2
