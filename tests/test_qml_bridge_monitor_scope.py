"""首启引导：monitorScopeEmpty 状态缓存与刷新时机。"""
from localdigest.gui.qml_bridge import Backend


class _FakeFacade:
    def __init__(self, peers, monitored):
        self.peers = peers
        self.monitored = set(monitored)
        self.monitor_calls = 0

    def appearance(self) -> dict:
        return {}

    def list_peers(self) -> list:
        return self.peers

    def monitor_peer_ranges(self) -> dict:
        return {}

    def peer_identities(self) -> dict:
        return {}

    def monitor_peers(self) -> set:
        self.monitor_calls += 1
        return self.monitored

    def monitor_start_time(self):
        return None

    def save_monitor_peers(self, keys, start_time=None) -> None:
        self.monitored = set(keys)

    def update_settings(self, patch) -> None:
        pass


def _bridge(peers, monitored):
    return Backend(_FakeFacade(peers, monitored))  # type: ignore[arg-type]


def test_scope_empty_without_any_peer():
    b = _bridge([], [])
    b.refreshPeers()
    assert b.monitorScopeEmpty is True


def test_scope_empty_with_unchecked_peers():
    b = _bridge([{"peer": "g1", "name": "班群", "kind": "group", "source": "qq"}], [])
    b.refreshPeers()
    assert b.monitorScopeEmpty is True


def test_scope_not_empty_when_checked():
    b = _bridge([{"peer": "g1", "name": "班群", "kind": "group", "source": "qq"}], ["g1"])
    b.refreshPeers()
    assert b.monitorScopeEmpty is False


def test_scope_signal_only_on_change():
    b = _bridge([], [])
    emitted = []
    b.monitorScopeChanged.connect(lambda: emitted.append(True))
    b.refreshPeers()
    b.refreshPeers()
    assert emitted == [True]


def test_monitor_peers_called_once_per_refresh():
    b = _bridge([], [])
    b.refreshPeers()
    assert b._facade.monitor_calls == 1
    b.refreshPeers()
    assert b._facade.monitor_calls == 2


def test_save_monitor_peers_refreshes_scope():
    b = _bridge([{"peer": "g1", "name": "班群", "kind": "group", "source": "qq"}], [])
    b.refreshPeers()
    assert b.monitorScopeEmpty is True
    b._peers.toggle(0)
    b.saveMonitorPeers()
    assert b.monitorScopeEmpty is False
