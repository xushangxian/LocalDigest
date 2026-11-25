"""待办视图：简洁列表（勾选圆点 + 标题），点标题展开 AI 摘要 + 原文。"""

from __future__ import annotations

from PySide6.QtCore import QDate, QDateTime, Qt, QTime, QTimer
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDateTimeEdit, QDialog, QHBoxLayout, QLabel, QLineEdit,
    QPlainTextEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from localdigest.gui import fmt


def _parse_due(due_at) -> QDateTime:
    if not due_at:
        return QDateTime.currentDateTime()
    s = str(due_at)
    try:
        if len(s) == 10:  # 纯日期
            return QDateTime(QDate.fromString(s, "yyyy-MM-dd"), QTime(9, 0))
        return QDateTime.fromString(s[:16], "yyyy-MM-ddTHH:mm")
    except Exception:
        return QDateTime.currentDateTime()


class _EditDialog(QDialog):
    """编辑待办（标题/摘要/分类/重要度/截止），保存后写入修正反馈供 AI 反向学习。"""

    def __init__(self, todo: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("编辑待办")
        self.setMinimumWidth(400)
        lay = QVBoxLayout(self)

        lay.addWidget(QLabel("标题"))
        self.title = QLineEdit(todo.get("title") or "")
        lay.addWidget(self.title)

        lay.addWidget(QLabel("AI 摘要 / 要点"))
        self.note = QPlainTextEdit(todo.get("note") or "")
        self.note.setFixedHeight(76)
        lay.addWidget(self.note)

        row = QHBoxLayout()
        row.addWidget(QLabel("分类"))
        self.category = QComboBox()
        for k, v in (("homework", "作业"), ("exam", "考试"), ("activity", "活动"), ("other", "其他")):
            self.category.addItem(v, k)
        self.category.setCurrentIndex(max(0, self.category.findData(todo.get("category") or "other")))
        row.addWidget(self.category, 1)
        row.addWidget(QLabel("重要度"))
        self.importance = QComboBox()
        for k, v in (("low", "低"), ("mid", "中"), ("high", "高")):
            self.importance.addItem(v, k)
        self.importance.setCurrentIndex(max(0, self.importance.findData(todo.get("importance") or "mid")))
        row.addWidget(self.importance, 1)
        lay.addLayout(row)

        due_row = QHBoxLayout()
        due_row.addWidget(QLabel("截止时间"))
        self.due = QDateTimeEdit(_parse_due(todo.get("due_at")))
        self.due.setCalendarPopup(True)
        self.due.setDisplayFormat("yyyy-MM-dd HH:mm")
        due_row.addWidget(self.due, 1)
        due_row.addWidget(QLabel("（无时间会自动按今天归类）"))
        lay.addLayout(due_row)

        btns = QHBoxLayout()
        ok = QPushButton("保存")
        ok.clicked.connect(self.accept)
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        btns.addStretch(1)
        btns.addWidget(ok)
        btns.addWidget(cancel)
        lay.addLayout(btns)

    def result(self) -> dict:
        return {
            "title": self.title.text().strip(),
            "note": self.note.toPlainText().strip(),
            "category": self.category.currentData(),
            "importance": self.importance.currentData(),
            "due_at": self.due.dateTime().toString("yyyy-MM-ddTHH:mm:ss"),
        }


class _TodoCard(QWidget):
    def __init__(self, todo: dict, facade, on_change, expanded=False, on_expanded=None,
                 on_pause=None, on_resume=None):
        super().__init__()
        self.todo = todo
        self.facade = facade
        self.on_change = on_change
        self.expanded = expanded
        self._detail_open = expanded
        self.on_expanded = on_expanded
        self.on_pause = on_pause
        self.on_resume = on_resume
        self.setObjectName("todocard")
        self._build()

    def _build(self):
        t = self.todo
        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 9, 12, 9)
        outer.setSpacing(4)

        row = QHBoxLayout()
        row.setSpacing(6)
        self.done_cb = QCheckBox()
        self.done_cb.setChecked(bool(t["done"]))
        self.done_cb.toggled.connect(self._set_done)
        row.addWidget(self.done_cb)

        self.title_btn = QPushButton(t["title"] or "")
        self.title_btn.setFlat(True)
        self.title_btn.setObjectName("todoTitle")
        self.title_btn.clicked.connect(self._toggle_detail)
        row.addWidget(self.title_btn, 1)

        if t.get("due_at"):
            due = QLabel(fmt.fmt_due(t["due_at"]))
            due.setObjectName("muted")
            row.addWidget(due)

        edit = QPushButton("编辑")
        edit.setObjectName("edit")
        edit.setCursor(Qt.PointingHandCursor)
        edit.setToolTip("编辑 / 修正 AI 归纳")
        edit.clicked.connect(self._edit)
        pin = QPushButton("置顶")
        pin.setObjectName("pin")
        pin.setCursor(Qt.PointingHandCursor)
        pin.setToolTip("置顶 / 取消置顶")
        pin.clicked.connect(self._toggle_pin)
        dele = QPushButton("删除")
        dele.setObjectName("danger")
        dele.setCursor(Qt.PointingHandCursor)
        dele.setToolTip("删除（删除后 AI 不再识别）")
        dele.clicked.connect(self._delete)
        row.addWidget(edit)
        row.addWidget(pin)
        row.addWidget(dele)
        outer.addLayout(row)

        has_detail = bool(t.get("note") or t.get("source_text") or t.get("source_group"))
        self.detail = QWidget()
        dl = QVBoxLayout(self.detail)
        dl.setContentsMargins(26, 4, 0, 0)
        dl.setSpacing(2)
        if t.get("note"):
            dl.addWidget(self._lbl("要点  " + t["note"], "detailNote"))
        if t.get("source_text"):
            dl.addWidget(self._lbl(
                "原文  " + (t.get("source_sender") or "") + "：" + t["source_text"], "muted"))
        if t.get("source_group"):
            dl.addWidget(self._lbl("来源  " + t["source_group"], "faint"))
        self.detail.setVisible(self.expanded)
        outer.addWidget(self.detail)

    def _lbl(self, text, object_name):
        l = QLabel(text)
        l.setWordWrap(True)
        l.setObjectName(object_name)
        return l

    def _toggle_detail(self):
        self._detail_open = not self._detail_open
        self.detail.setVisible(self._detail_open)
        if self.on_expanded:
            self.on_expanded(self.todo["id"], self._detail_open)

    def _set_done(self, checked):
        self.on_change()
        self.facade.set_todo_done(self.todo["id"], checked)
        self.on_change()

    def _toggle_pin(self):
        self.facade.set_todo_pinned(self.todo["id"], not self.todo.get("pinned"))
        self.on_change()

    def _edit(self):
        if self.on_pause:
            self.on_pause()
        try:
            dlg = _EditDialog(self.todo, self)
            if dlg.exec() == QDialog.Accepted:
                self.facade.edit_todo(self.todo["id"], dlg.result())
        finally:
            if self.on_resume:
                self.on_resume()
        self.on_change()

    def _delete(self):
        self.facade.delete_todo(self.todo["id"])
        self.on_change()


class TodosView(QWidget):
    def __init__(self, facade):
        super().__init__()
        self.facade = facade
        self.view = "active"
        self._expanded_ids: set = set()
        self._last_sig: tuple | None = None
        self._editing = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 8)

        add_row = QHBoxLayout()
        self.title_edit = QLineEdit()
        self.title_edit.setPlaceholderText("新建待办…")
        self.has_due = QCheckBox("截止")
        self.due_edit = QDateTimeEdit(QDateTime.currentDateTime())
        self.due_edit.setCalendarPopup(True)
        self.due_edit.setDisplayFormat("yyyy-MM-dd HH:mm")
        self.due_edit.setEnabled(False)
        self.has_due.toggled.connect(self.due_edit.setEnabled)
        add_btn = QPushButton("添加")
        add_btn.clicked.connect(self._add)
        add_row.addWidget(self.title_edit, 1)
        add_row.addWidget(self.has_due)
        add_row.addWidget(self.due_edit)
        add_row.addWidget(add_btn)
        lay.addLayout(add_row)

        # 过滤器：进行中 / 已完成 / 全部
        self.filter_buttons = {}
        filter_row = QHBoxLayout()
        filter_row.setSpacing(4)
        for key, label in (("active", "进行中"), ("done", "已完成"), ("all", "全部")):
            b = QPushButton(label)
            b.setFlat(True)
            b.setCheckable(True)
            b.setAutoExclusive(True)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=key: self._set_view(k))
            filter_row.addWidget(b)
            self.filter_buttons[key] = b
        filter_row.addStretch(1)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("搜索标题 / 摘要 / 原文 / 来源…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self.refresh)
        filter_row.addWidget(self.search_edit, 2)
        lay.addLayout(filter_row)
        self._update_filter_style()

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.container = QWidget()
        self.list_lay = QVBoxLayout(self.container)
        self.list_lay.setAlignment(Qt.AlignTop)
        self.list_lay.setSpacing(6)

        head = QHBoxLayout()
        title = QLabel("待办")
        title.setObjectName("sectionTitle")
        head.addWidget(title)
        head.addStretch(1)
        lay.insertLayout(0, head)
        self.scroll.setWidget(self.container)
        lay.addWidget(self.scroll, 1)

        self.refresh()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(8000)

    def _add(self):
        self._last_sig = None
        title = self.title_edit.text().strip()
        if not title:
            return
        data = {"title": title}
        if self.has_due.isChecked():
            data["due_at"] = self.due_edit.dateTime().toString("yyyy-MM-ddTHH:mm:ss")
        self.facade.create_todo(data)
        self.title_edit.clear()
        self.refresh()

    def _set_view(self, view):
        self.view = view
        self._last_sig = None
        self._update_filter_style()
        self.refresh()

    def _update_filter_style(self):
        for k, b in self.filter_buttons.items():
            on = (k == self.view)
            b.setObjectName("filterOn" if on else "filterOff")
            b.style().unpolish(b)
            b.style().polish(b)

    def refresh(self):
        if self._editing:  # 编辑弹窗打开期间暂停刷新，避免弹窗随卡片重建消失
            return
        acct = self.facade.active_account("qq")
        wx = self.facade.active_account("wechat")
        todos = [t for t in self.facade.list_todos(view=self.view, limit=500)
                 if not t.get("account") or t.get("account") in (acct, wx)]
        kw = (self.search_edit.text() or "").strip().lower()
        if kw:
            todos = [t for t in todos if kw in " ".join(
                str(t.get(k) or "") for k in
                ("title", "note", "source_text", "source_group", "source_sender")
            ).lower()]
        if self._signature(todos) == self._last_sig:
            return  # 内容没变不重建：每 8s 整表重建会造成界面闪烁、丢滚动位置
        self._last_sig = self._signature(todos)
        self._clear_list()
        if not todos:
            msg = {"active": "暂无进行中的待办", "done": "暂无已完成的待办", "all": "暂无待办"}.get(self.view, "暂无待办")
            empty = QLabel(msg)
            empty.setAlignment(Qt.AlignCenter)
            empty.setObjectName("emptyState")
            empty.setMinimumHeight(120)
            self.list_lay.addWidget(empty)
            return
        for t in todos:
            self.list_lay.addWidget(_TodoCard(
                t, self.facade, self.refresh, t["id"] in self._expanded_ids,
                self._on_card_expanded, self._pause_refresh, self._resume_refresh))

    @staticmethod
    def _signature(todos) -> tuple:
        return tuple(
            (t["id"], t["title"], t.get("done"), t.get("due_at"),
             t.get("pinned"), t.get("note"), t.get("source_text"))
            for t in todos)

    def _on_card_expanded(self, todo_id, expanded):
        if expanded:
            self._expanded_ids.add(todo_id)
        else:
            self._expanded_ids.discard(todo_id)

    def _pause_refresh(self):
        self._editing = True

    def _resume_refresh(self):
        self._editing = False

    def _clear_list(self):
        while self.list_lay.count():
            item = self.list_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()