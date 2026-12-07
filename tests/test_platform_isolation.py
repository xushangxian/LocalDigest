"""P1 平台隔离：只勾选某平台时不打开其它平台的库；未解密仓储缺失时安全返回。"""
import sqlite3

import pytest

from localdigest import runlog
from localdigest.core.adapters import qq_repo
from localdigest.pipeline import adapters as pads
from localdigest.pipeline.collect import collect_once
from localdigest.runtime import collector_loop
from localdigest.todos.store import SCHEMA


class SpySource:
    def __init__(self):
        self.calls: list[str] = []

    def peers(self, only_peers=None, min_time=None):
        self.calls.append("qq")
        return iter(())

    def wechat_messages(self, only_peers=None, min_time=None, include_media=None):
        self.calls.append("wx")
        return None

    def dingtalk_messages(self, only_peers=None):
        self.calls.append("dt")
        return None


class FakeLedger:
    def record_scan(self, *a, **k):
        pass

    def shadow_extract(self, *a, **k):
        pass

    def shadow_training(self, *a, **k):
        pass

    def close(self):
        pass


class FakeJudge:
    backend = None


class FakeRepo:
    def __init__(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    def connection(self):
        return self.conn

    def close(self):
        self.conn.close()


def _collect(only_peers):
    source = SpySource()
    collect_once(
        source=source, ledger=FakeLedger(), judge=FakeJudge(), todo_repo=FakeRepo(),
        now=1000, only_peers=only_peers,
        classifier_config={"force_all_llm": True},
        on_log=lambda _m: None,
    )
    return source.calls


def test_only_dingtalk_does_not_touch_qq_or_wechat():
    assert _collect({"dt:g1"}) == ["dt"]


def test_only_qq_does_not_touch_wechat_or_dingtalk():
    assert _collect({"g1"}) == ["qq"]


def test_only_wechat_does_not_touch_qq_or_dingtalk():
    assert _collect({"wx:g1"}) == ["wx"]


def test_mixed_selection_still_scans_all_platforms():
    assert set(_collect({"g1", "wx:g2", "dt:g3"})) == {"qq", "wx", "dt"}


def test_qq_repo_missing_file_returns_empty(tmp_path):
    missing = tmp_path / "no_plain.db"
    assert list(qq_repo.iter_messages(missing)) == []
    assert qq_repo.load_sender_names(missing) == {}
    assert qq_repo.load_peer_names(missing) == {}
    assert qq_repo.list_peers(missing) == []


def test_qq_source_shortcut_when_only_wechat_selected(tmp_path, monkeypatch):
    plain = tmp_path / "qq.plain"
    plain.write_bytes(b"")
    called = []

    def _boom(*a, **k):
        called.append(1)
        raise AssertionError("不应打开 QQ 库")

    monkeypatch.setattr(pads, "iter_messages", _boom)
    source = pads.QQWechatSource(plain)
    assert list(source.peers(only_peers={"wx:g1"})) == []
    assert called == []


def test_manual_scan_failure_is_labeled(monkeypatch):
    messages = []
    for fn in ("refresh_snapshot", "refresh_wechat_snapshot", "refresh_dingtalk_snapshot"):
        monkeypatch.setattr(collector_loop, fn, lambda: None)

    def _fail():
        raise sqlite3.OperationalError("unable to open database file")

    monkeypatch.setattr(collector_loop, "run_round", _fail)
    monkeypatch.setattr(runlog, "exception", lambda m: messages.append(m))
    result = collector_loop.refresh_all_and_scan()
    assert result["found"] == 0 and result["errors"]
    assert any("手动扫描失败" in m and "OperationalError" in m for m in messages), messages


def test_collect_loop_survives_failed_round(monkeypatch):
    import time as time_mod

    class _Stop(Exception):
        pass

    messages = []
    monkeypatch.setattr(runlog, "exception", lambda m: messages.append(m))
    monkeypatch.setattr(runlog, "log", lambda m: None)
    monkeypatch.setattr(collector_loop.settings, "get_intervals",
                        lambda: {"scan_interval": 0, "refresh_interval": 10 ** 9})
    for fn in ("refresh_snapshot", "refresh_wechat_snapshot", "refresh_dingtalk_snapshot"):
        monkeypatch.setattr(collector_loop, fn, lambda: None)

    rounds = []

    def _round():
        rounds.append(1)
        if len(rounds) == 1:
            raise sqlite3.OperationalError("unable to open database file")

    sleeps = []

    def _sleep(_seconds):
        sleeps.append(1)
        if len(sleeps) >= 2:
            raise _Stop()

    monkeypatch.setattr(collector_loop, "run_round", _round)
    monkeypatch.setattr(time_mod, "sleep", _sleep)
    with pytest.raises(_Stop):
        collector_loop.collect_loop(startup_delay=0)
    assert len(rounds) == 2, "单轮失败后循环应继续下一轮"
    assert any("采集轮次异常" in m for m in messages), messages
