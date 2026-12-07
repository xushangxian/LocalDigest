"""API Key 凭据存储：DPAPI 优先、旧明文保留、异常降级、掩码不写盘。"""
import pytest

from localdigest import config as cfgmod
from localdigest import secret_store
from localdigest.core.adapters import memory_reader
from localdigest.gui.qml_bridge import Backend
from localdigest import settings_store


class _FakeCache:
    data = {}
    fail = False

    def __init__(self, path):
        self.path = path

    def store(self, blob):
        if _FakeCache.fail:
            raise OSError("dpapi unavailable")
        _FakeCache.data[self.path] = blob

    def load(self):
        return _FakeCache.data.get(self.path)


@pytest.fixture(autouse=True)
def _isolate(monkeypatch, tmp_path):
    monkeypatch.setattr(cfgmod.config, "data_dir", str(tmp_path))
    monkeypatch.setattr(memory_reader, "DPAPICache", _FakeCache)
    _FakeCache.data = {}
    _FakeCache.fail = False
    yield


def test_load_from_dpapi_first(monkeypatch):
    path = str(secret_store._path())
    _FakeCache.data[path] = b"sk-dpapi"
    monkeypatch.setattr(settings_store, "load_settings",
                        lambda: {"llm": {"openai_api_key": "sk-legacy"}})
    assert secret_store.load_api_key() == "sk-dpapi"


def test_migrate_legacy_keeps_plaintext(monkeypatch):
    monkeypatch.setattr(settings_store, "load_settings",
                        lambda: {"llm": {"openai_api_key": "sk-legacy"}})
    assert secret_store.load_api_key() == "sk-legacy"
    assert str(secret_store._path()) in _FakeCache.data
    # 旧明文仍可读：回退到老版本 exe 时不丢密钥
    assert settings_store.load_settings()["llm"]["openai_api_key"] == "sk-legacy"


def test_env_fallback(monkeypatch):
    monkeypatch.setattr(settings_store, "load_settings", lambda: {"llm": {}})
    monkeypatch.setattr(cfgmod.config, "llm_openai_api_key", "sk-env")
    assert secret_store.load_api_key() == "sk-env"


def test_dpapi_failure_falls_back_to_plaintext(monkeypatch):
    _FakeCache.fail = True
    saved = []
    monkeypatch.setattr(settings_store, "update_settings",
                        lambda patch: saved.append(patch))
    secret_store.save_api_key("sk-new")
    assert saved and saved[0]["llm"]["openai_api_key"] == "sk-new"


def test_masked_key_not_written():
    secret_store.save_api_key(secret_store.MASKED)
    assert not _FakeCache.data


class _FakeFacade:
    def __init__(self):
        self.patches = []

    def appearance(self) -> dict:
        return {}

    def update_settings(self, patch):
        self.patches.append(patch)

    def llm_config(self) -> dict:
        return {}


def test_save_llm_does_not_write_key_to_settings(monkeypatch):
    written = []
    monkeypatch.setattr(secret_store, "save_api_key", lambda key: written.append(key))
    facade = _FakeFacade()
    b = Backend(facade)  # type: ignore[arg-type]
    b.saveLlm("openai", "", "", "https://api.example/v1", "model", "sk-new")
    assert "openai_api_key" not in facade.patches[0]["llm"]
    assert written == ["sk-new"]
