"""平台适配器端口 + 注册表（P2-C）。

目标：新增一个聊天平台时，只需新增一个实现 :class:`PlatformAdapter` 的文件
并在 ``PLATFORM_ADAPTERS`` 注册（或配置驱动），不必改 collect/facade/GUI。

设计权衡：现有 QQ/微信/钉钉已由 ``pipeline.adapters.QQWechatSource`` 聚合并
跑通，故本次**只落地扩展点，不切换主调用路径**（保留 re-export shim，零回归）。
新平台可先经 Registry 接入，验证稳定后再逐步迁移既有三平台。

``PlatformAdapter`` 的最小契约：
- ``available()``：本机该平台明文库是否就绪；
- ``build_source()``：返回可被 collect_once 消费的消息源（有 peers 等方法）。
"""
from __future__ import annotations

from typing import Callable, Protocol


class PlatformAdapter(Protocol):
    name: str

    def available(self, paths: dict) -> bool:
        """给定路径集合，判断本平台是否可用于本轮扫描。"""
        ...

    def build_source(self, paths: dict):
        """构造消息源对象（供 collect_once 的 source 参数）。"""
        ...


class PlatformRegistry:
    """适配器注册表：按平台名注册/构建，配置驱动。"""

    def __init__(self) -> None:
        self._adapters: dict[str, Callable[[], PlatformAdapter]] = {}

    def register(self, name: str, factory: Callable[[], PlatformAdapter]) -> None:
        self._adapters[name] = factory

    def has(self, name: str) -> bool:
        return name in self._adapters

    def names(self) -> list[str]:
        return sorted(self._adapters)

    def available(self, paths: dict) -> list[str]:
        return [n for n, f in self._adapters.items()
                if bool(f().available(paths))]

    def build_source(self, name: str, paths: dict):
        f = self._adapters.get(name)
        if f is None:
            return None
        return f().build_source(paths)


# 注册表单例：新平台在此注册即可，不改业务代码
registry = PlatformRegistry()


def register_builtin() -> None:
    """注册内建 QQ/微信/钉钉适配器（复用现有 QQWechatSource，不重写）。"""
    if registry.has("qq"):
        return

    class _BuiltinAdapter:
        name = "builtin"

        def available(self, paths: dict) -> bool:
            from pathlib import Path
            for key in ("qq", "wechat", "dingtalk"):
                p = paths.get(key)
                if not p:
                    continue
                path = Path(p)
                if key == "wechat":
                    if path.is_dir() and any(path.glob("msg_*.plain")):
                        return True
                elif path.exists():
                    return True
            return False

        def build_source(self, paths: dict):
            from pathlib import Path
            from localdigest.pipeline.adapters import QQWechatSource

            def _p(key):
                v = paths.get(key)
                return Path(v) if v else None

            return QQWechatSource(_p("qq") or Path("."),
                                  _p("wechat"), _p("dingtalk"))

    factory = _BuiltinAdapter
    for name in ("qq", "wechat", "dingtalk"):
        registry.register(name, factory)
