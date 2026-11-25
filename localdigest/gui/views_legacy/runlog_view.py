"""运行日志页：实时显示后台采集/解密/推送处在哪一步、哪里报错。"""

from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QCheckBox, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget,
)

class RunLogView(QWidget):
    def __init__(self, facade):
        super().__init__()
        self.facade = facade
        self._seq = facade.runlog_seq()

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 10)

        head = QHBoxLayout()
        title = QLabel("运行日志")
        title.setObjectName("sectionTitle")
        head.addWidget(title)
        hint = QLabel("后台采集 / 解密 / 推送的实时进度与报错")
        hint.setObjectName("sectionSub")
        head.addWidget(hint)
        head.addStretch(1)

        self.only_errors = QCheckBox("只看警告和错误")
        self.only_errors.toggled.connect(self._refresh)
        head.addWidget(self.only_errors)

        self.autoscroll = QCheckBox("自动滚动")
        self.autoscroll.setChecked(True)
        head.addWidget(self.autoscroll)

        clear_btn = QPushButton("清空显示")
        clear_btn.setObjectName("secondary")
        clear_btn.clicked.connect(self._clear)
        head.addWidget(clear_btn)
        lay.addLayout(head)

        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setObjectName("logBox")
        self.text.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.text.setPlaceholderText("还没有日志；后台开始采集后这里会实时更新")
        lay.addWidget(self.text, 1)

        # 开局先把最近的日志铺上
        self.text.setPlainText("\n".join(self.facade.runlog_tail(300)))
        self._seq = self.facade.runlog_seq()

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._refresh)
        self._timer.start(800)

    def _clear(self) -> None:
        self.text.clear()
        self._seq = self.facade.runlog_seq()

    def _refresh(self) -> None:
        lines, seq = self.facade.runlog_since(self._seq)
        if not lines:
            return
        self._seq = seq
        if self.only_errors.isChecked():
            lines = [ln for ln in lines if "[WARN]" in ln or "[ERROR]" in ln]
        if not lines:
            return
        self.text.appendPlainText("\n".join(lines))
        if self.autoscroll.isChecked():
            sb = self.text.verticalScrollBar()
            sb.setValue(sb.maximum())

    def showEvent(self, ev):  # noqa: N802
        super().showEvent(ev)
        self._refresh()
        if self.autoscroll.isChecked():
            sb = self.text.verticalScrollBar()
            sb.setValue(sb.maximum())
