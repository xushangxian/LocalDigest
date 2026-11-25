"""AI 调试 / 对话视图：接入模型指示 + 提示词调试 + 通知分析送审 + 自由对话。

- 顶部显示当前接入的是「本地模型（Ollama）」还是「大模型 API（OpenAI 兼容）」。
- 提示词可编辑、保存、恢复默认（存 settings 的 ai_debug.notice_prompt）。
- 「通知分析」用当前提示词判定一条通知，展示结构化结果，可一键送进审批队列。
- 「对话」自由问答，用于分析其它通知 / 调试模型输出。

模型调用是同步阻塞的（httpx），统一丢后台线程跑，用 queue + QTimer 回收，
避免卡住 UI。
"""

from __future__ import annotations

import queue
import threading
from datetime import datetime

from PySide6.QtCore import QDateTime, Qt, QTimer
from PySide6.QtWidgets import (
    QDateTimeEdit, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QPlainTextEdit,
    QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from localdigest.gui import fmt


def _now_fmt() -> str:
    dt = datetime.now()
    return dt.strftime("%Y-%m-%d %H:%M") + " 周" + "一二三四五六日"[dt.weekday()]


class AIChatView(QWidget):
    def __init__(self, facade):
        super().__init__()
        self.facade = facade
        self._results: "queue.Queue[tuple]" = queue.Queue()
        self._busy = False
        self._analysis: list[dict] = []
        self._analysis_content = ""
        self._build()

        self._poll = QTimer(self)
        self._poll.timeout.connect(self._drain)
        self._poll.start(200)

    # ---------------------------------------------------------------- 布局

    def _build(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 8)
        self._build_header(outer)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        cont = QWidget()
        self.form = QVBoxLayout(cont)
        scroll.setWidget(cont)
        outer.addWidget(scroll, 1)
        # 顺序：通知分析 → AI 对话 → 提示词调试（调试放最后）
        self._build_analysis()
        self._build_chat()
        self._build_prompt()
        self.form.addStretch(1)

    def _build_header(self, outer):
        head = QHBoxLayout()
        title = QLabel("AI 调试 / 对话")
        title.setObjectName("sectionTitle")
        head.addWidget(title)
        head.addStretch(1)
        self.model_badge = QLabel("")
        self.model_badge.setStyleSheet(
            "background:#eef1fb; color:#4f6ef7; border-radius:11px; padding:3px 12px; "
            "font-size:12px; font-weight:600;")
        head.addWidget(self.model_badge)
        outer.addLayout(head)

        self.model_detail = QLabel("")
        self.model_detail.setObjectName("muted")
        outer.addWidget(self.model_detail)

    def _group(self, title):
        gb = QGroupBox(title)
        self.form.addWidget(gb)
        return QVBoxLayout(gb)

    def _build_prompt(self):
        lay = self._group("提示词调试（改完记得保存，分析即用）")
        self.prompt_edit = QPlainTextEdit()
        self.prompt_edit.setMinimumHeight(120)
        lay.addWidget(self.prompt_edit)
        row = QHBoxLayout()
        reset = QPushButton("恢复默认")
        reset.setObjectName("edit")
        reset.clicked.connect(self._reset_prompt)
        save = QPushButton("保存提示词")
        save.clicked.connect(self._save_prompt)
        self.prompt_status = QLabel("")
        self.prompt_status.setObjectName("muted")
        row.addWidget(reset)
        row.addWidget(save)
        row.addWidget(self.prompt_status)
        row.addStretch(1)
        lay.addLayout(row)

    def _build_analysis(self):
        lay = self._group("通知分析（分析结果可送进审批队列）")
        row = QHBoxLayout()
        row.addWidget(QLabel("会话/群名"))
        self.group_edit = QLineEdit()
        self.group_edit.setPlaceholderText("如：2026 届研究生班群")
        row.addWidget(self.group_edit, 1)
        row.addWidget(QLabel("发送者"))
        self.sender_edit = QLineEdit()
        self.sender_edit.setPlaceholderText("可选")
        row.addWidget(self.sender_edit, 1)
        row.addWidget(QLabel("发送时间"))
        self.time_edit = QDateTimeEdit(QDateTime.currentDateTime())
        self.time_edit.setCalendarPopup(True)
        self.time_edit.setDisplayFormat("yyyy-MM-dd HH:mm")
        self.time_edit.setToolTip("模型据此推算「本周五 / 明天」这类相对时间，可改")
        row.addWidget(self.time_edit)
        lay.addLayout(row)

        self.content_edit = QPlainTextEdit()
        self.content_edit.setPlaceholderText("粘贴一条通知原文…")
        self.content_edit.setMinimumHeight(64)
        lay.addWidget(self.content_edit)

        btn_row = QHBoxLayout()
        self.analyze_btn = QPushButton("分析")
        self.analyze_btn.clicked.connect(self._analyze)
        self.send_review_btn = QPushButton("送审到审批队列")
        self.send_review_btn.setObjectName("approve")
        self.send_review_btn.setEnabled(False)
        self.send_review_btn.clicked.connect(self._send_review)
        self.analyze_status = QLabel("")
        self.analyze_status.setObjectName("muted")
        btn_row.addWidget(self.analyze_btn)
        btn_row.addWidget(self.send_review_btn)
        btn_row.addWidget(self.analyze_status)
        btn_row.addStretch(1)
        lay.addLayout(btn_row)

        self.analysis_result = QLabel("")
        self.analysis_result.setWordWrap(True)
        self.analysis_result.setObjectName("resultBox")
        self.analysis_result.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.analysis_result)

    def _build_chat(self):
        lay = self._group("对话（分析其它通知 / 调试模型）")
        self.chat_scroll = QScrollArea()
        self.chat_scroll.setWidgetResizable(True)
        self.chat_body = QWidget()
        self.chat_lay = QVBoxLayout(self.chat_body)
        self.chat_lay.setAlignment(Qt.AlignTop)
        self.chat_lay.setSpacing(6)
        self.chat_scroll.setWidget(self.chat_body)
        self.chat_scroll.setMinimumHeight(160)
        lay.addWidget(self.chat_scroll)

        row = QHBoxLayout()
        self.chat_input = QLineEdit()
        self.chat_input.setPlaceholderText("输入内容，回车发送…")
        self.chat_input.returnPressed.connect(self._chat_send)
        self.chat_send_btn = QPushButton("发送")
        self.chat_send_btn.clicked.connect(self._chat_send)
        row.addWidget(self.chat_input, 1)
        row.addWidget(self.chat_send_btn)
        lay.addLayout(row)

    # ---------------------------------------------------------------- 提示词

    def _reset_prompt(self):
        self.prompt_edit.setPlainText(self.facade.default_prompt())
        self.prompt_status.setText("已加载默认提示词（保存后生效）")

    def _save_prompt(self):
        self.facade.save_ai_prompt(self.prompt_edit.toPlainText())
        self.prompt_status.setText("已保存")

    # ---------------------------------------------------------------- 模型指示

    def _load_model(self):
        cfg = self.facade.llm_config()
        backend = cfg.get("backend", "ollama")
        if backend == "openai":
            self.model_badge.setText("大模型 API · OpenAI 兼容")
            self.model_detail.setText(
                f"模型：{cfg.get('openai_model') or '（未配置）'}    "
                f"Endpoint：{cfg.get('openai_endpoint') or '（未配置）'}")
        elif backend == "fake":
            self.model_badge.setText("测试后端 · Fake")
            self.model_detail.setText("不发网络请求，固定返回测试文本。")
        else:
            self.model_badge.setText("本地模型 · Ollama")
            self.model_detail.setText(
                f"模型：{cfg.get('ollama_model') or '（未配置）'}    "
                f"地址：{cfg.get('ollama_endpoint') or '（未配置）'}")

    def refresh(self):
        self._load_model()
        current = self.prompt_edit.toPlainText().strip()
        if not current:
            self.prompt_edit.setPlainText(self.facade.ai_prompt())

    # ---------------------------------------------------------------- 分析

    def _manual_time(self) -> str:
        dt = self.time_edit.dateTime().toPython()
        return dt.strftime("%Y-%m-%d %H:%M") + " 周" + "一二三四五六日"[dt.weekday()]

    def _current_prompt(self) -> str:
        p = self.prompt_edit.toPlainText().strip()
        # 兜底：编辑器里若是旧版提示词（单对象 is_notice / 没有 v2 规则），
        # 即使界面没触发刷新也绝不用它去分析——旧格式会让数组解析直接失败。
        if p and ("is_notice" in p or "输出一个 JSON 对象" in p) \
                and "只要含任一具体事项" not in p:
            return self.facade.ai_prompt()
        return p or self.facade.ai_prompt()

    def _analyze(self):
        content = self.content_edit.toPlainText().strip()
        if not content:
            self.analyze_status.setText("请先粘贴通知原文")
            return
        if self._busy:
            return
        group = self.group_edit.text().strip() or "未知会话"
        sender = self.sender_edit.text().strip()
        when = self._manual_time()
        when_dt = self.time_edit.dateTime().toPython()
        prompt = self._current_prompt()
        try:
            text = self.facade.render_prompt(prompt, group, sender, content, when)
        except (KeyError, IndexError, ValueError) as e:
            self.analyze_status.setText(f"提示词占位符错误：{e}")
            return
        self._busy = True
        self.analyze_btn.setEnabled(False)
        self.send_review_btn.setEnabled(False)
        self.analyze_status.setText("分析中…")
        self._run_in_thread(("analyze", content, group, sender, text, when, when_dt))

    def _send_review(self):
        if not self._analysis:
            return
        ok = 0
        errors: list[str] = []
        for i, a in enumerate(self._analysis):
            try:
                res = self.facade.submit_review(
                    self._analysis_content,
                    self.group_edit.text().strip(),
                    self.sender_edit.text().strip(),
                    a,
                    i,
                )
            except Exception as e:  # noqa: BLE001 —— 单条失败不影响其余
                errors.append(f"{type(e).__name__}: {e}")
                continue
            if res.get("ok"):
                ok += 1
            else:
                errors.append(str(res.get("error") or "未知错误"))
        if errors:
            self.analyze_status.setText(
                f"已送审 {ok} 条，失败 {len(errors)} 条：{errors[0]}")
        else:
            self.analyze_status.setText(f"已送审 {ok} 条，去「审批」页批准/拒绝")

    # ---------------------------------------------------------------- 对话

    def _chat_send(self):
        text = self.chat_input.text().strip()
        if not text or self._busy:
            return
        self._busy = True
        self.chat_send_btn.setEnabled(False)
        self.chat_input.clear()
        self._add_bubble(text, "user")
        self._add_bubble("…思考中…", "ai")
        self._run_in_thread(("chat", text))

    # ---------------------------------------------------------------- 后台调用

    def _run_in_thread(self, payload):
        def task():
            try:
                kind = payload[0]
                if kind == "analyze":
                    _, content, group, sender, text, when, when_dt = payload
                    items, raw = self.facade.analyze(
                        text, content, group, sender, when, when_dt)
                    self._results.put(
                        ("analyze_ok", content, group, sender, raw, items))
                else:  # chat
                    self._results.put(("chat_ok", self.facade.chat(payload[1])))
            except Exception as e:  # noqa: BLE001
                self._results.put((payload[0] + "_err", str(e)))

        threading.Thread(target=task, daemon=True).start()

    def _drain(self):
        try:
            while True:
                payload = self._results.get_nowait()
                tag = payload[0]
                if tag == "analyze_ok":
                    self._busy = False
                    self.analyze_btn.setEnabled(True)
                    _, content, group, sender, raw, items = payload
                    self._analysis_content = content
                    self._show_analysis(raw, items)
                elif tag == "analyze_err":
                    self._busy = False
                    self.analyze_btn.setEnabled(True)
                    self.analyze_status.setText("分析失败：" + payload[1])
                elif tag == "chat_ok":
                    self._busy = False
                    self.chat_send_btn.setEnabled(True)
                    self._finish_last_bubble(payload[1])
                elif tag == "chat_err":
                    self._busy = False
                    self.chat_send_btn.setEnabled(True)
                    self._finish_last_bubble("（调用失败：" + payload[1] + "）")
        except queue.Empty:
            pass

    def _show_analysis(self, raw: str, items: list[dict]):
        self._analysis = items
        self.send_review_btn.setEnabled(bool(items))

        lines = []
        if not items:
            lines.append("【非通知】未识别出需要行动的内容")
        else:
            lines.append(f"【通知】共拆分出 {len(items)} 条")
        for i, a in enumerate(items, 1):
            lines.append("")
            lines.append(f"{i}. {a.get('title') or '（无标题）'}")
            cat = fmt.CATEGORY_NAMES.get(a.get("category"), a.get("category"))
            if cat:
                lines.append("   分类：" + cat)
            if a.get("importance"):
                lines.append("   重要度：" +
                             fmt.IMPORTANCE_NAMES.get(a["importance"], a["importance"]))
            if a.get("due_at"):
                lines.append("   截止：" + fmt.fmt_due(a["due_at"]))
            else:
                lines.append("   截止：无")
            if a.get("note"):
                lines.append("   要点：" + str(a["note"]))
        lines.append("")
        lines.append("原始输出：")
        lines.append(raw.strip())
        self.analysis_result.setText("\n".join(lines))
        self.analyze_status.setText(
            f"分析完成，拆分出 {len(items)} 条" if items
            else "分析完成（非通知，无需送审）")

    # ---------------------------------------------------------------- 聊天气泡

    def _add_bubble(self, text: str, who: str):
        row = QHBoxLayout()
        bubble = QLabel(text)
        bubble.setWordWrap(True)
        bubble.setTextInteractionFlags(Qt.TextSelectableByMouse)
        bubble.setMaximumWidth(460)
        if who == "user":
            accent = self.facade.appearance()["accent"]
            bubble.setStyleSheet(
                f"background:{accent}; color:#ffffff; border-radius:10px; padding:7px 11px;")
            row.addStretch(1)
            row.addWidget(bubble)
        else:  # ai
            bubble.setStyleSheet(
                "background:#ffffff; color:#2b2f36; border-radius:10px; padding:7px 11px; "
                "border:1px solid #e8ebf1;")
            row.addWidget(bubble)
            row.addStretch(1)
        self.chat_lay.addLayout(row)
        self._scroll_chat()
        # 记录「…思考中…」气泡的标签，聊天返回后替换
        if who == "ai":
            self._thinking_bubble = bubble

    def _finish_last_bubble(self, text: str):
        if getattr(self, "_thinking_bubble", None):
            self._thinking_bubble.setText(text)
        self._scroll_chat()

    def _scroll_chat(self):
        QTimer.singleShot(
            0, lambda: self.chat_scroll.verticalScrollBar().setValue(
                self.chat_scroll.verticalScrollBar().maximum()))