"""桌面 GUI 入口：单窗口 + 系统托盘 + 后台线程（worker + 极简日历 HTTP）。

默认加载 QML 界面（``gui/qml/Main.qml`` + ``QmlWindow``）。
保留 Widgets 旧界面作为回滚通道：``python -m localdigest --legacy-widgets``。

注意导入顺序：FastAPI/pydantic 必须在 PySide6 之前加载——先 import PySide6 会让
shiboken 的 import hook 在 pydantic 内部触发，导致 "partially initialized module"。
"""

from __future__ import annotations

import os
import sys
import threading

# 后台常驻降载：即使将来回退到 sklearn/joblib 权重，也不让 OpenBLAS/OMP
# 按 CPU 核数起一堆空转线程（实测会多出 5 个线程、烧掉上百秒 CPU）。
# 必须在任何可能的 numpy 导入之前设置；用户显式配置过的值保持不动。
for _thread_env in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS",
                    "NUMEXPR_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
    os.environ.setdefault(_thread_env, "1")

import localdigest.web.calendar_only  # noqa: F401  预热 FastAPI/pydantic
import uvicorn
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from localdigest.facade import LocalFacade


def _ensure_std_streams() -> None:
    """窗口模式（PyInstaller console=False）下 stdout/stderr 是 None。

    uvicorn 的 DefaultFormatter 会直接调用 ``sys.stdout.isatty()``，中文
    Windows 打包版因此启动即崩（v0.3.5 实测 ValueError: Unable to configure
    formatter 'default'）。在构造 uvicorn.Config 之前把空流指向 devnull，
    第三方库对标准流的常规假设就不会再把 GUI 带崩。
    """
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")


def _spawn(target, *, name: str = "") -> None:
    """后台线程统一入口：异常必须落日志，不能在 console=False 的打包版里静默消失。"""

    def _runner() -> None:
        try:
            target()
        except Exception as e:  # noqa: BLE001 —— 线程异常无处冒泡，只能记日志
            try:
                from localdigest import runlog

                runlog.error(f"后台线程异常{(' ' + name) if name else ''}："
                             f"{type(e).__name__}: {e}")
            except Exception:  # noqa: BLE001
                pass

    threading.Thread(target=_runner, daemon=True).start()


def _mask_url(url: str) -> str:
    """订阅 URL 写日志前把 token 参数掩码，避免凭据进日志文件。"""
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

    parts = urlsplit(url)
    if not parts.query:
        return url
    query = [(key, "***" if key.lower() == "token" else value)
             for key, value in parse_qsl(parts.query, keep_blank_values=True)]
    return urlunsplit((parts.scheme, parts.netloc, parts.path,
                       urlencode(query, safe="*"), parts.fragment))


def _probe_calendar(host: str, port: int, on_ok, on_error, *,
                    attempts: int = 20, interval: float = 0.1,
                    connector=None) -> bool:
    """等待日历端口真正可连接后才报「已启动」；失败必须显式报错。"""
    import socket
    import time

    connector = connector or socket.create_connection
    probe_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    for _ in range(max(1, attempts)):
        try:
            with connector((probe_host, port), timeout=0.15):
                on_ok()
                return True
        except OSError:
            if interval:
                time.sleep(interval)
    on_error()
    return False


def _make_calendar_server(app, facade) -> "uvicorn.Server":
    """构造订阅服务；显式关掉 ANSI 颜色，避免窗口模式探测 isatty 崩溃。"""
    config = uvicorn.Config(
        app, host=facade.host(), port=facade.port(),
        log_level="warning", access_log=False, use_colors=False)
    server = uvicorn.Server(config)
    server.install_signal_handlers = lambda: None  # 非主线程不能注册信号
    return server


def _make_tray(win, facade, app, icon) -> QSystemTrayIcon:
    tray = QSystemTrayIcon(icon, app)
    tray.setToolTip("LocalDigest")
    menu = QMenu()
    a_show = menu.addAction("打开窗口")
    a_show.triggered.connect(win.show_and_raise)

    def do_scan():
        _spawn(facade.scan)

    # 只有一项：facade.scan 就是「重新解密 QQ/微信快照 → 跑一轮扫描」，
    # 原来「立即扫描」和「刷新数据并扫描」连的是同一个函数，属于纯重复入口。
    a_scan = menu.addAction("立即扫描（刷新数据后扫描）")
    a_scan.triggered.connect(do_scan)
    menu.addSeparator()
    a_quit = menu.addAction("退出")
    a_quit.triggered.connect(app.quit)
    tray.setContextMenu(menu)
    tray.activated.connect(
        lambda reason: win.show_and_raise() if reason == QSystemTrayIcon.Trigger else None)
    tray.show()
    return tray


def main() -> int:
    # 必须先兜底标准流：uvicorn.Config 在下面构造时会配置 formatter，
    # console=False 下 stdout=None 会直接让整个 GUI 启动失败。
    _ensure_std_streams()

    # Windows 任务栏按 AppUserModelID 分组：源码用 python.exe 启动时若不显式
    # 声明，任务栏会显示 python 图标而不是窗口的品牌图标。必须在 QApplication
    # 创建前调用（Qt 文档要求），否则设置无效。
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "LocalDigest.App.1")
        except Exception:  # noqa: BLE001 —— 非 Windows / 老系统忽略
            pass

    # 必须在 QApplication 创建前选定控件风格，否则自定义 background 会被原生
    # 风格拒绝（E1）。位置错了这条修法完全无效，勿移动。
    from localdigest.gui.qml_window import apply_quick_style

    apply_quick_style()

    app = QApplication.instance() or QApplication(sys.argv)
    # 应用级图标：与 AppUserModelID 一起确保任务栏显示品牌图标而非 python.exe
    app.setWindowIcon(_icon_from("app_blue.ico"))
    app.setQuitOnLastWindowClosed(False)

    # 单实例：托盘程序重复启动会让两个进程同时扫描、重复建待办
    try:
        import ctypes
        mutex = ctypes.windll.kernel32.CreateMutexW(
            None, False, "LocalDigest.SingleInstance")
        app._single_mutex = mutex  # 保持句柄存活
        if ctypes.windll.kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.information(
                None, "LocalDigest",
                "LocalDigest 已经在运行（系统托盘里）。\n"
                "请从托盘图标打开窗口，不要重复启动。")
            return 0
    except Exception:  # noqa: BLE001 —— 非 Windows / 取不到 API 时不做限制
        pass

    # 单机一体：GUI 与业务层同进程，只通过 AppFacade 调用
    facade = LocalFacade()
    facade.ensure_dirs()
    facade.log_session_header()

    facade.start_background()
    from localdigest import runlog
    from localdigest.web.calendar_only import app as _cal_app

    # 显式 Server + 异常落日志：旧的 uvicorn.run 在 daemon 线程里失败时
    # console=False 的打包版完全不可见，日志却无条件写「已启动」。
    _cal_server = _make_calendar_server(_cal_app, facade)
    _spawn(_cal_server.run, name="日历订阅服务")

    def _calendar_ready() -> None:
        facade.log(f"日历订阅服务已启动：{_mask_url(facade.subscription_url())}")

    def _calendar_failed() -> None:
        runlog.error("日历订阅服务不可用：端口未监听，手机日历订阅将失败")

    _spawn(lambda: _probe_calendar(facade.host(), facade.port(),
                                   _calendar_ready, _calendar_failed),
           name="日历订阅探测")

    legacy = "--legacy-widgets" in sys.argv
    if legacy:
        from localdigest.gui.window import MainWindow

        win = MainWindow(facade)
        tray = _make_tray(win, facade, app, _tray_icon())
        win.attach_tray(tray)
        facade.log("GUI：Widgets 旧界面（--legacy-widgets）")
    else:
        from localdigest.gui.qml_bridge import Backend
        from localdigest.gui.qml_window import DesktopNotifier, QmlWindow

        backend = Backend(facade)
        win = QmlWindow(backend)
        tray = _make_tray(win, facade, app, _tray_icon(backend.trayIconFile))
        # 主题切换时托盘图标一同更换（窗口图标由 QmlWindow 自己监听）
        backend.appearanceChanged.connect(
            lambda: tray.setIcon(_tray_icon(backend.trayIconFile)))
        notifier = DesktopNotifier(facade, win)
        notifier.attach_tray(tray)
        app._desktop_notifier = notifier  # 保持引用，避免被 GC
        # 首次进入时把待办页数据拉到最新（页面自身只负责筛选状态）
        backend.refreshTodos()
        backend.refreshPendingCount()
        facade.log("GUI：QML 界面（默认）")
    win.show()
    facade.log("托盘图标已就绪")
    return app.exec()


def _icon_from(name: str):
    """从 qml 资源目录加载图标；资源缺失时返回空 QIcon（调用方回退）。"""
    from pathlib import Path
    from PySide6.QtGui import QIcon
    path = Path(__file__).resolve().parent / "qml" / name
    if not path.is_file():
        return QIcon()
    icon = QIcon(str(path))
    return icon if not icon.isNull() else QIcon()


def _tray_icon(file_name: str | None = None):
    """系统托盘图标：用简化版（去掉小尺寸看不清的对勾徽记）。"""
    from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
    icon = _icon_from(file_name or "tray.png")
    if not icon.isNull():
        return icon
    pm = QPixmap(64, 64)
    pm.fill(QColor("#3A5D88"))  # 晴湖蓝（默认主题）
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor("white"))
    p.drawRoundedRect(2, 2, 60, 60, 14, 14)
    p.end()
    return QIcon(pm)


def _legacy_icon():
    """旧界面窗口图标：与主界面一致，从 app.ico 加载，失败回退绘制。"""
    from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
    icon = _icon_from("app.ico")
    if not icon.isNull():
        return icon
    pm = QPixmap(64, 64)
    pm.fill(QColor("#3A5D88"))  # 晴湖蓝（默认主题）
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor("white"))
    p.drawRoundedRect(2, 2, 60, 60, 14, 14)
    p.end()
    return QIcon(pm)


if __name__ == "__main__":
    raise SystemExit(main())
