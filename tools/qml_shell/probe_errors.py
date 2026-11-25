"""第 0.5 步探针：把 E1–E6 的真实报错挖出来，而不是靠猜。

用法：
    .venv/Scripts/python.exe tools/qml_shell/probe_errors.py
    .venv/Scripts/python.exe tools/qml_shell/probe_errors.py --style basic

两种模式各跑一次就能判定「报错是否与 Qt 控件风格有关」：
- 默认（不设风格）→ 如果出现 background 定制报错，E1 成立；
- ``--style basic`` → 如果报错消失，E1 的修法有效。

探针会主动触发各页的代码路径（不是只切页）：
切页 + 搜索框聚焦 + 解密进度信号 + 审批列表刷新 + AI 页面信号。
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "qml_demo"))

# 收集所有 Qt 的 warning/critical/debug 消息
_MESSAGES: list[str] = []


def _install_handler() -> None:
    from PySide6.QtCore import qInstallMessageHandler

    def handler(mode, ctx, msg):  # noqa: ARG001
        _MESSAGES.append(msg)

    qInstallMessageHandler(handler)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--style", default="", help="Basic / Fusion / Windows …")
    ap.add_argument("--real", action="store_true")
    args = ap.parse_args()

    if args.style:
        os.environ["QT_QUICK_CONTROLS_STYLE"] = args.style

    from PySide6.QtGui import QGuiApplication

    _install_handler()
    from PySide6.QtQuickControls2 import QQuickStyle

    if args.style:
        QQuickStyle.setStyle(args.style)
    else:
        # 与正式入口一致：默认走 Basic，才能自定义 background
        from localdigest.gui.qml_window import apply_quick_style

        apply_quick_style()

    app = QGuiApplication.instance() or QGuiApplication(sys.argv)

    from localdigest.gui.qml_bridge import Backend
    from localdigest.gui.qml_window import QmlWindow

    if args.real:
        from localdigest.facade import LocalFacade

        facade = LocalFacade()
    else:
        from demo_backend import FakeFacade

        facade = FakeFacade()

    backend = Backend(facade)
    win = QmlWindow(backend)
    win.show()
    app.processEvents()

    root = win.rootObject()

    # 1) 逐页切换并让每页做自己的 Component.onCompleted / onVisibleChanged
    for i in range(6):
        root.setProperty("currentPage", i)
        app.processEvents()

    # 2) 搜索框聚焦（SearchField 有 background 定制，E1 的触发点）
    for name in (""):  # 按类型名找不稳，直接遍历 children
        pass
    stack = root.findChild(type(root), "pageStack")

    def walk(item, depth=0):
        yield item, depth
        if depth > 8:
            return
        for child in item.children():
            yield from walk(child, depth + 1)

    if stack is not None:
        from PySide6.QtQuick import QQuickItem

        for it, _ in walk(stack):
            if isinstance(it, QQuickItem):
                mo = it.metaObject()
                if "TextField" in str(mo.className()):
                    it.setProperty("text", "测试")
                    it.forceActiveFocus() if hasattr(it, "forceActiveFocus") else None
                    app.processEvents()
                    it.setProperty("text", "")
                    app.processEvents()

    # 3) 主动发信号，触发 Connections 里的处理器（E3/E5/E6 的触发点）
    backend.decryptProgress.emit("探针：解密进度")
    backend.decryptFinished.emit({"errors": [], "error": ""})
    app.processEvents()
    backend.settingsLoaded.emit()
    backend.llmTestFinished.emit(True, "ok")
    backend.pushTestFinished.emit("push ok")
    backend.toast.emit("探针 toast")
    backend.accountInfoChanged.emit()
    backend.peersLoaded.emit()
    app.processEvents()

    root.setProperty("currentPage", 5)
    app.processEvents()
    root.setProperty("currentPage", 0)
    app.processEvents()

    win.close()
    win.deleteLater()

    # 输出
    print(f"\n=== 探针 style={args.style or '(未设置)'} real={args.real} ===")
    print(f"消息总数：{len(_MESSAGES)}")
    seen: dict[str, int] = {}
    for m in _MESSAGES:
        key = m.strip()
        seen[key] = seen.get(key, 0) + 1
    for msg, n in seen.items():
        print(f"  [{n}x] {msg}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
