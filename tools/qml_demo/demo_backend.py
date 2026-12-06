"""步骤 1 最小 QML 验证用的桥接原型（不属于正式 gui/，验证完即弃）。

验证四件事：
1. ``@Slot`` 从 QML 可调用，参数/返回值正常；
2. ``QAbstractListModel`` + ``dataChanged`` 能驱动 ListView 增量刷新；
3. ``@Property(notify=...)`` 的绑定更新；
4. 后端只依赖 ``AppFacade`` 协议（这里用 FakeFacade，避免碰真实数据库）。

正式桥接层（步骤 2）会把这个文件里的模式搬进 ``gui/qml_bridge.py``，
并把 ``setContextProperty`` 换成 ``@QmlElement`` 类型注册。
"""

from __future__ import annotations

from PySide6.QtCore import (
    QAbstractListModel, QModelIndex, Property, QObject, Qt, Signal, Slot,
)
from PySide6.QtGui import QWindow


# --------------------------------------------------------------------- FakeFacade
class FakeFacade:
    """只读演示数据；不写库、不碰 core。

    故意实现和 AppFacade 同名同签名的少数方法，用来证明桥接层只认协议。
    """

    def __init__(self) -> None:
        self._tick = 0
        self._pending = [
            {"message_key": "m1", "group_name": "软工 2201", "sender": "张老师",
             "content": "这周五前把实验报告交到课程平台，逾期不再收",
             "title": "交编译原理实验报告", "note": "截止周五 18:00",
             "due_at": "2026-11-20T18:00:00", "category": "homework",
             "importance": "high", "analyzed_at": "2026-11-17 20:10:00"},
            {"message_key": "m2", "group_name": "毕业设计组", "sender": "李同学",
             "content": "下周三下午两点答辩，记得提前准备 PPT",
             "title": "准备小组答辩 PPT", "note": "讲第 3 节",
             "due_at": "2026-11-25T14:00:00", "category": "activity",
             "importance": "mid", "analyzed_at": "2026-11-17 19:40:00"},
        ]
        self._rows = [
            {"id": "t1", "title": "交编译原理实验报告",
             "note": "实验三：语法分析器", "source_text": "周五前交到课程平台",
             "source_group": "软工 2201", "source_sender": "张老师",
             "due_at": "2026-11-20T18:00:00", "done": 0, "pinned": 0,
             "category": "homework", "importance": "high", "account": "qq:10086"},
            {"id": "t2", "title": "准备小组答辩 PPT",
             "note": "讲第 3 节：本地解密流程", "source_text": "下周三下午答辩",
             "source_group": "毕业设计组", "source_sender": "李同学",
             "due_at": "2026-11-25T14:00:00", "done": 0, "pinned": 1,
             "category": "activity", "importance": "mid", "account": "qq:10086"},
            {"id": "t3", "title": "取回打印的实习证明",
             "note": "", "source_text": "打印店已到货",
             "source_group": "室友群", "source_sender": "王同学",
             "due_at": "", "done": 0, "pinned": 0,
             "category": "other", "importance": "low", "account": "wx:g1"},
            {"id": "t4", "title": "线上提交奖学金材料",
             "note": "成绩单 + 获奖证书扫描件", "source_text": "截止到月底",
             "source_group": "班群", "source_sender": "辅导员",
             "due_at": "2026-11-17T23:59:00", "done": 1, "pinned": 0,
             "category": "other", "importance": "high", "account": "qq:10086"},
        ]

    def list_todos(self, view="all", limit=500, offset=0):
        rows = list(self._rows)
        if view == "active":
            rows = [r for r in rows if not r["done"]]
        elif view == "done":
            rows = [r for r in rows if r["done"]]
        return rows[offset:offset + limit]

    def set_todo_done(self, todo_id, done):
        row = self._find(todo_id)
        if row is not None:
            row["done"] = 1 if done else 0
        return row

    def set_todo_pinned(self, todo_id, pinned):
        row = self._find(todo_id)
        if row is not None:
            row["pinned"] = 1 if pinned else 0
        return row

    def delete_todo(self, todo_id):
        self._rows = [r for r in self._rows if r["id"] != todo_id]

    def create_todo(self, data):
        self._tick += 1
        row = {"id": f"local-{self._tick}", "title": data.get("title", ""),
               "note": data.get("note", ""), "source_text": "",
               "source_group": "", "source_sender": "",
               "due_at": data.get("due_at", ""), "done": 0, "pinned": 0,
               "category": data.get("category", "other"),
               "importance": data.get("importance", "mid"), "account": "qq:10086"}
        self._rows.insert(0, row)
        return row

    def edit_todo(self, todo_id, data):
        row = self._find(todo_id)
        if row is not None:
            row.update(data)
        return row

    def active_account(self, platform):
        return "qq:10086" if platform == "qq" else "wx:g1"

    # 审批（演示数据）
    def pending_approvals(self, limit=200, include_low_relevance=False):
        return list(self._pending)[:limit]

    def pending_count(self):
        return len(self._pending)

    def approve(self, message_key, title=None):
        item = self._find_pending(message_key)
        if item is None:
            return {"ok": False, "error": "not_found"}
        self._pending = [p for p in self._pending if p["message_key"] != message_key]
        return {"ok": True, "todo_id": "demo"}

    def reject(self, message_key):
        self._pending = [p for p in self._pending if p["message_key"] != message_key]
        return {"ok": True}

    def _find_pending(self, message_key):
        for item in self._pending:
            if item["message_key"] == message_key:
                return item
        return None

    def subscription_url(self):
        return "http://127.0.0.1:8766/calendar.ics"

    # ---- AI 调试
    def ai_prompt(self):
        return ("你是本地聊天通知分析助手。会话 {group_name}，上下文：{context}。\n"
                "只要含任一具体事项，就输出 JSON 数组。")

    def default_prompt(self):
        return self.ai_prompt()

    def save_ai_prompt(self, text):
        self._saved_prompt = text

    def render_prompt(self, prompt, group_name, sender, content, when):
        return prompt.replace("{group_name}", group_name).replace("{context}", content)

    def analyze(self, prompt, content, group_name, sender, when, when_dt):
        items = [{"title": "演示分析结果", "note": "来自假数据", "category": "homework",
                  "importance": "mid", "due_at": "2026-11-25T18:00:00"}]
        return items, '{"demo": true}'

    def chat(self, prompt):
        return "这是演示模型的回复：" + prompt

    def llm_usage(self):
        # 演示用的假用量：真实后端从响应里取（Ollama 的 eval_count /
        # OpenAI 兼容接口的 usage），这里只是让截图能看到这行文字。
        return {"prompt_tokens": 1234, "completion_tokens": 456,
                "total_tokens": 1690, "calls": 1, "reported": True}

    # ---- 运行日志
    def runlog_seq(self):
        return getattr(self, "_log_seq", 3)

    def runlog_since(self, seq):
        new = getattr(self, "_log_new", [])
        return new, self.runlog_seq()

    def runlog_tail(self, n=300):
        if not hasattr(self, "_log_tail"):
            self._log_tail = [
                "2026-11-17 10:00:00 [INFO] 后台采集线程已启动",
                "2026-11-17 10:00:01 [INFO] 日历订阅服务已启动",
                "2026-11-17 10:01:00 [WARN] 暂无新的微信消息",
                "2026-11-17 10:02:00 [ERROR] 演示：解密失败（假数据）",
                "2026-11-17 10:03:00 [INFO] 扫描完成",
            ]
        return list(self._log_tail)[-n:]

    # ---- 设置页（演示用内存值）
    def _settings_defaults(self):
        if not hasattr(self, "_settings_data"):
            self._settings_data = {
                "appearance": {"bg_color": "#f6f7fb", "opacity": 0.97,
                               "accent": "#4f6ef7", "font_size": 13},
                "notify": {"pending_toast": True, "due_remind": True,
                           "due_minutes": 30},
                "intervals": {"scan_interval": 60, "refresh_interval": 600},
                "llm": {"backend": "ollama", "ollama_endpoint": "http://127.0.0.1:11434",
                        "ollama_model": "qwen2.5:7b", "openai_endpoint": "",
                        "openai_api_key": "", "openai_model": ""},
                "push": {"wxpusher_token": "", "serverchan_key": "",
                         "pushplus_token": "", "quiet_start": "23:00",
                         "quiet_end": "07:00"},
                "window": {"always_on_top": False},
            }
        return self._settings_data

    def update_settings(self, partial):
        data = self._settings_defaults()
        for key, value in (partial or {}).items():
            if isinstance(value, dict):
                data.setdefault(key, {}).update(value)
            else:
                data[key] = value
        return data

    def source_paths(self):
        return {"qq": "", "wechat": "", "qq_env": "", "wechat_env": ""}

    def resolved_source_paths(self):
        return {"qq": [r"E:\Tencent Files\123456\nt_qq\nt_db\nt_msg.db"],
                "wechat": [r"D:\xwechat_files\wxid_demo"]}

    def set_source_paths(self, qq="", wechat=""):
        return {"qq": [qq] if qq else [], "wechat": [wechat] if wechat else [],
                "qq_ok": bool(qq), "wechat_ok": bool(wechat)}

    def account_options_source(self):
        return []

    def known_accounts(self, platform=None):
        rows = [{"key": "qq:10086", "present": True},
                {"key": "qq:20000", "present": False}] if platform == "qq" else \
               [{"key": "wx:g1", "present": True}]
        return rows

    def account_label(self, key):
        return {"qq:10086": "QQ 10086", "qq:20000": "QQ 20000（当前未登录）",
                "wx:g1": "微信 wxid_demo"}.get(key, key or "未检测到")

    def account_present(self, account):
        return bool(account.get("present"))

    def account_diagnosis(self, platform="wechat"):
        return []

    def monitor_start_time(self):
        return None

    def save_monitor_peers(self, peers, start_time=None):
        self._monitored = set(peers)

    def monitor_peers(self):
        return getattr(self, "_monitored", set())

    def list_peers(self):
        return [
            {"peer": "10086", "kind": "group", "name": "软工 2201", "source": "qq"},
            {"peer": "223344", "kind": "c2c", "name": "李同学", "source": "qq"},
            {"peer": "g1", "kind": "group", "name": "毕业设计组", "source": "wechat"},
        ]

    def set_active_account(self, platform, key):
        self.active = dict(getattr(self, "active", {}))

    def reset_collected(self):
        return {"removed": 0}

    def dedupe_todos(self):
        return 0

    def test_llm(self, *args):
        return True, "演示：连接正常（假数据）"

    def test_push(self):
        return {"ok": True, "channels": "demo"}

    def auto_approve(self):
        return False

    def appearance(self):
        return dict(self._settings_defaults()["appearance"])

    def notify_config(self):
        return dict(self._settings_defaults()["notify"])

    def intervals(self):
        return dict(self._settings_defaults()["intervals"])

    def llm_config(self):
        return dict(self._settings_defaults()["llm"])

    def push_config(self):
        return dict(self._settings_defaults()["push"])

    def window_config(self):
        return dict(self._settings_defaults()["window"])

    def refresh_registry(self):
        return {"active": {}, "known": []}

    def default_prompt(self):
        return "默认提示词 {group_name} {context}"

    # 演示 dataChanged：每次刷新让一条标题变化，观察 QML 增量更新。
    def demo_tick(self):
        self._tick += 1
        if self._rows:
            self._rows[0]["title"] = f"交编译原理实验报告（刷新 {self._tick}）"
        return self._tick

    def _find(self, todo_id):
        for row in self._rows:
            if row["id"] == todo_id:
                return row
        return None


# --------------------------------------------------------------------- Model
class TodosModel(QAbstractListModel):
    """QML 列表模型：roleNames 提供 QML 可读字段。"""

    IdRole = Qt.UserRole + 1
    TitleRole = Qt.UserRole + 2
    NoteRole = Qt.UserRole + 3
    SourceTextRole = Qt.UserRole + 4
    SourceGroupRole = Qt.UserRole + 5
    SourceSenderRole = Qt.UserRole + 6
    DueRole = Qt.UserRole + 7
    DoneRole = Qt.UserRole + 8
    PinnedRole = Qt.UserRole + 9
    ExpandedRole = Qt.UserRole + 10
    CategoryRole = Qt.UserRole + 11
    ImportanceRole = Qt.UserRole + 12

    _ROLES = {
        IdRole: b"todoId",
        TitleRole: b"title",
        NoteRole: b"note",
        SourceTextRole: b"sourceText",
        SourceGroupRole: b"sourceGroup",
        SourceSenderRole: b"sourceSender",
        DueRole: b"dueText",
        DoneRole: b"done",
        PinnedRole: b"pinned",
        ExpandedRole: b"expanded",
        CategoryRole: b"category",
        ImportanceRole: b"importance",
    }

    # UI 状态（展开/详情）不来自 facade；正式桥接层同样在 model 内维护。
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._rows: list[dict] = []
        self._expanded: set[str] = set()

    # ---- QAbstractListModel 三件套
    def rowCount(self, parent=QModelIndex()):  # noqa: N802
        return 0 if parent.isValid() else len(self._rows)

    def roleNames(self):  # noqa: N802
        return dict(self._ROLES)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self._rows)):
            return None
        row = self._rows[index.row()]
        if role == self.IdRole:
            return row.get("id", "")
        if role == self.TitleRole:
            return row.get("title", "")
        if role == self.NoteRole:
            return row.get("note", "")
        if role == self.SourceTextRole:
            return row.get("source_text", "")
        if role == self.SourceGroupRole:
            return row.get("source_group", "")
        if role == self.SourceSenderRole:
            return row.get("source_sender", "")
        if role == self.DueRole:
            return _fmt_due(row.get("due_at", ""))
        if role == self.DoneRole:
            return bool(row.get("done"))
        if role == self.PinnedRole:
            return bool(row.get("pinned"))
        if role == self.ExpandedRole:
            return row.get("id") in self._expanded
        if role == self.CategoryRole:
            return row.get("category", "other")
        if role == self.ImportanceRole:
            return row.get("importance", "mid")
        return None

    # ---- 增量刷新
    def set_rows(self, rows: list[dict]) -> None:
        """结构不变时用 dataChanged 增量刷新；结构变化才 reset。

        真实桥接层还要处理 beginInsertRows/beginRemoveRows；这里先证明
        dataChanged 生效（刷新按钮只改标题，不重置模型/滚动位置）。
        """
        old = self._rows
        same_ids = (len(old) == len(rows)
                    and all(a.get("id") == b.get("id")
                            for a, b in zip(old, rows)))
        self._rows = [dict(r) for r in rows]
        if same_ids:
            if self._rows:
                self.dataChanged.emit(
                    self.index(0, 0), self.index(len(self._rows) - 1, 0),
                    list(self._ROLES.keys()))
            return
        self.beginResetModel()
        self.endResetModel()

    def set_done(self, row_index: int, done: bool) -> None:
        if 0 <= row_index < len(self._rows):
            self._rows[row_index]["done"] = 1 if done else 0
            idx = self.index(row_index, 0)
            self.dataChanged.emit(idx, idx, [self.DoneRole])

    def set_pinned(self, row_index: int, pinned: bool) -> None:
        if 0 <= row_index < len(self._rows):
            self._rows[row_index]["pinned"] = 1 if pinned else 0
            idx = self.index(row_index, 0)
            self.dataChanged.emit(idx, idx, [self.PinnedRole])

    def toggle_expanded(self, row_index: int) -> None:
        if not (0 <= row_index < len(self._rows)):
            return
        todo_id = self._rows[row_index].get("id", "")
        if todo_id in self._expanded:
            self._expanded.discard(todo_id)
        else:
            self._expanded.add(todo_id)
        idx = self.index(row_index, 0)
        self.dataChanged.emit(idx, idx, [self.ExpandedRole])

    def remove_at(self, row_index: int) -> None:
        if not (0 <= row_index < len(self._rows)):
            return
        self.beginRemoveRows(QModelIndex(), row_index, row_index)
        self._rows.pop(row_index)
        self.endRemoveRows()

    def id_at(self, row_index: int) -> str:
        if 0 <= row_index < len(self._rows):
            return self._rows[row_index].get("id", "")
        return ""


def _fmt_due(due_at: str) -> str:
    """演示用的极简截止显示；正式 GUI 复用 gui/fmt.fmt_due。"""
    if not due_at:
        return ""
    s = str(due_at)
    if len(s) >= 16:
        return s[5:16].replace("T", " ")
    return s


# --------------------------------------------------------------------- Backend
class DemoBackend(QObject):
    """QML 唯一入口：所有业务调用经 facade。"""

    lastActionChanged = Signal()
    toast = Signal(str)
    alwaysOnTopChanged = Signal()

    def __init__(self, facade, model: TodosModel, parent=None) -> None:
        super().__init__(parent)
        self._facade = facade
        self._model = model
        self._view = None
        self._view_name = "active"
        self._search = ""
        self._last_action = "就绪"
        self._always_on_top = False

    def attach_view(self, view) -> None:
        self._view = view

    # ---- 只读 Property：QML 绑定会自动跟随 notify
    def _get_last_action(self) -> str:
        return self._last_action

    def _set_last_action(self, text: str) -> None:
        if text != self._last_action:
            self._last_action = text
            self.lastActionChanged.emit()

    lastAction = Property(str, _get_last_action, _set_last_action,
                          notify=lastActionChanged)

    def _get_always_on_top(self) -> bool:
        return self._always_on_top

    def _set_always_on_top(self, on: bool) -> None:
        on = bool(on)
        if on == self._always_on_top:
            return
        self._always_on_top = on
        if self._view is not None:
            was_visible = self._view.isVisible()
            self._view.hide()
            self._view.setFlag(Qt.WindowStaysOnTopHint, on)
            if was_visible:
                self._view.show()
        self.alwaysOnTopChanged.emit()

    alwaysOnTop = Property(bool, _get_always_on_top, _set_always_on_top,
                           notify=alwaysOnTopChanged)

    @Property(str, constant=True)
    def subscriptionUrl(self) -> str:  # noqa: N802
        return self._facade.subscription_url()

    @Property(int, constant=True)
    def pendingCount(self) -> int:  # noqa: N802
        return self._facade.pending_count()

    # ---- 待办操作（全部 @Slot）
    @Slot(str, str)
    def applyFilter(self, view: str, search: str) -> None:  # noqa: N802
        self._view_name = view if view in ("active", "done", "all") else "all"
        self._search = (search or "").strip()
        self._reload()
        label = {"active": "进行中", "done": "已完成", "all": "全部"}[self._view_name]
        self._set_last_action(
            f"筛选：{label}" + (f" · 搜索「{self._search}」" if self._search else ""))

    @Slot(str)
    def setViewName(self, view: str) -> None:  # noqa: N802
        self.applyFilter(view, self._search)

    @Slot(str)
    def setSearch(self, text: str) -> None:  # noqa: N802
        self.applyFilter(self._view_name, text)

    @Slot()
    def refresh(self) -> None:  # noqa: N802
        tick = self._facade.demo_tick()
        self._reload()
        self._set_last_action(f"已刷新（第 {tick} 次，dataChanged 增量更新）")

    @Slot(str, result=bool)
    def addTodo(self, title: str) -> bool:  # noqa: N802
        title = (title or "").strip()
        if not title:
            self._set_last_action("标题为空，未添加")
            return False
        self._facade.create_todo({"title": title})
        self._reload()
        self._set_last_action(f"已添加：{title}")
        self.toast.emit(f"已添加「{title}」")
        return True

    @Slot(int, bool)
    def setDone(self, row: int, done: bool) -> None:  # noqa: N802
        todo_id = self._model.id_at(row)
        if not todo_id:
            return
        self._facade.set_todo_done(todo_id, done)
        self._model.set_done(row, done)
        self._set_last_action(f"{'已完成' if done else '重新打开'}：{todo_id}")
        # 进行中视图下完成后应移出列表；放到下一个事件循环避免在委托回调里
        # 直接回收当前委托。
        if self._view_name != "all":
            from PySide6.QtCore import QTimer
            QTimer.singleShot(0, self._reload)

    @Slot(int)
    def togglePin(self, row: int) -> None:  # noqa: N802
        todo_id = self._model.id_at(row)
        if not todo_id:
            return
        row_data = self._model._rows[row] if 0 <= row < len(self._model._rows) else {}
        pinned = not bool(row_data.get("pinned"))
        self._facade.set_todo_pinned(todo_id, pinned)
        self._model.set_pinned(row, pinned)
        self._set_last_action(f"{'置顶' if pinned else '取消置顶'}：{todo_id}")

    @Slot(int)
    def toggleDetail(self, row: int) -> None:  # noqa: N802
        self._model.toggle_expanded(row)

    @Slot(int)
    def deleteTodo(self, row: int) -> None:  # noqa: N802
        todo_id = self._model.id_at(row)
        if not todo_id:
            return
        self._facade.delete_todo(todo_id)
        self._model.remove_at(row)
        self._set_last_action(f"已删除：{todo_id}")
        self.toast.emit("已删除")

    # ---- 窗口控制（步骤 5 会正式迁进窗口壳）
    @Slot()
    def startMove(self) -> None:  # noqa: N802
        if self._view is not None and hasattr(self._view, "startSystemMove"):
            # 原生拖动：让系统处理吸附/平铺，不在 Move 事件里改几何（防重入）
            self._view.startSystemMove()

    @Slot()
    def toggleMaximized(self) -> None:  # noqa: N802
        if self._view is None:
            return
        if self._view.visibility() == QWindow.Maximized:
            self._view.showNormal()
        else:
            self._view.showMaximized()
        self._set_last_action(
            "已最大化" if self._view.visibility() == QWindow.Maximized else "已还原")

    @Slot()
    def minimize(self) -> None:  # noqa: N802
        if self._view is not None:
            self._view.showMinimized()

    @Slot()
    def closeWindow(self) -> None:  # noqa: N802
        if self._view is not None:
            self._view.close()

    # ---- 内部
    def _reload(self) -> None:
        todos = self._facade.list_todos(view=self._view_name, limit=500)
        if self._search:
            kw = self._search.lower()
            todos = [t for t in todos if kw in " ".join(
                str(t.get(k) or "") for k in
                ("title", "note", "source_text", "source_group", "source_sender")
            ).lower()]
        self._model.set_rows(todos)
