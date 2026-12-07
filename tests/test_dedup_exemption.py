"""定时通知判重豁免：按群/显示名 + 发送者 + 关键词放行，其余判重不变。"""
from __future__ import annotations

from pathlib import Path

from localdigest import settings as settings_mod
from localdigest.core.messages import Message
from localdigest.gui.qml_bridge import Backend
from localdigest.processing.store import ProcessingStore

ROOT = Path(__file__).resolve().parents[1]
QML = ROOT / "localdigest" / "gui" / "qml"


def _msg(msg_id: int, when: int, *, text: str = "晚自习请假：今晚不参加",
         peer: str = "123456", sender: str = "Q群管家") -> Message:
    return Message(table="group", msg_id=msg_id, time=when, peer=peer,
                   sender_uid="u_bot", sender_nick=sender, elem_type=1,
                   text=text, raw=b"")


def _mark_analyzed(store: ProcessingStore, msg: Message) -> None:
    from localdigest.processing.store import message_key
    store.conn.execute(
        "UPDATE processed_messages SET state='analyzed' WHERE message_key=?",
        (message_key(msg),))
    store.conn.commit()


def _exempt(monkeypatch, **overrides):
    item = {"peer": "123456", "sender": "Q群管家", "keyword": "晚自习请假"}
    item.update(overrides)
    monkeypatch.setattr(settings_mod, "get_dedup_config",
                        lambda: {"exemptions": [item]})
    monkeypatch.setattr(settings_mod, "get_peer_identity", lambda key: {})


def test_whitelisted_daily_message_within_window_is_released(monkeypatch):
    """管家 5 分钟后再发同文通知：命中白名单也要放行（每天各建一份）。"""
    _exempt(monkeypatch)
    store = ProcessingStore(":memory:")
    first = _msg(4001, 1_760_000_000)
    assert store.record(first) == "new"
    _mark_analyzed(store, first)
    assert store.record(_msg(4002, 1_760_000_000 + 300)) == "new"


def test_non_matching_message_still_deduped(monkeypatch):
    """白名单只豁免命中项：换个发送者仍按 12 小时窗口判重。"""
    _exempt(monkeypatch)
    store = ProcessingStore(":memory:")
    first = _msg(4101, 1_760_000_000, sender="班长", text="明天下午三点前提交表格")
    assert store.record(first) == "new"
    _mark_analyzed(store, first)
    dup = _msg(4102, 1_760_000_000 + 300, sender="班长",
               text="明天下午三点前提交表格")
    assert store.record(dup) == "unchanged"


def test_group_display_name_can_match(monkeypatch):
    """配置里填会话显示名（如「测试」）而不是群号，也能命中。"""
    _exempt(monkeypatch, peer="测试", sender="", keyword="晚自习请假")
    monkeypatch.setattr(settings_mod, "get_peer_identity",
                        lambda key: {"display": "测试"})
    store = ProcessingStore(":memory:")
    first = _msg(4201, 1_760_000_000)
    assert store.record(first) == "new"
    _mark_analyzed(store, first)
    assert store.record(_msg(4202, 1_760_000_000 + 60)) == "new"


def test_same_message_still_idempotent_when_exempt(monkeypatch):
    """豁免不等于关判重：同一条消息下一轮扫描仍返回 unchanged。"""
    _exempt(monkeypatch)
    store = ProcessingStore(":memory:")
    msg = _msg(4301, 1_760_000_000)
    assert store.record(msg) == "new"
    _mark_analyzed(store, msg)
    assert store.record(msg) == "unchanged"


def test_config_bad_entries_are_ignored(monkeypatch):
    """设置文件里混入非对象条目不能让豁免判断崩溃。"""
    monkeypatch.setattr(settings_mod, "load_settings", lambda: {
        "dedup": {"exemptions": ["oops", None, {"peer": "123456", "keyword": "请假"}]}})
    cfg = settings_mod.get_dedup_config()
    assert cfg["exemptions"] == [{"peer": "123456", "sender": "", "keyword": "请假"}]


# ------------------------------------------------------------------ 设置页桥接
class _FakeFacade:
    def __init__(self) -> None:
        self.state = {"dedup": {"exemptions": []}}

    def dedup_config(self) -> dict:
        return {"exemptions": list(self.state["dedup"]["exemptions"])}

    def update_settings(self, patch: dict) -> None:
        self.state.update(patch)


def test_bridge_adds_and_removes_exemption():
    facade = _FakeFacade()
    bridge = Backend(facade)  # type: ignore[arg-type]
    assert bridge.addDedupExempt("123456", "Q群管家", "晚自习请假") is True
    assert facade.state["dedup"]["exemptions"] == [
        {"peer": "123456", "sender": "Q群管家", "keyword": "晚自习请假"}]
    assert bridge.settingsSnapshot()["dedup"]["exemptions"]
    assert bridge.removeDedupExempt(0) is True
    assert facade.state["dedup"]["exemptions"] == []
    assert bridge.addDedupExempt("", "", "") is False


def test_settings_view_exposes_exemption_editor():
    text = (QML / "SettingsView.qml").read_text(encoding="utf-8")
    assert "定时通知判重豁免" in text
    assert "addDedupExempt" in text
    assert "removeDedupExempt" in text
    assert "dedupExemptions" in text
