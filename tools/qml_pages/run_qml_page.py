"""步骤 4：逐页 QML 迁移的独立运行脚本。

用法（仓库根目录）：
    .venv/Scripts/python.exe tools/qml_pages/run_qml_page.py --page approval --fake
    .venv/Scripts/python.exe tools/qml_pages/run_qml_page.py --page approval --fake --autotest
    .venv/Scripts/python.exe tools/qml_pages/run_qml_page.py --page approval          # 真实 LocalFacade
    .venv/Scripts/python.exe tools/qml_pages/run_qml_page.py --page calendar --fake --shot out.png

``--autotest`` 只读：不执行批准/拒绝/删除等写操作。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE.parent / "qml_demo"))

from PySide6.QtCore import Qt, QTimer, QUrl  # noqa: E402
from PySide6.QtGui import QColor, QGuiApplication  # noqa: E402
from PySide6.QtQuick import QQuickView  # noqa: E402

from run_qml_demo import DemoView, NativeResize, _make_icon  # noqa: E402

from localdigest.facade import LocalFacade  # noqa: E402
from localdigest.gui.qml_bridge import Backend  # noqa: E402

HITS = {"decrypt": 0}


class CountingLocalFacade(LocalFacade):
    def decrypt_current_account(self, progress=None):
        HITS["decrypt"] += 1
        return super().decrypt_current_account(progress)


def build_view(facade, page: str) -> DemoView:
    helper = NativeResize(None)
    view = DemoView(helper)
    helper.window = view

    backend = Backend(facade)
    view._backend = backend
    view._facade = facade

    view.setTitle(f"LocalDigest · {page}")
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

    root = view.rootObject()
    root.setProperty("bridge", backend)
    root.setProperty("page", page)

    if page == "approval":
        backend.refreshApprovals()
    elif page == "calendar":
        backend.refreshCalendar()
    elif page == "settings":
        backend.loadSettings()
    elif page == "ai":
        backend.refreshAi()
    elif page == "runlog":
        backend.refreshRunlog()
    else:
        backend.refreshTodos()
    backend.refreshPendingCount()
    return view


def _find_all(node, type_name: str, first_only=False):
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


def _autotest(view, page: str) -> bool:
    root = view.rootObject()
    backend = view._backend
    results: list[tuple[str, bool, str]] = []

    results.append(("QML root", root is not None, page))
    results.append(("加载期未解密", HITS["decrypt"] == 0, f"{HITS['decrypt']} 次"))

    if page == "approval":
        model = backend.approvalsModel
        n = model.rowCount()
        cards = len(_find_all(root, "ApprovalCard"))
        results.append(("审批卡片行数", cards == n, f"卡片={cards} 行={n}"))
        results.append(("角标与队列一致",
                        backend.pendingCount == n,
                        f"pendingCount={backend.pendingCount} rowCount={n}"))
        # 搜索过滤（只读）
        before = backend.approvalSearch
        backend.applyApprovalsSearch("答辩")
        matched = model.rowCount()
        results.append(("审批搜索生效", matched <= n and backend.approvalSearch == "答辩",
                        f"{n} → {matched}"))
        backend.applyApprovalsSearch("")
        results.append(("清空搜索恢复", model.rowCount() == n,
                        f"恢复为 {model.rowCount()}"))
        results.append(("搜索前有内容", before == "", repr(before)))
    elif page == "calendar":
        cells = backend.calendarCells
        results.append(("月历 42 格", len(cells) == 42, f"cells={len(cells)}"))
        in_month = [c for c in cells if c["inMonth"]]
        results.append(("本月天数正确", 28 <= len(in_month) <= 31,
                        f"{backend.calendarMonth} 共 {len(in_month)} 天"))
        results.append(("选中日有标题", len(backend.calendarSelectedDay) == 10,
                        backend.calendarSelectedDay))
        results.append(("当月至少标记 1 天",
                        any(c["hasTodos"] for c in cells),
                        f"标记 {sum(1 for c in cells if c['hasTodos'])} 天"))
        month_before = backend.calendarMonth
        backend.shiftMonth(1)
        results.append(("翻月生效", backend.calendarMonth != month_before,
                        f"{month_before} → {backend.calendarMonth}"))
        backend.goToday()
        results.append(("回到今天", backend.calendarMonth == month_before,
                        f"{backend.calendarMonth}"))
        day_model = backend.calendarDayModel
        results.append(("当天列表 model 可用", day_model is not None,
                        f"rowCount={day_model.rowCount()}"))
        today_n = len([c for c in cells if c["day"] == backend.calendarSelectedDay])
        results.append(("选中日在网格内", today_n == 1, f"{today_n} 格"))
    elif page == "ai":
        results.append(("模型指示", backend.aiModelBadge != "",
                        backend.aiModelBadge + " / " + backend.aiModelDetail[:40]))
        results.append(("提示词非空", backend.aiPrompt() != "",
                        backend.aiPrompt()[:36].replace(chr(10), " ")))
        results.append(("默认提示词非空", backend.defaultPrompt() != "",
                        backend.defaultPrompt()[:36].replace(chr(10), " ")))
        results.append(("初始未在分析", backend.aiBusy is False and backend.analysisCount() == 0,
                        f"busy={backend.aiBusy} items={backend.analysisCount()}"))
    elif page == "runlog":
        model = backend.runlogModel
        results.append(("日志行数", model.rowCount() >= 0, f"rowCount={model.rowCount()}"))
        results.append(("游标已初始化", backend._runlog_primed is True,
                        f"seq={backend._runlog_seq}"))
        results.append(("级别过滤默认关闭", backend.runlogOnlyErrors is False, ""))
    elif page == "settings":
        snap = backend.settingsSnapshot()
        results.append(("设置快照非空", bool(snap), ",".join(sorted(snap.keys()))))
        for key in ("paths", "intervals", "notify", "llm", "push", "appearance"):
            results.append((f"分组 {key}", isinstance(snap.get(key), dict),
                            str(len(snap.get(key) or {})) + " 项"))
        results.append(("外观值可读", 0.1 <= backend.panelOpacity <= 1.0,
                        f"bg={backend.bgColor} accent={backend.accentColor} "
                        f"font={backend.fontSize} opacity={backend.panelOpacity}"))
        results.append(("账号概要非空", backend.accountInfo != "",
                        backend.accountInfo.replace(chr(10), " / ")[:60]))
        results.append(("订阅地址", backend.subscriptionUrl.endswith("calendar.ics"),
                        backend.subscriptionUrl))
        # 外观只在本地改内存不写库：这里只验证 Property notify
        from PySide6.QtTest import QSignalSpy
        spy = QSignalSpy(backend.appearanceChanged)
        backend.loadSettings()
        results.append(("settingsLoaded → appearanceChanged", spy.count() >= 1,
                        f"{spy.count()} 次"))
    else:
        model = backend.todosModel
        results.append(("待办行数", model.rowCount() >= 0,
                        f"rowCount={model.rowCount()}"))

    print(f"\n=== 步骤 4 页面自检：{page} ===")
    ok_n = 0
    for name, ok, detail in results:
        print(f"[{'PASS' if ok else 'FAIL'}] {name:<22} {detail}")
        ok_n += 1 if ok else 0
    print(f"{ok_n}/{len(results)} passed")
    _screenshot(view, HERE / f"{page}_shot.png")
    return ok_n == len(results)


def _screenshot(view, path: Path) -> None:
    img = view.grabWindow()
    img.save(str(path))
    print(f"截图：{path}  ({img.width()}x{img.height()})")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--page", default="approval",
                    choices=["todos", "approval", "calendar", "settings", "ai", "runlog"])
    ap.add_argument("--fake", action="store_true")
    ap.add_argument("--offscreen", action="store_true")
    ap.add_argument("--autotest", action="store_true")
    ap.add_argument("--shot", default="")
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

    view = build_view(facade, args.page)

    if args.autotest:
        view.show()
        app.processEvents()
        ok = _autotest(view, args.page)
        return 0 if ok else 1

    view.show()
    if args.shot:
        QTimer.singleShot(800, lambda: (_screenshot(view, Path(args.shot)), app.quit()))
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
