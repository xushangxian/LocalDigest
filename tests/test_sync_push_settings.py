"""推送/日历同步开关的默认值、限幅与向后兼容。"""
from __future__ import annotations

from localdigest import settings


def test_push_config_defaults_and_limits(monkeypatch):
    monkeypatch.setattr(settings, "load_settings", lambda: {})
    p = settings.get_push_config()
    assert p["deadline_enabled"] is True
    assert p["on_change_enabled"] is False
    assert p["lead_minutes"] == 60
    assert p["quiet_start"] and p["quiet_end"]

    monkeypatch.setattr(settings, "load_settings", lambda: {
        "push": {"deadline_enabled": False, "on_change_enabled": True,
                 "lead_minutes": 99999}})
    p = settings.get_push_config()
    assert p["deadline_enabled"] is False
    assert p["on_change_enabled"] is True
    assert p["lead_minutes"] == 1440

    monkeypatch.setattr(settings, "load_settings", lambda: {
        "push": {"lead_minutes": "not-int"}})
    assert settings.get_push_config()["lead_minutes"] == 60


def test_sync_config_defaults_and_limits(monkeypatch):
    monkeypatch.setattr(settings, "load_settings", lambda: {})
    s = settings.get_sync_config()
    assert s["caldav_enabled"] is False
    assert s["caldav_downlink"] is True
    assert s["poll_interval"] == 30
    assert s["caldav_url"] == ""

    monkeypatch.setattr(settings, "load_settings", lambda: {
        "sync": {"caldav_enabled": True, "poll_interval": 9999,
                 "caldav_url": "  http://100.107.240.121:5232/  ",
                 "caldav_user": " u ", "caldav_password": "pw"}})
    s = settings.get_sync_config()
    assert s["caldav_enabled"] is True
    assert s["poll_interval"] == 600
    assert s["caldav_url"] == "http://100.107.240.121:5232/"
    assert s["caldav_user"] == "u"
    assert s["caldav_password"] == "pw"


def test_facade_and_bridge_expose_sync_config(monkeypatch):
    from localdigest.facade import LocalFacade
    from localdigest.gui.qml_bridge import Backend

    assert hasattr(LocalFacade, "sync_config")
    assert hasattr(Backend, "saveSync")
    assert hasattr(Backend, "loadSettings")
