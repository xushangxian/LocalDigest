"""步骤 3：待办页 QML 垂直切片的独立运行脚本。

用法（在仓库根目录）：
    .venv/Scripts/python.exe tools/qml_todos/run_qml_todos.py --fake
    .venv/Scripts/python.exe tools/qml_todos/run_qml_todos.py            # 真实 LocalFacade（只读加载）
    .venv/Scripts/python.exe tools/qml_todos/run_qml_todos.py --fake --autotest
    .venv/Scripts/python.exe tools/qml_todos/run_qml_todos.py --fake --shot out.png

注意：``--autotest`` 只读列表，不执行新建/删除/编辑，不会写本机数据。
真实模式打开后，界面上的操作会正常写库（与正式 GUI 一致）。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT))                       # localdigest 包
sys.path.insert(0, str(HERE.parent / "qml_demo"))   # 复用步骤 1 的窗口壳/假数据

from PySide6.QtCore import Qt, QTimer, QUrl  # noqa: E402
from PySide6.QtGui import QColor, QGuiApplication  # noqa: E402
from PySide6.QtQuick import QQuickView  # noqa: E402

from run_qml_demo import DemoView, NativeResize, _make_icon  # noqa: E402

from localdigest.facade import LocalFacade  # noqa: E402
from localdigest.gui.qml_bridge import Backend  # noqa: E402

HITS = {"decrypt": 0}


class CountingLocalFacade(LocalFacade):
    """自检用：记录解密是否被调用（步骤 3 不应在构造/加载期解密）。"""

    def decrypt_current_account(self, progress=None):
        HITS["decrypt"] += 1
        return super().decrypt_current_account(progress)


def build_view(facade) -> DemoView:
    helper = NativeResize(None)
    view = DemoView(helper)
    helper.window = view

    backend = Backend(facade)
    view._backend = backend
    view._facade = facade

    view.setTitle("LocalDigest · 待办")
    view.setFlags(Qt.FramelessWindowHint | Qt.Window)
    view.setColor(QColor(0, 0, 0, 0))
    view.resize(940, 660)
    view.setIcon(_make_icon())

    engine = view.engine()
    backend.attach_view(view)
    engine.rootContext().setContextProperty("backend", backend)
    view.setSource(QUrl.fromLocalFile(str(HERE / "Shell.qml")))
    if view.status() == QQuickView.Error:
        raise SystemExit("QML 加载失败：\n" + "\n".join(e.toString() for e in view.errors()))

    # 根节点自己声明了 property var bridge，会遮蔽同名 context 属性，
    # 必须显式赋值（正式入口由窗口壳注入，同理）。
    view.rootObject().setProperty("bridge", backend)

    backend.refreshTodos()
    backend.refreshPendingCount()
    return view


def _find_all(node, type_name: str, first_only=False):
    out: list = []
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


def _find_child_item(node, type_name: str):
    found = _find_all(node, type_name, first_only=True)
    return found[0] if found else None


def _count_delegates(root) -> int:
    """统计 ListView 实际创建的委托。

    PySide6 没暴露 ``qmlTypeName()``，无法按 QML 类型名找 TodoCard；
    ListView 的委托是 ``contentItem`` 的直接子项，数量即已实例化行数。
    """
    lv = _find_all(root, "QQuickListView", first_only=True)
    if not lv:
        return 0
    content = lv[0].property("contentItem")
    return len(content.childItems()) if content is not None else 0


def _autotest(view) -> bool:
    root = view.rootObject()
    backend = view._backend
    model = backend.todosModel
    results: list[tuple[str, bool, str]] = []

    results.append(("QML root", root is not None, type(root).__name__ if root else "None"))
    results.append(("Bridge 注入", view._backend is backend, "backend context property"))
    results.append(("加载期未解密", HITS["decrypt"] == 0, f"decrypt 调用 {HITS['decrypt']} 次"))

    count = model.rowCount()
    results.append(("model 行数与 UI 一致", backend.todoCount == count,
                    f"todoCount={backend.todoCount} rowCount={count}"))

    cards = _count_delegates(root)
    results.append(("TodoCard 委托渲染", cards == count,
                    f"委托={cards} 行={count}"))

    roles = set(model.roleNames().values())
    results.append(("QML role 完整", {b"title", b"dueText", b"expanded"} <= roles,
                    ",".join(sorted(r.decode() for r in roles))))

    edit_sheet = _find_all(root, "EditSheet")
    results.append(("编辑弹层已加载", len(edit_sheet) == 1,
                    f"{len(edit_sheet)} 个 EditSheet"))

    print("\n=== 步骤 3 待办页自检 ===")
    ok_n = 0
    for name, ok, detail in results:
        print(f"[{'PASS' if ok else 'FAIL'}] {name:<26} {detail}")
        ok_n += 1 if ok else 0
    print(f"{ok_n}/{len(results)} passed")
    _screenshot(view, HERE / "todos_shot.png")
    return ok_n == len(results)


def _screenshot(view, path: Path) -> None:
    img = view.grabWindow()
    img.save(str(path))
    print(f"截图：{path}  ({img.width()}x{img.height()})")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fake", action="store_true", help="使用内存假数据（不碰真实库）")
    ap.add_argument("--offscreen", action="store_true")
    ap.add_argument("--autotest", action="store_true")
    ap.add_argument("--shot", default="")
    ap.add_argument("--quit-after", type=int, default=0)
    args = ap.parse_args()

    if args.offscreen:
        import os
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    app = QGuiApplication.instance() or QGuiApplication(sys.argv)

    if args.fake:
        from demo_backend import FakeFacade
        facade = FakeFacade()
    else:
        facade = CountingLocalFacade()

    view = build_view(facade)

    if args.autotest:
        view.show()
        app.processEvents()
        ok = _autotest(view)
        return 0 if ok else 1

    view.show()
    if args.shot:
        QTimer.singleShot(800, lambda: (_screenshot(view, Path(args.shot)), app.quit()))
    elif args.quit_after:
        QTimer.singleShot(args.quit_after, app.quit)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
