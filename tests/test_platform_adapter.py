"""P2-C 平台适配器注册表：新增平台无需改业务代码。"""
from localdigest.ports import platform_adapter as pa


class FakeAdapter:
    name = "fake"

    def __init__(self, available=True):
        self._available = available

    def available(self, paths):
        return self._available

    def build_source(self, paths):
        return {"source": paths}


def test_registry_register_and_build():
    reg = pa.PlatformRegistry()
    reg.register("fake", lambda: FakeAdapter())
    assert reg.has("fake")
    assert reg.names() == ["fake"]
    assert reg.available({"x": 1}) == ["fake"]
    assert reg.build_source("fake", {"x": 1}) == {"source": {"x": 1}}


def test_registry_unavailable():
    reg = pa.PlatformRegistry()
    reg.register("fake", lambda: FakeAdapter(available=False))
    assert reg.available({}) == []


def test_registry_unknown_source_returns_none():
    reg = pa.PlatformRegistry()
    assert reg.build_source("nope", {}) is None


def test_builtin_adapters_registered():
    pa.register_builtin()
    assert pa.registry.has("qq")
    assert pa.registry.has("wechat")
    assert pa.registry.has("dingtalk")
    # 注册幂等
    pa.register_builtin()
    assert len([n for n in pa.registry.names() if n in ("qq", "wechat", "dingtalk")]) == 3
