"""QML 桥接层：QML 访问业务的唯一入口（只依赖 ``facade.AppFacade``）。

为什么要单独一层：
- QML 不能直接调 Python 业务模块；``QAbstractListModel`` / ``@Slot`` / ``@Property``
  必须由 Python 侧承载，这一层就是「协议 → QML 类型」的翻译。
- 与 ``gui/views/*.py``（Widgets）并列，两者都只认 ``AppFacade``；结构性测试
  （``tests/test_facade.py``）扫描 ``gui/`` 全部 ``.py``，本文件因此不得 import
  ``store_sync`` / ``approval`` / ``settings`` / ``accounts`` / ``runlog`` / ``core``
  / ``llm`` / ``push`` / ``worker`` / ``config`` 等业务模块。

设计约定（步骤 1 验证过的结论）：
1. 从 QML 调用的方法一律 ``@Slot``，带确切类型，否则反射调用慢 20–50%。
2. ``@Property`` 必须配 ``notify``，值变了 emit，否则 QML 绑定不刷新。
3. Model 的 ``data()`` 直接产出「可直接显示」的字符串（如已格式化的截止时间），
   QML 里不写日期/分类映射逻辑 —— 那些映射复用 ``gui/fmt.py``。
4. UI 局部状态（展开/详情、监听勾选）不来自 facade，由 model 自己维护并 emit。
5. 列表刷新：结构未变走 ``dataChanged``（滚动位置不丢）；结构变了才 reset。
   增删行走 ``beginInsertRows`` / ``beginRemoveRows``。
6. 阻塞调用（解密、AI、扫描）不进 QML 线程 —— 统一走 :meth:`Backend.run_task`。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Callable

from PySide6.QtCore import (
    QAbstractListModel, QModelIndex, Property, QObject, QRunnable, QThreadPool,
    Qt, Signal, Slot,
)
from PySide6.QtQml import QmlElement

from localdigest.gui import fmt

# QML 侧：import LocalDigest 1.0
QML_IMPORT_NAME = "LocalDigest"
QML_IMPORT_MAJOR_VERSION = 1

# 11 套品牌主题。与 settings.THEME_KEYS / DesignTokens.qml.themes 保持一致。
# 前四套为原有主题，后七套取自「小安鱼篓 AnBasket · 主题色库 v1.1」（综合.html）。
# 注意：本层按架构约定不得 import settings 业务模块，故在此重复一份元信息；
# 主题 key 从 facade.appearance()["theme"] 读取（那里已做白名单校验）。
# accent / bg_color 用于 Main.qml 的 applyTheme()——Theme 单例属性被赋值后会
# 断开 palette 绑定，所以切主题时必须连同这两个值一起重算并重新赋值。
# dark=True 的主题（墨夜）走深色色板，Main.qml 会同步设置 Theme.isDark。
_THEMES: dict[str, dict[str, str]] = {
    # 默认主题晴湖蓝放在首位：themeList() 按此顺序生成设置页卡片。
    "blue":     {"label": "晴湖蓝", "accent": "#3A5D88", "bg": "#ffffff",
                 "logo": "logo_blue.png", "ico": "app_blue.ico", "tray": "tray_blue.png"},
    "bamboo":   {"label": "暖竹青", "accent": "#2F6F63", "bg": "#ffffff",
                 "logo": "logo.png", "ico": "app.ico", "tray": "tray.png"},
    "pink":     {"label": "桃夭粉", "accent": "#A34C66", "bg": "#ffffff",
                 "logo": "logo_pink.png", "ico": "app_pink.ico", "tray": "tray_pink.png"},
    "ink":      {"label": "黑白墨", "accent": "#1C1A17", "bg": "#ffffff",
                 "logo": "logo_ink.png", "ico": "app_ink.ico", "tray": "tray_ink.png"},
    "dusk":     {"label": "霜霭紫", "accent": "#544B8B", "bg": "#ffffff",
                 "logo": "logo_dusk.png", "ico": "app_dusk.ico", "tray": "tray_dusk.png"},
    "sakura":   {"label": "樱序粉", "accent": "#A81F57", "bg": "#fff9fb",
                 "logo": "logo_sakura.png", "ico": "app_sakura.ico", "tray": "tray_sakura.png"},
    "camel":    {"label": "沙丘棕", "accent": "#8B5E38", "bg": "#ffffff",
                 "logo": "logo_camel.png", "ico": "app_camel.ico", "tray": "tray_camel.png"},
    "tide":     {"label": "潮汐青", "accent": "#22707F", "bg": "#ffffff",
                 "logo": "logo_tide.png", "ico": "app_tide.ico", "tray": "tray_tide.png"},
    "terra":    {"label": "暮橘陶", "accent": "#A44C2F", "bg": "#ffffff",
                 "logo": "logo_terra.png", "ico": "app_terra.ico", "tray": "tray_terra.png"},
    "celadon":  {"label": "青瓷蓝", "accent": "#3B5A69", "bg": "#ffffff",
                 "logo": "logo_celadon.png", "ico": "app_celadon.ico", "tray": "tray_celadon.png"},
    "midnight": {"label": "墨夜深", "accent": "#4FBFAE", "bg": "#152229", "dark": "1",
                 "logo": "logo_midnight.png", "ico": "app_midnight.ico",
                 "tray": "tray_midnight.png"},
}
DEFAULT_THEME = "blue"


# --------------------------------------------------------------------------- 线程


class _TaskSignals(QObject):
    finished = Signal(object)   # 正常返回：{"ok": True, "value": ...}
    failed = Signal(str)


class _Task(QRunnable):
    """把可能阻塞的 facade 调用丢到 QThreadPool，结果用 Signal 回主线程。"""

    def __init__(self, fn: Callable[[], object], signals: _TaskSignals) -> None:
        super().__init__()
        self._fn = fn
        self._signals = signals
        self.setAutoDelete(True)

    def run(self) -> None:  # noqa: D401 —— QRunnable 接口
        try:
            value = self._fn()
        except Exception as e:  # noqa: BLE001 —— 任何业务异常都要回报给界面
            self._signals.failed.emit(f"{type(e).__name__}: {e}")
            return
        self._signals.finished.emit({"ok": True, "value": value})


# --------------------------------------------------------------------------- 待办


def build_todo_record(todo: dict) -> dict:
    """把 facade 的待办 dict 转成 model 内部记录（含展示用字符串）。"""
    return {
        "id": str(todo.get("id") or ""),
        "title": str(todo.get("title") or ""),
        "note": str(todo.get("note") or ""),
        "source_text": str(todo.get("source_text") or ""),
        "source_group": str(todo.get("source_group") or ""),
        "source_sender": str(todo.get("source_sender") or ""),
        "due_at": str(todo.get("due_at") or ""),
        "due_text": fmt.fmt_due(todo.get("due_at")),
        "meta_text": fmt.todo_meta(todo),
        "done": bool(todo.get("done")),
        "pinned": bool(todo.get("pinned")),
        "category": str(todo.get("category") or "other"),
        "category_text": fmt.CATEGORY_NAMES.get(
            str(todo.get("category") or "other"), "其他"),
        "importance": str(todo.get("importance") or "mid"),
        "importance_text": fmt.IMPORTANCE_NAMES.get(
            str(todo.get("importance") or "mid"), "中"),
        "account": str(todo.get("account") or ""),
        # 阶段一溯源：时间原文 + 低置信标记（<0.7 视为需人工核对）
        "time_expr": str(todo.get("time_expr") or ""),
        "time_hint": str(todo.get("time_reason") or ""),
        "need_review": _need_review(todo),
        # 日历专用：当天按时刻分组时，组内第一条带「HH:MM」分割线文案。
        "time_divider": str(todo.get("time_divider") or ""),
    }


def _need_review(todo: dict) -> bool:
    """时间置信度低（规则未解析 / 规则与模型冲突）→ 需在 UI 标「需核对」。

    没有 time_confidence 的用户手动待办不标记；只有 AI 生成且确实低置信的才标。
    """
    conf = todo.get("time_confidence")
    if conf is None:
        return False
    try:
        return float(conf) < 0.7
    except (TypeError, ValueError):
        return False


_WEEKDAYS = "一二三四五六日"


def _now_when() -> str:
    from datetime import datetime

    dt = datetime.now()
    return dt.strftime("%Y-%m-%d %H:%M") + " 周" + _WEEKDAYS[dt.weekday()]


def _parse_when_dt(text: str):
    from datetime import datetime

    raw = str(text or "").strip()
    if " 周" in raw:
        raw = raw.split(" 周", 1)[0]
    try:
        return datetime.fromisoformat(raw.replace(" ", "T"))
    except ValueError:
        return datetime.now()


def render_analysis_text(items: list[dict], raw: str) -> str:
    """把分析结果渲染成可直接显示的文本（QML 不做分类/日期映射）。"""
    lines: list[str] = []
    if not items:
        lines.append("【非通知】未识别出需要行动的内容")
    else:
        lines.append(f"【通知】共拆分出 {len(items)} 条")
    for i, item in enumerate(items, 1):
        lines.append("")
        lines.append(f"{i}. {item.get('title') or '（无标题）'}")
        cat = fmt.CATEGORY_NAMES.get(str(item.get("category") or ""),
                                     str(item.get("category") or ""))
        if cat:
            lines.append("   分类：" + cat)
        if item.get("importance"):
            lines.append("   重要度：" + fmt.IMPORTANCE_NAMES.get(
                str(item["importance"]), str(item["importance"])))
        lines.append("   截止：" + (fmt.fmt_due(item.get("due_at")) or "无"))
        if item.get("note"):
            lines.append("   要点：" + str(item["note"]))
    lines.append("")
    lines.append("原始输出：")
    lines.append(str(raw).strip())
    return "\n".join(lines)


def _parse_due_text(text: str) -> str | None:
    """把界面输入的截止时间解析为 ``YYYY-MM-DDTHH:mm:ss``；非法返回 None。"""
    from datetime import date, datetime

    raw = text.strip().replace("/", "-")
    if len(raw) == 10:
        try:
            d = date.fromisoformat(raw)
        except ValueError:
            return None
        return f"{d.isoformat()}T09:00:00"
    if "T" not in raw:
        raw = raw.replace(" ", "T", 1)
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return dt.replace(microsecond=0).isoformat()


def todo_sort_key(record: dict) -> tuple:
    """置顶 → 未完成 → 有截止时间 → 时间升序；无截止时间排最后。"""
    return (
        0 if record.get("pinned") else 1,
        0 if not record.get("done") else 1,
        0 if record.get("due_at") else 1,
        str(record.get("due_at") or ""),
    )


def todo_group_rank(record: dict) -> tuple[int, str]:
    """展示分组：给出排序序号与标题。只依赖 due_at/done，不改业务数据。

    组内顺序仍由 todo_sort_key 决定；这里只负责把相近截止时间的任务聚到一起，
    供 ListView 的 section 使用，避免出现「今天/逾期/今天」反复跳组。
    """
    from datetime import date as _date
    from datetime import datetime as _datetime

    if record.get("done"):
        return (5, "已完成")
    due = str(record.get("due_at") or "")
    if not due:
        return (4, "无截止日期")
    now = _datetime.now()
    try:
        # 按完整时刻比较：今天但已过截止时刻（如 14:09）也归入「逾期」。
        dt = _datetime.fromisoformat(due.replace(" ", "T", 1))
    except (ValueError, TypeError):
        try:
            d = _date.fromisoformat(due[:10])
            dt = _datetime(d.year, d.month, d.day, 23, 59)
        except (ValueError, TypeError):
            return (4, "无截止日期")
    delta = (dt.date() - now.date()).days
    # 展示顺序按用户习惯：今天 → 逾期 → 本周 → 以后 → 无日期 → 已完成。
    # 逾期虽然更紧急，但排在今天之后，便于先处理当天任务再回头补旧账。
    # 今天但已过截止时刻同样算逾期（保留此前的完整时刻判断），
    # 只是展示分组排到「今天」之后；TaskItem 上的逾期红标不受影响。
    if dt < now:
        return (1, "逾期")
    if delta == 0:
        return (0, "今天")
    if delta <= 7:
        return (2, "本周")
    return (3, "以后")


def todo_signature(records: list[dict]) -> tuple:
    """增量刷新判定：只比会驱动 QML 重建的字段，不比 UI 局部状态（expanded）。"""
    keys = ("id", "title", "note", "source_text", "source_group", "source_sender",
            "due_text", "done", "pinned", "category", "importance",
            "time_expr", "time_hint", "need_review")
    return tuple(tuple(r.get(k) for k in keys) for r in records)


@QmlElement
class TodosModel(QAbstractListModel):
    """待办列表模型。``expanded`` 是 UI 局部状态，不由 facade 提供。"""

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
    MetaRole = Qt.UserRole + 13
    CategoryTextRole = Qt.UserRole + 14
    ImportanceTextRole = Qt.UserRole + 15
    GroupLabelRole = Qt.UserRole + 16  # 纯展示分组（逾期/今天/本周/以后/无日期/已完成）
    TimeExprRole = Qt.UserRole + 17    # 阶段一溯源：识别到的时间原文串
    TimeHintRole = Qt.UserRole + 18    # 阶段一溯源：解析依据/需核对原因
    NeedReviewRole = Qt.UserRole + 19  # 阶段一溯源：低置信需人工核对
    TimeDividerRole = Qt.UserRole + 20  # 日历当天按时刻分组的分割线文案（HH:MM）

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
        MetaRole: b"metaText",
        CategoryTextRole: b"categoryText",
        ImportanceTextRole: b"importanceText",
        GroupLabelRole: b"groupLabel",
        TimeExprRole: b"timeExpr",
        TimeHintRole: b"timeHint",
        NeedReviewRole: b"needReview",
        TimeDividerRole: b"timeDivider",
    }

    #: 单行刷新时只 emit 相关 role（勾选/置顶）
    DONE_ROLES = (DoneRole,)
    PIN_ROLES = (PinnedRole,)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._rows: list[dict] = []
        self._expanded: set[str] = set()

    # ---------------------------------------------------------- 三件套
    def rowCount(self, parent=QModelIndex()):  # noqa: N802
        return 0 if parent.isValid() else len(self._rows)

    def roleNames(self):  # noqa: N802
        return dict(self._ROLES)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self._rows)):
            return None
        row = self._rows[index.row()]
        if role == self.IdRole:
            return row["id"]
        if role == self.TitleRole:
            return row["title"]
        if role == self.NoteRole:
            return row["note"]
        if role == self.SourceTextRole:
            return row["source_text"]
        if role == self.SourceGroupRole:
            return row["source_group"]
        if role == self.SourceSenderRole:
            return row["source_sender"]
        if role == self.DueRole:
            return row["due_text"]
        if role == self.DoneRole:
            return row["done"]
        if role == self.PinnedRole:
            return row["pinned"]
        if role == self.ExpandedRole:
            return row["id"] in self._expanded
        if role == self.CategoryRole:
            return row["category"]
        if role == self.ImportanceRole:
            return row["importance"]
        if role == self.MetaRole:
            return row["meta_text"]
        if role == self.CategoryTextRole:
            return row["category_text"]
        if role == self.ImportanceTextRole:
            return row["importance_text"]
        if role == self.GroupLabelRole:
            return todo_group_rank(row)[1]
        if role == self.TimeExprRole:
            return row.get("time_expr", "")
        if role == self.TimeHintRole:
            return row.get("time_hint", "")
        if role == self.NeedReviewRole:
            return row.get("need_review", False)
        if role == self.TimeDividerRole:
            return row.get("time_divider", "")
        return None

    # ---------------------------------------------------------- 刷新
    def set_rows(self, todos: list[dict]) -> bool:
        """用新的 facade 结果替换列表。返回是否发生了实际变化。

        结构不变 → 只 ``dataChanged``（不 reset，滚动位置/展开状态都保留）；
        结构变化 → ``beginResetModel``（换筛选/搜索导致集合变化时才走）。
        """
        records = [build_todo_record(t) for t in todos]
        if todo_signature(records) == todo_signature(self._rows):
            return False
        if not self._rows:
            # 首次加载：小列表逐行 insert，让 ListView 的 add Transition 播出入场
            # 动画；大列表一次 reset，避免几百个 insert 信号拖慢首帧。
            if len(records) <= 80:
                for i, rec in enumerate(records):
                    self.beginInsertRows(QModelIndex(), i, i)
                    self._rows.insert(i, rec)
                    self.endInsertRows()
                return True
            self.beginResetModel()
            self._rows = records
            self.endResetModel()
            return True

        new_ids = {r["id"] for r in records}
        # 已不存在的行：倒序移除（索引不互相干扰）
        for i in reversed(range(len(self._rows))):
            if self._rows[i]["id"] not in new_ids:
                self.beginRemoveRows(QModelIndex(), i, i)
                self._rows.pop(i)
                self.endRemoveRows()
        # 新增行：按目标顺序在正确位置插入（先于 reorder，保证后续位置正确）
        present = {r["id"] for r in self._rows}
        for i, rec in enumerate(records):
            if rec["id"] not in present:
                self.beginInsertRows(QModelIndex(), i, i)
                self._rows.insert(i, rec)
                self.endInsertRows()
                present.add(rec["id"])
        # 顺序变化（置顶/截止时间改变）：用 moveRows，委托不重建，
        # ListView 的 displaced Transition 才能播出来。
        for i, rec in enumerate(records):
            if self._rows[i]["id"] == rec["id"]:
                continue
            j = next(k for k in range(i + 1, len(self._rows))
                     if self._rows[k]["id"] == rec["id"])
            self.beginMoveRows(QModelIndex(), j, j, QModelIndex(), i)
            row = self._rows.pop(j)
            self._rows.insert(i, row)
            self.endMoveRows()
        # 内容更新
        for i, rec in enumerate(records):
            self._rows[i] = rec
        self._expanded &= new_ids
        self.dataChanged.emit(self.index(0, 0),
                              self.index(len(records) - 1, 0),
                              list(self._ROLES.keys()))
        return True

    def insert_row(self, todo: dict, at: int = 0) -> None:
        at = max(0, min(int(at), len(self._rows)))
        self.beginInsertRows(QModelIndex(), at, at)
        self._rows.insert(at, build_todo_record(todo))
        self.endInsertRows()

    def remove_at(self, row_index: int) -> bool:
        if not (0 <= row_index < len(self._rows)):
            return False
        self._expanded.discard(self._rows[row_index]["id"])
        self.beginRemoveRows(QModelIndex(), row_index, row_index)
        self._rows.pop(row_index)
        self.endRemoveRows()
        return True

    def update_row(self, row_index: int, todo: dict) -> bool:
        if not (0 <= row_index < len(self._rows)):
            return False
        record = build_todo_record(todo)
        keep_expanded = self._rows[row_index]["id"] in self._expanded
        self._rows[row_index] = record
        if keep_expanded:
            self._expanded.add(record["id"])
        idx = self.index(row_index, 0)
        self.dataChanged.emit(idx, idx, list(self._ROLES.keys()))
        return True

    # ---------------------------------------------------------- 单行状态
    def set_done(self, row_index: int, done: bool) -> None:
        if 0 <= row_index < len(self._rows):
            self._rows[row_index]["done"] = bool(done)
            idx = self.index(row_index, 0)
            self.dataChanged.emit(idx, idx, list(self.DONE_ROLES))

    def set_pinned(self, row_index: int, pinned: bool) -> None:
        if 0 <= row_index < len(self._rows):
            self._rows[row_index]["pinned"] = bool(pinned)
            idx = self.index(row_index, 0)
            self.dataChanged.emit(idx, idx, list(self.PIN_ROLES))

    def toggle_expanded(self, row_index: int) -> bool:
        if not (0 <= row_index < len(self._rows)):
            return False
        todo_id = self._rows[row_index]["id"]
        if todo_id in self._expanded:
            self._expanded.discard(todo_id)
        else:
            self._expanded.add(todo_id)
        idx = self.index(row_index, 0)
        self.dataChanged.emit(idx, idx, [self.ExpandedRole])
        return True

    # ---------------------------------------------------------- 查询
    def is_expanded(self, row_index: int) -> bool:
        return (0 <= row_index < len(self._rows)
                and self._rows[row_index]["id"] in self._expanded)

    def id_at(self, row_index: int) -> str:
        if 0 <= row_index < len(self._rows):
            return self._rows[row_index]["id"]
        return ""

    def record_at(self, row_index: int) -> dict:
        if 0 <= row_index < len(self._rows):
            return dict(self._rows[row_index])
        return {}

    def index_of(self, todo_id: str) -> int:
        for i, row in enumerate(self._rows):
            if row["id"] == todo_id:
                return i
        return -1

    def row_ids(self) -> list[str]:
        return [r["id"] for r in self._rows]


# --------------------------------------------------------------------------- 审批


def _identity_display(item: dict) -> dict:
    """审批卡/详情共用的身份关联展示字段（旧行 → 未标注）。"""
    rel = str(item.get("identity_relevance") or "").strip().lower()
    has_snapshot = bool(str(item.get("identity_snapshot") or "").strip())
    if rel == "related":
        label, tone = "与我有关", "success"
    elif rel == "unrelated":
        label, tone = "与我无关", "neutral"
    elif rel == "uncertain":
        label, tone = "不确定", "warning"
    else:
        label, tone = ("未标注" if has_snapshot else "未设身份"), "neutral"

    def _points(raw) -> str:
        if isinstance(raw, list):
            vals = raw
        else:
            try:
                vals = json.loads(raw or "[]")
            except (TypeError, ValueError):
                vals = []
        if not isinstance(vals, list):
            return ""
        return "\n".join(f"· {str(v).strip()}" for v in vals[:3] if str(v).strip())

    return {
        "identity_text": label,
        "identity_tone": tone,
        "related_text": _points(item.get("related_points")),
        "unrelated_text": _points(item.get("unrelated_points")),
        "reason_text": str(item.get("relevance_reason") or "").strip(),
        "suggest_text": {"keep": "建议保留", "review": "建议复核",
                         "ignore": "建议忽略"}.get(
                             str(item.get("suggest_action") or "").strip().lower(), ""),
        "identity_snapshot": str(item.get("identity_snapshot") or "").strip(),
    }


def _name_list_display(item: dict) -> dict:
    """审批卡/详情共用的名单核对展示字段（旧行 → 无核对）。"""
    result = str(item.get("name_list_result") or "").strip().lower()
    if result == "selected":
        label, tone = "名单已选中", "success"
    elif result == "not_found":
        label, tone = "名单未选中", "warning"
    elif result == "unavailable":
        summary = str(item.get("name_list_summary") or "")
        if "未设置" in summary:
            # 未配置本群身份：醒目提醒用户去设置，而不是灰色的「无法判断」
            label, tone = "未设置群身份", "warning"
        else:
            label, tone = "名单无法判断", "neutral"
    else:
        label, tone = "", "neutral"

    def _points(raw) -> str:
        if isinstance(raw, list):
            vals = raw
        else:
            try:
                vals = json.loads(raw or "[]")
            except (TypeError, ValueError):
                vals = []
        if not isinstance(vals, list):
            return ""
        return "\n".join(f"· {str(v).strip()}" for v in vals[:8] if str(v).strip())

    return {
        "name_list_text": label,
        "name_list_tone": tone,
        "name_list_matches": _points(item.get("name_list_matches")),
        "name_list_summary": str(item.get("name_list_summary") or "").strip(),
    }


_HIT_GROUP_RE = re.compile(r"全体|所有同学|各位同学|同学们|大家|全班")


def _points_list(raw) -> list[str]:
    """把 JSON 字符串 / list 统一成去空字符串列表。"""
    if isinstance(raw, list):
        vals = raw
    else:
        try:
            vals = json.loads(raw or "[]")
        except (TypeError, ValueError):
            vals = []
    if not isinstance(vals, list):
        return []
    return [str(v).strip() for v in vals if str(v).strip()]


def _my_aliases(snapshot: str) -> list[str]:
    """从身份摘要里取我的称呼；摘要由 prompts.identity_summary 生成。"""
    text = str(snapshot or "")
    names = [a.strip() for a in re.findall(r"「([^」]+)」", text) if a.strip()]
    if names:
        return names[:8]
    # 老数据/自定义摘要可能没有书名号，退化为按顿号切短词。
    plain = text.replace("我是", "").replace("群里也叫", "")
    return [p.strip(" 。，,；;：:") for p in re.split(r"[，,。；;]", plain)
            if 2 <= len(p.strip(" 。，,；;：:")) <= 12][:8]


def _hit_source_display(item: dict) -> dict:
    """命中来源标签：与「与我有关」正交，只描述证据从哪来。

    绝不改 identity_relevance：OCR 名单命中时仍由原判定链决定「与我有关」，
    这里只额外标注「图片名单命中 / 双重命中」，便于跨机核对。
    """
    rel = str(item.get("identity_relevance") or "").strip().lower()
    snapshot = str(item.get("identity_snapshot") or "")
    aliases = _my_aliases(snapshot)
    content = str(item.get("content") or "")
    related = _points_list(item.get("related_points"))
    blob = content + "\n" + "\n".join(related)
    hit_names = [n for n in aliases if n in blob]
    text_hit = bool(hit_names)

    name_result = str(item.get("name_list_result") or "").strip().lower()
    image_hit = name_result == "selected"
    image_pending = name_result == "unavailable" and bool(
        text_hit or rel in ("related", "uncertain"))
    group_hit = (rel == "related" and not text_hit
                 and any(_HIT_GROUP_RE.search(p) for p in related))

    if text_hit and image_hit:
        label, tone = "双重命中", "success"
    elif text_hit:
        label, tone = "正文点名", "success"
    elif image_hit:
        label, tone = "图片名单命中", "success"
    elif image_pending:
        label, tone = "命中待核", "warning"
    elif group_hit:
        label, tone = "群体包含", "neutral"
    else:
        label, tone = "未命中", "neutral"

    summary = str(item.get("name_list_summary") or "").strip()
    matches = _points_list(item.get("name_list_matches"))
    matched_names = [n for n in aliases if any(n in m for m in matches)]
    evidence: list[str] = []
    if hit_names:
        evidence.append("正文点名：" + "/".join(hit_names[:2]))
    if image_hit:
        who = "/".join(matched_names[:2]) or "OCR"
        detail = ("｜" + summary[:48]) if summary and summary not in who else ""
        evidence.append("名单命中：" + who + detail)
    elif image_pending and summary:
        evidence.append("名单待核：" + summary[:60])
    if group_hit:
        group_point = next((p for p in related if _HIT_GROUP_RE.search(p)), "")
        if group_point:
            evidence.append("群体包含：" + group_point[:60])

    return {
        "hit_source_text": label,
        "hit_source_tone": tone,
        "hit_evidence_text": "；".join(evidence),
    }


def _display_sender(sender: str) -> str:
    """未解析的 QQ 加密 uid 显示为短标签，避免整串随机字符像乱码。"""
    s = str(sender or "")
    m = re.fullmatch(r"u_([A-Za-z0-9_-]{6})[A-Za-z0-9_-]+", s)
    return f"成员 {m.group(1)}…" if m else s


def build_approval_record(item: dict) -> dict:
    return {
        "message_key": str(item.get("message_key") or ""),
        "group": str(item.get("group_name") or ""),
        "sender": _display_sender(str(item.get("sender") or "")),
        "content": str(item.get("content") or ""),
        "title": str(item.get("title") or ""),
        "note": str(item.get("note") or ""),
        "due_text": fmt.fmt_due(item.get("due_at")),
        "category_text": fmt.CATEGORY_NAMES.get(
            str(item.get("category") or "other"), "其他"),
        "importance_text": fmt.IMPORTANCE_NAMES.get(
            str(item.get("importance") or "mid"), "中"),
        "when": str(item.get("analyzed_at") or ""),
        # 修改关联：'modification' 表示这条是对既有待办的修改（批准时更新原待办）
        "change_type": str(item.get("change_type") or ""),
        # 真实 result 值：pending_approval 或（P0-6）needs_review 变更待恢复。
        "status": str(item.get("result") or "pending_approval"),
        **_identity_display(item),
        **_name_list_display(item),
        **_hit_source_display(item),
    }


def approval_signature(records: list[dict]) -> tuple:
    keys = ("message_key", "group", "sender", "content", "title", "when",
            "hit_source_text", "hit_evidence_text")
    return tuple(tuple(r.get(k) for k in keys) for r in records)


@QmlElement
class ApprovalsModel(QAbstractListModel):
    """待审批队列。批准/拒绝后整表重取（队列短，语义就是「移走」）。"""

    MessageKeyRole = Qt.UserRole + 1
    GroupRole = Qt.UserRole + 2
    SenderRole = Qt.UserRole + 3
    ContentRole = Qt.UserRole + 4
    TitleRole = Qt.UserRole + 5
    NoteRole = Qt.UserRole + 6
    DueRole = Qt.UserRole + 7
    CategoryRole = Qt.UserRole + 8
    ImportanceRole = Qt.UserRole + 9
    WhenRole = Qt.UserRole + 10
    IdentityTextRole = Qt.UserRole + 11
    IdentityToneRole = Qt.UserRole + 12
    RelatedTextRole = Qt.UserRole + 13
    UnrelatedTextRole = Qt.UserRole + 14
    ReasonTextRole = Qt.UserRole + 15
    SuggestTextRole = Qt.UserRole + 16
    IdentitySnapshotRole = Qt.UserRole + 17
    NameListTextRole = Qt.UserRole + 18
    NameListToneRole = Qt.UserRole + 19
    NameListMatchesRole = Qt.UserRole + 20
    NameListSummaryRole = Qt.UserRole + 21
    ChangeTypeRole = Qt.UserRole + 22
    HitSourceTextRole = Qt.UserRole + 23
    HitSourceToneRole = Qt.UserRole + 24
    HitEvidenceTextRole = Qt.UserRole + 25

    _ROLES = {
        MessageKeyRole: b"messageKey",
        GroupRole: b"group",
        SenderRole: b"sender",
        ContentRole: b"content",
        TitleRole: b"suggestTitle",
        NoteRole: b"note",
        DueRole: b"dueText",
        CategoryRole: b"categoryText",
        ImportanceRole: b"importanceText",
        WhenRole: b"when",
        IdentityTextRole: b"identityText",
        IdentityToneRole: b"identityTone",
        RelatedTextRole: b"relatedText",
        UnrelatedTextRole: b"unrelatedText",
        ReasonTextRole: b"reasonText",
        SuggestTextRole: b"suggestText",
        IdentitySnapshotRole: b"identitySnapshot",
        NameListTextRole: b"nameListText",
        NameListToneRole: b"nameListTone",
        NameListMatchesRole: b"nameListMatches",
        NameListSummaryRole: b"nameListSummary",
        ChangeTypeRole: b"changeType",
        HitSourceTextRole: b"hitSourceText",
        HitSourceToneRole: b"hitSourceTone",
        HitEvidenceTextRole: b"hitEvidenceText",
    }

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._rows: list[dict] = []

    def rowCount(self, parent=QModelIndex()):  # noqa: N802
        return 0 if parent.isValid() else len(self._rows)

    def roleNames(self):  # noqa: N802
        return dict(self._ROLES)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self._rows)):
            return None
        row = self._rows[index.row()]
        return {
            self.MessageKeyRole: row["message_key"],
            self.GroupRole: row["group"],
            self.SenderRole: row["sender"],
            self.ContentRole: row["content"],
            self.TitleRole: row["title"],
            self.NoteRole: row["note"],
            self.DueRole: row["due_text"],
            self.CategoryRole: row["category_text"],
            self.ImportanceRole: row["importance_text"],
            self.WhenRole: row["when"],
            self.IdentityTextRole: row["identity_text"],
            self.IdentityToneRole: row["identity_tone"],
            self.RelatedTextRole: row["related_text"],
            self.UnrelatedTextRole: row["unrelated_text"],
            self.ReasonTextRole: row["reason_text"],
            self.SuggestTextRole: row["suggest_text"],
            self.IdentitySnapshotRole: row["identity_snapshot"],
            self.NameListTextRole: row["name_list_text"],
            self.NameListToneRole: row["name_list_tone"],
            self.NameListMatchesRole: row["name_list_matches"],
            self.NameListSummaryRole: row["name_list_summary"],
            self.ChangeTypeRole: row["change_type"],
            self.HitSourceTextRole: row["hit_source_text"],
            self.HitSourceToneRole: row["hit_source_tone"],
            self.HitEvidenceTextRole: row["hit_evidence_text"],
        }.get(role)

    def set_rows(self, items: list[dict]) -> bool:
        records = [build_approval_record(i) for i in items]
        if approval_signature(records) == approval_signature(self._rows):
            return False
        if not self._rows:
            if len(records) <= 80:
                for i, rec in enumerate(records):
                    self.beginInsertRows(QModelIndex(), i, i)
                    self._rows.insert(i, rec)
                    self.endInsertRows()
                return True
            self.beginResetModel()
            self._rows = records
            self.endResetModel()
            return True
        new_keys = {r["message_key"] for r in records}
        for i in reversed(range(len(self._rows))):
            if self._rows[i]["message_key"] not in new_keys:
                self.beginRemoveRows(QModelIndex(), i, i)
                self._rows.pop(i)
                self.endRemoveRows()
        present = {r["message_key"] for r in self._rows}
        for i, rec in enumerate(records):
            if rec["message_key"] not in present:
                self.beginInsertRows(QModelIndex(), i, i)
                self._rows.insert(i, rec)
                self.endInsertRows()
                present.add(rec["message_key"])
        for i, rec in enumerate(records):
            if self._rows[i]["message_key"] != rec["message_key"]:
                j = next(k for k in range(i + 1, len(self._rows))
                         if self._rows[k]["message_key"] == rec["message_key"])
                self.beginMoveRows(QModelIndex(), j, j, QModelIndex(), i)
                row = self._rows.pop(j)
                self._rows.insert(i, row)
                self.endMoveRows()
            self._rows[i] = rec
        if records:
            self.dataChanged.emit(self.index(0, 0),
                                  self.index(len(records) - 1, 0),
                                  list(self._ROLES.keys()))
        return True

    def remove_at(self, row_index: int) -> bool:
        if not (0 <= row_index < len(self._rows)):
            return False
        self.beginRemoveRows(QModelIndex(), row_index, row_index)
        self._rows.pop(row_index)
        self.endRemoveRows()
        return True

    def message_key_at(self, row_index: int) -> str:
        if 0 <= row_index < len(self._rows):
            return self._rows[row_index]["message_key"]
        return ""

    def record_at(self, row_index: int) -> dict:
        if 0 <= row_index < len(self._rows):
            return dict(self._rows[row_index])
        return {}


# --------------------------------------------------------------------------- 会话


def _ts_to_text(ts) -> str:
    """unix 秒 → 'YYYY-MM-DD HH:mm'；None/非法 → 空串。"""
    if ts is None:
        return ""
    try:
        from datetime import datetime
        return datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d %H:%M")
    except (ValueError, TypeError, OSError):
        return ""


def build_peer_record(peer: dict, monitored: set[str],
                      ranges: dict | None = None,
                      identities: dict | None = None) -> dict:
    """会话列表项：``key`` 决定监听是否勾选（``wx:`` 前缀归微信）。

    ranges（阶段二.5）：{key:{start,end}}，为每个会话带上独立时间段文本。
    identities：{key:{display,aliases,role,note}}，每群「我的身份」配置。
    """
    source = str(peer.get("source") or "")
    raw = str(peer.get("peer") or "")
    if source == "wechat" and not raw.startswith("wx:"):
        key = "wx:" + raw
    else:
        key = raw
    name = str(peer.get("name") or "").strip()
    if not name and key.startswith("u_"):
        # 最后的兜底：映射表里也没有 QQ 号时，别把 24 位加密 uid 整串摆到界面上
        # （看起来就是乱码），截短并标注为好友。
        name = "QQ好友 " + key[2:8]
    kind = str(peer.get("kind") or "")
    cfg = (ranges or {}).get(key) or {}
    start_ts, end_ts = cfg.get("start"), cfg.get("end")
    start_text, end_text = _ts_to_text(start_ts), _ts_to_text(end_ts)
    ident = (identities or {}).get(key) or {}
    if not isinstance(ident, dict):
        ident = {}
    my_names = str(ident.get("aliases") or "").strip()
    if not my_names:
        my_names = str(ident.get("display") or "").strip()
    my_role = str(ident.get("role") or "").strip()
    return {
        "key": key,
        "name": name or key,
        "kind": kind,
        "kind_text": "群聊" if kind == "group" else "私聊",
        "source": source,
        "source_text": {"qq": "QQ", "wechat": "微信", "dingtalk": "钉钉"}.get(source, source),
        "checked": key in monitored,
        # 阶段二.5：每会话独立时间段
        "start_text": start_text,
        "end_text": end_text,
        "has_range": bool(start_text or end_text),
        # 每群「我的身份」：names=名字/别名，role=职责一句话
        "my_names": my_names,
        "my_role": my_role,
        "has_identity": bool(my_names or my_role),
    }


def build_month_grid(month: str, today: str, marked: set[str]) -> list[dict]:
    """生成月历网格（6 行 × 7 列，周一起始）。

    每个格子是 ``{day, inMonth, isToday, hasTodos}``；
    跨月的前导/尾随格子 ``inMonth=False`` 且 ``day`` 为空（不显示数字）。
    """
    from datetime import date, timedelta

    try:
        first = date.fromisoformat(month + "-01")
    except ValueError:
        first = date.today().replace(day=1)
    # 周一起始：Python weekday() 周一=0
    start = first - timedelta(days=first.weekday())
    cells: list[dict] = []
    cur = start
    for _ in range(42):
        in_month = (cur.year == first.year and cur.month == first.month)
        iso = cur.isoformat()
        cells.append({
            # 跨月格子只提供显示数字（弱化），day 仍为空 → 不可点击、
            # 不参与选中/任务标记，日期计算逻辑保持不变。
            "day": iso if in_month else "",
            "label": str(cur.day),
            "inMonth": in_month,
            "isToday": iso == today,
            "hasTodos": in_month and iso in marked,
        })
        cur += timedelta(days=1)
    return cells


@QmlElement
class PeersModel(QAbstractListModel):
    """监听范围：所有会话 + 当前是否监听。勾选是本地 UI 状态，
    ``Backend.saveMonitorPeers`` 才真正落盘。"""

    KeyRole = Qt.UserRole + 1
    NameRole = Qt.UserRole + 2
    KindTextRole = Qt.UserRole + 3
    SourceTextRole = Qt.UserRole + 4
    CheckedRole = Qt.UserRole + 5
    StartTextRole = Qt.UserRole + 6   # 阶段二.5：每会话独立起始时间文本
    EndTextRole = Qt.UserRole + 7     # 阶段二.5：每会话独立结束时间文本
    HasRangeRole = Qt.UserRole + 8    # 阶段二.5：是否已配置独立时间段
    MyNamesRole = Qt.UserRole + 9     # 每群我的名字/别名（逗号分隔）
    MyRoleRole = Qt.UserRole + 10     # 每群我的身份/职责（一句话）
    HasIdentityRole = Qt.UserRole + 11  # 是否已配置身份

    _ROLES = {
        KeyRole: b"peerKey",
        NameRole: b"peerName",
        KindTextRole: b"kindText",
        SourceTextRole: b"sourceText",
        CheckedRole: b"checked",
        StartTextRole: b"startText",
        EndTextRole: b"endText",
        HasRangeRole: b"hasRange",
        MyNamesRole: b"myNames",
        MyRoleRole: b"myRole",
        HasIdentityRole: b"hasIdentity",
    }

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._all_rows: list[dict] = []   # 全量会话（勾选状态的唯一真相）
        self._rows: list[dict] = []       # 过滤后的可见视图，元素是 _all_rows 里的同一 dict 引用
        self._source_filter: str = ""     # "" / "qq" / "wechat" / "dingtalk"
        self._keyword: str = ""

    def rowCount(self, parent=QModelIndex()):  # noqa: N802
        return 0 if parent.isValid() else len(self._rows)

    def roleNames(self):  # noqa: N802
        return dict(self._ROLES)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self._rows)):
            return None
        row = self._rows[index.row()]
        return {
            self.KeyRole: row["key"],
            self.NameRole: row["name"],
            self.KindTextRole: row["kind_text"],
            self.SourceTextRole: row["source_text"],
            self.CheckedRole: row["checked"],
            self.StartTextRole: row.get("start_text", ""),
            self.EndTextRole: row.get("end_text", ""),
            self.HasRangeRole: row.get("has_range", False),
            self.MyNamesRole: row.get("my_names", ""),
            self.MyRoleRole: row.get("my_role", ""),
            self.HasIdentityRole: row.get("has_identity", False),
        }.get(role)

    def _apply_filter(self) -> None:
        """按来源 + 关键词重建可见视图；不改动任何勾选状态。"""
        kw = (self._keyword or "").strip().lower()
        src = self._source_filter or ""
        self._rows = [
            r for r in self._all_rows
            if (not src or r.get("source") == src)
            and (not kw or kw in (r.get("name") or "").lower())
        ]

    def set_peers(self, peers: list[dict], monitored, ranges=None,
                  identities=None) -> None:
        self.beginResetModel()
        self._all_rows = [
            build_peer_record(p, set(monitored or ()), ranges, identities)
            for p in peers
        ]
        self._apply_filter()
        self.endResetModel()

    def set_source_filter(self, source: str) -> None:
        """来源分栏：空字符串表示全部。"""
        source = source or ""
        if source == self._source_filter:
            return
        self.beginResetModel()
        self._source_filter = source
        self._apply_filter()
        self.endResetModel()

    def set_keyword(self, keyword: str) -> None:
        """按会话名关键词过滤（修复原来 QML 侧 visible 过滤留空行的问题）。"""
        keyword = keyword or ""
        if keyword == self._keyword:
            return
        self.beginResetModel()
        self._keyword = keyword
        self._apply_filter()
        self.endResetModel()

    def checked_keys(self) -> list[str]:
        """返回全量里勾选的会话，避免过滤视图隐藏掉已勾选项导致保存丢失。"""
        return [r["key"] for r in self._all_rows if r["checked"]]

    def toggle(self, row_index: int) -> bool:
        if not (0 <= row_index < len(self._rows)):
            return False
        row = self._rows[row_index]          # 与 _all_rows 共享引用，改这里即改全量
        row["checked"] = not row["checked"]
        idx = self.index(row_index, 0)
        self.dataChanged.emit(idx, idx, [self.CheckedRole])
        return True

    def set_all_checked(self, checked: bool) -> None:
        """全选/全不选作用于当前可见行（配合分栏用），但改的是共享引用。"""
        if not self._rows:
            return
        for row in self._rows:
            row["checked"] = bool(checked)
        self.dataChanged.emit(self.index(0, 0), self.index(len(self._rows) - 1, 0),
                              [self.CheckedRole])

    def set_range(self, row_index: int, start_text: str, end_text: str) -> bool:
        """阶段二.5：设置某会话的独立时间段（本地 UI 状态，保存时统一落盘）。"""
        if not (0 <= row_index < len(self._rows)):
            return False
        row = self._rows[row_index]
        row["start_text"] = (start_text or "").strip()
        row["end_text"] = (end_text or "").strip()
        row["has_range"] = bool(row["start_text"] or row["end_text"])
        idx = self.index(row_index, 0)
        self.dataChanged.emit(idx, idx,
                              [self.StartTextRole, self.EndTextRole, self.HasRangeRole])
        return True

    def ranges_map(self) -> dict:
        """导出 {key:{start_text,end_text}}，供保存时转成时间戳落盘。"""
        out: dict = {}
        for row in self._all_rows:
            if row.get("has_range"):
                out[row["key"]] = {
                    "start_text": row.get("start_text", ""),
                    "end_text": row.get("end_text", ""),
                }
        return out

    def set_identity(self, row_index: int, names: str, role: str) -> bool:
        """设置某会话「我的身份」（本地 UI 状态，点保存后落盘）。"""
        if not (0 <= row_index < len(self._rows)):
            return False
        row = self._rows[row_index]
        row["my_names"] = (names or "").strip()
        row["my_role"] = (role or "").strip()
        row["has_identity"] = bool(row["my_names"] or row["my_role"])
        idx = self.index(row_index, 0)
        self.dataChanged.emit(idx, idx,
                              [self.MyNamesRole, self.MyRoleRole, self.HasIdentityRole])
        return True

    def identity_map(self) -> dict:
        """导出 {key:{aliases,role}}，供保存时转成身份配置落盘。"""
        out: dict = {}
        for row in self._all_rows:
            names = (row.get("my_names") or "").strip()
            role = (row.get("my_role") or "").strip()
            if not (names or role):
                continue
            # 第一个称呼作为 display，其余作为 aliases；LLM 摘要会重排为
            # 「我是 X，群里也叫 Y/Z」的自然句。
            parts = [p.strip() for p in names.replace("，", ",").split(",") if p.strip()]
            out[row["key"]] = {
                "display": parts[0] if parts else "",
                "aliases": ",".join(parts[1:]) if len(parts) > 1 else "",
                "role": role,
                "note": "",
            }
        return out


# --------------------------------------------------------------------------- 运行日志


def parse_runlog_line(line: str) -> tuple[str, str]:
    """``runlog`` 每行形如 ``10:00:00 [INFO] 内容``。
    解析不出来时返回 (``""``, 原文)，界面照样显示。"""
    text = str(line)
    level = ""
    start = text.find("[")
    if start != -1:
        end = text.find("]", start)
        if end != -1:
            level = text[start + 1:end].strip().upper()
    return level, text


# 日志本身没有来源字段；这里只按消息文本的常见前缀做「展示分组」，
# 不写回任何日志数据。匹配不到的归入「通用」。
_RUNLOG_SOURCE_HINTS = (
    ("AI", "AI"), ("LLM", "AI"),
    ("QQ", "QQ"),
    ("微信", "微信"),
    ("推送", "推送"),
    ("解密", "解密"),
    ("扫描", "扫描"),
    ("采集", "采集"),
    ("日历", "日历"),
    ("GUI", "界面"),
    ("托盘", "托盘"),
    ("设置", "设置"),
    ("后台", "后台"),
)


def infer_runlog_source(message: str) -> str:
    """按消息内容推断展示用的来源标签（只影响界面，不改变日志数据）。"""
    text = str(message or "")
    head = text[:32]
    for needle, label in _RUNLOG_SOURCE_HINTS:
        if needle in head:
            return label
    return "通用"


def infer_runlog_layer(message: str) -> str:
    """旧文本日志（无结构化 layer）的层级推断，仅用于界面展示。"""
    text = str(message or "").lstrip()[:24]
    hints = (
        ("[富化", "富化"), ("[判重", "判重"), ("[重复", "判重"),
        ("[审批", "审批"), ("[写库", "写库"), ("[推送", "推送"),
        ("[LLM-CALL", "AI"), ("[AI", "AI"),
        ("手动刷新", "采集"), ("扫描完成", "采集"), ("采集轮次", "采集"),
    )
    for needle, label in hints:
        if text.startswith(needle):
            return label
    return "通用"


def parse_runlog_fields(line) -> dict:
    """拆出时间 / 级别 / 来源 / 正文，供日志页分层显示。

    优先接受 runlog 的结构化 dict（真实 topic 作来源）；旧字符串仍走文本解析，
    保证日志文件/测试里的历史行也能显示。原始整行始终以 ``line`` 提供。
    """
    if isinstance(line, dict):
        source = str(line.get("topic") or "").strip()
        source_map = {"qqkey": "QQ", "decrypt": "解密", "wechatkey": "微信",
                      "wechat": "微信", "analysis": "AI", "paths": "设置"}
        source = source_map.get(source, source) or "通用"
        message = str(line.get("message") or line.get("line") or "")
        return {
            "time": str(line.get("time") or ""),
            "level": str(line.get("level") or ""),
            "source": source,
            "layer": str(line.get("layer") or "") or infer_runlog_layer(message),
            "message": message,
            "line": str(line.get("line") or ""),
        }
    text = str(line)
    time_text = ""
    rest = text
    # 兼容两种来源：运行内存里是 ``HH:MM:SS [LEVEL] ...``，
    # 日志文件/测试数据里是 ``YYYY-MM-DD HH:MM:SS [LEVEL] ...``。
    if (len(text) >= 19 and text[4] == "-" and text[7] == "-"
            and text[10] == " " and text[13] == ":" and text[16] == ":"):
        time_text = text[11:19]
        rest = text[19:].lstrip()
    elif (len(text) >= 8 and text[2] == ":" and text[5] == ":"
          and text[0:2].isdigit() and text[3:5].isdigit()
          and text[6:8].isdigit()):
        time_text = text[:8]
        rest = text[8:].lstrip()
    level = ""
    if rest.startswith("["):
        end = rest.find("]")
        if end != -1:
            level = rest[1:end].strip().upper()
            rest = rest[end + 1:].lstrip()
    return {
        "time": time_text,
        "level": level,
        "source": infer_runlog_source(rest),
        "layer": infer_runlog_layer(rest),
        "message": rest if (time_text or level) else text,
        "line": text,
    }


@QmlElement
class RunlogModel(QAbstractListModel):
    """运行日志：增量追加（bridge 维护游标，``runlog_since`` 只取新增）。"""

    LevelRole = Qt.UserRole + 1
    LineRole = Qt.UserRole + 2
    TimeRole = Qt.UserRole + 3
    MessageRole = Qt.UserRole + 4
    SourceRole = Qt.UserRole + 5
    LayerRole = Qt.UserRole + 6

    _ROLES = {
        LevelRole: b"level",
        LineRole: b"line",
        TimeRole: b"time",
        MessageRole: b"message",
        SourceRole: b"source",
        LayerRole: b"stage",
    }

    def __init__(self, parent=None, max_rows: int = 3000) -> None:
        super().__init__(parent)
        self._rows: list[dict] = []
        self._max_rows = int(max_rows)

    def rowCount(self, parent=QModelIndex()):  # noqa: N802
        return 0 if parent.isValid() else len(self._rows)

    def roleNames(self):  # noqa: N802
        return dict(self._ROLES)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self._rows)):
            return None
        row = self._rows[index.row()]
        if role == self.LevelRole:
            return row["level"]
        if role == self.LineRole:
            return row["line"]
        if role == self.TimeRole:
            return row["time"]
        if role == self.MessageRole:
            return row["message"]
        if role == self.SourceRole:
            return row["source"]
        if role == self.LayerRole:
            return row.get("layer", "通用")
        return None

    def append_lines(self, lines) -> int:
        lines = [parse_runlog_fields(x) for x in lines]
        if not lines:
            return 0
        # 超上限时先裁旧行，避免日志页跑一天后列表无限增长
        overflow = len(self._rows) + len(lines) - self._max_rows
        if overflow > 0:
            overflow = min(overflow, len(self._rows))
            self.beginRemoveRows(QModelIndex(), 0, overflow - 1)
            del self._rows[:overflow]
            self.endRemoveRows()
        start = len(self._rows)
        self.beginInsertRows(QModelIndex(), start, start + len(lines) - 1)
        self._rows.extend(lines)
        self.endInsertRows()
        return len(lines)

    def set_lines(self, lines) -> None:
        self.beginResetModel()
        self._rows = [parse_runlog_fields(x) for x in lines][-self._max_rows:]
        self.endResetModel()

    def text(self) -> str:
        """当前可见日志的整行文本（复制用，保留时间/级别/正文）。"""
        return "\n".join(row["line"] for row in self._rows)

    def clear(self) -> None:
        if not self._rows:
            return
        self.beginResetModel()
        self._rows = []
        self.endResetModel()


# --------------------------------------------------------------------------- Backend


@QmlElement
class Backend(QObject):
    """QML 访问业务的唯一对象。构造时只接收 ``AppFacade``，不 import 任何业务模块。"""

    toast = Signal(str)                     # 轻提示
    error = Signal(str)                     # 需要用户注意的失败
    pendingCountChanged = Signal()
    alwaysOnTopChanged = Signal()
    busyChanged = Signal()
    todosChanged = Signal()                 # 列表集合变了
    todosFilterChanged = Signal()           # 当前视图/搜索词变了
    approvalsChanged = Signal()
    approvalsFilterChanged = Signal()
    calendarChanged = Signal()
    settingsLoaded = Signal()               # 设置页取数完成，QML 可以回填表单
    appearanceChanged = Signal()
    accountInfoChanged = Signal()
    peersLoaded = Signal()
    llmTestFinished = Signal(bool, str)
    pushTestFinished = Signal(str)
    dataResetFinished = Signal(int)
    settingsSaved = Signal(bool, str)
    openAiDebugRequested = Signal()
    aiBusyChanged = Signal()
    aiModelChanged = Signal()
    aiAnalyzeFinished = Signal(str)
    aiAnalyzeFailed = Signal(str)
    attachmentReady = Signal(str, str)      # 附件解析完成：(文件名, 文本)
    attachmentFailed = Signal(str)          # 附件解析失败：错误信息
    aiChatFinished = Signal(str)
    analysisChanged = Signal()          # 分析结果条数变了（送审按钮的可用状态依赖它）
    aiUsageChanged = Signal()           # 最近一次调用的 token 用量变了
    runlogFilterChanged = Signal()
    runlogSearchChanged = Signal()
    runlogLevelChanged = Signal()
    runlogLayerChanged = Signal()
    runlogPausedChanged = Signal()
    peersChanged = Signal()
    monitorScopeChanged = Signal()
    decryptProgress = Signal(str)
    decryptFinished = Signal(dict)
    # 单平台取钥解密：进度/完成携带平台标识（qq / wechat / dingtalk）
    decryptPlatformProgress = Signal(str, str)   # (platform, text)
    decryptPlatformFinished = Signal(str, dict)  # (platform, result)
    scanFinished = Signal(dict)
    # 「保存并重新识别」的即时反馈：点击后先 started（含路径解析摘要），
    # 后台重扫结束再 finished。原先只有一次性返回值 + 短暂 toast，用户
    # 单点一次看不到任何「进行中」状态，以为按钮没反应。
    sourcePathsStarted = Signal(str)
    sourcePathsFinished = Signal(bool, str)      # (ok, summary)

    def __init__(self, facade, parent=None) -> None:
        super().__init__(parent)
        self._facade = facade
        self._view = None                   # 窗口壳（步骤 5 注入）
        self._todos = TodosModel(self)
        self._calendar_day_model = TodosModel(self)
        self._approvals = ApprovalsModel(self)
        self._peers = PeersModel(self)
        self._peers_sig = None  # refreshPeers 内容签名：未变则跳过模型重建
        self._monitor_scope_empty = False  # 首启引导：监听范围为空（缓存，不在 getter 里读配置）
        self._runlog = RunlogModel(self)
        # 默认「全部」：筛选栏里必须有一个被选中的项，否则启动时五个按钮
        # 全是未选中态，用户会以为按钮失效。已完成任务由分组排到最后。
        self._todo_view = "all"
        self._todo_search = ""
        self._approval_search = ""
        self._approval_category = ""
        self._show_low_relevance = False     # P0-13：默认过滤低相关审批项
        self._show_filtered = False          # 规则丢弃审计（与低相关互斥）
        self._calendar_month = None          # "YYYY-MM"，None = 跟随当前月份
        self._selected_day = None            # "YYYY-MM-DD"
        self._calendar_rows: list[dict] = []
        self._pending_count = 0
        self._ai_busy = False
        self._ai_analysis: list[dict] = []
        self._ai_content = ""
        self._ai_usage: dict = {}            # 最近一次调用的 token 用量
        self._ai_calls = 0                   # 本次打开的会话累计调用次数
        self._ai_total_tokens = 0
        self._usage_ledger: dict = {}        # 进程累计（本地/网络API 分开）
        self._runlog_only_errors = False
        self._runlog_search = ""
        self._runlog_level = ""
        self._runlog_layer = ""
        self._runlog_paused = False
        self._force_all_llm = False         # P4 分类器逃生：强制全量走 LLM
        self._settings: dict = {}           # 设置页最近一次读取的完整快照
        self._account_info = ""
        self._bg_color = "#ffffff"
        self._accent = "#3A5D88"
        self._theme = DEFAULT_THEME
        self._font_size = 12
        self._opacity = 0.97
        self._always_on_top = False
        self._busy = 0
        self._runlog_seq = 0
        self._runlog_primed = False
        self._pool = QThreadPool(self)
        # 启动时就把持久化的主题同步进来：Main.qml 的 Component.onCompleted
        # 会立即读 themeName/accentColor 应用外观。此前这里写死 DEFAULT_THEME，
        # 导致重启先闪蓝、直到用户点开设置页触发 loadSettings() 才切成粉色。
        self._restore_theme_from_settings()

    def _restore_theme_from_settings(self) -> None:
        """从持久化 appearance 回填主题三元组（构造时调用一次）。

        与 loadSettings() 用同一份白名单 + 同一套「主题色优先于自定义色」规则，
        但只读 appearance 一个分组、不 emit 信号（此时 QML 尚未建立连接）。
        任何读取异常都退回默认蓝，绝不让主题读取挡住窗口创建。
        """
        try:
            app = dict(getattr(self._facade, "appearance", lambda: {})() or {})
        except Exception:  # noqa: BLE001
            app = {}
        key = app.get("theme")
        if key not in _THEMES:
            key = DEFAULT_THEME
        meta = _THEMES[key]
        self._theme = key
        self._accent = meta["accent"]
        self._bg_color = meta["bg"]
        try:
            self._font_size = int(app.get("font_size") or self._font_size)
            self._opacity = float(app.get("opacity") or self._opacity)
        except (TypeError, ValueError):
            pass

    # ---------------------------------------------------------- 暴露给 QML
    @Property(TodosModel, constant=True)
    def todosModel(self) -> TodosModel:  # noqa: N802
        return self._todos

    @Property(ApprovalsModel, constant=True)
    def approvalsModel(self) -> ApprovalsModel:  # noqa: N802
        return self._approvals

    @Property(TodosModel, constant=True)
    def calendarDayModel(self) -> TodosModel:  # noqa: N802
        """日历页当天待办（独立 model，不复用待办页筛选状态）。"""
        return self._calendar_day_model

    @Property(PeersModel, constant=True)
    def peersModel(self) -> PeersModel:  # noqa: N802
        return self._peers

    @Property(RunlogModel, constant=True)
    def runlogModel(self) -> RunlogModel:  # noqa: N802
        return self._runlog

    @Property(str, notify=todosFilterChanged)
    def todoView(self) -> str:  # noqa: N802
        return self._todo_view

    @Property(str, notify=todosFilterChanged)
    def todoSearch(self) -> str:  # noqa: N802
        return self._todo_search

    @Property(int, notify=todosChanged)
    def todoCount(self) -> int:  # noqa: N802
        return self._todos.rowCount()

    @Property(int, notify=pendingCountChanged)
    def pendingCount(self) -> int:  # noqa: N802
        return self._pending_count

    @Property(str, notify=approvalsFilterChanged)
    def approvalSearch(self) -> str:  # noqa: N802
        return self._approval_search

    @Property(str, notify=approvalsFilterChanged)
    def approvalCategory(self) -> str:  # noqa: N802
        return self._approval_category

    @Property(bool, notify=approvalsFilterChanged)
    def showLowRelevance(self) -> bool:  # noqa: N802
        """P0-13：是否显示「低相关」审批项（默认关闭）。"""
        return self._show_low_relevance

    @Property(bool, notify=monitorScopeChanged)
    def monitorScopeEmpty(self) -> bool:  # noqa: N802
        """没有可监听会话，或尚未勾选任何会话（首启引导用）。"""
        return self._monitor_scope_empty

    @Property(bool, notify=approvalsFilterChanged)
    def showFiltered(self) -> bool:  # noqa: N802
        """是否显示规则层丢弃的审计记录（只读，不可审批）。"""
        return self._show_filtered

    @Property(bool, notify=settingsSaved)
    def forceAllLlm(self) -> bool:  # noqa: N802
        """P4：分类器逃生开关，True 时无视权重一律走 LLM。"""
        return self._force_all_llm

    @Property(bool, notify=busyChanged)
    def busy(self) -> bool:
        return self._busy > 0

    def _get_always_on_top(self) -> bool:
        return self._always_on_top

    def _set_always_on_top(self, on: bool) -> None:
        self._apply_always_on_top(bool(on))

    alwaysOnTop = Property(bool, _get_always_on_top, _set_always_on_top,
                           notify=alwaysOnTopChanged)

    @Property(str, constant=True)
    def subscriptionUrl(self) -> str:  # noqa: N802
        return self._facade.subscription_url()

    # ---------------------------------------------------------- 窗口壳
    def attach_view(self, view) -> None:
        """由窗口壳（QQuickView/QQuickWindow）注入；本层只调 QWindow 通用方法。"""
        self._view = view

    @Slot()
    def startMove(self) -> None:  # noqa: N802
        """原生拖动：系统接管吸附/平铺；不在 Move 事件里改几何（防重入）。"""
        if self._view is not None and hasattr(self._view, "startSystemMove"):
            self._view.startSystemMove()

    @Slot()
    def toggleMaximized(self) -> None:  # noqa: N802
        from PySide6.QtGui import QWindow

        if self._view is None:
            return
        toggle = getattr(self._view, "toggle_maximized", None)
        if callable(toggle):
            toggle()  # QmlWindow 的统一入口（会同步 QML 的 maximized）
            return
        if self._view.visibility() == QWindow.Maximized:
            self._view.showNormal()
        else:
            self._view.showMaximized()

    @Slot()
    def minimize(self) -> None:  # noqa: N802
        if self._view is not None:
            self._view.showMinimized()

    @Slot()
    def closeToTrayRequested(self) -> None:  # noqa: N802
        """标题栏 ✕：只是隐藏窗口（应用继续在托盘驻留，退出走托盘菜单）。"""
        if self._view is not None:
            self._view.hide()

    def _apply_always_on_top(self, on: bool) -> None:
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
        self._facade.update_settings({"window": {"always_on_top": on}})
        self.alwaysOnTopChanged.emit()

    # ---------------------------------------------------------- 线程通道

    def run_task(self, fn: Callable[[], object],
                 on_done: Callable[[object], None] | None = None,
                 on_fail: Callable[[str], None] | None = None) -> None:
        """把阻塞调用丢到线程池；回调一定在主线程执行。"""
        signals = _TaskSignals(self)
        self._busy += 1
        self.busyChanged.emit()

        def _finish(payload) -> None:
            self._busy = max(0, self._busy - 1)
            self.busyChanged.emit()
            # 不要在这里 deleteLater：信号槽正在执行，延迟删除可能在下一轮
            # processEvents 里与仍在收尾的工作线程冲突。TaskSignals 很小，
            # 由 Backend 生命周期统一回收即可。
            if on_done is not None:
                on_done(payload["value"])

        def _fail(message: str) -> None:
            self._busy = max(0, self._busy - 1)
            self.busyChanged.emit()
            self.error.emit(message)
            if on_fail is not None:
                on_fail(message)

        signals.finished.connect(_finish)
        signals.failed.connect(_fail)
        self._pool.start(_Task(fn, signals))

    # ---------------------------------------------------------- 待办
    @Slot(str, result=int)
    def todoGroupCount(self, label: str) -> int:  # noqa: N802
        """纯展示：当前列表中属于某分组的行数，供 section 标题显示「今天 3」。"""
        return sum(1 for row in self._todos._rows if todo_group_rank(row)[1] == label)

    @Slot(str, str)
    def applyTodosFilter(self, view: str, search: str) -> None:  # noqa: N802
        # store.py 的 get_todos 已原生支持 today/week/overdue，这里只放开
        # 暴露给 UI 的白名单，不改后端过滤规则与数据结构。
        view = view if view in ("active", "done", "all", "today", "week", "overdue") else "all"
        if view == self._todo_view and (search or "").strip() == self._todo_search:
            return
        self._todo_view = view
        self._todo_search = (search or "").strip()
        self.todosFilterChanged.emit()
        self.refreshTodos()

    @Slot()
    def refreshTodos(self) -> None:  # noqa: N802
        if self._todos.set_rows(self._load_todos()):
            self.todosChanged.emit()

    def _visible_accounts(self) -> set[str]:
        """日历与待办页共用的可见账号集合。

        历史数据可能属于同一台机器上「已登录但不为当前激活」的账号（例如用户
        切换过 QQ 号），这类待办不该消失。这里放宽到所有 known 账号 + 当前激活
        账号，两者视图与日历用同一套规则，避免出现「日历有、待办页没有」。
        FakeFacade 没有 known_accounts 时自然回退到仅激活账号，不影响既有测试。
        """
        allowed: set[str] = set()
        try:
            for platform in ("qq", "wechat", "dingtalk"):
                acct = self._facade.active_account(platform)
                if acct:
                    allowed.add(str(acct))
        except (AttributeError, Exception):  # noqa: BLE001
            pass
        try:
            known = self._facade.known_accounts() or []
            for item in known:
                key = item.get("key") if isinstance(item, dict) else item
                if key:
                    allowed.add(str(key))
        except (AttributeError, Exception):  # noqa: BLE001
            pass
        return allowed

    def _load_todos(self) -> list[dict]:
        """按当前视图 + 搜索词取待办，并过滤掉不属于本机任何账号的历史数据。

        过滤规则与日历页共用 ``_visible_accounts``，避免两页显示不一致。
        """
        allowed = self._visible_accounts()
        rows = [t for t in self._facade.list_todos(view=self._todo_view, limit=1000)
                if not t.get("account") or str(t.get("account")) in allowed]
        if self._todo_search:
            kw = self._todo_search.lower()
            fields = ("title", "note", "source_text", "source_group", "source_sender")
            rows = [t for t in rows
                    if kw in " ".join(str(t.get(k) or "") for k in fields).lower()]
        # 显式排序：不依赖 facade 的 SQL 排序（置顶在前、未完成在前、
        # 有截止时间的按时间升序、无截止时间靠后）。置顶后要立刻跳位，
        # 这里必须有稳定排序，否则刷新前后顺序可能不一致。
        # 原始 todo dict 与 model 记录使用同一组键名，可直接复用排序键。
        # 展示分组优先（今天→逾期→本周→以后→无日期→已完成），组内维持原排序键，
        # 这样 ListView 的 section 标题不会出现反复跳组。仅影响展示顺序。
        rows.sort(key=lambda r: (todo_group_rank(r)[0], todo_sort_key(r)))
        return rows

    @Slot(str, result=bool)
    def createTodo(self, title: str) -> bool:  # noqa: N802
        return self._create({"title": (title or "").strip()})

    @Slot(str, str, result=bool)
    def createTodoWithDue(self, title: str, due_at: str) -> bool:  # noqa: N802
        data = {"title": (title or "").strip()}
        if (due_at or "").strip():
            iso = _parse_due_text(due_at)
            if iso is None:
                self.error.emit("截止时间格式应为 YYYY-MM-DD 或 YYYY-MM-DD HH:mm")
                return False
            data["due_at"] = iso
        return self._create(data)

    @Slot(str, str, str, str, str, result=bool)
    def createTodoDetailed(self, title: str, note: str, category: str,  # noqa: N802
                           importance: str, due_text: str) -> bool:
        """新建弹层：一次性带齐标题/摘要/分类/重要度/截止时间。"""
        data = {
            "title": (title or "").strip(),
            "note": note or "",
            "category": category if category in fmt.CATEGORY_NAMES else "other",
            "importance": importance if importance in fmt.IMPORTANCE_NAMES else "mid",
        }
        raw = (due_text or "").strip()
        if raw:
            iso = _parse_due_text(raw)
            if iso is None:
                self.error.emit("截止时间格式应为 YYYY-MM-DD 或 YYYY-MM-DD HH:mm")
                return False
            data["due_at"] = iso
        return self._create(data)

    def _create(self, data: dict) -> bool:
        title = data.get("title") or ""
        if not title:
            self.error.emit("标题不能为空")
            return False
        todo = self._facade.create_todo(data)
        self.insert_todo_if_visible(todo)
        self.toast.emit(f"已添加「{title}」")
        return True

    def insert_todo_if_visible(self, todo: dict | None) -> None:
        """新建：当前筛选下可见就插到顶部并播放入场动画，否则整表刷新。"""
        if not todo:
            self.refreshTodos()
            return
        # 时间类视图（today/week/overdue）的可见性依赖后端按日期判定，
        # 本地无法可靠推断，统一整表刷新，避免快速插入导致列表与视图不一致。
        if self._todo_view in ("today", "week", "overdue"):
            self.refreshTodos()
            return
        record = build_todo_record(todo)
        visible = self._todo_view != "done" or record["done"]
        if visible and self._todo_search:
            kw = self._todo_search.lower()
            fields = ("title", "note", "source_text", "source_group", "source_sender")
            visible = kw in " ".join(str(todo.get(k) or "") for k in fields).lower()
        if visible:
            # 按与刷新一致的排序键插入，避免「先跳顶部、下次刷新又跳走」。
            # 排序键需与 _load_todos 完全一致（含展示分组前缀），否则新建后
            # 首次刷新任务会跳到别的分组。
            key = (todo_group_rank(record)[0], todo_sort_key(record))
            at = self._todos.rowCount()
            for i in range(self._todos.rowCount()):
                other = self._todos.record_at(i)
                if (todo_group_rank(other)[0], todo_sort_key(other)) > key:
                    at = i
                    break
            self._todos.insert_row(todo, at)
        else:
            self.refreshTodos()
        self.todosChanged.emit()

    @Slot(int, bool)
    def setTodoDone(self, row: int, done: bool) -> None:  # noqa: N802
        todo_id = self._todos.id_at(row)
        if not todo_id:
            return
        updated = self._facade.set_todo_done(todo_id, bool(done))
        self._todos.set_done(row, bool(done))
        if updated is not None:
            self._todos.update_row(row, updated)
            self.toast.emit("已完成" if done else "已恢复为进行中")
        else:
            self.error.emit("更新任务状态失败")
        # 「进行中」视图下完成 = 移出列表；延迟一拍，避免在委托回调里回收自身
        if self._todo_view != "all":
            from PySide6.QtCore import QTimer
            QTimer.singleShot(0, self.refreshTodos)

    @Slot(int)
    def toggleTodoPinned(self, row: int) -> None:  # noqa: N802
        record = self._todos.record_at(row)
        todo_id = record.get("id", "")
        if not todo_id:
            return
        pinned = not bool(record.get("pinned"))
        updated = self._facade.set_todo_pinned(todo_id, pinned)
        self._todos.set_pinned(row, pinned)
        if updated is not None:
            self._todos.update_row(row, updated)
        # 置顶改变排序：refresh 会让它跳到顶部（displaced Transition 播动画）
        self.refreshTodos()
        self.toast.emit("已置顶" if pinned else "已取消置顶")

    @Slot(int)
    def toggleTodoDetail(self, row: int) -> None:  # noqa: N802
        self._todos.toggle_expanded(row)

    # ------------------------------------------------- 日历页的当天列表
    # 日历的委托索引属于 _calendar_day_model，不能复用 _todos 的行号，
    # 否则点击勾选/展开会静默落到别的待办上（QML 迁移后的真实 bug）。
    @Slot(int, bool)
    def setCalendarDayDone(self, row: int, done: bool) -> None:  # noqa: N802
        todo_id = self._calendar_day_model.id_at(row)
        if not todo_id:
            return
        updated = self._facade.set_todo_done(todo_id, bool(done))
        self._calendar_day_model.set_done(row, bool(done))
        if updated is not None:
            self._calendar_day_model.update_row(row, updated)
        # 主待办列表同步一份，切回待办页时无需等刷新才看到状态
        idx = self._todos.index_of(todo_id)
        if idx >= 0:
            self._todos.set_done(idx, bool(done))
            if updated is not None:
                self._todos.update_row(idx, updated)
            self.todosChanged.emit()

    @Slot(int)
    def toggleCalendarDayDetail(self, row: int) -> None:  # noqa: N802
        self._calendar_day_model.toggle_expanded(row)

    @Slot(int, result="QVariantList")
    def todoSources(self, row: int) -> list:  # noqa: N802
        """P2-E：待办的全部来源消息（含改期消息），供详情展示。"""
        todo_id = self._todos.id_at(row)
        if not todo_id:
            return []
        try:
            from localdigest.todos.store_sync import _conn
            conn = _conn()
            try:
                from localdigest.todos.store import todo_sources
                return todo_sources(conn, todo_id)
            finally:
                conn.close()
        except Exception:  # noqa: BLE001
            return []

    @Slot(int, result="QVariantMap")
    def todoRecord(self, row: int) -> dict:  # noqa: N802
        """编辑弹窗取整行字段（QML 不能直接调 model 的 Python 方法）。

        键名与 QML role 保持一致（``dueText``/``categoryText`` 而不是 snake_case），
        否则 QML 侧要自己维护一张命名映射表。
        """
        rec = self._todos.record_at(row)
        if not rec:
            return {}
        return {
            "todoId": rec["id"],
            "title": rec["title"],
            "note": rec["note"],
            "sourceText": rec["source_text"],
            "sourceGroup": rec["source_group"],
            "sourceSender": rec["source_sender"],
            "dueText": rec["due_text"],
            "metaText": rec["meta_text"],
            "done": rec["done"],
            "pinned": rec["pinned"],
            "category": rec["category"],
            "categoryText": rec["category_text"],
            "importance": rec["importance"],
            "importanceText": rec["importance_text"],
        }

    @Slot(int, str, str, str, str, result=bool)
    def editTodo(self, row: int, title: str, note: str,  # noqa: N802
                 category: str, importance: str) -> bool:
        todo_id = self._todos.id_at(row)
        if not todo_id:
            return False
        title = (title or "").strip()
        if not title:
            self.error.emit("标题不能为空")
            return False
        data = {
            "title": title,
            "note": note or "",
            "category": category if category in fmt.CATEGORY_NAMES else "other",
            "importance": importance if importance in fmt.IMPORTANCE_NAMES else "mid",
        }
        updated = self._facade.edit_todo(todo_id, data)
        if updated is None:
            self.error.emit("保存失败：这条待办已不存在")
            self.refreshTodos()
            return False
        self._todos.update_row(row, updated)
        self.toast.emit("已保存")
        return True

    @Slot(int, str, result=bool)
    def setTodoDue(self, row: int, due_at: str) -> bool:  # noqa: N802
        """编辑弹窗里改截止时间（空串 = 清除）。"""
        todo_id = self._todos.id_at(row)
        if not todo_id:
            return False
        updated = self._facade.update_todo(
            todo_id, {"due_at": (due_at or "").strip() or None})
        if updated is None:
            return False
        self._todos.update_row(row, updated)
        # 截止时间可能改变排序（有截止的排在无截止之前）
        self.refreshTodos()
        return True

    @Slot(result="QVariantList")
    def todoCategories(self) -> list:  # noqa: N802
        """编辑弹窗的分类选项：QML 不做中文映射。"""
        return [{"key": k, "label": v} for k, v in fmt.CATEGORY_NAMES.items()]

    @Slot(result="QVariantList")
    def todoImportances(self) -> list:  # noqa: N802
        return [{"key": k, "label": v} for k, v in fmt.IMPORTANCE_NAMES.items()]

    @Slot(int, str, result=bool)
    def setTodoDueText(self, row: int, text: str) -> bool:  # noqa: N802
        """把编辑弹窗里的文本截止时间解析成 ISO 存储格式。

        接受 ``YYYY-MM-DD``、``YYYY-MM-DD HH:mm``、``YYYY-MM-DDTHH:mm``；
        纯日期按 09:00 处理（与 Widgets 版一致）。空串 = 清除截止时间。
        """
        raw = (text or "").strip()
        if not raw:
            return self.setTodoDue(row, "")
        iso = _parse_due_text(raw)
        if iso is None:
            self.error.emit("截止时间格式应为 YYYY-MM-DD 或 YYYY-MM-DD HH:mm")
            return False
        return self.setTodoDue(row, iso)

    @Slot(int)
    def deleteTodo(self, row: int) -> None:  # noqa: N802
        todo_id = self._todos.id_at(row)
        if not todo_id:
            return
        self._facade.delete_todo(todo_id)
        if self._todos.remove_at(row):
            self.todosChanged.emit()
        self.toast.emit("已删除（AI 不再识别该内容）")

    # ---------------------------------------------------------- 审批
    @Slot()
    def refreshApprovals(self) -> None:  # noqa: N802
        if self._show_filtered:
            # 规则丢弃审计：只读记录，不并入待审批/变更恢复。
            try:
                items = list(self._facade.filtered_records(limit=200) or [])
            except Exception:  # noqa: BLE001 —— 老 facade 无此接口时显示空
                items = []
        else:
            # P0-13：默认过滤低相关项，记录不物理删除；开关开启后一并显示。
            items = list(self._facade.pending_approvals(
                limit=200, include_low_relevance=self._show_low_relevance) or [])
            # P0-6：并入「变更待人工恢复」（曾拒绝/屏蔽且正文被改）。
            # 这些行 status=needs_review，用户批准即人工恢复审批；不自动重建。
            try:
                items += list(self._facade.needs_review_queue(limit=200) or [])
            except Exception:  # noqa: BLE001 —— 老 facade 无此方法时按原行为
                pass
        if self._approval_category:
            def _cat(it: dict) -> str:
                raw = str(it.get("category") or "other")
                return raw if raw in fmt.CATEGORY_NAMES else "other"
            items = [it for it in items if _cat(it) == self._approval_category]
        if self._approval_search:
            kw = self._approval_search.lower()
            fields = ("title", "content", "note", "group_name", "sender")
            items = [it for it in items
                     if kw in " ".join(str(it.get(k) or "") for k in fields).lower()]
        if self._approvals.set_rows(items):
            self.approvalsChanged.emit()
        self.refreshPendingCount()

    @Slot(str)
    def applyApprovalsSearch(self, search: str) -> None:  # noqa: N802
        search = (search or "").strip()
        if search == self._approval_search:
            return
        self._approval_search = search
        self.approvalsFilterChanged.emit()
        self.refreshApprovals()

    @Slot(str)
    def applyApprovalsCategory(self, category: str) -> None:  # noqa: N802
        """按真实通知类型筛选（homework/exam/activity/other；空 = 全部）。

        只影响审批队列的展示，不改变审批状态或业务规则。
        """
        category = (category or "").strip()
        category = category if category in fmt.CATEGORY_NAMES else ""
        if category == self._approval_category:
            return
        self._approval_category = category
        self.approvalsFilterChanged.emit()
        self.refreshApprovals()

    @Slot(bool)
    def setShowLowRelevance(self, show: bool) -> None:  # noqa: N802
        """P0-13：切换是否显示低相关审批项（仅影响展示，不改审批状态）。"""
        show = bool(show)
        if show == self._show_low_relevance:
            return
        self._show_low_relevance = show
        if show:
            self._show_filtered = False
        self.approvalsFilterChanged.emit()
        self.refreshApprovals()

    @Slot(bool)
    def setShowFiltered(self, show: bool) -> None:  # noqa: N802
        """切换规则丢弃审计视图（与低相关互斥）。"""
        show = bool(show)
        if show == self._show_filtered:
            return
        self._show_filtered = show
        if show:
            self._show_low_relevance = False
        self.approvalsFilterChanged.emit()
        self.refreshApprovals()

    @Slot(int, result="QVariantMap")
    def approvalRecord(self, row: int) -> dict:  # noqa: N802
        """详情面板读取一行完整字段（键名与 QML role 保持一致）。"""
        rec = self._approvals.record_at(row)
        if not rec:
            return {}
        return {
            "messageKey": rec["message_key"],
            "group": rec["group"],
            "sender": rec["sender"],
            "content": rec["content"],
            "suggestTitle": rec["title"],
            "note": rec["note"],
            "dueText": rec["due_text"],
            "categoryText": rec["category_text"],
            "importanceText": rec["importance_text"],
            "when": rec["when"],
            "status": rec.get("status", "pending_approval"),
            "identityText": rec.get("identity_text", ""),
            "identityTone": rec.get("identity_tone", "neutral"),
            "relatedText": rec.get("related_text", ""),
            "unrelatedText": rec.get("unrelated_text", ""),
            "reasonText": rec.get("reason_text", ""),
            "suggestText": rec.get("suggest_text", ""),
            "identitySnapshot": rec.get("identity_snapshot", ""),
            "nameListText": rec.get("name_list_text", ""),
            "nameListTone": rec.get("name_list_tone", "neutral"),
            "nameListMatches": rec.get("name_list_matches", ""),
            "nameListSummary": rec.get("name_list_summary", ""),
            "hitSourceText": rec.get("hit_source_text", ""),
            "hitSourceTone": rec.get("hit_source_tone", "neutral"),
            "hitEvidenceText": rec.get("hit_evidence_text", ""),
        }

    @Slot()
    def refreshPendingCount(self) -> None:  # noqa: N802
        n = int(self._facade.pending_count() or 0)
        if n != self._pending_count:
            self._pending_count = n
            self.pendingCountChanged.emit()

    @Slot(int)
    @Slot(int, str)
    def approve(self, row: int, title: str = "") -> None:  # noqa: N802
        key = self._approvals.message_key_at(row)
        if not key:
            return
        result = self._facade.approve(key, (title or "").strip() or None)
        if not result.get("ok"):
            self.error.emit(f"批准失败：{result.get('error') or '未知原因'}")
            return
        self._approvals.remove_at(row)
        if result.get("already"):
            self.toast.emit("这条已经批准过")
        elif result.get("blocked"):
            self.toast.emit("该内容已被删除屏蔽，不再识别")
        elif result.get("deduped"):
            self.toast.emit("同内容已有待办，未重复创建")
        else:
            self.toast.emit("已批准，已创建待办")
        self.refreshPendingCount()
        self.refreshTodos()

    @Slot(int)
    def reject(self, row: int) -> None:  # noqa: N802
        key = self._approvals.message_key_at(row)
        if not key:
            return
        result = self._facade.reject(key)
        if isinstance(result, dict) and result.get("ok") is False:
            self.error.emit(f"拒绝失败：{result.get('error') or '未知原因'}")
            return
        self._approvals.remove_at(row)
        self.refreshPendingCount()
        self.toast.emit("已拒绝")

    # ---------------------------------------------------------- 设置页
    @Slot()
    def loadSettings(self) -> None:  # noqa: N802
        """一次读出设置页需要的所有分组，emit settingsLoaded 让 QML 回填。"""
        facade = self._facade
        paths = facade.source_paths()
        resolved = facade.resolved_source_paths()
        mon = facade.monitor_start_time()
        self._settings = {
            "paths": {
                "qq": paths.get("qq") or paths.get("qq_env") or "",
                "wechat": paths.get("wechat") or paths.get("wechat_env") or "",
                "dingtalk": paths.get("dingtalk") or paths.get("dingtalk_env") or "",
                "resolved_qq": [str(p) for p in (resolved.get("qq") or [])[:3]],
                "resolved_wechat": [str(p) for p in (resolved.get("wechat") or [])[:3]],
                "resolved_dingtalk": [str(p) for p in (resolved.get("dingtalk") or [])[:3]],
            },
            "intervals": dict(facade.intervals() or {}),
            "notify": dict(facade.notify_config() or {}),
            "llm": dict(facade.llm_config() or {}),
            "push": dict(facade.push_config() or {}),
            "sync": dict(getattr(facade, "sync_config", lambda: {})() or {}),
            "window": dict(facade.window_config() or {}),
            "appearance": dict(facade.appearance() or {}),
            "auto_approve": bool(facade.auto_approve()),
            # P4 分类器逃生开关（settings.json 的 ml.classifier，供设置页回填）
            # getattr 兜底：FakeFacade/老 facade 无此方法时按「关闭」处理
            "classifier": dict(getattr(facade, "classifier_config", lambda: {})() or {}),
            # 定时通知判重豁免（设置页「扫描与提醒」可增删）
            "dedup": dict(getattr(facade, "dedup_config", lambda: {})() or {}),
            # 阶段 13：媒体富化开关与依赖可用性（供设置页三个开关回填/显示状态）
            # getattr 兜底：老版本/测试 FakeFacade 没有这两个方法时按「全关+未知」处理
            "media": dict(getattr(facade, "media_config", lambda: {})() or {}),
            "media_availability": dict(
                getattr(facade, "media_availability", lambda: {})() or {}),
            # 必须是用户可读的 "YYYY-MM-DD HH:mm"：这里原来直接 str(epoch)，
            # 设置页回填后起始时间框里会显示 "1793462400"，再保存就解析失败。
            "monitor_start": self.monitorStartText(),
            "subscription_url": facade.subscription_url(),
        }
        self._force_all_llm = bool(self._settings["classifier"].get("force_all_llm", False))
        app = self._settings["appearance"]
        self._theme = app.get("theme") if app.get("theme") in _THEMES else DEFAULT_THEME
        theme_meta = _THEMES[self._theme]
        # 主题色优先于旧的自定义 accent/bg_color：选择主题后应看到该主题的完整配色，
        # 否则残留的自定义色会让界面与 logo 不配套。
        self._accent = theme_meta["accent"]
        self._bg_color = theme_meta["bg"]
        self._font_size = int(app.get("font_size") or self._font_size)
        self._opacity = float(app.get("opacity") or self._opacity)
        self._account_info = self._build_account_info()
        self.settingsLoaded.emit()
        self.appearanceChanged.emit()
        self.accountInfoChanged.emit()

    @Slot(result="QVariantMap")
    def settingsSnapshot(self) -> dict:  # noqa: N802
        return dict(self._settings)

    def _build_account_info(self) -> str:
        """账号概要 + 微信未检测到时的排障提示（与 Widgets 版一致）。"""
        facade = self._facade
        qq = facade.account_label(facade.active_account("qq"))
        wx = facade.account_label(facade.active_account("wechat"))
        parts = [f"当前 QQ：{qq}", f"当前微信：{wx}"]
        try:
            dt = facade.account_label(facade.active_account("dingtalk"))
            parts.append(f"当前钉钉：{dt}")
        except Exception:  # noqa: BLE001 —— 老 FakeFacade 没钉钉时兼容
            pass
        diag = facade.account_diagnosis("wechat") or []
        if diag:
            parts.append("微信排障：" + "；".join(str(d) for d in diag))
        return "\n".join(parts)

    @Property(str, notify=accountInfoChanged)
    def accountInfo(self) -> str:  # noqa: N802
        return self._account_info

    @Property(str, notify=appearanceChanged)
    def bgColor(self) -> str:  # noqa: N802
        return self._bg_color

    @Property(str, notify=appearanceChanged)
    def accentColor(self) -> str:  # noqa: N802
        return self._accent

    @Property(str, notify=appearanceChanged)
    def themeName(self) -> str:  # noqa: N802
        """当前主题 key；可选值见 _THEMES（共 11 套）。"""
        return self._theme

    @Property(bool, notify=appearanceChanged)
    def isDarkTheme(self) -> bool:  # noqa: N802
        """当前主题是否为深色系（墨夜），供 Main.qml 设置 Theme.isDark。"""
        return _THEMES[self._theme].get("dark") == "1"

    @Property(str, notify=appearanceChanged)
    def logoSource(self) -> str:  # noqa: N802
        """当前主题对应的侧边栏 logo 文件名。"""
        return _THEMES[self._theme]["logo"]

    @Property(str, notify=appearanceChanged)
    def windowIconFile(self) -> str:  # noqa: N802
        """当前主题对应的窗口/任务栏图标文件名。"""
        return _THEMES[self._theme]["ico"]

    @Property(str, notify=appearanceChanged)
    def trayIconFile(self) -> str:  # noqa: N802
        """当前主题对应的托盘图标文件名。"""
        return _THEMES[self._theme]["tray"]

    @Slot(result="QVariantList")
    def themeList(self) -> list[dict]:  # noqa: N802
        """设置页主题选择器的选项（key / label / color）。"""
        return [{"key": k, "label": v["label"], "color": v["accent"]}
                for k, v in _THEMES.items()]

    @Slot(str, result=bool)
    def applyTheme(self, theme: str) -> bool:  # noqa: N802
        """切换品牌主题：即时生效 + 落盘。unknown key 回退晴湖蓝（默认主题）。"""
        key = theme if theme in _THEMES else DEFAULT_THEME
        meta = _THEMES[key]
        self._theme = key
        self._accent = meta["accent"]
        self._bg_color = meta["bg"]
        # 与外观设置共用同一份持久化结构，theme 与 accent/bg 一起存，
        # 下次启动 loadSettings 回填时不会出现「主题是粉色、强调色还是竹青」。
        self._facade.update_settings({"appearance": {
            "theme": key,
            "accent": self._accent,
            "bg_color": self._bg_color,
            "font_size": self._font_size,
            "opacity": self._opacity,
        }})
        self.appearanceChanged.emit()
        self.settingsSaved.emit(True, f"已切换到「{meta['label']}」主题")
        return True

    @Property(int, notify=appearanceChanged)
    def fontSize(self) -> int:  # noqa: N802
        return self._font_size

    @Property(float, notify=appearanceChanged)
    def panelOpacity(self) -> float:  # noqa: N802
        return self._opacity

    @Slot(str, str, int, float, result=bool)
    def applyAppearance(self, bg: str, accent: str, font_size: int,  # noqa: N802
                        opacity: float) -> bool:
        """外观即时预览 + 保存（主题色/背景色/字号/透明度）。"""
        self._bg_color = (bg or "").strip() or self._bg_color
        self._accent = (accent or "").strip() or self._accent
        self._font_size = max(10, min(24, int(font_size or 14)))
        self._opacity = max(0.1, min(1.0, float(opacity if opacity else 0.97)))
        self._facade.update_settings({"appearance": {
            "bg_color": self._bg_color,
            "accent": self._accent,
            "font_size": self._font_size,
            "opacity": self._opacity,
            "theme": self._theme,   # 别让旧的外观保存抹掉主题选择
        }})
        self.appearanceChanged.emit()
        self.settingsSaved.emit(True, "外观已应用")
        self.refreshCalendar()
        return True

    @Slot(str, str, str, result=str)
    def applySourcePaths(self, qq: str, wechat: str, dingtalk: str) -> str:  # noqa: N802
        """保存聊天记录位置并重扫账号；返回给界面显示的结果摘要。"""
        res = self._facade.set_source_paths(qq, wechat, dingtalk)
        parts = []
        parts.append(f"QQ：{len(res['qq'])} 个消息库" if res.get("qq_ok")
                     else "QQ：未找到 nt_msg.db")
        wx_dbs = res.get("wechat_dbs") or []
        parts.append(f"微信：{len(wx_dbs)} 个消息库 / {len(res['wechat'])} 个数据目录"
                     if wx_dbs else
                     ("微信：找到目录但没有 message_*.db（请填 xwechat_files 根目录）"
                      if res.get("wechat_ok") else "微信：未找到 xwechat_files"))
        parts.append(f"钉钉：{len(res['dingtalk'])} 个数据目录" if res.get("dingtalk_ok")
                     else "钉钉：未找到 DBFiles/dingtalk.db")
        self._account_info = self._build_account_info()
        self.accountInfoChanged.emit()
        self.refreshPeers()
        # 「保存并重新识别」必须真的重新解密+扫描：只保存路径的话，用户改完
        # 微信路径后界面毫无变化（签名缓存已在 facade 里清掉，这里触发一轮）。
        def job():
            return self._facade.scan()

        def done(result) -> None:
            self.refreshPeers()
            self.loadSettings()
            self.sourcePathsFinished.emit(True, summary + "；重新识别完成")
            self.toast.emit("已按新路径重新解密并扫描完成")

        def fail(message: str) -> None:
            detail = str(message)[:80]
            self.sourcePathsFinished.emit(False, summary + "；重新识别失败：" + detail)
            self.toast.emit("已保存路径，但重新解密失败：" + detail)

        parts.append("已开始重新解密并扫描")
        summary = "；".join(parts)
        self.sourcePathsStarted.emit(summary)
        self.run_task(job, on_done=done, on_fail=fail)
        return summary

    @Slot()
    def requestAiDebug(self) -> None:  # noqa: N802
        self.openAiDebugRequested.emit()

    @Slot(str, str, result=str)
    def chooseDirectory(self, title: str, start: str) -> str:  # noqa: N802
        """浏览目录：QML 没有原生目录选择器，走 Python 的 QFileDialog。"""
        from PySide6.QtWidgets import QFileDialog

        path = QFileDialog.getExistingDirectory(None, title or "选择目录",
                                                (start or "").strip())
        return path.replace("/", "\\") if path else ""

    @Slot(result=str)
    def chooseAttachment(self) -> str:  # noqa: N802
        """AI 调试页：选一个附件文件（拖放之外的入口）。"""
        from PySide6.QtWidgets import QFileDialog

        path, _ = QFileDialog.getOpenFileName(
            None, "选择附件", "",
            "支持格式 (*.pdf *.docx *.xlsx *.xlsm *.txt *.md *.csv *.log);;所有文件 (*.*)")
        return str(path or "").replace("/", "\\")

    @Slot(str, bool)
    def readAttachment(self, url_or_path: str, summarize: bool) -> None:  # noqa: N802
        """AI 调试页：解析附件。summarize=False 抽原文，True 走本地 LLM 摘要。

        解析在线程池执行，完成/失败通过 attachmentReady / attachmentFailed
        回传，避免大 PDF 阻塞 UI。原文不出本机。
        """
        raw = str(url_or_path or "").strip()
        if not raw:
            self.attachmentFailed.emit("附件路径为空")
            return
        path = raw
        if raw.lower().startswith("file:"):
            try:
                from PySide6.QtCore import QUrl
                path = QUrl(raw).toLocalFile()
            except Exception:  # noqa: BLE001
                path = raw
        name = Path(path).name or "附件"

        from localdigest.media import attachment as att

        def work() -> str:
            if summarize:
                return att.file_to_summary(path)
            return att.extract_text(path)

        def done(text: object) -> None:
            self.attachmentReady.emit(name, str(text or ""))

        def fail(exc: str) -> None:
            self.attachmentFailed.emit(f"{name}：{exc}")

        self.run_task(work, on_done=done, on_fail=fail)

    @Slot(result="QVariantList")
    def accountOptions(self) -> list:  # noqa: N802
        """设置页三个平台账号下拉的选项（QQ / 微信 / 钉钉）。"""
        # 路径/账号变化后下拉必须跟着更新：旧实现只读持久化的 known，
        # 用户改完微信路径不重扫就看不到新账号，只能靠反复点解密试。
        try:
            refresh = getattr(self._facade, "accounts", None)
            if callable(refresh):
                refresh()
        except Exception:  # noqa: BLE001 —— 重扫失败仍显示上次的列表
            pass
        out = []
        for platform in ("qq", "wechat", "dingtalk"):
            items = [{"key": "", "label": "（自动 / 未选择）",
                      "active": self._facade.active_account(platform) is None}]
            for a in self._facade.known_accounts(platform):
                key = str(a.get("key") or "")
                label = self._facade.account_label(key)
                if platform == "wechat":
                    # 跨机反馈：4~5 个 wxid 看不出哪个是自己登录的账号。
                    # 在下拉项里直接标出库数与最近消息时间，无需逐个切换试探。
                    try:
                        import datetime as _dt
                        dbs = a.get("message_dbs") or []
                        bits = [f"{len(dbs)} 个库"]
                        mt = a.get("mtime")
                        if mt:
                            bits.append("最近 " + _dt.datetime.fromtimestamp(
                                float(mt)).strftime("%m-%d %H:%M"))
                        label += "（" + "｜".join(bits) + "）"
                    except Exception:  # noqa: BLE001 —— 只是提示，不能影响选项
                        pass
                if not self._facade.account_present(a):
                    label += "（当前未登录）"
                items.append({
                    "key": key,
                    "label": label,
                    "active": key == self._facade.active_account(platform),
                })
            out.append({"platform": platform, "items": items})
        return out

    @Slot(bool, bool, int, result=bool)
    def saveNotify(self, pending_toast: bool, due_remind: bool,  # noqa: N802
                   due_minutes: int) -> bool:
        self._facade.update_settings({"notify": {
            "pending_toast": bool(pending_toast),
            "due_remind": bool(due_remind),
            "due_minutes": max(1, int(due_minutes or 30)),
        }})
        self._settings["notify"] = dict(self._facade.notify_config() or {})
        self.settingsSaved.emit(True, "提醒设置已保存")
        return True

    def _dedup_items(self) -> list[dict]:  # noqa: N802
        getter = getattr(self._facade, "dedup_config", lambda: {})
        return list((getter() or {}).get("exemptions") or [])

    @Slot(str, str, str, result=bool)
    def addDedupExempt(self, peer: str, sender: str, keyword: str) -> bool:  # noqa: N802
        """添加「定时通知每天各建一份」白名单；三项至少填一项。

        留空的维度视为通配。设置页填群号（或会话显示名）、发送者昵称与
        关键词，能精确豁免 Q 群管家这类机器人，而不影响其他消息判重。
        """
        item = {
            "peer": str(peer or "").strip()[:128],
            "sender": str(sender or "").strip()[:64],
            "keyword": str(keyword or "").strip()[:200],
        }
        if not any(item.values()):
            self.toast.emit("请至少填写群号、发送者或关键词中的一项")
            return False
        items = self._dedup_items()
        items.append(item)
        self._facade.update_settings({"dedup": {"exemptions": items}})
        self._settings["dedup"] = {"exemptions": items}
        self.settingsLoaded.emit()
        self.settingsSaved.emit(True, "判重豁免已添加")
        return True

    @Slot(int, result=bool)
    def removeDedupExempt(self, index: int) -> bool:  # noqa: N802
        """按序号删除一条判重豁免。"""
        items = self._dedup_items()
        if index < 0 or index >= len(items):
            return False
        items.pop(index)
        self._facade.update_settings({"dedup": {"exemptions": items}})
        self._settings["dedup"] = {"exemptions": items}
        self.settingsLoaded.emit()
        self.settingsSaved.emit(True, "判重豁免已删除")
        return True

    @Slot(int, int, result=bool)
    def saveIntervals(self, scan_interval: int, refresh_interval: int) -> bool:  # noqa: N802
        self._facade.update_settings({"intervals": {
            "scan_interval": max(10, int(scan_interval or 60)),
            "refresh_interval": max(60, int(refresh_interval or 600)),
        }})
        self._settings["intervals"] = dict(self._facade.intervals() or {})
        self.settingsSaved.emit(True, "刷新间隔已保存")
        return True

    @Slot(bool)
    def setAutoApprove(self, on: bool) -> None:  # noqa: N802
        # settings.auto_approve() 从顶层读取；必须写顶层键，嵌套在 llm 下会让开关失效。
        self._facade.update_settings({"auto_approve": bool(on)})
        self._settings["auto_approve"] = bool(on)
        self.settingsSaved.emit(True, "自动审批已" + ("开启" if on else "关闭"))

    @Slot(bool)
    def setForceAllLlm(self, on: bool) -> None:  # noqa: N802
        """P4 分类器逃生开关：立即落盘 ml.classifier.force_all_llm，下一轮生效。

        与 setAutoApprove 一样写 settings.json 对应分组；collect 每轮重读配置，
        无需重启。开启后所有消息跳过分类器，一律送 LLM 判定。
        """
        on = bool(on)
        self._facade.update_settings({"ml": {"classifier": {"force_all_llm": on}}})
        self._force_all_llm = on
        self._settings.setdefault("classifier", {})["force_all_llm"] = on
        self.settingsSaved.emit(True, "全量 LLM 判定已" + ("开启" if on else "关闭"))

    @Slot(bool)
    def setMediaOcr(self, on: bool) -> None:  # noqa: N802
        """图片 OCR 开关；立即落盘，下一轮采集生效，无需重启。"""
        self._facade.update_settings({"media": {"ocr_enabled": bool(on)}})
        self._settings.setdefault("media", {})["ocr_enabled"] = bool(on)
        self.settingsSaved.emit(True, "图片 OCR 已" + ("开启" if on else "关闭"))

    @Slot(bool)
    def setWechatMedia(self, on: bool) -> None:  # noqa: N802
        """微信图片扫描 + 按需解密 OCR 开关；立即落盘，下一轮采集生效。

        微信 4.x 图片是加密 .dat，默认关闭避免后台开销；开启后只在扫描到
        新图片消息时按 md5 解密单张并复用已有 OCR，不预抓、不常驻新模型。
        """
        self._facade.update_settings({"media": {"wechat_media_enabled": bool(on)}})
        self._settings.setdefault("media", {})["wechat_media_enabled"] = bool(on)
        self.settingsSaved.emit(True, "微信图片识别已" + ("开启" if on else "关闭"))

    @Slot(bool)
    def setMediaAsr(self, on: bool) -> None:  # noqa: N802
        """语音 ASR 开关（样本未验证，开启前 UI 会提示）。"""
        self._facade.update_settings({"media": {"asr_enabled": bool(on)}})
        self._settings.setdefault("media", {})["asr_enabled"] = bool(on)
        self.settingsSaved.emit(True, "语音转写已" + ("开启" if on else "关闭"))

    @Slot(str)
    def setAsrModelSize(self, size: str) -> None:  # noqa: N802
        """语音转写模型档位；立即落盘，下一轮采集生效。"""
        if size not in ("tiny", "base", "small", "medium"):
            return
        self._facade.update_settings({"media": {"asr_model_size": size}})
        self._settings.setdefault("media", {})["asr_model_size"] = size
        self.settingsSaved.emit(True, f"语音模型已切换为 {size}（首次使用需下载）")

    @Slot(bool)
    def setMediaAttachment(self, on: bool) -> None:  # noqa: N802
        """附件摘要开关。"""
        self._facade.update_settings({"media": {"attachment_enabled": bool(on)}})
        self._settings.setdefault("media", {})["attachment_enabled"] = bool(on)
        self.settingsSaved.emit(True, "附件摘要已" + ("开启" if on else "关闭"))

    @Slot(result=str)
    def monitorStartText(self) -> str:  # noqa: N802
        """当前实际生效的起始监听时间（空 = 从头监听）。

        设置页保存完要用它回读一次：勾选框是本地状态，而 ``effective_start_time``
        可能因为某个账号仍是「从头监听」而返回空，两边不一致时用户会看到
        「勾上了又自己取消」。
        """
        from datetime import datetime

        ts = self._facade.monitor_start_time()
        if ts is None:
            return ""
        return datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d %H:%M")

    def _persist_peer_ranges(self) -> int:
        """把 PeersModel 里的每会话时间段文本转成时间戳并落盘，返回保存条数。"""
        from datetime import datetime  # 本文件按局部导入惯例；此前缺失导致保存单群范围 NameError

        try:
            ranges_map = self._peers.ranges_map()
        except AttributeError:
            return 0
        out: dict = {}
        for key, val in ranges_map.items():
            item: dict = {}
            for field in ("start_text", "end_text"):
                text = (val.get(field) or "").strip()
                iso = _parse_due_text(text) if text else None
                item[field[:-5]] = (int(datetime.fromisoformat(iso).timestamp())
                                    if iso else None)  # start_text→start, end_text→end
            out[key] = item
        try:
            self._facade.save_monitor_ranges(out)
        except (AttributeError, Exception):  # 兼容未提供该接口的 facade
            return 0
        return len(out)

    def _persist_peer_identities(self) -> int:
        """把 PeersModel 里的每群身份配置落盘，返回保存条数。"""
        try:
            identities = self._peers.identity_map()
        except AttributeError:
            return 0
        try:
            self._facade.save_peer_identities(identities)
        except (AttributeError, Exception):  # 兼容未提供该接口的 facade
            return 0
        return len(identities)

    @Slot(int, str, str)
    def setPeerRange(self, row: int, start_text: str, end_text: str) -> None:  # noqa: N802
        """阶段二.5：设置某会话的独立监听时间段（本地状态，点保存后落盘）。"""
        self._peers.set_range(row, start_text, end_text)

    @Slot(result=int)
    def saveMonitorRanges(self) -> int:  # noqa: N802
        """仅保存每会话时间段，返回保存条数。"""
        n = self._persist_peer_ranges()
        self.toast.emit(f"已保存 {n} 个会话的独立时间段")
        return n

    @Slot(str, result=bool)
    def saveMonitorStart(self, start_text: str) -> bool:  # noqa: N802
        raw = (start_text or "").strip()
        self._persist_peer_ranges()  # 阶段二.5：顺带保存每会话独立时间段
        self._persist_peer_identities()  # 每群「我的身份」与监听范围共用同一保存入口
        if not raw:
            self._facade.save_monitor_peers(self._peers.checked_keys(), None)
            self.settingsSaved.emit(True, "已取消起始监听时间（从头监听）")
            return True
        iso = _parse_due_text(raw)
        if iso is None:
            self.settingsSaved.emit(False, "起始时间格式应为 YYYY-MM-DD HH:mm")
            return False
        from datetime import datetime

        ts = int(datetime.fromisoformat(iso).timestamp())
        self._facade.save_monitor_peers(self._peers.checked_keys(), ts)
        self.settingsSaved.emit(True, "已保存起始监听时间")
        return True

    @Slot()
    def clearCollected(self) -> None:  # noqa: N802
        result = self._facade.reset_collected() or {}
        # settings.reset_collected() 返回 agent_todos_deleted / processed_cleared，
        # 旧代码读 "removed" 导致 toast 永远显示 0 条。
        if isinstance(result, dict):
            removed = int(result.get("agent_todos_deleted") or 0)
            cleared = bool(result.get("processed_cleared"))
        else:
            removed, cleared = 0, False
        self.dataResetFinished.emit(removed)
        self.refreshTodos()
        self.toast.emit(
            f"已清空 {removed} 条已生成数据" if cleared else "清空数据未完成"
        )

    @Slot()
    def dedupeTodos(self) -> None:  # noqa: N802
        n = int(self._facade.dedupe_todos() or 0)
        self.refreshTodos()
        self.toast.emit(f"已清理 {n} 条重复待办")

    @Slot(str, str, str, str, str, str)
    def testLlm(self, kind: str, ollama_endpoint: str, ollama_model: str,  # noqa: N802
                openai_endpoint: str, openai_model: str, openai_key: str) -> None:
        """用表单当前值测试连接（不要求先保存），线程池里跑。"""
        from localdigest import secret_store
        if (openai_key or "").strip() == secret_store.MASKED:
            openai_key = secret_store.load_api_key()

        def job():
            try:
                ok, msg = self._facade.test_llm(
                    kind, ollama_endpoint, ollama_model,
                    openai_endpoint, openai_model, openai_key)
            except Exception as e:  # noqa: BLE001
                return (False, str(e))
            return (bool(ok), str(msg))

        def done(result) -> None:
            ok, msg = result
            self.llmTestFinished.emit(ok, msg)

        self.run_task(job, on_done=done)

    @Slot(result=str)
    def testPush(self) -> str:  # noqa: N802
        result = self._facade.test_push() or {}
        if result.get("ok", True):
            msg = f"已推送至 {result.get('channels') or '默认渠道'}"
        else:
            msg = f"推送失败：{result.get('error') or result}"
        self.pushTestFinished.emit(msg)
        return msg

    @Slot(str, str, str, str, str, bool, int, bool, result=bool)
    def savePush(self, wxpusher: str, serverchan: str, pushplus: str,  # noqa: N802
                 quiet_start: str, quiet_end: str, deadline_enabled: bool,
                 lead_minutes: int, on_change_enabled: bool) -> bool:
        self._facade.update_settings({"push": {
            "wxpusher_token": (wxpusher or "").strip(),
            "serverchan_key": (serverchan or "").strip(),
            "pushplus_token": (pushplus or "").strip(),
            "quiet_start": (quiet_start or "").strip(),
            "quiet_end": (quiet_end or "").strip(),
            "deadline_enabled": bool(deadline_enabled),
            "lead_minutes": max(1, min(1440, int(lead_minutes or 60))),
            "on_change_enabled": bool(on_change_enabled),
        }})
        self._settings["push"] = dict(self._facade.push_config() or {})
        self.settingsSaved.emit(True, "推送设置已保存")
        return True

    @Slot(str, bool, str, str, str, str, bool, bool, int, result=bool)
    def saveSync(self, mode: str, enabled: bool, url: str, user: str,  # noqa: N802
                 password: str, event_url: str, downlink: bool,
                 uplink: bool, interval: int) -> bool:
        """保存手机日历同步设置（连接模式 caldav/url/ics/off）。

        ``uplink``（手机→电脑回写）默认关——用户明确不要回滚：手机删日程
        不写回电脑，下轮下行会把 VEVENT 重新推送（复活）。
        """
        mode = str(mode or "caldav").strip().lower()
        if mode not in ("caldav", "url", "ics", "off"):
            mode = "caldav"
        self._facade.update_settings({"sync": {
            "mode": mode,
            "caldav_enabled": bool(enabled),
            "caldav_url": (url or "").strip(),
            "caldav_user": (user or "").strip(),
            "caldav_password": password or "",
            "event_url": (event_url or "").strip(),
            "caldav_downlink": bool(downlink),
            "uplink": bool(uplink),
            "poll_interval": max(10, min(600, int(interval or 30))),
        }})
        self._settings["sync"] = dict(
            getattr(self._facade, "sync_config", lambda: {})() or {})
        hint = {
            "caldav": "（重启后生效）", "url": "（URL 订阅即时可用）",
            "ics": "（请用导出按钮生成文件）", "off": "",
        }.get(mode, "")
        self.settingsSaved.emit(True, f"手机日历设置已保存{hint}")
        return True

    @Slot(str, str, str, str, str, str, result=bool)
    def saveLlm(self, kind: str, ollama_endpoint: str, ollama_model: str,  # noqa: N802
                openai_endpoint: str, openai_model: str, openai_key: str) -> bool:
        self._facade.update_settings({"llm": {
            "backend": kind if kind in ("ollama", "openai") else "ollama",
            "ollama_endpoint": (ollama_endpoint or "").strip(),
            "ollama_model": (ollama_model or "").strip(),
            "openai_endpoint": (openai_endpoint or "").strip(),
            "openai_model": (openai_model or "").strip(),
        }})
        # Key 不进 settings.json：真实值写 DPAPI；掩码占位符表示「未修改」。
        from localdigest import secret_store
        key = (openai_key or "").strip()
        if key and key != secret_store.MASKED:
            secret_store.save_api_key(key)
        self._settings["llm"] = dict(self._facade.llm_config() or {})
        self.settingsSaved.emit(True, "AI 配置已保存")
        return True

    # ---------------------------------------------------------- AI 调试
    @Property(bool, notify=aiBusyChanged)
    def aiBusy(self) -> bool:  # noqa: N802
        return self._ai_busy

    @Property(str, notify=aiModelChanged)
    def aiModelBadge(self) -> str:  # noqa: N802
        cfg = self._facade.llm_config() or {}
        backend = cfg.get("backend") or "ollama"
        if backend == "openai":
            return "大模型 API · OpenAI 兼容"
        if backend == "fake":
            return "测试后端 · Fake"
        return "本地模型 · Ollama"

    @Property(str, notify=aiModelChanged)
    def aiModelDetail(self) -> str:  # noqa: N802
        cfg = self._facade.llm_config() or {}
        backend = cfg.get("backend") or "ollama"
        if backend == "openai":
            return (f"模型：{cfg.get('openai_model') or '（未配置）'}    "
                    f"Endpoint：{cfg.get('openai_endpoint') or '（未配置）'}")
        if backend == "fake":
            return "不发网络请求，固定返回测试文本。"
        return (f"模型：{cfg.get('ollama_model') or '（未配置）'}    "
                f"地址：{cfg.get('ollama_endpoint') or '（未配置）'}")

    @Property(str, notify=aiModelChanged)
    def aiModelName(self) -> str:  # noqa: N802
        """当前模型名（只读展示；不改变模型选择方式）。"""
        cfg = self._facade.llm_config() or {}
        backend = cfg.get("backend") or "ollama"
        if backend == "openai":
            return str(cfg.get("openai_model") or "未配置模型")
        if backend == "fake":
            return "Fake LLM"
        return str(cfg.get("ollama_model") or "未配置模型")

    @Property(str, notify=aiModelChanged)
    def aiEndpoint(self) -> str:  # noqa: N802
        cfg = self._facade.llm_config() or {}
        backend = cfg.get("backend") or "ollama"
        if backend == "openai":
            return str(cfg.get("openai_endpoint") or "未配置 Endpoint")
        if backend == "fake":
            return "本地测试后端（不发网络请求）"
        return str(cfg.get("ollama_endpoint") or "未配置地址")

    @Property(str, notify=aiModelChanged)
    def aiBackendKind(self) -> str:  # noqa: N802
        cfg = self._facade.llm_config() or {}
        return str(cfg.get("backend") or "ollama")

    @Slot()
    def testCurrentAiConnection(self) -> None:  # noqa: N802
        """用当前保存的配置测试连接（不要求设置页先保存）。"""
        cfg = self._facade.llm_config() or {}
        kind = str(cfg.get("backend") or "ollama")

        def job():
            try:
                ok, msg = self._facade.test_llm(
                    kind,
                    str(cfg.get("ollama_endpoint") or ""),
                    str(cfg.get("ollama_model") or ""),
                    str(cfg.get("openai_endpoint") or ""),
                    str(cfg.get("openai_model") or ""),
                    str(cfg.get("openai_api_key") or ""))
            except Exception as e:  # noqa: BLE001
                return (False, str(e))
            return (bool(ok), str(msg))

        def done(result) -> None:
            ok, msg = result
            self.llmTestFinished.emit(ok, msg)

        self.run_task(job, on_done=done)

    @Slot()
    def refreshAi(self) -> None:  # noqa: N802
        self.aiModelChanged.emit()

    @Slot(result=str)
    def aiPrompt(self) -> str:  # noqa: N802
        return self._facade.ai_prompt()

    @Slot(result=str)
    def defaultPrompt(self) -> str:  # noqa: N802
        return self._facade.default_prompt()

    @Slot(str, result=str)
    def saveAiPrompt(self, text: str) -> str:  # noqa: N802
        self._facade.save_ai_prompt(text)
        return "已保存"

    def _set_ai_busy(self, busy: bool) -> None:
        if busy != self._ai_busy:
            self._ai_busy = busy
            self.aiBusyChanged.emit()

    @Slot(str, str, str, str, str)
    def analyzeNotice(self, content: str, group: str, sender: str,  # noqa: N802
                      when_text: str, prompt: str) -> None:
        """分析一条通知：渲染提示词（不变量 7）+ 后台调用模型。"""
        content = (content or "").strip()
        if not content:
            self.aiAnalyzeFailed.emit("请先粘贴通知原文")
            return
        if self._ai_busy:
            return
        group = (group or "").strip() or "未知会话"
        sender = (sender or "").strip()
        when_text = (when_text or "").strip() or _now_when()
        prompt = self._effective_prompt(prompt)
        try:
            rendered = self._facade.render_prompt(prompt, group, sender, content,
                                                  when_text)
        except (KeyError, IndexError, ValueError) as e:
            self.aiAnalyzeFailed.emit(f"提示词占位符错误：{e}")
            return
        when_dt = _parse_when_dt(when_text)
        self._set_ai_busy(True)

        def job():
            return self._facade.analyze(rendered, content, group, sender,
                                        when_text, when_dt)

        def done(result) -> None:
            self._set_ai_busy(False)
            items, raw = result
            self._ai_analysis = list(items or [])
            self._ai_content = content
            # 先补用量再发完成信号：界面一次性拿到结果与 token 数
            self._note_usage()
            self.analysisChanged.emit()
            self.aiAnalyzeFinished.emit(render_analysis_text(items or [], raw or ""))

        def fail(message: str) -> None:
            self._set_ai_busy(False)
            self._note_usage()
            self.aiAnalyzeFailed.emit(f"分析失败：{message}")

        self.run_task(job, on_done=done, on_fail=fail)

    def _effective_prompt(self, prompt: str) -> str:
        """兜底：旧版提示词（单对象格式）绝不用来分析（与 Widgets 版一致）。"""
        p = (prompt or "").strip()
        if p and ("is_notice" in p or "输出一个 JSON 对象" in p) \
                and "只要含任一具体事项" not in p:
            return self._facade.ai_prompt()
        return p or self._facade.ai_prompt()

    @Slot(result=int)
    def analysisCount(self) -> int:  # noqa: N802
        return len(self._ai_analysis)

    # 分析条数必须是带 notify 的属性：之前只有 analysisCount() 这个 Slot，
    # QML 的 `enabled: analysisCount() > 0` 绑定没有任何可追踪依赖，而
    # aiBusyChanged 又在 _ai_analysis 更新之前发出，于是「送审」按钮永远灰着。
    @Property(int, notify=analysisChanged)
    def analysisReady(self) -> int:  # noqa: N802
        return len(self._ai_analysis)

    @Slot()
    def refreshUsage(self) -> None:  # noqa: N802
        """刷新 token 快照（供窗口定时器轮询后台扫描的累计消耗）。"""
        self._note_usage()

    def _note_usage(self) -> None:
        """记录最近一次模型的 token 用量（后端不返回时也是空 dict）。"""
        usage: dict = {}
        getter = getattr(self._facade, "llm_usage", None)
        if callable(getter):
            try:
                usage = dict(getter() or {})
            except Exception:  # noqa: BLE001 —— 用量统计绝不影响主流程
                usage = {}
        self._ai_usage = usage
        if usage.get("calls"):
            self._ai_calls += int(usage["calls"])
            self._ai_total_tokens += int(usage.get("total_tokens") or 0)
        # 进程台账（本地 / 网络 API 分开）供界面显示累计花费
        try:
            from localdigest.llm.backends import usage_ledger
            self._usage_ledger = usage_ledger()
        except Exception:  # noqa: BLE001
            self._usage_ledger = {}
        self.aiUsageChanged.emit()

    @Property(str, notify=aiUsageChanged)
    def aiUsageText(self) -> str:  # noqa: N802
        u = self._ai_usage
        if not u or not u.get("calls"):
            return ""
        if not u.get("reported"):
            return "本次调用未返回用量（该后端不统计 token）"
        return (f"本次：输入 {int(u.get('prompt_tokens') or 0)}"
                f" · 输出 {int(u.get('completion_tokens') or 0)}"
                f" · 合计 {int(u.get('total_tokens') or 0)} tokens")

    @Property(str, notify=aiUsageChanged)
    def aiUsageTotalText(self) -> str:  # noqa: N802
        if self._ai_calls <= 0:
            return ""
        return f"累计 {self._ai_calls} 次调用 · {self._ai_total_tokens} tokens"

    @Property(str, notify=aiUsageChanged)
    def aiUsageLedgerText(self) -> str:  # noqa: N802
        """按层展示进程累计 token：本地 Ollama 与网络 API 分开。

        后台扫描的 token 也进这份台账（后端每次调用都累加）；窗口定时器调用
        refreshUsage() 把快照同步过来，因此这里能看到手动分析之外的消耗。
        即使尚未发生任何调用也返回 0 次占位，保证界面上始终有一行可读数字。
        """
        ledger = getattr(self, "_usage_ledger", None) or {}
        parts: list[str] = []
        for layer, label in (("local", "本地模型"), ("api", "网络API")):
            u = ledger.get(layer) or {}
            calls = int(u.get("calls") or 0)
            tok = int(u.get("total_tokens") or 0)
            if calls and u.get("reported"):
                parts.append(f"{label} {calls}次/{tok}tok")
            elif calls:
                parts.append(f"{label} {calls}次(无用量)")
            else:
                parts.append(f"{label} 0次")
        return " · ".join(parts)

    @Slot(str, str, result=str)
    def sendAnalysisToReview(self, group: str, sender: str) -> str:  # noqa: N802
        """把分析结果逐条送进审批队列；单条失败不影响其余。"""
        ok = 0
        errors: list[str] = []
        for i, item in enumerate(self._ai_analysis):
            try:
                res = self._facade.submit_review(
                    self._ai_content, (group or "").strip(), (sender or "").strip(),
                    item, sub_index=i)
            except Exception as e:  # noqa: BLE001
                errors.append(f"{type(e).__name__}: {e}")
                continue
            if isinstance(res, dict) and res.get("ok"):
                ok += 1
            else:
                errors.append(str((res or {}).get("error") or "未知错误"))
        self.refreshApprovals()
        self.refreshPendingCount()
        if errors:
            return f"已送审 {ok} 条，失败 {len(errors)} 条：{errors[0]}"
        return f"已送审 {ok} 条，去「审批」页批准/拒绝"

    @Slot(str)
    def chat(self, text: str) -> None:  # noqa: N802
        text = (text or "").strip()
        if not text or self._ai_busy:
            return
        self._set_ai_busy(True)

        def done(result) -> None:
            self._set_ai_busy(False)
            self._note_usage()
            self.aiChatFinished.emit(str(result))

        def fail(message: str) -> None:
            self._set_ai_busy(False)
            self._note_usage()
            self.aiChatFinished.emit(f"（调用失败：{message}）")

        self.run_task(lambda: self._facade.chat(text), on_done=done, on_fail=fail)

    # ---------------------------------------------------------- 日历
    @Property("QVariantList", notify=calendarChanged)
    def calendarCells(self) -> list:  # noqa: N802
        return self._calendar_rows

    @Property(str, notify=calendarChanged)
    def calendarMonth(self) -> str:  # noqa: N802
        from datetime import date

        if self._calendar_month:
            return self._calendar_month
        return date.today().isoformat()[:7]

    @Property(str, notify=calendarChanged)
    def calendarSelectedDay(self) -> str:  # noqa: N802
        return self._selected_day or ""

    @Property(str, notify=calendarChanged)
    def calendarDayHeader(self) -> str:  # noqa: N802
        day = self._selected_day or ""
        if len(day) == 10:
            return f"{day[:4]}年{day[5:7]}月{day[8:10]}日 的待办"
        return ""

    @Slot()
    def refreshCalendar(self) -> None:  # noqa: N802
        """重算月份网格 + 当天列表；与 Widgets 版一样在内容未变时不动。"""
        from datetime import date

        today = date.today().isoformat()
        if not self._selected_day:
            self._selected_day = today
        self._calendar_rows = build_month_grid(
            self.calendarMonth, today, self._marked_dates())
        self.calendarChanged.emit()
        self.refreshCalendarDay()

    def _marked_dates(self) -> set[str]:
        """所有有截止日期的待办日期（YYYY-MM-DD），含已完成。

        与待办页共用账号过滤，保证「日历高亮」和「当天列表 / 待办页」是同一批数据。
        """
        out: set[str] = set()
        allowed = self._visible_accounts()
        for t in self._facade.list_todos(limit=1000):
            if t.get("account") and str(t.get("account")) not in allowed:
                continue
            due = t.get("due_at")
            if due:
                s = str(due)[:10]
                if len(s) == 10:
                    out.add(s)
            # 报名类的动作日也要高亮（如今天报名、活动在下周）
            action = t.get("action_date")
            if action:
                s = str(action)[:10]
                if len(s) == 10:
                    out.add(s)
        return out

    @Slot(str)
    def selectDay(self, day: str) -> None:  # noqa: N802
        if len(day) != 10 or day == self._selected_day:
            return
        self._selected_day = day
        self.calendarChanged.emit()
        self.refreshCalendarDay()

    @Slot(int)
    def shiftMonth(self, delta: int) -> None:  # noqa: N802
        """翻月（-1 / +1）；切到别的月份时清空选中日，避免选中日不在网格里。"""
        from datetime import date

        base = date.fromisoformat(self.calendarMonth + "-01")
        month = base.month - 1 + delta
        year = base.year + month // 12
        month = month % 12 + 1
        self._calendar_month = f"{year:04d}-{month:02d}"
        if (self._selected_day or "")[:7] != self._calendar_month:
            self._selected_day = self._calendar_month + "-01"
        self._calendar_rows = build_month_grid(
            self._calendar_month, date.today().isoformat(), self._marked_dates())
        self.calendarChanged.emit()
        self.refreshCalendarDay()

    @Slot()
    def goToday(self) -> None:  # noqa: N802
        from datetime import date

        today = date.today().isoformat()
        self._calendar_month = today[:7]
        self._selected_day = today
        self._calendar_rows = build_month_grid(today[:7], today, self._marked_dates())
        self.calendarChanged.emit()
        self.refreshCalendarDay()

    @Property(str, notify=calendarChanged)
    def calendarMonthTitle(self) -> str:  # noqa: N802
        m = self.calendarMonth
        return f"{m[:4]}年{m[5:7]}月" if len(m) == 7 else m

    @Slot()
    def refreshCalendarDay(self) -> None:  # noqa: N802
        """当天待办列表：复用 TodosModel，按 24 小时时刻排序并标注时间分割线。"""
        day = self._selected_day or ""
        if len(day) != 10:
            self._calendar_day_model.set_rows([])
            return
        allowed = self._visible_accounts()
        rows = [t for t in self._facade.list_todos(view="all", limit=1000)
                if str(t.get("due_at") or "")[:10] == day
                and (not t.get("account") or str(t.get("account")) in allowed)]

        def _clock(t: dict) -> str:
            """due_at 的 HH:MM；日终占位 23:59 视为「无具体时刻」。"""
            s = str(t.get("due_at") or "")
            clock = s[11:16] if len(s) >= 16 and s[10] in ("T", " ") else ""
            if not re.fullmatch(r"\d{2}:\d{2}", clock):
                return ""
            return "" if clock in ("00:00", "23:59") else clock

        def _day_sort(t: dict) -> tuple:
            clock = _clock(t)
            # 有具体时刻的按时刻升序在前；无时刻的排后面，组内沿用 todo_sort_key。
            return (0 if clock else 1, clock, todo_sort_key(t))

        rows.sort(key=_day_sort)
        # 相邻两条时刻不同 → 在这一条挂分割线文案；无时刻项的分割线为「全天」。
        prev: str | None = None
        for t in rows:
            clock = _clock(t)
            key = clock or "__none__"
            if key != prev:
                t["time_divider"] = clock or "全天"
                prev = key
            else:
                t["time_divider"] = ""
        self._calendar_day_model.set_rows(rows)

    # ---------------------------------------------------------- 会话 / 监听
    def _update_monitor_scope(self, peers, monitored) -> None:
        """缓存首启空态；getter 不读配置，避免 effective_peers 的迁移副作用。"""
        empty = (not peers) or (not monitored)
        if empty != self._monitor_scope_empty:
            self._monitor_scope_empty = empty
            self.monitorScopeChanged.emit()

    @Slot()
    def refreshPeers(self) -> None:  # noqa: N802
        peers = self._facade.list_peers()
        ranges = {}
        try:
            ranges = self._facade.monitor_peer_ranges() or {}
        except (AttributeError, Exception):  # 兼容未提供该接口的 fake facade
            ranges = {}
        identities = {}
        try:
            identities = self._facade.peer_identities() or {}
        except (AttributeError, Exception):  # 兼容未提供该接口的 fake facade
            identities = {}
        monitored = self._facade.monitor_peers()
        # 即使下面的模型签名去重命中，也要刷新首启引导状态。
        self._update_monitor_scope(peers, monitored)
        # 内容签名去重：切页/重复刷新时若会话与配置都没变，跳过 set_peers。
        # beginResetModel 会重建全部 ListView 委托，是切页卡顿的另一半来源。
        sig = json.dumps({
            "peers": [[p.get("peer"), p.get("name"), p.get("kind"),
                       p.get("source")] for p in peers],
            "monitored": sorted(str(x) for x in (monitored or ())),
            "ranges": ranges,
            "identities": identities,
        }, sort_keys=True, default=str, ensure_ascii=False)
        if sig == self._peers_sig:
            return
        self._peers_sig = sig
        self._peers.set_peers(peers, monitored, ranges, identities)
        self.peersChanged.emit()

    @Slot(int)
    def togglePeer(self, row: int) -> None:  # noqa: N802
        self._peers.toggle(row)

    @Slot(int, str, str)
    def setPeerIdentity(self, row: int, names: str, role: str) -> None:  # noqa: N802
        """设置某会话「我的身份」（本地状态，保存监听范围时一并落盘）。"""
        self._peers.set_identity(row, names, role)

    @Slot(bool)
    def setAllPeers(self, checked: bool) -> None:  # noqa: N802
        self._peers.set_all_checked(checked)

    @Slot(str)
    def setPeerSourceFilter(self, source: str) -> None:  # noqa: N802
        """监听范围按来源分栏："" / "qq" / "wechat" / "dingtalk"。"""
        self._peers.set_source_filter(source)

    @Slot(str)
    def setPeerKeyword(self, keyword: str) -> None:  # noqa: N802
        """监听范围按会话名过滤（Python 端过滤，QML 不再用 visible）。"""
        self._peers.set_keyword(keyword)

    @Slot(result=bool)
    def saveMonitorPeers(self) -> bool:  # noqa: N802
        keys = self._peers.checked_keys()
        self._facade.save_monitor_peers(keys, self._facade.monitor_start_time())
        self._persist_peer_ranges()
        self._persist_peer_identities()
        self.refreshPeers()  # 保存后立刻刷新首启引导状态
        self.toast.emit(f"监听范围已保存（{len(keys)} 个会话）")
        return True

    # ---------------------------------------------------------- 账号 / 解密
    @Slot(result="QVariantList")
    def knownAccounts(self) -> list:  # noqa: N802
        """设置页账号下拉：`` [{key, platform, label, present, active}] ``。"""
        out = []
        for platform in ("qq", "wechat", "dingtalk"):
            for a in self._facade.known_accounts(platform):
                key = str(a.get("key") or "")
                out.append({
                    "key": key,
                    "platform": platform,
                    "label": self._facade.account_label(key),
                    "present": self._facade.account_present(a),
                    "active": key == self._facade.active_account(platform),
                })
        return out

    @Slot(str, str)
    def setActiveAccount(self, platform: str, key: str) -> None:  # noqa: N802
        if platform not in ("qq", "wechat", "dingtalk"):
            return
        self._facade.set_active_account(platform, key or None)
        self.refreshTodos()
        self.refreshApprovals()
        self.refreshPeers()  # 换号后会话/监听范围随之变化

    @Slot()
    def decryptCurrentAccount(self) -> None:  # noqa: N802
        """解密必须走 facade；进度用 Signal 回 QML，线程池里跑。"""
        from PySide6.QtCore import Q_ARG, QMetaObject

        def progress(text: str) -> None:
            # 回调发生在工作线程：跨线程只投递信号
            QMetaObject.invokeMethod(
                self, "_emit_decrypt_progress", Qt.QueuedConnection,
                Q_ARG(str, text))

        def job():
            return self._facade.decrypt_current_account(progress)

        def done(result) -> None:
            self.decryptFinished.emit(dict(result or {}))
            errors = (result or {}).get("errors") or []
            if errors:
                self.error.emit("解密有错误：" + "；".join(str(e) for e in errors[:3]))
            else:
                self.toast.emit("解密完成")
            self.refreshPeers()

        self.run_task(job, on_done=done)

    @Slot(str)
    def _emit_decrypt_progress(self, text: str) -> None:
        self.decryptProgress.emit(text)

    @Slot(str)
    def decryptPlatform(self, platform: str) -> None:  # noqa: N802
        """单平台取钥+解密（QQ / 微信 / 钉钉 三按钮入口，线程池里跑）。

        重登确认由 QML 弹窗负责：QQ/微信点击后先弹框，用户完成重登并点确认才调
        本方法；钉钉无需重登，直接调用。
        """
        from PySide6.QtCore import Q_ARG, QMetaObject

        platform = str(platform or "")
        if platform not in ("qq", "wechat", "dingtalk"):
            self.error.emit(f"未知平台：{platform}")
            return

        def progress(text: str) -> None:
            QMetaObject.invokeMethod(
                self, "_emit_platform_decrypt_progress", Qt.QueuedConnection,
                Q_ARG(str, platform), Q_ARG(str, text))

        def job():
            return self._facade.decrypt_platform(platform, progress)

        def done(result) -> None:
            self.decryptPlatformFinished.emit(platform, dict(result or {}))
            errors = (result or {}).get("errors") or []
            label = {"qq": "QQ", "wechat": "微信", "dingtalk": "钉钉"}.get(platform, platform)
            if errors:
                self.error.emit(f"{label}取钥解密有错误：" + "；".join(str(e) for e in errors[:3]))
            else:
                self.toast.emit(f"{label}取钥解密完成")
            self.refreshPeers()
            self.loadSettings()

        self.run_task(job, on_done=done)

    @Slot(str, str)
    def _emit_platform_decrypt_progress(self, platform: str, text: str) -> None:
        self.decryptPlatformProgress.emit(platform, text)

    @Slot(str, result=str)
    def accountDiagnosis(self, platform: str) -> str:  # noqa: N802
        return "\n".join(self._facade.account_diagnosis(platform))

    @Slot()
    def migratePeers(self) -> None:  # noqa: N802
        self._facade.migrate_peers()
        self.refreshPeers()
        self.toast.emit("监听范围已迁移到当前账号")

    # ---------------------------------------------------------- 运行日志（增量）
    @Slot()
    def refreshRunlog(self) -> None:  # noqa: N802
        """首次取尾部若干行；之后按游标只追加新增行。"""
        tail_struct = getattr(self._facade, "runlog_tail_struct", None)
        since_struct = getattr(self._facade, "runlog_since_struct", None)
        if not self._runlog_primed:
            lines = tail_struct(300) if tail_struct else self._facade.runlog_tail(300)
            self._runlog.set_lines(self._filter_runlog(lines))
            self._runlog_seq = int(self._facade.runlog_seq() or 0)
            self._runlog_primed = True
            return
        if since_struct:
            lines, seq = since_struct(self._runlog_seq)
        else:
            lines, seq = self._facade.runlog_since(self._runlog_seq)
        self._runlog_seq = int(seq)
        # 暂停只冻结展示，游标照常推进；恢复时不会补一堆历史行。
        if self._runlog_paused:
            return
        self._runlog.append_lines(self._filter_runlog(lines))

    def _filter_runlog(self, lines) -> list:
        out: list = []
        wanted_level = self._runlog_level
        wanted_layer = self._runlog_layer
        needle = self._runlog_search.strip().lower()
        for item in lines:
            structured = isinstance(item, dict)
            text = item.get("line", "") if structured else str(item)
            level = item.get("level", "") if structured else ""
            layer = item.get("layer", "") if structured else ""
            if self._runlog_only_errors and "[WARN]" not in text and "[ERROR]" not in text:
                continue
            if wanted_level and (f"[{wanted_level}]" not in text
                                 or (level and level != wanted_level)):
                continue
            if wanted_layer:
                actual = layer or parse_runlog_fields(text)["layer"]
                if actual != wanted_layer:
                    continue
            if needle and needle not in text.lower():
                continue
            out.append(item)
        return out

    def _reload_runlog(self) -> None:
        """按当前筛选重新取尾部，并同步游标，后续仍走增量。"""
        active = (self._runlog_only_errors or self._runlog_level
                  or self._runlog_layer or self._runlog_search)
        tail_struct = getattr(self._facade, "runlog_tail_struct", None)
        lines = tail_struct(3000 if active else 300) if tail_struct \
            else self._facade.runlog_tail(3000 if active else 300)
        self._runlog.set_lines(self._filter_runlog(lines))
        self._runlog_seq = int(self._facade.runlog_seq() or 0)
        self._runlog_primed = True

    @Property(bool, notify=runlogFilterChanged)
    def runlogOnlyErrors(self) -> bool:  # noqa: N802
        return self._runlog_only_errors

    @Slot(bool)
    def setRunlogOnlyErrors(self, only_errors: bool) -> None:  # noqa: N802
        """切换级别过滤：重取尾部并按当前游标继续增量。"""
        only_errors = bool(only_errors)
        if only_errors == self._runlog_only_errors:
            return
        self._runlog_only_errors = only_errors
        self.runlogFilterChanged.emit()
        self._reload_runlog()

    @Property(str, notify=runlogSearchChanged)
    def runlogSearch(self) -> str:  # noqa: N802
        return self._runlog_search

    @Slot(str)
    def applyRunlogSearch(self, text: str) -> None:  # noqa: N802
        """日志文本搜索（大小写不敏感），只影响展示。"""
        value = (text or "").strip()
        if value == self._runlog_search:
            return
        self._runlog_search = value
        self.runlogSearchChanged.emit()
        self._reload_runlog()

    @Property(str, notify=runlogLevelChanged)
    def runlogLevel(self) -> str:  # noqa: N802
        return self._runlog_level

    @Slot(str)
    def setRunlogLevel(self, level: str) -> None:  # noqa: N802
        """按 INFO / WARN / ERROR 过滤；空串 = 全部。"""
        value = (level or "").strip().upper()
        if value not in ("", "INFO", "WARN", "ERROR"):
            value = ""
        if value == self._runlog_level:
            return
        self._runlog_level = value
        self.runlogLevelChanged.emit()
        self._reload_runlog()

    @Property(str, notify=runlogLayerChanged)
    def runlogLayer(self) -> str:  # noqa: N802
        return self._runlog_layer

    @Slot(str)
    def setRunlogLayer(self, layer: str) -> None:  # noqa: N802
        """按处理层级过滤；空串 = 全部层级。"""
        value = (layer or "").strip()
        if value == self._runlog_layer:
            return
        self._runlog_layer = value
        self.runlogLayerChanged.emit()
        self._reload_runlog()

    @Slot(result=str)
    def runlogText(self) -> str:  # noqa: N802
        """当前可见日志的整行文本（复制全部）。"""
        return self._runlog.text()

    @Slot()
    def clearRunlog(self) -> None:  # noqa: N802
        self._runlog.clear()

    @Property(bool, notify=runlogPausedChanged)
    def runlogPaused(self) -> bool:  # noqa: N802
        """暂停只冻结日志页展示，后台游标仍推进，恢复时不会补旧行。"""
        return self._runlog_paused

    @Slot(bool)
    def setRunlogPaused(self, paused: bool) -> None:  # noqa: N802
        value = bool(paused)
        if value == self._runlog_paused:
            return
        self._runlog_paused = value
        self.runlogPausedChanged.emit()

    @Slot(str, result=bool)
    def exportRunlog(self, path: str) -> bool:  # noqa: N802
        """把当前可见（含筛选）日志导出为 UTF-8 文本。"""
        try:
            from PySide6.QtCore import QUrl
            local = QUrl(str(path or "")).toLocalFile() or str(path or "")
            if not local:
                return False
            target = Path(local)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(self._runlog.text(), encoding="utf-8")
            self.toast.emit(f"日志已导出：{target.name}")
            return True
        except Exception as e:  # noqa: BLE001
            self.toast.emit(f"日志导出失败：{type(e).__name__}: {e}")
            return False

    @Slot()
    def openLogDir(self) -> None:  # noqa: N802
        """在系统文件管理器中打开日志目录。"""
        try:
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices
            logdir = str(self._facade.runlog_dir())
            QDesktopServices.openUrl(QUrl.fromLocalFile(logdir))
        except Exception as e:  # noqa: BLE001
            self.toast.emit(f"打开日志目录失败：{type(e).__name__}: {e}")

    # ---------------------------------------------------------- 其它动作
    @Slot()
    def scanNow(self) -> None:  # noqa: N802
        def done(result) -> None:
            self.scanFinished.emit(dict(result or {}))
            self.toast.emit("扫描完成")
            self.refreshTodos()
            self.refreshApprovals()

        self.run_task(self._facade.scan, on_done=done)

    @Slot()
    def openSubscription(self) -> None:  # noqa: N802
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        QDesktopServices.openUrl(QUrl(self.subscription_url))

    @Slot(str)
    def openUrl(self, url: str) -> None:  # noqa: N802
        """在默认浏览器打开待办里的报名/详情链接。只放行 http(s)，防恶意协议。"""
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        value = str(url or "").strip()
        if not value.lower().startswith(("http://", "https://")):
            self.toast.emit("链接协议不受支持（仅允许 http/https）")
            return
        QDesktopServices.openUrl(QUrl(value, QUrl.TolerantMode))

    @Slot(result=bool)
    def exportCalendarIcs(self) -> bool:  # noqa: N802
        """导出全部待办为 .ics 到下载目录，供手机本地 ICS 导入。"""
        from pathlib import Path

        from localdigest.todos import ics, store_sync
        try:
            todos = store_sync.get_todos(view="all", limit=1000)
            body = ics.build_ics(todos).encode("utf-8")
            out = Path.home() / "Downloads" / "localdigest_todos.ics"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(body)  # bytes 写入，避免 Windows 下的 \r\r\n
            self.toast.emit(f"已导出到 {out}")
            return True
        except Exception as exc:  # noqa: BLE001
            self.toast.emit(f"导出失败：{exc}")
            return False

    @Slot(result=str)
    def calendarInfo(self) -> str:  # noqa: N802
        """返回手机日历连接串（JSON）：两种订阅地址 + CalDAV 根地址 + 凭据。

        QML 直接用 JSON.parse 取字段。密码只在自定义组件里掩码显示，
        复制到剪贴板的连接串不含密码（避免敏感信息落到剪贴板历史）。
        """
        import json
        from localdigest import settings
        cfg = settings.get_sync_config()
        return json.dumps({
            "mode": cfg["mode"],
            "subscription_url": self._facade.subscription_url(),
            "caldav_root": (cfg["event_url"] or cfg["caldav_url"] or "").rstrip("/"),
            "event_url": cfg["event_url"],
            "user": cfg["caldav_user"],
            "has_password": bool(cfg["caldav_password"]),
        }, ensure_ascii=False)

    @Slot(str, result=str)
    def testCalendarConnection(self, url: str) -> str:  # noqa: N802
        """测试 CalDAV 集合可达性：PROPFIND Depth:0，返回可读中文结果。"""
        from localdigest import settings as settings_mod
        from localdigest.sync.caldav_client import CaldavClient

        cfg = settings_mod.get_sync_config()
        value = str(url or cfg.get("event_url") or cfg.get("caldav_url") or "").strip()
        if not value:
            return "未填写 CalDAV 地址"
        cli = CaldavClient(value, cfg.get("caldav_user", ""),
                           cfg.get("caldav_password", ""))
        try:
            if not cli.probe():
                return "连接失败：鉴权不通过或集合不存在"
            count = len(cli.list_items())
        except Exception as exc:  # noqa: BLE001
            return f"连接失败：{exc}"
        if count == 0:
            return ("连接成功：集合可访问，但当前有 0 条日程。"
                    "请确认「电脑→手机同步（下行）」已开启并重启程序后等待一轮同步。")
        return f"连接成功：集合可访问，已有 {count} 条日程"

    @Slot(str, result=bool)
    def copyText(self, text: str) -> bool:  # noqa: N802
        from PySide6.QtGui import QGuiApplication

        cb = QGuiApplication.clipboard()
        if cb is None:
            return False
        cb.setText(text or "")
        self.toast.emit("已复制")
        return True
