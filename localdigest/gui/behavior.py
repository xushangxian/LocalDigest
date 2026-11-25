"""窗口行为：拖动 / 缩放 / 边缘自动隐藏 / 置顶。

设计要点（详见 .claude/skills/pyqt6-ui-designer/references/frameless-window.md）：

- 缩放走 Windows 原生 ``WM_NCHITTEST``：透明 margin 也算窗口区域，抓边即缩放。
- 边缘自动隐藏只在「拖动结束后窗口贴边」时触发；拖动过程中绝不隐藏。
- 隐藏后靠光标轮询还原，不再需要独立细条窗口。
- 所有几何变更都不在 Move 事件里同步执行（防重入崩溃）。
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes

from PySide6.QtCore import QEvent, QObject, QPoint, QTimer, Qt
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtWidgets import QApplication

# ------------------------------------------------------------------ Win32 常量

WM_NCHITTEST = 0x0084
HTCLIENT, HTLEFT, HTRIGHT, HTTOP, HTBOTTOM = 1, 10, 11, 12, 15
HTTOPLEFT, HTTOPRIGHT, HTBOTTOMLEFT, HTBOTTOMRIGHT = 13, 14, 16, 17

EDGE_SNAP = 24      # 拖动结束时距屏幕边缘多少像素算「贴边」
EDGE_REVEAL = 3     # 隐藏后光标离边缘多少像素触发还原
SLIVER = 8          # 隐藏时留在屏幕内的细条宽度
RESIZE_BORDER = 8   # 缩放命中区宽度
HIDE_DELAY_MS = 320  # 拖动结束后等多久判定贴边
REVEAL_COOLDOWN_MS = 800


class WindowBehavior(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.auto_hide = True
        self._hidden = False
        self._hidden_side = "right"
        self._hidden_avail = None   # 隐藏时对应屏幕的可用区域（多屏还原用）
        self._dragging = False      # 标题栏拖动中
        self._armed = False         # 光标离开过边缘后才允许自动弹出（防「隐藏即弹回」闪烁）
        self._restore_geo = None
        self._busy = False
        self._cooldown = False

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self._evaluate_dock)

        self._poll = QTimer(self)
        self._poll.setInterval(120)
        self._poll.timeout.connect(self._poll_reveal)

        self._cooldown_timer = QTimer(self)
        self._cooldown_timer.setSingleShot(True)
        self._cooldown_timer.timeout.connect(lambda: setattr(self, "_cooldown", False))

        window.installEventFilter(self)

    # -------------------------------------------------------------- 置顶

    def set_always_on_top(self, on: bool) -> None:
        flag = Qt.WindowStaysOnTopHint
        if bool(self.window.windowFlags() & flag) == bool(on):
            return
        was_visible = self.window.isVisible()
        self.window.hide()
        self.window.setWindowFlag(flag, on)
        if was_visible:
            self.window.show()

    def set_auto_hide(self, on: bool) -> None:
        self.auto_hide = bool(on)

    # -------------------------------------------------------------- 缩放（原生）

    def native_event(self, event_type, message):
        """由窗口的 nativeEvent 转发。返回 (handled, result) 或 None。"""
        try:
            if event_type == b"windows_generic_MSG":
                msg = wintypes.MSG.from_address(int(message))
                if msg.message == WM_NCHITTEST:
                    return True, self._hit_test(msg.lParam)
        except Exception:  # noqa: BLE001 —— 非 Windows / 消息结构异常时退回默认
            pass
        return None

    def _hit_test(self, lparam) -> int:
        if self.window.isMaximized() or self.window.isFullScreen() or self._hidden:
            return HTCLIENT
        dpr = self.window.devicePixelRatioF() or 1.0
        # lParam 是物理像素坐标；Qt 的 geometry 是逻辑像素
        x = ctypes.c_short(lparam & 0xFFFF).value / dpr
        y = ctypes.c_short((lparam >> 16) & 0xFFFF).value / dpr
        r = self.window.geometry()
        w = self.window.width()
        h = self.window.height()
        b = min(RESIZE_BORDER, w // 4, h // 4)

        local_x = x - r.left()
        local_y = y - r.top()
        if local_x < 0 or local_y < 0 or local_x >= w or local_y >= h:
            return HTCLIENT

        left = local_x < b
        right = local_x >= w - b
        top = local_y < b
        bottom = local_y >= h - b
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

    # -------------------------------------------------------------- 事件过滤

    def eventFilter(self, obj, ev):  # noqa: N802
        """只跟踪窗口自身的 Move。

        这里仅用于「拖拽过程中标记正在移动」，真正的贴边判定由标题栏松手
        （``end_drag``）或原生缩放结束触发。不能凭 QEvent.Move 判定贴边：
        最大化/还原、系统摆放、还原回位、DWM 调整都会发 Move，
        在边缘反复滑出/弹回就是闪烁的来源。
        """
        if obj is self.window and ev.type() == QEvent.Move:
            if self._dragging:
                self._hide_timer.start(HIDE_DELAY_MS)
        return super().eventFilter(obj, ev)

    # -------------------------------------------------------------- 拖拽生命周期

    def begin_drag(self) -> None:
        self._dragging = True

    def end_drag(self) -> None:
        """标题栏松手：若期间移动过（或位置离上次判定有变化）才判定贴边。"""
        self._dragging = False
        self._hide_timer.stop()
        if self.auto_hide and not self._hidden:
            QTimer.singleShot(150, self._evaluate_dock)

    def _screen(self):
        c = self.window.frameGeometry().center()
        return QGuiApplication.screenAt(c) or QGuiApplication.primaryScreen()

    def _evaluate_dock(self) -> None:
        if not self.auto_hide or self._hidden or self._cooldown or self._busy:
            return
        if self.window.isMaximized() or self.window.isMinimized() or not self.window.isVisible():
            return
        if QApplication.mouseButtons() != Qt.NoButton:
            # 判定时鼠标仍按着（比如缩放窗口）：这次不判定。
            # 不重新起表，避免每 320ms 重复判定造成界面抖动。
            return
        s = self._screen()
        if s is None:
            return
        avail = s.availableGeometry()
        fg = self.window.frameGeometry()
        # 只认「拖出去」的两条边距离，顶边等于贴着标题栏/任务栏，不算
        side = "right" if abs(avail.right() - fg.right()) <= abs(fg.left() - avail.left()) else "left"
        if min(abs(fg.left() - avail.left()), abs(avail.right() - fg.right())) <= EDGE_SNAP:
            self._hide(side)

    # -------------------------------------------------------------- 隐藏/还原

    def hide_to_edge(self) -> None:
        """强制隐藏到最近边缘（设置页按钮 / 托盘菜单）。"""
        if self._hidden:
            return
        s = self._screen()
        if s is None:
            return
        avail = s.availableGeometry()
        fg = self.window.frameGeometry()
        side = "right" if abs(avail.right() - fg.right()) <= abs(fg.left() - avail.left()) else "left"
        self._hide(side)

    def toggle_hide(self) -> None:
        if self._hidden:
            self.restore()
        else:
            self.hide_to_edge()

    def _hide(self, side: str) -> None:
        if self._hidden or self.window.isMaximized() or not self.window.isVisible():
            return  # 最大化时不隐藏：还原后窗口尺寸和位置都变了
        s = self._screen()
        if s is None:
            return
        avail = s.availableGeometry()
        fg = self.window.frameGeometry()
        self._restore_geo = self.window.geometry()
        w, h = fg.width(), fg.height()
        x, y = fg.left(), fg.top()
        if side == "left":
            x = avail.left() - w + SLIVER
        elif side == "right":
            x = avail.right() - SLIVER
        elif side == "top":
            y = avail.top() - h + SLIVER
        else:  # bottom
            y = avail.bottom() - SLIVER
        if side in ("left", "right"):
            y = max(avail.top(), min(y, avail.bottom() - h))
        else:
            x = max(avail.left(), min(x, avail.right() - w))

        self._busy = True
        self.window.setGeometry(x, y, w, h)
        self._busy = False
        self._hidden = True
        self._hidden_side = side
        self._hidden_avail = avail
        self._armed = False
        # 窗口移出屏幕后系统不会再给它重绘机会，不主动 repaint 会留一块「残影」
        # 在桌面上，看起来像闪烁。这里立即重绘一次。
        self.window.repaint()
        self._poll.start()

    def restore(self) -> None:
        if not self._hidden:
            return
        self._poll.stop()
        self._hidden = False
        if self._restore_geo is not None:
            self._busy = True
            self.window.setGeometry(self._restore_geo)
            self._busy = False
        self.window.raise_()
        # 还原后冷却，避免立刻又被判为贴边
        self._cooldown = True
        self._cooldown_timer.start(REVEAL_COOLDOWN_MS)
        self._hide_timer.stop()

    def _poll_reveal(self) -> None:
        if not self._hidden:
            self._poll.stop()
            return
        # 隐藏后窗口中心已在屏幕外，不能用 _screen() 反查；用隐藏时记下的屏幕
        avail = self._hidden_avail
        if avail is None:
            s = self._screen()
            if s is None:
                return
            avail = s.availableGeometry()
        cur: QPoint = QCursor.pos()
        # 隐藏瞬间光标往往还在边缘（刚拖过去），此时不能立刻弹回——
        # 必须先离开边缘一次（armed），再回到边缘才还原，否则会反复闪。
        if self._hidden_side == "left":
            near = avail.left() <= cur.x() <= avail.left() + EDGE_REVEAL
            away = cur.x() > avail.left() + EDGE_REVEAL + 24
        elif self._hidden_side == "right":
            near = avail.right() - EDGE_REVEAL <= cur.x() <= avail.right()
            away = cur.x() < avail.right() - EDGE_REVEAL - 24
        elif self._hidden_side == "top":
            near = avail.top() <= cur.y() <= avail.top() + EDGE_REVEAL
            away = cur.y() > avail.top() + EDGE_REVEAL + 24
        else:
            near = avail.bottom() - EDGE_REVEAL <= cur.y() <= avail.bottom()
            away = cur.y() < avail.bottom() - EDGE_REVEAL - 24
        if away:
            self._armed = True
        if near and self._armed:
            self.restore()
