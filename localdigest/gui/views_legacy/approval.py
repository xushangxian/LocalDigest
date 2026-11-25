"""审批视图：AI 判定为通知但未批准的条目，批准（建待办）/ 拒绝。"""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea,
    QVBoxLayout, QWidget,
)

from localdigest.gui import fmt


class _ApprovalCard(QFrame):
    def __init__(self, item: dict, facade, on_change):
        super().__init__()
        self.item = item
        self.facade = facade
        self.on_change = on_change
        self.setObjectName("todocard")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)

        head = QHBoxLayout()
        badge = QLabel("待审批")
        badge.setObjectName("badgeDanger")
        head.addWidget(badge)
        title = QLabel((item.get("title") or "").strip() or "（无标题）")
        title.setObjectName("cardTitle")
        head.addWidget(title)
        cat_key = item.get("category") or "other"
        cat = fmt.CATEGORY_NAMES.get(cat_key, cat_key or "其他")
        head.addWidget(QLabel("【" + (cat or "其他") + "】"))
        head.addStretch(1)
        ok = QPushButton("批准")
        ok.setObjectName("approve")
        ok.clicked.connect(self._approve)
        no = QPushButton("拒绝")
        no.setObjectName("danger")
        no.clicked.connect(self._reject)
        head.addWidget(ok)
        head.addWidget(no)
        lay.addLayout(head)

        # 原文
        sender = item.get("sender") or ""
        content = item.get("content") or ""
        orig = QLabel(sender + ("：" if sender else "") + content)
        orig.setWordWrap(True)
        orig.setObjectName("detailNote")
        lay.addWidget(orig)

        # AI 摘要
        if item.get("note"):
            note = QLabel("要点  " + item["note"])
            note.setWordWrap(True)
            note.setObjectName("muted")
            lay.addWidget(note)

        # 群名
        group = QLabel("来源：" + (item.get("group_name") or "未知群"))
        group.setObjectName("faint")
        lay.addWidget(group)

    def _approve(self):
        self.facade.approve(self.item["message_key"])
        self.on_change()

    def _reject(self):
        self.facade.reject(self.item["message_key"])
        self.on_change()


class ApprovalView(QWidget):
    def __init__(self, facade):
        super().__init__()
        self.facade = facade
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 10)

        head = QHBoxLayout()
        title = QLabel("审批")
        title.setObjectName("sectionTitle")
        head.addWidget(title)
        hint = QLabel("AI 判定为通知但尚未批准。批准 → 生成待办；拒绝 → 忽略。")
        hint.setObjectName("sectionSub")
        head.addWidget(hint)
        head.addStretch(1)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("搜索标题 / 原文 / 摘要 / 群名…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self.refresh)
        head.addWidget(self.search_edit, 1)
        lay.addLayout(head)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.container = QWidget()
        self.list_lay = QVBoxLayout(self.container)
        self.list_lay.setAlignment(Qt.AlignTop)
        self.scroll.setWidget(self.container)
        lay.addWidget(self.scroll, 1)

        self.refresh()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(8000)

    def refresh(self):
        items = self.facade.pending_approvals()
        kw = (self.search_edit.text() or "").strip().lower()
        if kw:
            items = [it for it in items if kw in " ".join(
                str(it.get(k) or "") for k in
                ("title", "content", "note", "group_name", "sender")
            ).lower()]
        self._clear_list()
        if not items:
            empty = QLabel("暂无待审批的通知")
            empty.setObjectName("emptyState")
            empty.setMinimumHeight(120)
            empty.setAlignment(Qt.AlignCenter)
            self.list_lay.addWidget(empty)
            return
        for it in items:
            self.list_lay.addWidget(_ApprovalCard(it, self.facade, self.refresh))

    def _clear_list(self):
        while self.list_lay.count():
            item = self.list_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()