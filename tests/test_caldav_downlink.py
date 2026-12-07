"""CalDAV 下行：本地待办 → VTODO，以及写库钩子防回环。"""
from __future__ import annotations

import sqlite3

import pytest

from localdigest import config as cfgmod
from localdigest import settings
from localdigest.sync import outbox
from localdigest.todos.store import ensure_schema_sync


class FakeClient:
    def __init__(self):
        self.puts: dict[str, str] = {}
        self.deleted: list[str] = []

    def list_items(self):
        class Item:
            def __init__(self, uid):
                self.href = f"/{uid}.ics"
                self.uid = uid
                self.last_modified = ""
        return [Item(uid) for uid in self.puts]

    def put_item(self, uid, body):
        self.puts[uid] = body
        return True

    def delete_item(self, href):
        self.deleted.append(href)
        self.puts.pop(href.rsplit("/", 1)[-1][:-4], None)
        return True


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(cfgmod.config, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "load_settings", lambda: {"sync": {
        "caldav_enabled": True, "caldav_downlink": True,
        "caldav_url": "http://100.107.240.121:5232/localdigest/todos3/",
        "caldav_user": "localdigest"}})
    conn = sqlite3.connect(tmp_path / "digest.sqlite3")
    conn.row_factory = sqlite3.Row
    ensure_schema_sync(conn)
    conn.execute("INSERT INTO todos (id,title,due_at,note,done,updated_at) "
                 "VALUES (?,?,?,?,?,?)",
                 ("t1", "测试，任务", "2026-12-31T18:00:00", "第一行\n第二行", 0,
                  "2026-12-01 00:00:00"))
    conn.commit()
    conn.close()
    return tmp_path / "digest.sqlite3"


def test_build_vtodo_is_single_uid_and_escaped(db):
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    todo = dict(conn.execute("SELECT * FROM todos WHERE id='t1'").fetchone())
    conn.close()
    text = outbox.build_vtodo(todo)
    assert text.count("BEGIN:VTODO") == 1
    assert "SUMMARY:测试，任务" in text
    assert "DESCRIPTION:第一行\\n第二行" in text
    assert "STATUS:NEEDS-ACTION" in text
    assert "DUE;TZID=Asia/Shanghai:20261231T180000" in text
    import vobject
    cal = vobject.readOne(text)
    assert list(cal.components())[0].name == "VTODO"


def test_sync_one_todo_writes_and_records_fingerprint(db):
    cli = FakeClient()
    assert outbox.sync_one_todo("t1", client=cli) is True
    assert "t1@localdigest" in cli.puts
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    row = dict(conn.execute("SELECT * FROM todos WHERE id='t1'").fetchone())
    conn.close()
    assert row["caldav_uid"] == "t1@localdigest"
    assert row["caldav_synced_at"]


def test_sync_downlink_skips_recorded_and_deletes_orphan(db):
    cli = FakeClient()
    outbox.sync_one_todo("t1", client=cli)
    stats = outbox.sync_downlink(client=cli)
    assert stats["put"] == 0  # 已同步且本地未更新 → 防回环跳过
    outbox.sync_one_todo("t1", client=cli, action="delete")
    assert cli.deleted and "t1@localdigest" not in cli.puts


def test_downlink_disabled_skips(db, monkeypatch):
    monkeypatch.setattr(settings, "load_settings", lambda: {})
    stats = outbox.sync_downlink(client=FakeClient())
    assert stats["skipped"] is True


def test_build_vevent_is_single_event_with_alarm(db):
    """下行写的是单个 VEVENT（含 VALARM），手机原生日历才显示。"""
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    todo = dict(conn.execute("SELECT * FROM todos WHERE id='t1'").fetchone())
    conn.close()
    text = outbox.ics.build_vevent(todo)
    assert text.count("BEGIN:VEVENT") == 1
    assert text.count("BEGIN:VTODO") == 0
    assert "BEGIN:VALARM" in text and "TRIGGER:-PT15M" in text
    assert "SUMMARY:测试，任务" in text
    import vobject
    cal = vobject.readOne(text)
    assert list(cal.components())[-1].name == "VEVENT"


def test_done_todo_gets_completed_prefix(db):
    """完成态用 [已完成] 标题前缀表达（VEVENT 在手机日历无勾选框）。"""
    from localdigest.todos import ics as icsmod
    todo = {"id": "x", "title": "报名截止", "due_at": "2026-12-31T18:00:00",
            "done": 1, "done_at": "2026-12-30T10:00:00"}
    text = icsmod.build_vevent(todo)
    assert "SUMMARY:[已完成] 报名截止" in text
    assert "STATUS:CONFIRMED" in text  # VEVENT 不支持 STATUS:COMPLETED
    assert "BEGIN:VALARM" not in text   # 已完成待办不再触发提醒
    assert "UID:x@localdigest" in text  # 前缀不改变 UID，手机端是更新非新增


def test_sync_one_todo_writes_vevent(db):
    """变更钩子写入的是 VEVENT 而非 VTODO。"""
    cli = FakeClient()
    assert outbox.sync_one_todo("t1", client=cli) is True
    assert "BEGIN:VEVENT" in cli.puts["t1@localdigest"]
    assert "BEGIN:VTODO" not in cli.puts["t1@localdigest"]


def test_long_todo_id_uses_stable_short_uid():
    """真实待办 ID 含特殊字符且很长；Radicale 资源名必须短且稳定。"""
    todo_id = "agent:76d17f8a63c488a82a90a73e89be7d56d4bcef2a85d6326b7c7fcc7e23a12b11#b96c65a8ed42"
    first = outbox._uid({"id": todo_id})
    second = outbox._uid({"id": todo_id})
    assert first == second
    assert first.startswith("ld-") and first.endswith("@localdigest")
    assert len(first) < 40
    assert all(ch.isalnum() or ch in "-@." for ch in first)


def test_remote_item_uid_excludes_ics_suffix():
    """PROPFIND href 中的 .ics 是资源扩展名，不是 UID 的一部分。"""
    from localdigest.sync.caldav_client import RemoteItem
    item = RemoteItem(href="/localdigest/events/t1%40localdigest.ics")
    assert item.uid == "t1@localdigest"
