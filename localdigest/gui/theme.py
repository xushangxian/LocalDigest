"""动态 QSS 主题：极简便签风。

窗口底色/透明度由 RoundedPanel 的 paintEvent 绘制（QSS 管不到顶层窗口的圆角），
QSS 负责控件样式。主题色 `accent`、字号 `font_size`、背景色 `bg_color` 运行时可变；
背景亮度决定文字/表面的明暗（浅色底 → 深色字，深色底 → 浅色字）。
"""

from PySide6.QtGui import QColor


def _adjust(hex_color: str, factor: float) -> str:
    c = QColor(hex_color)
    r = max(0, min(255, int(c.red() * factor)))
    g = max(0, min(255, int(c.green() * factor)))
    b = max(0, min(255, int(c.blue() * factor)))
    return QColor(r, g, b).name()


def _luminance(hex_color: str) -> float:
    c = QColor(hex_color)
    return (c.red() * 299 + c.green() * 587 + c.blue() * 114) / 1000.0


_TEMPLATE = """
/* 字号：以正文 §FF§px 为基准的模块化刻度（1.2），只保留 3 档 */
* {
    font-family: "Segoe UI Variable", "Segoe UI", "Microsoft YaHei UI",
                 "PingFang SC", sans-serif;
    font-size: §FF§px;
    line-height: 1.45;
    outline: none;
}
QMainWindow, QWidget { background: transparent; color: §TEXT§; }
QLabel { background: transparent; }
QToolTip {
    background: §SURFACE§; color: §TEXT§; border: 1px solid §BORDER§;
    border-radius: 6px; padding: 5px 8px;
}

/* 原生弹出菜单 / 下拉列表 / 对话框：半透明窗口下必须显式不透明，否则渲染成黑块 */
QMenu {
    background: §SURFACE§; color: §TEXT§; border: 1px solid §BORDER§;
    border-radius: 10px; padding: 5px;
}
QMenu::item { background: transparent; padding: 7px 22px; border-radius: 7px; }
QMenu::item:selected { background: §AC§; color: §ON_AC§; }
QMenu::separator { height: 1px; background: §BORDER§; margin: 5px 10px; }
QComboBox QAbstractItemView {
    background: §SURFACE§; color: §TEXT§; border: 1px solid §BORDER§;
    selection-background-color: §AC§; selection-color: §ON_AC§; padding: 4px;
}
QDialog { background: §SURFACE_SUNKEN§; color: §TEXT§; }

/* 标题栏 */
#titlebar { background: transparent; }
#brandTitle { font-size: §H2§px; font-weight: 600; color: §TEXT§; }
#brandSub { color: §MUTED§; }
QToolButton#winbtn {
    background: transparent; border: none; border-radius: 8px;
    padding: 4px 9px; color: §MUTED§; font-size: 14px;
}
QToolButton#winbtn:hover { background: §HOVER_BG§; color: §TEXT§; }
QToolButton#winbtnClose {
    background: transparent; border: none; border-radius: 8px;
    padding: 4px 9px; color: §MUTED§; font-size: 14px;
}
QToolButton#winbtnClose:hover { background: #F56C6C; color: #FFFFFF; }

/* 左侧导航 */
#nav { background: transparent; border: none; }
#nav::item {
    padding: 10px 14px; margin: 3px 10px; border-radius: 10px;
    color: §MUTED§; font-size: §FF§px;
}
#nav::item:selected { background: §AC§; color: §ON_AC§; font-weight: 600; }
#nav::item:hover:!selected { background: §TINT§; color: §TEXT§; }

/* 按钮层级 */
QPushButton {
    background: §AC§; color: §ON_AC§; border: none; border-radius: 10px;
    padding: 8px 16px; font-weight: 500;
}
QPushButton:hover { background: §ACH§; }
QPushButton:pressed { background: §ACP§; }
QPushButton:disabled { background: §DISABLED§; color: §MUTED§; }
QPushButton#secondary {
    background: §SURFACE§; color: §TEXT§; border: 1px solid §BORDER_STRONG§;
}
QPushButton#secondary:hover { background: §HOVER_BG§; }
QPushButton#secondary:pressed { background: §BORDER§; }
QPushButton[flat="true"] {
    background: transparent; color: §TEXT§; font-weight: 500; padding: 6px 10px;
}
QPushButton[flat="true"]:hover { background: §TINT§; }
/* 键盘焦点必须可见（WCAG 2.4.7）——全局 outline:none 后要显式补回来 */
QPushButton:focus { border: 2px solid §TEXT§; }
QPushButton#secondary:focus, QPushButton[flat="true"]:focus,
QPushButton#todoTitle:focus, QPushButton#filterOn:focus, QPushButton#filterOff:focus {
    border: 2px solid §AC§; background: §TINT§;
}
QToolButton:focus { background: §TINT§; border: 1px solid §AC§; }
QCheckBox:focus, QRadioButton:focus { color: §AC§; }
QComboBox:focus, QSpinBox:focus, QDateTimeEdit:focus { border: 2px solid §AC§; }
#nav:focus { border: 1px solid §AC§; border-radius: 12px; }

/* Element UI 风格的小号语义色按钮 */
QPushButton#edit, QPushButton#pin, QPushButton#danger, QPushButton#approve {
    color: #FFFFFF; padding: 6px 12px; border-radius: 8px; font-weight: 500;
}
QPushButton#edit { background: #409EFF; }
QPushButton#edit:hover { background: #66b1ff; }
QPushButton#edit:pressed { background: #3a8ee6; }
QPushButton#pin { background: #E6A23C; }
QPushButton#pin:hover { background: #ebb563; }
QPushButton#pin:pressed { background: #cf9236; }
QPushButton#danger { background: #F56C6C; }
QPushButton#danger:hover { background: #f78989; }
QPushButton#danger:pressed { background: #dd6161; }
QPushButton#approve { background: #67C23A; }
QPushButton#approve:hover { background: #85ce61; }
QPushButton#approve:pressed { background: #5aa832; }

/* 输入 */
QLineEdit, QDateTimeEdit, QComboBox, QSpinBox {
    background: §SURFACE§; color: §TEXT§; border: 1px solid §BORDER_STRONG§;
    border-radius: 9px; padding: 7px 11px;
    selection-background-color: §AC§; selection-color: #FFFFFF;
}
QLineEdit:focus, QDateTimeEdit:focus, QComboBox:focus, QSpinBox:focus {
    border: 1px solid §AC§;
}
QLineEdit[readOnly="true"] { background: transparent; border: none; }
QPlainTextEdit, QTextEdit {
    background: §SURFACE§; color: §TEXT§; border: 1px solid §BORDER_STRONG§;
    border-radius: 9px; padding: 6px;
    selection-background-color: §AC§; selection-color: #FFFFFF;
}

/* 勾选框 / 单选 */
QCheckBox, QRadioButton { color: §TEXT§; spacing: 7px; }
QCheckBox::indicator, QRadioButton::indicator { width: 16px; height: 16px; }
QCheckBox::indicator:unchecked {
    background: §SURFACE§; border: 1px solid §BORDER_STRONG§; border-radius: 4px;
}
QCheckBox::indicator:checked { background: §AC§; border: 1px solid §AC§; border-radius: 4px; }
QRadioButton::indicator:unchecked {
    background: §SURFACE§; border: 1px solid §BORDER_STRONG§; border-radius: 8px;
}
QRadioButton::indicator:checked {
    background: §AC§; border: 4px solid §SURFACE§; border-radius: 8px;
    outline: 1px solid §AC§;
}

/* 分组 */
QGroupBox {
    background: §GROUP_BG§; border: 1px solid §BORDER§; border-radius: 14px;
    margin-top: 16px; padding: 14px 12px 10px 12px; font-weight: 600; color: §TEXT§;
}
QGroupBox::title {
    subcontrol-origin: margin; left: 14px; padding: 0 6px; color: §TEXT§;
}

/* 滚动 */
QScrollArea { border: none; background: transparent; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: §SCROLL§; border-radius: 5px; min-height: 28px; }
QScrollBar::handle:vertical:hover { background: §ACP§; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal { background: §SCROLL§; border-radius: 5px; min-width: 28px; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }

/* 卡片 */
#todocard { background: §CARD_BG§; border: 1px solid §BORDER§; border-radius: 14px; }
#todocard:hover { background: §SURFACE§; }
#todocard[done="true"] QPushButton#todoTitle {
    color: §FAINT§; text-decoration: line-through;
}
#emptyState { color: §FAINT§; font-size: 13px; }
#sectionTitle { font-size: §H2§px; font-weight: 600; color: §TEXT§; }
#sectionSub { color: §MUTED§; }
QToolButton#foldHeader {
    background: transparent; border: none; color: §TEXT§;
    font-weight: 600; padding: 6px 0; text-align: left;
}
QPushButton#todoTitle {
    background: transparent; border: none; text-align: left;
    font-weight: 600; color: §TEXT§; padding: 4px 6px;
}
QPushButton#todoTitle:hover { background: transparent; color: §AC§; }
QPushButton#filterOn { color: §TEXT§; font-weight: 600; background: transparent; }
QPushButton#filterOn:hover { background: transparent; color: §AC§; }
QPushButton#filterOff { color: §MUTED§; font-weight: 400; background: transparent; }
QPushButton#filterOff:hover { background: transparent; color: §TEXT§; }
#sectionTitle2 { font-weight: 600; color: §TEXT§; }
#cardTitle { font-weight: 600; color: §TEXT§; }
#logBox {
    background: §SURFACE_SUNKEN§; color: §TEXT§; border: 1px solid §BORDER§;
    border-radius: 10px; padding: 8px;
    font-family: "Cascadia Mono", "Consolas", "Microsoft YaHei UI", monospace;
    font-size: §FS1§px;
}
#resultBox {
    background: §CARD_BG§; border: 1px solid §BORDER§; border-radius: 10px;
    padding: 12px; color: §TEXT§;
}
#badgeDone {
    background: rgba(103, 194, 58, 0.14); color: #3f8f2a;
    border-radius: 9px; padding: 3px 10px; font-size: §FS1§px; font-weight: 600;
}
#todocard[done="true"] { background: §SURFACE_SUNKEN§; }
#todocard[done="true"] QPushButton#todoTitle { color: §FAINT§; text-decoration: line-through; }
#badgeDanger {
    background: #F56C6C; color: #FFFFFF; border-radius: 9px;
    padding: 3px 10px; font-size: §FS1§px; font-weight: 600;
}
QListWidget::item { padding: 6px 4px; border-radius: 8px; color: §TEXT§; }
QListWidget::item:selected { background: §TINT§; color: §TEXT§; }
#muted { color: §MUTED§; }
#faint { color: §FAINT§; }
#detailNote { color: §MUTED§; }

/* 日历（半透明窗口下必须不透明白底） */
QCalendarWidget { background: §SURFACE§; border-radius: 12px; }
QCalendarWidget QWidget { background: §SURFACE§; color: §TEXT§; }
QCalendarWidget QWidget#qt_calendar_navigationbar { background: §SURFACE§; }
QCalendarWidget QToolButton {
    background: transparent; color: §TEXT§; padding: 6px 12px;
    border-radius: 7px; font-weight: 600;
}
QCalendarWidget QToolButton:hover { background: §TINT§; }
QCalendarWidget QAbstractItemView {
    background: §SURFACE§; color: §TEXT§; selection-background-color: §AC§;
    selection-color: #FFFFFF; border: none; border-radius: 12px;
}
QCalendarWidget QAbstractItemView:disabled { color: §FAINT§; }

QListWidget, QListView, QTreeView { background: transparent; border: none; }

QSlider::groove:horizontal { height: 6px; background: §BORDER§; border-radius: 3px; }
QSlider::sub-page:horizontal { background: §AC§; border-radius: 3px; }
QSlider::handle:horizontal {
    background: #FFFFFF; border: 2px solid §AC§; width: 14px;
    margin: -6px 0; border-radius: 9px;
}
"""


def build_qss(accent: str = "#5B6CF9", font_size: int = 16, bg_color: str = "#F6F7FB") -> str:
    dark = _luminance(bg_color) < 110
    if dark:
        text, muted, faint = "#E8EBF2", "#A9B2C1", "#7D8697"
        surface, sunken = "#272C37", "#1A1E26"
        border, border_strong = "#363C49", "#485061"
        hover_bg, group_bg, card_bg = "#3A4150", "#2C3240", "#303644"
        scroll, disabled = "#4A5263", "#3A4150"
    else:
        text, muted, faint = "#1F2430", "#667085", "#98A1B0"
        surface, sunken = "#FFFFFF", "#F2F4F9"
        border, border_strong = "#E3E7EF", "#D2D8E4"
        hover_bg, group_bg, card_bg = "#F1F3F8", "#FFFFFF", "#FFFFFF"
        scroll, disabled = "#D5DBE6", "#C9CFDB"

    _ac = QColor(accent)
    tint = f"rgba({_ac.red()}, {_ac.green()}, {_ac.blue()}, 0.12)"
    # WCAG：主题色偏亮时白字对比不足（如 #00aaff 仅 2.56:1），改用深色字
    on_accent = "#FFFFFF" if _luminance(accent) < 150 else "#12232E"
    mapping = {
        "§AC§": accent,
        "§ACH§": _adjust(accent, 1.12),
        "§ACP§": _adjust(accent, 0.82),
        "§TINT§": tint,
        "§ON_AC§": on_accent,
        "§FF§": str(font_size),
        "§FS1§": str(max(12, round(font_size * 0.83))),   # 最小档（角标/次要）
        "§H2§": str(round(font_size * 1.2)),              # 标题档
        "§TEXT§": text,
        "§MUTED§": muted,
        "§FAINT§": faint,
        "§SURFACE§": surface,
        "§SURFACE_SUNKEN§": sunken,
        "§BORDER§": border,
        "§BORDER_STRONG§": border_strong,
        "§HOVER_BG§": hover_bg,
        "§GROUP_BG§": group_bg,
        "§CARD_BG§": card_bg,
        "§SCROLL§": scroll,
        "§DISABLED§": disabled,
    }
    qss = _TEMPLATE
    for k, v in mapping.items():
        qss = qss.replace(k, v)
    return qss


# 向后兼容：默认主题（品牌蓝 / 浅色便签）
QSS = build_qss()
