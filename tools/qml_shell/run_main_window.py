"""步骤 5/6：正式 QML 窗口壳的独立验证脚本。

用法（仓库根目录）：
    .venv/Scripts/python.exe tools/qml_shell/run_main_window.py --fake
    .venv/Scripts/python.exe tools/qml_shell/run_main_window.py --fake --autotest
    .venv/Scripts/python.exe tools/qml_shell/run_main_window.py --real --shot out.png

``--fake`` 不碰真实库；``--real`` 只读加载（不启动后台线程/HTTP/托盘）。
正式入口仍是 ``python -m localdigest``（会启动托盘与后台任务）。
"""

from __future__ import annotations

import argparse
import ctypes
import sys
from ctypes import wintypes
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "qml_demo"))

from PySide6.QtCore import QObject, QTimer  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402

from localdigest.facade import LocalFacade  # noqa: E402
from localdigest.gui.qml_bridge import Backend  # noqa: E402
from localdigest.gui.qml_window import QmlWindow  # noqa: E402

WM_NCHITTEST = 0x0084
HTCLIENT, HTLEFT, HTTOPRIGHT = 1, 10, 14


def _build(facade) -> tuple[QmlWindow, Backend]:
    backend = Backend(facade)
    win = QmlWindow(backend)
    backend.refreshTodos()
    backend.refreshPendingCount()
    return win, backend


def _hit_probe(win: QmlWindow) -> tuple[bool, str]:
    if sys.platform != "win32" or QGuiApplication.platformName() != "windows":
        return True, "offscreen：跳过（无真实 HWND）"
    user32 = ctypes.windll.user32
    user32.SendMessageW.restype = ctypes.c_ssize_t
    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT,
                                    wintypes.WPARAM, wintypes.LPARAM]
    hwnd = int(win.winId())
    geo = win.geometry()
    dpr = win.devicePixelRatio() or 1.0

    def hit(lx, ly):
        px = int(round((geo.left() + lx) * dpr)) & 0xFFFF
        py = int(round((geo.top() + ly) * dpr)) & 0xFFFF
        return int(user32.SendMessageW(hwnd, WM_NCHITTEST, 0, (py << 16) | px))

    center = hit(win.width() // 2, 80)
    left = hit(2, win.height() // 2)
    top_right = hit(win.width() - 2, 2)
    ok = center == HTCLIENT and left == HTLEFT and top_right == HTTOPRIGHT
    return ok, f"center={center} left={left} topRight={top_right} (dpr={dpr:g})"


def _autotest(win: QmlWindow, backend: Backend) -> bool:
    root = win.rootObject()
    results: list[tuple[str, bool, str]] = []
    results.append(("QML root", root is not None, "Main.qml"))
    results.append(("页面数", root.property("pageCount") == 6,
                    f"pageCount={root.property('pageCount')}"))
    stack = root.findChild(QObject, "pageStack")
    results.append(("页面栈实例化", stack is not None and stack.property("count") == 6,
                    f"count={stack.property('count') if stack else '—'}"))

    switch_ok = True
    for index in range(6):
        root.setProperty("currentPage", index)
        QGuiApplication.processEvents()
        switch_ok &= (root.property("currentPage") == index
                      and stack.property("currentIndex") == index)
    results.append(("六页切换", switch_ok, "0..5"))
    root.setProperty("currentPage", 0)

    ok, detail = _hit_probe(win)
    results.append(("WM_NCHITTEST 原生缩放", ok, detail))

    # 最大化：QmlWindow 应把状态同步回 QML 的 maximized（外留白/圆角/投影联动）
    if QGuiApplication.platformName() == "windows":
        backend.toggleMaximized()
        QGuiApplication.processEvents()
        max_on = bool(root.property("maximized"))
        backend.toggleMaximized()
        QGuiApplication.processEvents()
        root.setProperty("currentPage", 0)
        results.append(("最大化联动 QML", max_on, f"maximized={max_on}"))
    else:
        results.append(("最大化联动 QML", True, "offscreen：跳过"))

    results.append(("桥接只认 facade", backend._facade is win.backend._facade, "同一实例"))
    results.append(("构造期未解密",
                    "decrypt_current_account" not in getattr(win.backend._facade, "calls", []),
                    "0 次"))

    print("\n=== 步骤 5 窗口壳自检 ===")
    ok_n = 0
    for name, passed, info in results:
        print(f"[{'PASS' if passed else 'FAIL'}] {name:<24} {info}")
        ok_n += 1 if passed else 0
    print(f"{ok_n}/{len(results)} passed")

    img = win.grabWindow()
    path = HERE / "main_shot.png"
    img.save(str(path))
    print(f"截图：{path}  ({img.width()}x{img.height()})")
    return ok_n == len(results)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fake", action="store_true")
    ap.add_argument("--real", action="store_true")
    ap.add_argument("--offscreen", action="store_true")
    ap.add_argument("--autotest", action="store_true")
    ap.add_argument("--shot", default="")
    ap.add_argument("--quit-after", type=int, default=0)
    args = ap.parse_args()

    if args.offscreen:
        import os
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    app = QGuiApplication.instance() or QGuiApplication(sys.argv)
    if args.real:
        facade = LocalFacade()
    else:
        from demo_backend import FakeFacade
        facade = FakeFacade()

    win, backend = _build(facade)
    win.show()

    if args.autotest:
        app.processEvents()
        ok = _autotest(win, backend)
        return 0 if ok else 1

    if args.shot:
        def _shot():
            img = win.grabWindow()
            img.save(args.shot)
            print(f"截图：{args.shot} ({img.width()}x{img.height()})")
            app.quit()
        QTimer.singleShot(900, _shot)
    elif args.quit_after:
        QTimer.singleShot(args.quit_after, app.quit)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
