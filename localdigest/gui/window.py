"""主窗口：无边框半透明圆角 + 标题栏 + 左侧导航 + 五页（待办/日历/审批/AI/设置）。"""

from __future__ import annotations

from datetime import datetime, timedelta

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QListWidget, QListWidgetItem, QMainWindow,
    QStackedWidget, QSystemTrayIcon, QVBoxLayout, QWidget,
)

from localdigest.gui import behavior, theme
from localdigest.gui.panel import Backdrop, RoundedPanel, TitleBar
from localdigest.gui.views_legacy.ai_chat import AIChatView
from localdigest.gui.views_legacy.approval import ApprovalView
from localdigest.gui.views_legacy.calendar import CalendarView
from localdigest.gui.views_legacy.runlog_view import RunLogView
from localdigest.gui.views_legacy.settings import SettingsView
from localdigest.gui.views_legacy.todos import TodosView

NAV_ITEMS = (
    ("待办", "todo"),
    ("日历", "calendar"),
    ("审批", "approval"),
    ("AI 调试", "ai"),
    ("运行日志", "runlog"),
    ("设置", "settings"),
)
NAV_MARGIN = 12  # 未最大化时面板外的透明留白（留给投影 + 缩放命中区）


class MainWindow(QMainWindow):
    def __init__(self, facade):
        super().__init__()
        self.facade = facade
        from localdigest import __version__
        self.setWindowTitle(f"LocalDigest {__version__}")
        self.resize(940, 660)
        self.setMinimumSize(720, 480)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Window)
        self.setAttribute(Qt.WA_TranslucentBackground)

        self.outer = Backdrop(self)
        self.outer_lay = QVBoxLayout(self.outer)
        self.outer_lay.setContentsMargins(NAV_MARGIN, NAV_MARGIN, NAV_MARGIN, NAV_MARGIN)
        self.setCentralWidget(self.outer)

        self.panel = RoundedPanel()
        self.outer.attach_panel(self.panel)
        panel_lay = QVBoxLayout(self.panel)
        panel_lay.setContentsMargins(0, 0, 0, 0)
        panel_lay.setSpacing(0)
        self.outer_lay.addWidget(self.panel)

        self.titlebar = TitleBar(self, "LocalDigest",
                                 subtitle=f"本地聊天摘要助手 · v{__version__}")
        panel_lay.addWidget(self.titlebar)

        body = QWidget()
        body_lay = QHBoxLayout(body)
        body_lay.setContentsMargins(8, 2, 10, 10)
        body_lay.setSpacing(0)

        self.nav = QListWidget()
        self.nav.setObjectName("nav")
        self.nav.setFixedWidth(132)
        for label, key in NAV_ITEMS:
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, key)
            self.nav.addItem(item)
        self.nav.currentRowChanged.connect(self._switch)

        self.stack = QStackedWidget()
        self.todos_view = TodosView(facade)
        self.calendar_view = CalendarView(facade)
        self.approval_view = ApprovalView(facade)
        self.ai_view = AIChatView(facade)
        self.runlog_view = RunLogView(facade)
        self.settings_view = SettingsView(facade, self, self.apply_all)
        # 顺序必须和 NAV_ITEMS 一致
        for v in (self.todos_view, self.calendar_view, self.approval_view,
                  self.ai_view, self.runlog_view, self.settings_view):
            self.stack.addWidget(v)

        body_lay.addWidget(self.nav)
        body_lay.addWidget(self.stack, 1)
        panel_lay.addWidget(body, 1)

        self.behavior = behavior.WindowBehavior(self)
        self._tray: QSystemTrayIcon | None = None
        self._last_pending: int | None = None
        self._notified_due: set[str] = set()
        self._notify_cfg = self.facade.notify_config()

        self._due_timer = QTimer(self)
        self._due_timer.timeout.connect(self._check_due_reminders)
        self._due_timer.start(60_000)

        self.nav.setCurrentRow(0)
        self.reload_window_settings()
        self.apply_appearance()

        # 审批未读角标：定时刷新
        self._badge_timer = QTimer(self)
        self._badge_timer.timeout.connect(self._refresh_nav_badge)
        self._badge_timer.start(5000)
        self._refresh_nav_badge()

    # -------------------------------------------------------------- 缩放

    def nativeEvent(self, event_type, message):  # noqa: N802
        beh = getattr(self, "behavior", None)
        if beh is not None:
            handled = beh.native_event(event_type, message)
            if handled is not None:
                return handled
        return super().nativeEvent(event_type, message)

    # -------------------------------------------------------------- 最大化

    def toggle_maximized(self) -> None:
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    def keyPressEvent(self, ev):  # noqa: N802
        """Esc 从 AI 调试页返回设置页；其余 Ctrl+1..5 切换导航（无障碍/键盘可达）。"""
        if ev.key() == Qt.Key_Escape and self.stack.currentWidget() is self.ai_view:
            self.nav.setCurrentRow(NAV_ITEMS_INDEX["settings"])
            return
        if ev.modifiers() & Qt.ControlModifier:
            idx = ev.key() - Qt.Key_1
            if 0 <= idx < self.nav.count():
                self.nav.setCurrentRow(idx)
                return
        super().keyPressEvent(ev)

    def changeEvent(self, ev):  # noqa: N802
        super().changeEvent(ev)
        if ev.type() == QEvent.WindowStateChange and hasattr(self, "panel"):
            self._apply_maximized_style(self.isMaximized())

    def _apply_maximized_style(self, maximized: bool) -> None:
        m = 0 if maximized else NAV_MARGIN
        self.outer_lay.setContentsMargins(m, m, m, m)
        self.panel.set_radius(0 if maximized else 20)
        self.outer.set_shadow_enabled(not maximized)
        self.titlebar.set_maximized(maximized)

    # -------------------------------------------------------------- 导航

    def _switch(self, row):
        self.stack.setCurrentIndex(row)
        self._refresh_nav_badge()
        if row == 0:
            self.todos_view.refresh()
        elif row == 1:
            self.calendar_view.refresh()
        elif row == 2:
            self.approval_view.refresh()
        elif row == 3:
            self.ai_view.refresh()
        elif row == 4:
            self.runlog_view._refresh()
        elif row == 5:
            self.settings_view.refresh()

    # -------------------------------------------------------------- 显隐

    def show_and_raise(self):
        self.behavior.restore()
        self.show()
        self.raise_()
        self.activateWindow()

    def hide_to_tray(self):
        """标题栏 ✕：只是隐藏窗口，应用继续在托盘驻留。"""
        self.behavior.restore()
        self.hide()

    def toggle_hide(self):
        self.behavior.toggle_hide()

    def open_ai_debug(self):
        """设置页按钮：切到 AI 调试页。"""
        self.nav.setCurrentRow(NAV_ITEMS_INDEX["ai"])

    # -------------------------------------------------------------- 桌面提醒

    def attach_tray(self, tray: QSystemTrayIcon) -> None:
        """由 app 注入系统托盘，用于后台提醒；托盘不可用时静默跳过。"""
        self._tray = tray
        self._last_pending = None  # 启动时先记录基线，不补发历史积压

    def reload_notify_settings(self) -> None:
        self._notify_cfg = self.facade.notify_config()

    def _toast(self, title: str, body: str) -> None:
        if self._tray is not None and QSystemTrayIcon.supportsMessages():
            self._tray.showMessage(title, body, QSystemTrayIcon.Information, 8000)

    def _is_background(self) -> bool:
        return (not self.isVisible()) or self.isMinimized() or self.behavior._hidden

    def _maybe_toast_pending(self, n: int) -> None:
        cfg = self._notify_cfg
        if self._last_pending is None:
            self._last_pending = n
            return
        if cfg.get("pending_toast", True) and n > self._last_pending and self._is_background():
            self._toast("有待审核的消息", f"当前有 {n} 条通知待审批，打开窗口处理")
        self._last_pending = n

    def _check_due_reminders(self) -> None:
        if not self._notify_cfg.get("due_remind", True):
            return
        from localdigest.gui import fmt

        minutes = self._notify_cfg.get("due_minutes", 30)
        now = datetime.now()
        horizon = now + timedelta(minutes=minutes)
        alive: set[str] = set()
        for t in self.facade.list_todos(view="active", limit=500):
            due_s = t.get("due_at")
            if not due_s:
                continue
            try:
                due = datetime.fromisoformat(str(due_s))
            except (ValueError, TypeError):
                continue
            sig = f"{t['id']}|{due_s}"
            alive.add(sig)
            if sig in self._notified_due:
                continue
            if now <= due <= horizon:
                self._notified_due.add(sig)
                self._toast("待办即将到期",
                            f"{t.get('title') or '待办'}\n截止：{fmt.fmt_due(due_s)}")
        # 清理已不存在的条目，避免集合无限增长
        self._notified_due &= alive

    def refresh_data_views(self):
        """账号切换后刷新待办/审批与角标（不重载设置页本身）。"""
        self.todos_view.refresh()
        self.approval_view.refresh()
        self._refresh_nav_badge()

    def refresh_current(self):
        """账号切换后刷新当前页与角标。"""
        self._switch(self.nav.currentRow())
        self._refresh_nav_badge()

    # -------------------------------------------------------------- 设置应用

    def set_always_on_top(self, on: bool) -> None:
        self.behavior.set_always_on_top(bool(on))
        self.titlebar.set_pinned(bool(on))
        self.facade.update_settings({"window": {"always_on_top": bool(on)}})

    def reload_window_settings(self):
        cfg = self.facade.window_config()
        # 隐藏功能已移除：不再因为拖到屏幕边缘而自动收起
        self.behavior.set_auto_hide(False)
        self.behavior.set_always_on_top(cfg["always_on_top"])
        self.titlebar.set_pinned(cfg["always_on_top"])

    def apply_all(self):
        self.reload_window_settings()
        self.apply_appearance()

    def apply_appearance(self):
        a = self.facade.appearance()
        self.panel.set_style(a["bg_color"], a["opacity"])
        QApplication.instance().setStyleSheet(
            theme.build_qss(a["accent"], a["font_size"], a["bg_color"]))

    # -------------------------------------------------------------- 角标

    def _refresh_nav_badge(self):
        """「审批」导航项显示待审批未读数量（带色角标）。"""
        item = self.nav.item(NAV_ITEMS_INDEX["approval"])
        if item is None:
            return
        n = self.facade.pending_count()
        self._maybe_toast_pending(n)
        f = item.font()
        if n > 0:
            f.setBold(True)
            item.setFont(f)
            item.setText(f"审批   ● {n}")
            # 选中项底色是主题色，红字会糊；选中时用白字，其余用警示红
            selected = self.nav.currentRow() == NAV_ITEMS_INDEX["approval"]
            item.setForeground(QColor("#FFFFFF" if selected else "#F56C6C"))
        else:
            f.setBold(False)
            item.setFont(f)
            item.setText("审批")
            item.setData(Qt.ForegroundRole, None)  # 清除覆盖色，交回 QSS


NAV_ITEMS_INDEX = {key: i for i, (_, key) in enumerate(NAV_ITEMS)}
