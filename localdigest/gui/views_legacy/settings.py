"""设置视图：监听范围 / AI 配置 / 自动审批 / 推送 / 日历订阅 / 窗口行为。"""

from __future__ import annotations

import io

import qrcode
from PySide6.QtCore import QDateTime, Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDateTimeEdit, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QPlainTextEdit, QPushButton, QRadioButton, QScrollArea,
    QSlider, QSpinBox,
    QToolButton, QVBoxLayout, QWidget,
)



class _FoldSection(QWidget):
    """可折叠分组：点标题折叠/展开其内勾选项。"""

    def __init__(self, title: str, count: int):
        super().__init__()
        self.header = QToolButton()
        self.header.setText(f"{title}（{count}）")
        self.header.setCheckable(True)
        self.header.setChecked(False)   # 默认全部折叠
        self.header.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.header.setArrowType(Qt.RightArrow)
        self.header.setObjectName("foldHeader")
        self.header.toggled.connect(self._toggle)

        self.body = QWidget()
        self.body_lay = QVBoxLayout(self.body)
        self.body_lay.setContentsMargins(14, 0, 0, 2)
        self.body_lay.setSpacing(2)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self.header)
        outer.addWidget(self.body)
        self.body.setVisible(False)

    def _toggle(self, opened):
        self.body.setVisible(opened)
        self.header.setArrowType(Qt.DownArrow if opened else Qt.RightArrow)

    def add(self, widget):
        self.body_lay.addWidget(widget)


class SettingsView(QWidget):
    def __init__(self, facade, window, apply_all=None):
        super().__init__()
        self.facade = facade
        self.window = window
        self.apply_all = apply_all or (lambda: None)
        self.peer_checkboxes: dict[str, QCheckBox] = {}
        self._bg_color = "#f4f6fb"
        self._accent = "#4864e4"
        import queue as _queue
        self._refresh_queue = _queue.Queue()
        self._refresh_timer = QTimer(self)
        self._refresh_timer.timeout.connect(self._poll_refresh)
        self._refresh_timer.start(300)
        self._build()
        self.refresh()

    # ---------------------------------------------------------------- 布局

    def _build(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 10)
        title = QLabel("设置")
        title.setObjectName("sectionTitle")
        outer.addWidget(title)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        cont = QWidget()
        self.form = QVBoxLayout(cont)
        scroll.setWidget(cont)
        outer.addWidget(scroll, 1)

        self._build_monitor()
        self._build_source_paths()
        self._build_ai()
        self._build_push()
        self._build_intervals()
        self._build_notify()
        self._build_window()
        self._build_appearance()
        self._build_calendar()

        save_btn = QPushButton("保存全部设置")
        save_btn.clicked.connect(self.save)
        self.form.addWidget(save_btn)
        self.form.addStretch(1)

    def _box(self, title):
        gb = QGroupBox(title)
        lay = QVBoxLayout(gb)
        self.form.addWidget(gb)
        return lay

    # ---------------------------------------------------------------- 监听范围

    def _build_source_paths(self):
        """聊天记录存储位置：自动探测失败时手动指定。"""
        lay = self._box("聊天记录存储位置（自动探测不到时手动指定）")
        tip = QLabel("留空 = 自动探测。QQ 可填 nt_msg.db、账号目录或 Tencent Files 根目录；"
                     "微信可填 xwechat_files 根目录或某个账号目录。多个路径用 ; 分隔。")
        tip.setObjectName("muted")
        tip.setWordWrap(True)
        lay.addWidget(tip)

        self.qq_path_edit = QLineEdit()
        self.qq_path_edit.setPlaceholderText("留空 = 自动（%USERPROFILE%\\Documents\\Tencent Files）")
        qq_row = QHBoxLayout()
        qq_row.addWidget(QLabel("QQ 路径"))
        qq_row.addWidget(self.qq_path_edit, 1)
        qq_browse = QPushButton("浏览…")
        qq_browse.setObjectName("secondary")
        qq_browse.clicked.connect(lambda: self._browse_path(self.qq_path_edit, "qq"))
        qq_row.addWidget(qq_browse)
        lay.addLayout(qq_row)

        self.wx_path_edit = QLineEdit()
        self.wx_path_edit.setPlaceholderText("留空 = 自动（文档\\xwechat_files）")
        wx_row = QHBoxLayout()
        wx_row.addWidget(QLabel("微信路径"))
        wx_row.addWidget(self.wx_path_edit, 1)
        wx_browse = QPushButton("浏览…")
        wx_browse.setObjectName("secondary")
        wx_browse.clicked.connect(lambda: self._browse_path(self.wx_path_edit, "wechat"))
        wx_row.addWidget(wx_browse)
        lay.addLayout(wx_row)

        btn_row = QHBoxLayout()
        apply_btn = QPushButton("保存并重新识别")
        apply_btn.clicked.connect(self._apply_source_paths)
        self.path_status = QLabel("")
        self.path_status.setObjectName("muted")
        self.path_status.setWordWrap(True)
        btn_row.addWidget(apply_btn)
        btn_row.addWidget(self.path_status, 1)
        lay.addLayout(btn_row)

    def _browse_path(self, edit, kind: str) -> None:
        from PySide6.QtWidgets import QFileDialog

        start = (edit.text() or "").strip()
        if kind == "qq":
            path = QFileDialog.getExistingDirectory(
                self, "选择 QQ 数据目录（Tencent Files 或某个 QQ 号目录）", start)
        else:
            path = QFileDialog.getExistingDirectory(
                self, "选择微信数据目录（xwechat_files 或某个账号目录）", start)
        if path:
            path = path.replace("/", "\\")
            edit.setText(path)

    def _apply_source_paths(self) -> None:
        res = self.facade.set_source_paths(self.qq_path_edit.text(),
                                           self.wx_path_edit.text())
        parts = []
        parts.append(f"QQ：{len(res['qq'])} 个消息库" if res["qq_ok"]
                     else "QQ：未找到 nt_msg.db")
        parts.append(f"微信：{len(res['wechat'])} 个数据目录" if res["wechat_ok"]
                     else "微信：未找到 xwechat_files")
        self.path_status.setText("；".join(parts))
        self._load_accounts()
        self._load_monitor()

    def _load_source_paths(self) -> None:
        paths = self.facade.source_paths()
        self.qq_path_edit.setText(paths.get("qq") or paths.get("qq_env") or "")
        self.wx_path_edit.setText(paths.get("wechat") or paths.get("wechat_env") or "")
        resolved = self.facade.resolved_source_paths()
        hints = []
        if resolved.get("qq"):
            hints.append("QQ 实际使用：" + "；".join(resolved["qq"][:3]))
        if resolved.get("wechat"):
            hints.append("微信实际使用：" + "；".join(resolved["wechat"][:3]))
        self.path_status.setText("\n".join(hints))

    def _build_monitor(self):
        # 账号只影响 QQ/微信 的会话列表，放独立分组，避免混进「监听范围」
        acct_box = self._box("登录账号（换号后数据按账号分开存）")
        self.account_info = QLabel("")
        self.account_info.setObjectName("muted")
        self.account_info.setWordWrap(True)
        acct_box.addWidget(self.account_info)

        acct_row = QHBoxLayout()
        acct_row.addWidget(QLabel("QQ 账号"))
        self.qq_account = QComboBox()
        self.qq_account.currentIndexChanged.connect(
            lambda _i: self._on_account_changed("qq"))
        acct_row.addWidget(self.qq_account, 1)
        acct_row.addWidget(QLabel("微信账号"))
        self.wx_account = QComboBox()
        self.wx_account.currentIndexChanged.connect(
            lambda _i: self._on_account_changed("wechat"))
        acct_row.addWidget(self.wx_account, 1)
        acct_box.addLayout(acct_row)

        refresh_row = QHBoxLayout()
        self.account_refresh_btn = QPushButton("解密当前账号")
        self.account_refresh_btn.setObjectName("secondary")
        self.account_refresh_btn.clicked.connect(self._refresh_account_data)
        self.account_status = QLabel("")
        self.account_status.setObjectName("muted")
        refresh_row.addWidget(self.account_refresh_btn)
        refresh_row.addWidget(self.account_status, 1)
        acct_box.addLayout(refresh_row)

        self.refresh_log = QPlainTextEdit()
        self.refresh_log.setReadOnly(True)
        self.refresh_log.setPlaceholderText(
            "点「解密当前账号」后，这里会显示进度与报错。\n"
            "换 QQ 号时：点完按钮请在 90 秒内退出并重新登录该 QQ（密钥只在登录时传入）")
        self.refresh_log.setFixedHeight(120)
        acct_box.addWidget(self.refresh_log)

        lay = self._box("监听范围（勾选要监听的群 / 私聊）")

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("搜索群名 / 私聊 …")
        self.search_edit.textChanged.connect(self._load_monitor)
        lay.addWidget(self.search_edit)
        self.peers_wrap = QWidget()
        self.peers_lay = QVBoxLayout(self.peers_wrap)
        lay.addWidget(self.peers_wrap)

        row = QHBoxLayout()
        self.has_start = QCheckBox("只从该时间之后开始监听（不勾选 = 从头监听全部历史）")
        self.start_edit = QDateTimeEdit(QDateTime.currentDateTime())
        self.start_edit.setCalendarPopup(True)
        self.start_edit.setDisplayFormat("yyyy-MM-dd HH:mm")
        row.addWidget(self.has_start)
        row.addWidget(self.start_edit)
        self.start_edit.setEnabled(False)   # 未勾选时不该能改，避免误以为已生效
        self.has_start.toggled.connect(self.start_edit.setEnabled)
        row.addStretch(1)
        lay.addLayout(row)

        # 两个并行按钮：保存监听范围 = 只存勾选+起始时间；清空 = 只删已生成的数据
        btn_row = QHBoxLayout()
        self.save_mon_btn = QPushButton("保存监听范围")
        self.save_mon_btn.clicked.connect(self._save_monitor)
        clear_btn = QPushButton("清空已监听数据")
        clear_btn.setObjectName("secondary")
        clear_btn.clicked.connect(self._clear_data)
        dedupe_btn = QPushButton("清理重复待办")
        dedupe_btn.setObjectName("secondary")
        dedupe_btn.clicked.connect(self._dedupe_todos)
        btn_row.addWidget(self.save_mon_btn)
        btn_row.addWidget(clear_btn)
        btn_row.addWidget(dedupe_btn)
        lay.addLayout(btn_row)

    def _build_ai(self):
        lay = self._box("AI 配置")
        self.backend_group = QButtonGroup(self)
        row = QHBoxLayout()
        self.rb_ollama = QRadioButton("本地 Ollama")
        self.rb_openai = QRadioButton("大模型 API（OpenAI 兼容）")
        self.backend_group.addButton(self.rb_ollama)
        self.backend_group.addButton(self.rb_openai)
        row.addWidget(self.rb_ollama)
        row.addWidget(self.rb_openai)
        row.addStretch(1)
        lay.addLayout(row)

        self.ollama_endpoint = QLineEdit()
        self.ollama_model = QLineEdit()
        lay.addWidget(self._labeled("Ollama 地址", self.ollama_endpoint))
        lay.addWidget(self._labeled("Ollama 模型", self.ollama_model))

        self.openai_endpoint = QLineEdit()
        self.openai_endpoint.setPlaceholderText("https://api.siliconflow.cn/v1")
        self.openai_key = QLineEdit()
        self.openai_key.setEchoMode(QLineEdit.Password)
        self.openai_model = QLineEdit()
        lay.addWidget(self._labeled("API Base URL", self.openai_endpoint))
        lay.addWidget(self._labeled("API Key", self.openai_key))
        lay.addWidget(self._labeled("API 模型", self.openai_model))

        test_row = QHBoxLayout()
        self.test_llm_btn = QPushButton("测试当前 AI 连接")
        self.test_llm_btn.setObjectName("secondary")
        self.test_llm_btn.clicked.connect(self._test_llm)
        self.test_llm_result = QLabel("")
        self.test_llm_result.setObjectName("muted")
        self.test_llm_result.setWordWrap(True)
        test_row.addWidget(self.test_llm_btn)
        test_row.addWidget(self.test_llm_result, 1)
        lay.addLayout(test_row)

        self.auto_approve = QCheckBox("AI 自动审批（判定为通知后自动转待办，否则需手动批准）")
        lay.addWidget(self.auto_approve)
        ai_btn = QPushButton("打开 AI 调试 / 对话")
        ai_btn.setObjectName("secondary")
        ai_btn.clicked.connect(lambda: self.window.open_ai_debug())
        lay.addWidget(ai_btn)

    def _test_llm(self) -> None:
        """用当前表单里的配置造后端并发一条测试消息（不保存也能测）。"""
        import threading

        kind = "ollama" if self.rb_ollama.isChecked() else "openai"
        args = (kind,
                self.ollama_endpoint.text().strip(), self.ollama_model.text().strip(),
                self.openai_endpoint.text().strip(), self.openai_model.text().strip(),
                self.openai_key.text().strip())
        self.test_llm_btn.setEnabled(False)
        self.test_llm_result.setText("测试中…")

        def task():
            try:
                ok, msg = self.facade.test_llm(*args)
            except Exception as e:  # noqa: BLE001
                ok, msg = False, str(e)
            self._llm_test_queue.put((ok, msg))

        self.test_llm_queue_init()
        threading.Thread(target=task, daemon=True).start()

    def test_llm_queue_init(self) -> None:
        if not hasattr(self, "_llm_test_queue"):
            import queue
            self._llm_test_queue = queue.Queue()
            self._llm_test_timer = QTimer(self)
            self._llm_test_timer.timeout.connect(self._poll_llm_test)
            self._llm_test_timer.start(300)

    def _poll_llm_test(self) -> None:
        import queue
        try:
            ok, msg = self._llm_test_queue.get_nowait()
        except queue.Empty:
            return
        self.test_llm_btn.setEnabled(True)
        self.test_llm_result.setText(("连接成功：" if ok else "连接失败：") + msg)

    def _labeled(self, label, widget):
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        lb = QLabel(label)
        lb.setFixedWidth(110)
        h.addWidget(lb)
        h.addWidget(widget, 1)
        return w

    def _build_push(self):
        lay = self._box("推送渠道")
        self.wxpusher = QLineEdit()
        self.serverchan = QLineEdit()
        self.pushplus = QLineEdit()
        lay.addWidget(self._labeled("WxPusher token", self.wxpusher))
        lay.addWidget(self._labeled("Server 酱 key", self.serverchan))
        lay.addWidget(self._labeled("PushPlus token", self.pushplus))

        row = QHBoxLayout()
        row.addWidget(QLabel("免打扰 开始"))
        self.quiet_start = QLineEdit()
        self.quiet_start.setFixedWidth(60)
        row.addWidget(self.quiet_start)
        row.addWidget(QLabel("结束"))
        self.quiet_end = QLineEdit()
        self.quiet_end.setFixedWidth(60)
        row.addWidget(self.quiet_end)
        row.addStretch(1)
        test_btn = QPushButton("发送测试推送")
        test_btn.clicked.connect(self._test_push)
        row.addWidget(test_btn)
        lay.addLayout(row)
        self.push_result = QLabel("")
        self.push_result.setObjectName("muted")
        lay.addWidget(self.push_result)

    def _build_intervals(self):
        lay = self._box("采集节奏")
        row = QHBoxLayout()
        row.addWidget(QLabel("自动扫描间隔"))
        self.scan_interval = QSpinBox()
        self.scan_interval.setRange(5, 3600)
        self.scan_interval.setSuffix(" 秒")
        row.addWidget(self.scan_interval)
        row.addWidget(QLabel("重新解密间隔"))
        self.refresh_interval = QSpinBox()
        self.refresh_interval.setRange(5, 3600)
        self.refresh_interval.setSuffix(" 秒")
        row.addWidget(self.refresh_interval)
        row.addStretch(1)
        lay.addLayout(row)
        tip = QLabel("扫描间隔：多久检查一次新消息；重新解密间隔：多久从 QQ/微信 源库重新导出明文。"
                     "保存后立即生效，无需重启。")
        tip.setObjectName("muted")
        tip.setWordWrap(True)
        lay.addWidget(tip)

    def _load_intervals(self):
        iv = self.facade.intervals()
        self.scan_interval.setValue(iv["scan_interval"])
        self.refresh_interval.setValue(iv["refresh_interval"])

    def _build_notify(self):
        lay = self._box("提醒")
        self.pending_toast = QCheckBox("有新待审批时弹出系统通知（窗口在后台时）")
        lay.addWidget(self.pending_toast)

        row = QHBoxLayout()
        self.due_remind = QCheckBox("待办到期前弹窗提醒，提前")
        self.due_minutes = QSpinBox()
        self.due_minutes.setRange(5, 240)
        self.due_minutes.setSuffix(" 分钟")
        row.addWidget(self.due_remind)
        row.addWidget(self.due_minutes)
        row.addStretch(1)
        lay.addLayout(row)

    def _load_notify(self):
        cfg = self.facade.notify_config()
        self.pending_toast.setChecked(cfg["pending_toast"])
        self.due_remind.setChecked(cfg["due_remind"])
        self.due_minutes.setValue(cfg["due_minutes"])

    def _build_window(self):
        lay = self._box("窗口行为")
        self.always_top = QCheckBox("窗口置顶（always-on-top）")
        lay.addWidget(self.always_top)
        tip = QLabel("拖到窗口边角可缩放；双击标题栏最大化 / 还原。")
        tip.setObjectName("muted")
        tip.setWordWrap(True)
        lay.addWidget(tip)

    def _build_appearance(self):
        lay = self._box("外观（半透明便签）")
        bg_row = QHBoxLayout()
        bg_row.addWidget(QLabel("背景色"))
        self.bg_color_btn = QPushButton()
        self.bg_color_btn.clicked.connect(lambda: self._pick_color("bg"))
        bg_row.addWidget(self.bg_color_btn)
        bg_row.addStretch(1)
        lay.addLayout(bg_row)

        op_row = QHBoxLayout()
        op_row.addWidget(QLabel("透明度"))
        self.opacity_slider = QSlider(Qt.Horizontal)
        self.opacity_slider.setRange(15, 100)
        self.opacity_slider.valueChanged.connect(self._update_opacity_label)
        op_row.addWidget(self.opacity_slider, 1)
        self.opacity_label = QLabel("")
        self.opacity_label.setFixedWidth(40)
        op_row.addWidget(self.opacity_label)
        lay.addLayout(op_row)

        ac_row = QHBoxLayout()
        ac_row.addWidget(QLabel("主题色"))
        self.accent_btn = QPushButton()
        self.accent_btn.clicked.connect(lambda: self._pick_color("accent"))
        ac_row.addWidget(self.accent_btn)
        ac_row.addStretch(1)
        lay.addLayout(ac_row)

        fs_row = QHBoxLayout()
        fs_row.addWidget(QLabel("字号"))
        self.font_size = QSpinBox()
        self.font_size.setRange(10, 20)
        fs_row.addWidget(self.font_size)
        fs_row.addStretch(1)
        lay.addLayout(fs_row)

    def _update_opacity_label(self, v):
        self.opacity_label.setText(f"{v}%")

    def _pick_color(self, which):
        from PySide6.QtGui import QColor
        from PySide6.QtWidgets import QColorDialog
        cur = self._bg_color if which == "bg" else self._accent
        c = QColorDialog.getColor(QColor(cur), self, "选择颜色")
        if c.isValid():
            if which == "bg":
                self._bg_color = c.name()
                self._set_color_btn(self.bg_color_btn, self._bg_color)
            else:
                self._accent = c.name()
                self._set_color_btn(self.accent_btn, self._accent)

    def _set_color_btn(self, btn, color):
        from PySide6.QtGui import QColor
        c = QColor(color)
        lum = (c.red() * 299 + c.green() * 587 + c.blue() * 114) / 1000
        fg = "#333333" if lum > 150 else "#ffffff"
        btn.setText(color)
        btn.setStyleSheet(
            f"background:{color}; color:{fg}; border:none; border-radius:8px; padding:8px 16px;")

    def _load_appearance(self):
        a = self.facade.appearance()
        self._bg_color = a["bg_color"]
        self._accent = a["accent"]
        self._set_color_btn(self.bg_color_btn, self._bg_color)
        self._set_color_btn(self.accent_btn, self._accent)
        self.opacity_slider.setValue(int(a["opacity"] * 100))
        self.font_size.setValue(a["font_size"])

    def _build_calendar(self):
        lay = self._box("iPhone 日历订阅")
        self.cal_url = QLabel("")
        self.cal_url.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.cal_url.setWordWrap(True)
        lay.addWidget(self.cal_url)
        self.qr_label = QLabel()
        lay.addWidget(self.qr_label)

    # ---------------------------------------------------------------- 加载/保存

    def refresh(self):
        self._load_accounts()
        self._load_source_paths()
        self._load_monitor()
        self._load_ai()
        self._load_push()
        self._load_intervals()
        self._load_notify()
        self._load_window()
        self._load_appearance()
        self._load_calendar()

    def _load_accounts(self):
        reg = self.facade.accounts()
        known = {}
        for platform, combo in (("qq", self.qq_account), ("wechat", self.wx_account)):
            items = self.facade.known_accounts(platform)
            known[platform] = items
            active = (reg.get("active") or {}).get(platform)
            combo.blockSignals(True)
            combo.clear()
            combo.addItem("（未检测到）", None)
            for a in items:
                label = self.facade.account_label(a.get("key"))
                if not self.facade.account_present(a):
                    label += "（当前未登录）"
                combo.addItem(label, a.get("key"))
            idx = combo.findData(active)
            combo.setCurrentIndex(idx if idx >= 0 else 0)
            combo.blockSignals(False)
        qq = self.facade.account_label((reg.get("active") or {}).get("qq"))
        wx = self.facade.account_label((reg.get("active") or {}).get("wechat"))
        text = ("当前账号：" + qq + "  ·  " + wx +
                "（换号后按账号分别保存监听范围与待办，互不混淆）")
        if not known.get("wechat"):
            diag = self.facade.account_diagnosis("wechat")
            text += "\n未找到微信数据目录。请确认微信已登录，且「文档」目录下有 xwechat_files；详见 logs/wechat.log。"
            if diag:
                self.account_info.setToolTip("\n".join(diag[-12:]))
        else:
            self.account_info.setToolTip("")
        self.account_info.setText(text)

    def _refresh_account_data(self) -> None:
        """后台解密当前账号的 QQ / 微信库，过程与错误实时显示在下方日志里。"""
        import threading

        self.account_status.setText("正在解密当前账号…")
        self.account_refresh_btn.setEnabled(False)
        self._clear_peers()
        self.refresh_log.clear()

        def log(msg: str) -> None:
            self._refresh_queue.put(("log", msg))

        def task():
            try:
                result = self.facade.decrypt_current_account(log)
                err = result.get("error") or ""
            except Exception as e:  # noqa: BLE001
                err = f"{type(e).__name__}: {e}"
            self._refresh_queue.put(("done", err))

        threading.Thread(target=task, daemon=True).start()

    def _poll_refresh(self) -> None:
        """主线程定时器：收后台进度/结果（线程安全，队列传递）。"""
        import queue

        while True:
            try:
                kind, payload = self._refresh_queue.get_nowait()
            except queue.Empty:
                return
            if kind == "log":
                self.refresh_log.appendPlainText(payload)
                sb = self.refresh_log.verticalScrollBar()
                sb.setValue(sb.maximum())
                continue

            # done
            err = payload
            self.account_refresh_btn.setEnabled(True)
            if "key_missing" in err:
                err = err.replace(
                    "key_missing",
                    "密钥缺失（请先用该账号登录 QQ；程序需管理员权限）")
            if err:
                if "微信：" in err and "QQ：" not in err:
                    self.account_status.setText("QQ 已刷新；" + err)
                    self._load_monitor()
                else:
                    self.account_status.setText("解密失败：" + err)
                    self.refresh_log.appendPlainText("失败  " + err)
            else:
                self.account_status.setText("已刷新")
                self.refresh_log.appendPlainText("完成")
                self._load_accounts()
                self._load_monitor()

    def _on_account_changed(self, platform: str):
        combo = self.qq_account if platform == "qq" else self.wx_account
        key = combo.currentData()
        self.facade.set_active_account(platform, key)
        self.facade.migrate_peers()
        self._load_monitor()
        if hasattr(self.window, "refresh_data_views"):
            self.window.refresh_data_views()

    def _clear_peers(self) -> None:
        while self.peers_lay.count():
            it = self.peers_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        self.peer_checkboxes.clear()

    def _load_monitor(self):
        self._clear_peers()

        peers = self.facade.list_peers()
        selected = self.facade.monitor_peers()
        kw = (self.search_edit.text() or "").strip().lower()
        if not peers:
            hint = QLabel("当前账号还没有解密数据：点上方「解密当前账号」，"
                          "或等后台自动刷新（约 30 秒）后再进来。")
            hint.setObjectName("muted")
            hint.setWordWrap(True)
            self.peers_lay.addWidget(hint)
        groups = [
            ("QQ 群聊", [p for p in peers if p.get("source") != "wechat" and p["kind"] == "group"]),
            ("QQ 私聊", [p for p in peers if p.get("source") != "wechat" and p["kind"] == "c2c"]),
            ("微信 私聊", [p for p in peers if p.get("source") == "wechat" and p["kind"] == "c2c"]),
            ("微信 群聊", [p for p in peers if p.get("source") == "wechat" and p["kind"] == "group"]),
        ]
        for title, plist in groups:
            if not plist:
                continue
            sec = _FoldSection(title, len(plist))
            for p in plist:
                name = self._peer_display(p)
                # 搜索过滤：匹配显示名或 peer
                if kw and kw not in (name or "").lower() and kw not in p["peer"].lower():
                    continue
                tag = "微信" if p.get("source") == "wechat" else "QQ"
                kind = "群" if p["kind"] == "group" else "私聊"
                cb = QCheckBox(f"[{tag}·{kind}] {name}")
                cb.setChecked(p["peer"] in selected)
                cb.setProperty("peer", p["peer"])
                self.peer_checkboxes[p["peer"]] = cb
                sec.add(cb)
            self.peers_lay.addWidget(sec)

        st = self.facade.monitor_start_time()
        if st:
            self.has_start.setChecked(True)
            self.start_edit.setDateTime(QDateTime.fromSecsSinceEpoch(st))
        else:
            self.has_start.setChecked(False)

    def _peer_display(self, p):
        """显示名：有名字用名字；无名时群用群号、私聊用「好友」，隐藏原始 uid 乱码。"""
        name = (p.get("name") or "").strip()
        if name and not name.startswith("u_") and not name.startswith("wxid_"):
            return name
        raw = (p.get("peer") or "").replace("wx:", "", 1).replace("u_", "", 1)
        if p.get("kind") == "group":
            return "群 " + raw.split("@")[0]
        return "好友"

    def _load_ai(self):
        cfg = self.facade.llm_config()
        (self.rb_ollama if cfg["backend"] == "ollama" else self.rb_openai).setChecked(True)
        self.ollama_endpoint.setText(cfg["ollama_endpoint"] or "")
        self.ollama_model.setText(cfg["ollama_model"] or "")
        self.openai_endpoint.setText(cfg["openai_endpoint"] or "")
        self.openai_key.setText(cfg["openai_api_key"] or "")
        self.openai_model.setText(cfg["openai_model"] or "")
        self.auto_approve.setChecked(self.facade.auto_approve())

    def _load_push(self):
        p = self.facade.push_config()
        self.wxpusher.setText(p["wxpusher_token"] or "")
        self.serverchan.setText(p["serverchan_key"] or "")
        self.pushplus.setText(p["pushplus_token"] or "")
        self.quiet_start.setText(p["quiet_start"] or "")
        self.quiet_end.setText(p["quiet_end"] or "")

    def _load_window(self):
        w = self.facade.window_config()
        self.always_top.setChecked(w["always_on_top"])


    def _load_calendar(self):
        url = self.facade.subscription_url()
        self.cal_url.setText("订阅地址：" + url)
        try:
            img = qrcode.make(url)
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            pm = QPixmap()
            pm.loadFromData(buf.getvalue())
            self.qr_label.setPixmap(pm.scaledToWidth(180, Qt.SmoothTransformation))
        except Exception:
            self.qr_label.setText("二维码生成失败")

    def save(self):
        peers = [p for p, cb in self.peer_checkboxes.items() if cb.isChecked()]
        start_time = None
        if self.has_start.isChecked():
            start_time = int(self.start_edit.dateTime().toSecsSinceEpoch())

        llm = {
            "backend": "ollama" if self.rb_ollama.isChecked() else "openai",
            "ollama_endpoint": self.ollama_endpoint.text().strip(),
            "ollama_model": self.ollama_model.text().strip(),
            "openai_endpoint": self.openai_endpoint.text().strip(),
            "openai_api_key": self.openai_key.text().strip(),
            "openai_model": self.openai_model.text().strip(),
        }
        push = {
            "wxpusher_token": self.wxpusher.text().strip(),
            "serverchan_key": self.serverchan.text().strip(),
            "pushplus_token": self.pushplus.text().strip(),
            "quiet_start": self.quiet_start.text().strip(),
            "quiet_end": self.quiet_end.text().strip(),
        }
        window_cfg = {"always_on_top": self.always_top.isChecked()}
        appearance = {
            "bg_color": self._bg_color,
            "opacity": self.opacity_slider.value() / 100.0,
            "accent": self._accent,
            "font_size": self.font_size.value(),
        }
        # 存储位置跟着「保存全部设置」一起落盘（用户常常直接点底部保存）
        self.facade.set_source_paths(self.qq_path_edit.text(),
                                     self.wx_path_edit.text())
        self._persist_monitor(peers, start_time)
        self.facade.update_settings({
            "intervals": {
                "scan_interval": self.scan_interval.value(),
                "refresh_interval": self.refresh_interval.value(),
            },
            "notify": {
                "pending_toast": self.pending_toast.isChecked(),
                "due_remind": self.due_remind.isChecked(),
                "due_minutes": self.due_minutes.value(),
            },
            "auto_approve": self.auto_approve.isChecked(),
            "llm": llm,
            "push": push,
            "window": window_cfg,
            "appearance": appearance,
        })
        if hasattr(self.window, "reload_notify_settings"):
            self.window.reload_notify_settings()
        self.apply_all()
        # 重载账号与监听列表，让手动路径/勾选状态立即生效
        self._load_accounts()
        self._load_source_paths()
        self._load_monitor()

    # ---------------------------------------------------------------- 动作

    def _apply_window(self):
        self.apply_all()

    def _persist_monitor(self, peers, start_time) -> None:
        """按账号落盘：wx: 前缀归微信当前账号，其余归 QQ 当前账号。"""
        self.facade.save_monitor_peers(peers, start_time)

    def _save_monitor(self):
        """只保存监听范围（勾选的群/私聊 + 起始时间），不动其它设置、不清数据。

        必须按账号落盘（`_persist_monitor`）：只写全局 settings 的话，
        账号作用域读回来仍是空集，界面就会显示成「没勾上」。
        """
        peers = [p for p, cb in self.peer_checkboxes.items() if cb.isChecked()]
        start_time = None
        if self.has_start.isChecked():
            start_time = int(self.start_edit.dateTime().toSecsSinceEpoch())
        self._persist_monitor(peers, start_time)
        # 重载回显，让勾选状态与刚保存一致
        self._load_monitor()
        self.account_status.setText(f"已保存监听范围：{len(peers)} 项")

    def _dedupe_todos(self):
        """清理同账号 + 同标题 + 同截止的重复 AI 待办（保留最新）。"""
        from PySide6.QtWidgets import QMessageBox

        ans = QMessageBox.question(
            self, "清理重复待办",
            "将隐藏「同账号 + 同标题 + 同截止时间」的重复 AI 待办，只保留最新一条。\n"
            "手建待办不受影响。继续吗？")
        if ans != QMessageBox.Yes:
            return
        n = self.facade.dedupe_todos()
        self.account_status.setText(f"已清理 {n} 条重复待办")
        if hasattr(self.window, "refresh_data_views"):
            self.window.refresh_data_views()

    def _clear_data(self):
        self.facade.reset_collected()
        self.refresh()

    def _test_push(self):
        try:
            result = self.facade.test_push()
        except Exception as e:  # noqa: BLE001
            self.push_result.setText(f"推送失败：{e}")
            return
        names = [k for k, v in result.items() if v]
        self.push_result.setText(
            "已发送：" + (", ".join(names) if names else "（无渠道配置成功）"))