"""打包版 console=False 下标准流为 None 时，订阅服务不得拖垮 GUI 启动。

回归 v0.3.5：uvicorn.logging.DefaultFormatter 直接调用 sys.stdout.isatty()，
而 PyInstaller windowed 模式 sys.stdout is None，导致 uvicorn.Config 构造时
ValueError: Unable to configure formatter 'default'，程序启动即退出。
"""
import sys

from localdigest.gui import app as gui_app


class _FakeFacade:
    def host(self):
        return "127.0.0.1"

    def port(self):
        return 18766


def _asgi_noop(scope, receive, send):
    pass


def test_ensure_std_streams_replaces_none(monkeypatch):
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)

    gui_app._ensure_std_streams()

    assert sys.stdout is not None
    assert sys.stderr is not None
    sys.stdout.write("ok")
    sys.stderr.write("ok")


def test_calendar_server_builds_without_console(monkeypatch):
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    gui_app._ensure_std_streams()

    server = gui_app._make_calendar_server(_asgi_noop, _FakeFacade())

    assert server.config.use_colors is False
    assert server.config.host == "127.0.0.1"
    assert server.config.port == 18766
    assert server.install_signal_handlers() is None


def test_calendar_server_disables_colors_even_with_console(monkeypatch):
    """有控制台时也显式关颜色，避免给 GUI 进程引入 ANSI 输出。"""
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    gui_app._ensure_std_streams()

    server = gui_app._make_calendar_server(_asgi_noop, _FakeFacade())
    assert server.config.log_config["formatters"]["default"]["use_colors"] is False
