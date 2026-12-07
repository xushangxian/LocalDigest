"""QML 窗口壳：无边框 + 透明 + 原生缩放 + 最大化联动（Widgets 版行为的替代）。

为什么不能直接用 QML ``ApplicationWindow``：
- 它自带平台边框，``FramelessWindowHint`` 只能从 Python 侧设置；
- 原生缩放要接 ``WM_NCHITTEST``，只有 ``QWindow.nativeEvent`` 可覆盖；
- 最大化时 Qt 仍保留透明留白，需要把边距给 QML 同步下去。

设计（步骤 1 已验证）：
1. ``QQuickView``（QWindow 子类）+ ``FramelessWindowHint`` + ``setColor(alpha=0)``；
2. 缩放：Python 侧 ``nativeEvent`` 处理 ``WM_NCHITTEST``，按 DPR 把物理像素
   换回逻辑像素，再判四边四角；QML 只画视觉边框；
3. 最大化：``visibility() == QWindow.Maximized`` 时命中区全部返回 ``HTCLIENT``，
   并通知 QML 去掉外留白与圆角（与 Widgets 版 ``_apply_maximized_style`` 一致）；
4. 拖动：``startSystemMove()``（QML 标题栏按下时调），不在 Move 事件里改几何。

贴边自动隐藏按需求已移除，这里不再实现。
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap, QWindow
from PySide6.QtQml import QQmlEngine
from PySide6.QtQuick import QQuickView

QML_DIR = Path(__file__).resolve().parent / "qml"

#: Qt Quick Controls 风格。必须是非原生风格（Basic/Fusion/Material）才能自定义
#: ``background`` 等模板属性；Windows / FluentWinUI3 会拒绝并刷屏警告。
QUICK_CONTROLS_STYLE = "Basic"


def apply_quick_style() -> None:
    """选定控件风格，**必须在 QApplication/QGuiApplication 创建之前调用**。

    环境变量 ``QT_QUICK_CONTROLS_STYLE`` 本机实测无效（且小写值会被解析成
    不存在的 ``basic`` 模块），只有 ``QQuickStyle.setStyle()`` 可靠。
    应用创建之后再调用会被 Qt 忽略，所以入口必须先调本函数。
    """
    from PySide6.QtQuickControls2 import QQuickStyle

    if QQuickStyle.name() != QUICK_CONTROLS_STYLE:
        QQuickStyle.setStyle(QUICK_CONTROLS_STYLE)


# ------------------------------------------------------------------ Win32
WM_NCHITTEST = 0x0084
HTCLIENT, HTLEFT, HTRIGHT, HTTOP, HTBOTTOM = 1, 10, 11, 12, 15
HTTOPLEFT, HTTOPRIGHT, HTBOTTOMLEFT, HTBOTTOMRIGHT = 13, 14, 16, 17
RESIZE_BORDER = 8


def _make_icon(file_name: str | None = None) -> QIcon:
    """应用图标（窗口 / 任务栏）。file_name 为 qml 目录下的 ico 文件名；
    不传则取默认暖竹青。资源缺失时回退绘制。"""
    ico = QML_DIR / (file_name or "app.ico")
    if ico.is_file():
        icon = QIcon(str(ico))
        if not icon.isNull():
            return icon
    # 回退：资源缺失时画一个同品牌色的圆角方底（不至于退回默认 Qt 图标）
    pm = QPixmap(64, 64)
    pm.fill(QColor("#3A5D88"))  # 晴湖蓝（默认主题）
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor("white"))
    p.drawRoundedRect(2, 2, 60, 60, 14, 14)
    p.setBrush(QColor(255, 255, 255))
    p.drawEllipse(16, 18, 32, 28)
    p.end()
    return QIcon(pm)


class NativeResize(QObject):
    """复刻 ``gui/behavior.py`` 的 ``WM_NCHITTEST``，但按 QWindow API 改写。

    注意：QWindow 没有 ``isMaximized()/isFullScreen()``（那是 QWidget 的）。
    照搬 Widgets 实现会抛 AttributeError 并被吞掉，静默退化为不可缩放。
    """

    def __init__(self, window: QWindow) -> None:
        super().__init__(window)
        self.window = window
        self.enabled = True

    def handle(self, event_type, message):
        if not self.enabled or event_type != b"windows_generic_MSG":
            return None
        try:
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_NCHITTEST:
                return True, self._hit_test(msg.lParam)
        except Exception:  # noqa: BLE001 —— 非 Windows / 消息异常时退回默认
            pass
        return None

    def _hit_test(self, lparam) -> int:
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


class QmlWindow(QQuickView):
    """主窗口：QML 界面 + 桌面行为。"""

    #: 最大化状态变化（供外部观察；QML 由 root.maximized 自行更新）
    maximizedChanged = Signal(bool)

    def __init__(self, backend, parent=None) -> None:
        super().__init__(parent)
        self.backend = backend
        self._resize = NativeResize(self)

        self.setTitle("LocalDigest")
        self.setFlags(Qt.FramelessWindowHint | Qt.Window)
        # 透明背景 = setColor(alpha 0)。QWindow 没有 QWidget 的 WA_TranslucentBackground。
        self.setColor(QColor(0, 0, 0, 0))
        # 默认 SizeViewToRootObject 会被 QML 根节点的 implicit size 覆盖，
        # 导致窗口被夹到最小尺寸（720×480）。窗口尺寸由 Python 控制。
        self.setResizeMode(QQuickView.SizeRootObjectToView)
        self.resize(940, 660)
        # QWindow 的 setMinimumSize 只接受 QSize（不是 QWidget 的 (w, h)）
        from PySide6.QtCore import QSize

        self.setMinimumSize(QSize(720, 480))
        self._backend = backend
        # 启动图标按设置里的主题取（loadSettings 在设置页打开时才跑，
        # 这里直接读 backend 初始 theme；Backend 构造时已从 facade 回填）。
        self.setIcon(_make_icon(backend.windowIconFile))
        # 主题切换时同步任务栏图标（QML 侧 logo 走 Theme.logoSource 绑定）
        backend.appearanceChanged.connect(self._on_appearance_changed)

        engine: QQmlEngine = self.engine()
        engine.addImportPath(str(QML_DIR.parent))
        backend.attach_view(self)
        # bridge 必须在 setSource 之前就位：Main.qml 及各子页的
        # `Connections { target: root.bridge }` 在构造期就要能解析到对象，
        # 否则整个 Connections 绑定失效（E3），并连带一堆 undefined 赋值（E6）。
        # setInitialProperties 早于组件 Ready，比加载后 setProperty 正确；
        # 同时避免了未声明的上下文属性（qmllint unqualified access）。
        self.setInitialProperties({"bridge": backend})
        self.setSource(self._qml_url("Main.qml"))
        if self.status() == QQuickView.Error:
            raise RuntimeError("QML 加载失败：\n" +
                               "\n".join(e.toString() for e in self.errors()))

        root = self.rootObject()
        if root.property("bridge") is not backend:
            raise RuntimeError("QML 根节点的 bridge 未初始化为 backend")
        root.setProperty("maximized", False)
        # 最大化状态由 visibilityChanged 驱动 QML（不依赖 backend 自己发信号）
        self.visibilityChanged.connect(self._on_visibility)

        # 审批未读角标 + token 台账：定时把后台状态同步到 QML。
        # QML 侧只读 bridge 属性，不主动查库；后台扫描产生新审批/token 消耗后
        # 靠这个定时器让角标与 AI 调试页的按层 token 数字及时更新。
        backend.refreshPendingCount()
        backend.refreshUsage()
        self._status_timer = QTimer(self)
        self._status_timer.timeout.connect(backend.refreshPendingCount)
        self._status_timer.timeout.connect(backend.refreshUsage)
        self._status_timer.start(5000)

    @staticmethod
    def _qml_url(name: str):
        from PySide6.QtCore import QUrl

        return QUrl.fromLocalFile(str(QML_DIR / name))

    # ---------------------------------------------------------- 原生缩放
    def nativeEvent(self, event_type, message):  # noqa: N802
        handled = self._resize.handle(event_type, message)
        if handled is not None:
            return handled
        return super().nativeEvent(event_type, message)

    def _on_appearance_changed(self) -> None:
        """主题/外观切换：任务栏图标跟着换（QML 侧 logo 由 Theme 绑定处理）。"""
        try:
            self.setIcon(_make_icon(self._backend.windowIconFile))
        except Exception:  # noqa: BLE001 —— 图标切换失败不影响主题本身
            pass

    # ---------------------------------------------------------- 最大化
    def _on_visibility(self) -> None:
        is_max = self.visibility() == QWindow.Maximized
        root = self.rootObject()
        if root is not None:
            root.setProperty("maximized", is_max)
        # 窗口不可见（最小化/托盘）时停掉只服务于界面的状态轮询；
        # 托盘提醒的定时器在 DesktopNotifier 里，不受影响，后台仍能通知。
        timer = getattr(self, "_status_timer", None)
        if timer is not None:
            if self.isVisible() and self.visibility() != QWindow.Minimized:
                if not timer.isActive():
                    timer.start(5000)
            else:
                timer.stop()
        self.maximizedChanged.emit(is_max)

    def is_maximized(self) -> bool:
        return self.visibility() == QWindow.Maximized

    def toggle_maximized(self) -> None:
        if self.is_maximized():
            self.showNormal()
        else:
            self.showMaximized()

    # ---------------------------------------------------------- 显隐
    def show_and_raise(self) -> None:
        self.show()
        self.raise_()
        self.requestActivate()


class DesktopNotifier(QObject):
    """托盘提醒：待在后台时「审批增长」与「待办将到期」弹系统通知。

    与 Widgets 版 ``MainWindow._maybe_toast_pending/_check_due_reminders`` 等价；
    不恢复已移除的贴边自动隐藏。
    """

    def __init__(self, facade, window: QmlWindow, parent=None) -> None:
        super().__init__(parent)
        from PySide6.QtCore import QTimer

        self._facade = facade
        self._window = window
        self._tray = None
        self._last_pending: int | None = None
        self._notified_due: set[str] = set()

        self._pending_timer = QTimer(self)
        self._pending_timer.timeout.connect(self._check_pending)
        self._pending_timer.start(5000)

        self._due_timer = QTimer(self)
        self._due_timer.timeout.connect(self._check_due)
        self._due_timer.start(60_000)

    def attach_tray(self, tray) -> None:
        self._tray = tray
        self._last_pending = None  # 启动只记基线，不补发历史积压

    def _notify_config(self) -> dict:
        try:
            return self._facade.notify_config() or {}
        except Exception:  # noqa: BLE001
            return {}

    def _toast(self, title: str, body: str) -> None:
        from PySide6.QtWidgets import QSystemTrayIcon

        if self._tray is not None and QSystemTrayIcon.supportsMessages():
            self._tray.showMessage(title, body, QSystemTrayIcon.Information, 8000)

    def _is_background(self) -> bool:
        # QWindow 没有 QWidget 的 isMinimized()：窗口状态只能走 visibility()。
        # 照搬 Widgets 写法会抛 AttributeError，被下面的调用方吞掉后
        # 「最小化后不弹通知」永远不成立。
        return (not self._window.isVisible()) \
            or self._window.visibility() == QWindow.Minimized

    def _check_pending(self) -> None:
        # 复用 QmlWindow._status_timer 已刷新的 pendingCount，不再单独查库：
        # 原实现每 5s 额外做一次 pending_count() SQL，与角标刷新重复。
        # backend 在窗口构造时已同步一次真实值，基线不会从 0 误报。
        try:
            backend = getattr(self._window, "backend", None)
            n = int(backend.pendingCount) if backend is not None \
                else int(self._facade.pending_count() or 0)
        except Exception:  # noqa: BLE001
            return
        cfg = self._notify_config()
        if self._last_pending is None:
            self._last_pending = n
            return
        if cfg.get("pending_toast", True) and n > self._last_pending \
                and self._is_background():
            self._toast("有待审核的消息", f"当前有 {n} 条通知待审批，打开窗口处理")
        self._last_pending = n

    def _check_due(self) -> None:
        cfg = self._notify_config()
        if not cfg.get("due_remind", True):
            return
        from datetime import datetime, timedelta

        from localdigest.gui import fmt

        minutes = int(cfg.get("due_minutes", 30) or 30)
        now = datetime.now()
        horizon = now + timedelta(minutes=minutes)
        alive: set[str] = set()
        try:
            todos = self._facade.list_todos(view="active", limit=500)
        except Exception:  # noqa: BLE001
            return
        for t in todos:
            due_s = t.get("due_at")
            if not due_s:
                continue
            try:
                due = datetime.fromisoformat(str(due_s))
            except (ValueError, TypeError):
                continue
            sig = f"{t.get('id')}|{due_s}"
            alive.add(sig)
            if sig in self._notified_due:
                continue
            if now <= due <= horizon:
                self._notified_due.add(sig)
                self._toast("待办即将到期",
                            f"{t.get('title') or '待办'}\n截止：{fmt.fmt_due(due_s)}")
        self._notified_due &= alive  # 清理已不存在的条目
