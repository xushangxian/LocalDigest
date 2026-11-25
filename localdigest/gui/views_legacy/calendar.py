"""日历视图：月历（有待办的日期高亮）+ 选中日期的待办列表（可展开详情）。"""

from __future__ import annotations

from datetime import date

from PySide6.QtCore import QDate, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QTextCharFormat
from PySide6.QtWidgets import (
    QCalendarWidget, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QVBoxLayout, QWidget,
)



class _DayTodoCard(QWidget):
    """当天的一条待办：点标题展开 AI 摘要 / 原文 / 来源。"""

    def __init__(self, todo: dict, expanded: bool, on_toggle):
        super().__init__()
        self.todo = todo
        self._expanded = expanded
        self._on_toggle = on_toggle
        self.setObjectName("todocard")
        self.setProperty("done", bool(todo.get("done")))

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 9, 12, 9)
        lay.setSpacing(4)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.title_btn = QPushButton(todo.get("title") or "（无标题）")
        self.title_btn.setFlat(True)
        self.title_btn.setObjectName("todoTitle")
        self.title_btn.clicked.connect(self._toggle)
        row.addWidget(self.title_btn, 1)

        if todo.get("done"):
            done_tag = QLabel("已完成")
            done_tag.setObjectName("badgeDone")
            row.addWidget(done_tag)
        due = todo.get("due_at")
        if due and "T" in str(due):
            tag = QLabel(str(due)[11:16])
            tag.setObjectName("muted")
            row.addWidget(tag)
        lay.addLayout(row)

        self.detail = QWidget()
        dl = QVBoxLayout(self.detail)
        dl.setContentsMargins(8, 2, 0, 0)
        dl.setSpacing(3)
        if todo.get("note"):
            dl.addWidget(self._lbl("要点  " + todo["note"], "detailNote"))
        if todo.get("source_text"):
            sender = todo.get("source_sender") or ""
            dl.addWidget(self._lbl(
                "原文  " + (sender + "：" if sender else "") + todo["source_text"],
                "muted"))
        if todo.get("source_group"):
            dl.addWidget(self._lbl("来源  " + todo["source_group"], "faint"))
        if dl.count() == 0:
            dl.addWidget(self._lbl("没有更多详情", "faint"))
        self.detail.setVisible(expanded)
        lay.addWidget(self.detail)

    @staticmethod
    def _lbl(text: str, name: str) -> QLabel:
        l = QLabel(text)
        l.setWordWrap(True)
        l.setObjectName(name)
        return l

    def _toggle(self) -> None:
        self._expanded = not self._expanded
        self.detail.setVisible(self._expanded)
        self._on_toggle(self.todo["id"], self._expanded)


class CalendarView(QWidget):
    def __init__(self, facade):
        super().__init__()
        self.facade = facade
        self.todos: list[dict] = []
        self._marked_dates: list[date] = []
        self._expanded_ids: set[str] = set()
        self._last_sig: tuple | None = None
        self._day_sig: tuple | None = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 10)

        head = QHBoxLayout()
        title = QLabel("日历")
        title.setObjectName("sectionTitle")
        head.addWidget(title)
        hint = QLabel("高亮日期表示当天有截止的待办；点标题展开详情")
        hint.setObjectName("sectionSub")
        head.addWidget(hint)
        head.addStretch(1)
        lay.addLayout(head)

        self.cal = QCalendarWidget()
        self.cal.setGridVisible(True)
        self.cal.setFirstDayOfWeek(Qt.DayOfWeek.Monday)
        self.cal.setVerticalHeaderFormat(QCalendarWidget.NoVerticalHeader)
        self.cal.selectionChanged.connect(self._on_date)
        lay.addWidget(self.cal, 1)

        self.list_header = QLabel("")
        self.list_header.setObjectName("sectionTitle2")
        lay.addWidget(self.list_header)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.container = QWidget()
        self.cards_lay = QVBoxLayout(self.container)
        self.cards_lay.setAlignment(Qt.AlignTop)
        self.cards_lay.setSpacing(6)
        self.scroll.setWidget(self.container)
        lay.addWidget(self.scroll, 1)

        self.refresh()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(8000)

    # ---------------------------------------------------------------- 数据

    def refresh(self):
        todos = self.facade.list_todos(limit=1000)
        sig = tuple((t["id"], t.get("title"), t.get("done"), t.get("due_at"),
                     t.get("note"), t.get("source_text")) for t in todos)
        if sig == self._last_sig:
            return  # 内容没变不重建，避免闪动与展开状态丢失
        self._last_sig = sig
        self.todos = todos
        self._day_sig = None  # 内容变了，当天卡片必须重建（状态/标题可能变）
        self._mark_dates()
        self._on_date()

    def _due_date(self, t: dict) -> date | None:
        due = t.get("due_at")
        if not due:
            return None
        try:
            return date.fromisoformat(str(due)[:10])
        except ValueError:
            return None

    def _mark_dates(self):
        clear = QTextCharFormat()
        for d in self._marked_dates:
            self.cal.setDateTextFormat(QDate(d.year, d.month, d.day), clear)
        self._marked_dates = []

        mark = QTextCharFormat()
        mark.setBackground(QColor(self.facade.appearance()["accent"]))
        mark.setForeground(QColor("#ffffff"))
        mark.setFontWeight(QFont.Weight.Bold)
        for t in self.todos:
            d = self._due_date(t)
            if d is None:
                continue
            if d not in self._marked_dates:
                self._marked_dates.append(d)
            self.cal.setDateTextFormat(QDate(d.year, d.month, d.day), mark)

    # ---------------------------------------------------------------- 当天列表

    def _on_date(self):
        day = self.cal.selectedDate().toPython()
        self.list_header.setText(day.strftime("%Y年%m月%d日") + " 的待办")
        matched = [t for t in self.todos if self._due_date(t) == day]
        sig = (day, tuple(t["id"] for t in matched))
        if sig == self._day_sig:
            return  # 同一天同一批待办，不重建（保留展开状态、避免闪动）
        self._day_sig = sig
        self._clear_cards()
        if not matched:
            empty = QLabel("当天没有待办")
            empty.setObjectName("emptyState")
            empty.setAlignment(Qt.AlignCenter)
            empty.setMinimumHeight(60)
            self.cards_lay.addWidget(empty)
            return
        for t in matched:
            self.cards_lay.addWidget(_DayTodoCard(
                t, t["id"] in self._expanded_ids, self._on_toggle))

    def _on_toggle(self, todo_id: str, expanded: bool) -> None:
        if expanded:
            self._expanded_ids.add(todo_id)
        else:
            self._expanded_ids.discard(todo_id)

    def _clear_cards(self) -> None:
        while self.cards_lay.count():
            item = self.cards_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
