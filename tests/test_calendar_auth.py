"""日历订阅：可选 token 鉴权，空值时保持旧行为。"""
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from localdigest import config as cfgmod
from localdigest.facade import LocalFacade
from localdigest.web import calendar_only


@pytest.fixture(autouse=True)
def _no_real_db(monkeypatch):
    """测试不碰真实待办库，只验证鉴权与 URL 生成。"""
    monkeypatch.setattr(calendar_only.store_sync, "get_todos", lambda **kw: [])


def test_no_token_config_keeps_legacy_behavior(monkeypatch):
    monkeypatch.setattr(cfgmod.config, "token", "")
    resp = TestClient(calendar_only.app).get("/calendar.ics")
    assert resp.status_code == 200
    assert "text/calendar" in resp.headers["content-type"]


def test_token_required_when_configured(monkeypatch):
    monkeypatch.setattr(cfgmod.config, "token", "abc123")
    client = TestClient(calendar_only.app)
    assert client.get("/calendar.ics").status_code == 401
    assert client.get("/calendar.ics", params={"token": "wrong"}).status_code == 401
    assert client.get("/calendar.ics", params={"token": "abc123"}).status_code == 200


def test_subscription_url_uses_query_and_keeps_path(monkeypatch):
    monkeypatch.setattr(cfgmod.config, "token", "")
    assert LocalFacade().subscription_url().endswith("/calendar.ics")

    monkeypatch.setattr(cfgmod.config, "token", "a b")
    url = LocalFacade().subscription_url()
    assert urlsplit(url).path.endswith("/calendar.ics")
    assert parse_qs(urlsplit(url).query)["token"] == ["a b"]
