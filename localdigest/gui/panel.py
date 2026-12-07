"""圆角面板 + 无边框标题栏（便签式桌面外观）。"""

from __future__ import annotations
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QToolButton, QVBoxLayout, QWidget,
)


class Backdrop(QWidget):
    """承载面板的透明外层：在外边距里手绘柔和投影。

    不用 QGraphicsDropShadowEffect：它在无边框 + 透明窗口上会在每次重绘
    （定时刷新卡片、移动窗口）时闪一下，是「空闲也间歇闪」的主要来源。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._panel = None
        self._shadow_on = True

    def attach_panel(self, panel: QWidget) -> None:
        self._panel = panel

    def set_shadow_enabled(self, on: bool) -> None:
        self._shadow_on = bool(on)
        self.update()

    def paintEvent(self, ev):  # noqa: N802
        if not self._shadow_on or self._panel is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        base = QRectF(self._panel.geometry())
        radius = getattr(self._panel, "_radius", 20)
        # 由外向内叠多层低透明度圆角矩形，得到近似模糊的投影
        for i in range(12, 0, -1):
            alpha = 4 + (12 - i) // 2
            p.setBrush(QColor(23, 30, 56, alpha))
            p.drawRoundedRect(
                base.adjusted(-i, -i + 3, i, i + 3),
                radius + i, radius + i)
        p.end()


class RoundedPanel(QWidget):
    """圆角半透明容器：paintEvent 画圆角 + 底色/透明度。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._radius = 20
        self._bg = QColor("#F6F7FB")
        self._opacity = 0.97

    def set_style(self, bg_color: str, opacity: float) -> None:
        self._bg = QColor(bg_color)
        self._opacity = max(0.1, min(1.0, opacity))
        self.update()

    def set_radius(self, radius: int) -> None:
        self._radius = max(0, int(radius))
        self.update()

    def paintEvent(self, ev):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        color = QColor(self._bg)
        color.setAlphaF(self._opacity)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, self._radius, self._radius)
        p.fillPath(path, color)
        # 极淡的内描边，让面板和桌面背景分开
        pen = QPen(QColor(31, 36, 48, 18))
        pen.setWidthF(1.0)
        p.setPen(pen)
        p.drawPath(path)
        p.end()


class BrandMark(QLabel):
    """左上角品牌标：LocalDigest 新 LOGO，纯装饰。"""

    def __init__(self, text: str = "L", parent=None):
        super().__init__(parent)
        self.setFixedSize(28, 28)
        self.setAlignment(Qt.AlignCenter)
        logo = Path(__file__).resolve().parent / "qml" / "logo.png"
        if logo.is_file():
            from PySide6.QtGui import QPixmap
            pm = QPixmap(str(logo)).scaled(28, 28, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            self.setPixmap(pm)
        else:
            self.setText(text)
            self.setStyleSheet(
                "background:#4C9A8A; color:#FFFFFF; border-radius:9px;"
                "font-size:14px; font-weight:700;")


class TitleBar(QWidget):
    """无边框标题栏：品牌 + 标题 + 置顶/最小化/最大化/关闭，拖动移动。"""

    def __init__(self, window, title: str = "LocalDigest", subtitle: str = ""):
        super().__init__()
        self._window = window
        self.setObjectName("titlebar")
        self.setFixedHeight(52)
        self._drag = None

        lay = QHBoxLayout(self)
        lay.setContentsMargins(18, 8, 12, 8)
        lay.setSpacing(10)

        lay.addWidget(BrandMark("L"))

        text_col = QVBoxLayout()
        text_col.setSpacing(0)
        text_col.setContentsMargins(0, 0, 0, 0)
        title_label = QLabel(title)
        title_label.setObjectName("brandTitle")
        text_col.addWidget(title_label)
        if subtitle:
            sub = QLabel(subtitle)
            sub.setObjectName("brandSub")
            text_col.addWidget(sub)
        lay.addLayout(text_col)
        lay.addStretch(1)

        self.pin_btn = self._btn("置顶", "置顶 / 取消置顶", "winbtn")
        self.pin_btn.setCheckable(True)
        self.pin_btn.toggled.connect(self._window.set_always_on_top)
        self.min_btn = self._btn("—", "最小化", "winbtn")
        self.min_btn.clicked.connect(lambda: self._window.showMinimized())
        self.max_btn = self._btn("□", "最大化 / 还原", "winbtn")
        self.max_btn.clicked.connect(self._window.toggle_maximized)
        self.close_btn = self._btn("×", "关闭到托盘（托盘菜单可退出）", "winbtnClose")
        self.close_btn.clicked.connect(self._window.hide_to_tray)

        lay.addWidget(self.pin_btn)
        lay.addWidget(self.min_btn)
        lay.addWidget(self.max_btn)
        lay.addWidget(self.close_btn)

    def _btn(self, text: str, tip: str, object_name: str) -> QToolButton:
        b = QToolButton()
        b.setObjectName(object_name)
        b.setText(text)
        b.setToolTip(tip)
        b.setCursor(Qt.PointingHandCursor)
        return b

    def set_pinned(self, pinned: bool) -> None:
        self.pin_btn.blockSignals(True)
        self.pin_btn.setChecked(pinned)
        self.pin_btn.blockSignals(False)

    def set_maximized(self, maximized: bool) -> None:
        self.max_btn.setText("❐" if maximized else "□")
        self.max_btn.setToolTip("还原" if maximized else "最大化")

    # -------------------------------------------------------------- 拖动

    def mousePressEvent(self, e):  # noqa: N802
        if e.button() == Qt.LeftButton:
            self._drag = e.globalPosition().toPoint() - self._window.frameGeometry().topLeft()
            self._window.behavior.begin_drag()

    def mouseMoveEvent(self, e):  # noqa: N802
        if self._drag is not None and (e.buttons() & Qt.LeftButton):
            if self._window.isMaximized():
                return
            self._window.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, e):  # noqa: N802
        if self._drag is not None:
            self._drag = None
            self._window.behavior.end_drag()

    def mouseDoubleClickEvent(self, e):  # noqa: N802
        if e.button() == Qt.LeftButton:
            self._window.toggle_maximized()
