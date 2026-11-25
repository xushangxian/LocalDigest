"""步骤 1：最小 QML 验证脚本（独立于正式 gui/，不改任何现有 GUI 代码）。

用法（在仓库根目录）：
    .venv/Scripts/python.exe tools/qml_demo/run_qml_demo.py
    .venv/Scripts/python.exe tools/qml_demo/run_qml_demo.py --offscreen --autotest
    .venv/Scripts/python.exe tools/qml_demo/run_qml_demo.py --shot out.png

验证点：
- QQuickView + FramelessWindowHint + 透明底色组合是否可用；
- MultiEffect 投影是否渲染（非黑块 / 非空白）；
- @Slot 调用、QAbstractListModel dataChanged 刷新、Property notify 绑定；
- nativeEvent(WM_NCHITTEST) 在 QQuickView 上能否复刻原生四边缩放。
"""

from __future__ import annotations

import argparse
import ctypes
import sys
from ctypes import wintypes
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))

from PySide6.QtCore import QObject, Qt, QTimer, QUrl  # noqa: E402
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap, QWindow  # noqa: E402
from PySide6.QtQuick import QQuickView  # noqa: E402

from demo_backend import DemoBackend, FakeFacade, TodosModel  # noqa: E402

# ---------------------------------------------------------------- Win32 缩放
WM_NCHITTEST = 0x0084
HTCLIENT, HTLEFT, HTRIGHT, HTTOP, HTBOTTOM = 1, 10, 11, 12, 15
HTTOPLEFT, HTTOPRIGHT, HTBOTTOMLEFT, HTBOTTOMRIGHT = 13, 14, 16, 17
RESIZE_BORDER = 8


class NativeResize(QObject):
    """复刻 gui/behavior.py 的 WM_NCHITTEST：物理像素 → 逻辑像素按 DPR 换算。

    这是「QML 只负责视觉、原生缩放留在 Python」假设的验证点。
    """

    hits = 0  # 统计被拦截次数，--autotest 时打印
    warned = False

    def __init__(self, window):
        super().__init__(window)
        self.window = window

    def handle(self, event_type, message):
        try:
            if event_type == b"windows_generic_MSG":
                msg = wintypes.MSG.from_address(int(message))
                if msg.message == WM_NCHITTEST:
                    NativeResize.hits += 1
                    return True, self._hit_test(msg.lParam)
        except Exception as e:  # noqa: BLE001
            # 静默吞异常会让「缩放失效」完全无迹可循（本步骤踩过的坑）：
            # 至少要打出来一次。
            if not NativeResize.warned:
                NativeResize.warned = True
                print(f"[WARN] WM_NCHITTEST 处理异常，退回 HTCLIENT：{type(e).__name__}: {e}")
        return None

    def _hit_test(self, lparam):
        # QWindow 没有 isMaximized()/isFullScreen()（那是 QWidget 的），
        # 用 visibility() 判断；写成 QWidget 版会 AttributeError 被吞成 HTCLIENT。
        vis = self.window.visibility()
        if vis in (QWindow.Maximized, QWindow.FullScreen):
            return HTCLIENT
        dpr = self.window.devicePixelRatio() or 1.0
        x = ctypes.c_short(lparam & 0xFFFF).value / dpr
        y = ctypes.c_short((lparam >> 16) & 0xFFFF).value / dpr
        geo = self.window.geometry()
        w, h = self.window.width(), self.window.height()
        b = min(RESIZE_BORDER, w // 4, h // 4)
        local_x, local_y = x - geo.left(), y - geo.top()
        if local_x < 0 or local_y < 0 or local_x >= w or local_y >= h:
            return HTCLIENT
        left, right = local_x < b, local_x >= w - b
        top, bottom = local_y < b, local_y >= h - b
        if top and left:
            return HTTOPLEFT
        if top and right:
            return HTTOPRIGHT
        if bottom and left:
            return HTBOTTOMLEFT
        if bottom and right:
            return HTBOTTOMRIGHT
        if left:
            return HTLEFT
        if right:
            return HTRIGHT
        if top:
            return HTTOP
        if bottom:
            return HTBOTTOM
        return HTCLIENT


class DemoView(QQuickView):
    """QQuickView 子类：把 nativeEvent 转给 NativeResize。"""

    def __init__(self, resize_helper):
        super().__init__()
        self._resize_helper = resize_helper

    def nativeEvent(self, event_type, message):  # noqa: N802
        handled = self._resize_helper.handle(event_type, message)
        if handled is not None:
            return handled
        return super().nativeEvent(event_type, message)


def _make_icon() -> QIcon:
    """演示工具图标：与主程序共用 app.ico，保证截图一致。"""
    from pathlib import Path
    ico = Path(__file__).resolve().parents[2] / "localdigest" / "gui" / "qml" / "app.ico"
    if ico.is_file():
        icon = QIcon(str(ico))
        if not icon.isNull():
            return icon
    pm = QPixmap(64, 64)
    pm.fill(QColor(14, 165, 233))
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor("white"))
    p.drawEllipse(14, 14, 36, 36)
    p.end()
    return QIcon(pm)


def build_view() -> DemoView:
    facade = FakeFacade()
    model = TodosModel()
    backend = DemoBackend(facade, model)

    helper = NativeResize(None)
    view = DemoView(helper)
    helper.window = view

    view.setTitle("LocalDigest · QML Demo")
    view.setFlags(Qt.FramelessWindowHint | Qt.Window)
    # QQuickWindow 的透明背景=setColor(alpha 0)；QWindow 没有 QWidget 的
    # WA_TranslucentBackground。不要设 opacity/opaque，否则 DWM 会补底色。
    view.setColor(QColor(0, 0, 0, 0))
    view.resize(940, 660)
    view.setIcon(_make_icon())

    # 注意：setContextProperty 不转移所有权；Python 侧必须持有引用，
    # 否则对象被 GC 后 QML 里就是 null（正式入口同样由 MainWindow 持有 bridge）。
    view._backend = backend
    view._model = model
    view._facade = facade

    engine = view.engine()
    backend.attach_view(view)
    engine.rootContext().setContextProperty("backend", backend)
    engine.rootContext().setContextProperty("todosModel", model)
    engine.rootContext().setContextProperty("facade", facade)
    view.setSource(QUrl.fromLocalFile(str(HERE / "Demo.qml")))
    if view.status() == QQuickView.Error:
        raise SystemExit("QML 加载失败：\n" + "\n".join(e.toString() for e in view.errors()))

    backend.applyFilter("active", "")
    return view


# ---------------------------------------------------------------- 自检
def _check(view, model) -> bool:
    """不依赖人工肉眼：逐项断言 + 截图。"""
    root = view.rootObject()
    assert root is not None, "rootObject 为空"
    ctx = view._backend
    results: list[tuple[str, bool, str]] = []

    # 1. contextProperty 注入 + @Slot 可调用
    results.append(("contextProperty(backend)", ctx is not None, type(ctx).__name__))

    # 2. Property notify 生效（lastAction 由 slot 更新）
    before = ctx.property("lastAction")
    ctx.applyFilter("all", "")
    after = ctx.property("lastAction")
    results.append(("Property(notify) 更新", before != after, f"{before!r} → {after!r}"))

    # 3. Model roleNames + rowCount
    results.append(("Model rowCount", model.rowCount() == 4,
                    f"rowCount={model.rowCount()}"))
    results.append(("Model roleNames", b"title" in set(model.roleNames().values()),
                    ",".join(sorted(v.decode() for v in model.roleNames().values()))))

    # 4. dataChanged 增量刷新（不 reset）
    resets = {"n": 0}
    model.modelReset.connect(lambda: resets.__setitem__("n", resets["n"] + 1))
    changed = {"n": 0}
    model.dataChanged.connect(lambda *_: changed.__setitem__("n", changed["n"] + 1))
    ctx.refresh()
    results.append(("dataChanged 增量刷新", changed["n"] > 0 and resets["n"] == 0,
                    f"dataChanged={changed['n']} modelReset={resets['n']}"))

    # 5. 增删行
    n0 = model.rowCount()
    ctx.addTodo("自检新增")
    results.append(("create 后行数 +1", model.rowCount() == n0 + 1,
                    f"{n0} → {model.rowCount()}"))
    ctx.deleteTodo(0)
    results.append(("delete 后行数 -1", model.rowCount() == n0,
                    f"→ {model.rowCount()}"))

    # 6. 列表实际渲染了委托
    lv = _find_by_object(root, "QQuickListView")
    count = lv.property("count") if lv is not None else -1
    results.append(("ListView 渲染", count == model.rowCount(), f"count={count}"))

    # 7. MultiEffect 是否真的用上（shader 文件名非空说明 shader 已编译）
    effects = _find_all(root, "MultiEffect")
    frag = effects[0].property("fragmentShader") if effects else None
    results.append(("MultiEffect 可用", bool(frag), str(frag)))

    # 8. QQuickView.nativeEvent 可覆盖
    results.append(("QQuickView.nativeEvent 可覆盖",
                    type(view).nativeEvent is not QQuickView.nativeEvent,
                    "DemoView.nativeEvent"))

    # 9. 真正向窗口发 WM_NCHITTEST，验证原生缩放命中区已接管
    probe = _native_hittest_probe(view)
    if probe is not None:
        results.append(("WM_NCHITTEST 原生缩放", probe["ok"], probe["detail"]))
    else:
        print("[SKIP] WM_NCHITTEST 原生缩放：offscreen 平台无真实窗口句柄")
    results.append(("startSystemMove 可用",
                    hasattr(view, "startSystemMove"), "QWindow.startSystemMove"))

    print("\n=== 步骤 1 自检 ===")
    ok_n = 0
    for name, ok, detail in results:
        print(f"[{'PASS' if ok else 'FAIL'}] {name:<34} {detail}")
        ok_n += 1 if ok else 0
    print(f"{ok_n}/{len(results)} passed")

    _screenshot(view, Path(__file__).with_name("demo_shot.png"))
    return ok_n == len(results)


def _native_hittest_probe(view):
    """向真实窗口句柄发送 WM_NCHITTEST，确认 Python 覆盖的 nativeEvent 被调用。

    SendMessage 是本线程同步调用 Qt 的 WndProc，返回值就是 WM_NCHITTEST 的处理码。
    """
    if sys.platform != "win32":
        return None
    from PySide6.QtGui import QGuiApplication
    if QGuiApplication.platformName() != "windows":
        return None  # offscreen/minimal 没有真实 HWND，SendMessage 无意义
    try:
        hwnd = int(view.winId())
        dpr = view.devicePixelRatio() or 1.0
        geo = view.geometry()
        w, h = view.width(), view.height()

        def hit(lx, ly):
            px = int(round((geo.left() + lx) * dpr)) & 0xFFFF
            py = int(round((geo.top() + ly) * dpr)) & 0xFFFF
            lparam = (py << 16) | px
            return int(ctypes.windll.user32.SendMessageW(hwnd, WM_NCHITTEST, 0, lparam))

        before = NativeResize.hits
        center = hit(w // 2, 70)
        left = hit(2, h // 2)
        top_left = hit(2, 2)
        right = hit(w - 2, h // 2)
        seen = NativeResize.hits - before
        ok = (center == HTCLIENT and left == HTLEFT and top_left == HTTOPLEFT
              and right == HTRIGHT)
        detail = (f"center={center} left={left} topLeft={top_left} right={right} "
                  f"(nativeEvent 命中 {seen} 次, dpr={dpr:g})")
        return {"ok": ok, "detail": detail}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": f"{type(e).__name__}: {e}"}


def _find_by_object(node, type_name: str):
    found = _find_all(node, type_name, first_only=True)
    return found[0] if found else None


def _find_all(node, type_name: str, first_only=False):
    """按 QML 类型名包含匹配（MetaObject 里实际叫 QQuickMultiEffect）。"""
    out = []
    stack = [node]
    while stack:
        n = stack.pop()
        if type_name in n.metaObject().className():
            out.append(n)
            if first_only:
                return out
        for c in n.childItems():
            stack.append(c)
    return out


def _screenshot(view, path: Path) -> None:
    img = view.grabWindow()
    img.save(str(path))
    print(f"截图：{path}  ({img.width()}x{img.height()})")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--offscreen", action="store_true", help="不显示窗口（CI/自检用）")
    ap.add_argument("--autotest", action="store_true", help="跑自检并退出")
    ap.add_argument("--shot", default="", help="显示窗口后截图到该路径")  # noqa: E501
    ap.add_argument("--quit-after", type=int, default=0, help="N 毫秒后自动退出")
    args = ap.parse_args()

    if args.offscreen:
        import os
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    from PySide6.QtGui import QGuiApplication
    app = QGuiApplication.instance() or QGuiApplication(sys.argv)
    view = build_view()

    if args.autotest:
        view.show()
        app.processEvents()
        ok = _check(view, view._model)
        return 0 if ok else 1

    view.show()
    if args.shot:
        def _shot():
            _screenshot(view, Path(args.shot))
            app.quit()
        QTimer.singleShot(700, _shot)
    elif args.quit_after:
        QTimer.singleShot(args.quit_after, app.quit)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
