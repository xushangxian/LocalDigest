"""CalDAV 上行：手机勾选完成 / 取消勾选 / 删除 → 本地待办。"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from localdigest import config as cfgmod
from localdigest import settings
from localdigest.sync import service
from localdigest.sync.caldav_client import RemoteItem
from localdigest.todos.store import ensure_schema_sync


class FakeClient:
    def __init__(self, items: dict[str, str]):
        self.items = items

    def list_items(self):
        return [RemoteItem(href=f"/todos/{uid}.ics",
                           last_modified=(datetime.now(timezone.utc) + timedelta(days=1))
                           .strftime("%a, %d %b %Y %H:%M:%S GMT"))
                for uid in self.items]

    def get_item(self, href):
        return self.items[href.rsplit("/", 1)[-1][:-4]]


def _vtodo(uid: str, status: str) -> str:
    return (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//test//CN\r\n"
        "BEGIN:VTODO\r\n"
        f"UID:{uid}\r\n"
        f"DTSTAMP:{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}\r\n"
        f"DUE;TZID=Asia/Shanghai:20261231T180000\r\n"
        "SUMMARY:测试任务\r\n"
        f"STATUS:{status}\r\n"
        "END:VTODO\r\nEND:VCALENDAR\r\n"
    )


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(cfgmod.config, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "load_settings", lambda: {"sync": {
        "caldav_enabled": True, "uplink": True,  # 上行逻辑仍可测；生产默认关
        "caldav_url": "http://100.107.240.121:5232/localdigest/todos3/",
        "caldav_user": "localdigest", "caldav_password": "pw"}})
    conn = sqlite3.connect(tmp_path / "digest.sqlite3")
    ensure_schema_sync(conn)
    conn.execute(
        "INSERT INTO todos (id,title,due_at,done,updated_at,caldav_uid,caldav_synced_at,"
        "caldav_remote_modified) VALUES (?,?,?,?,?,?,?,?)",
        ("t1", "任务一", "2026-12-31T18:00:00", 0, "2026-12-01 00:00:00",
         "t1@localdigest", "2026-12-01 00:00:00", "2026-12-01 00:00:00"))
    conn.execute(
        "INSERT INTO todos (id,title,due_at,done,updated_at,caldav_uid,caldav_synced_at,"
        "caldav_remote_modified) VALUES (?,?,?,?,?,?,?,?)",
        ("t2", "任务二", "2026-12-31T18:00:00", 0, "2026-12-01 00:00:00",
         "t2@localdigest", "2026-12-02 00:00:00", "2026-12-02 00:00:00"))
    conn.commit()
    conn.close()
    return tmp_path / "digest.sqlite3"


def _row(db, todo_id):
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute("SELECT * FROM todos WHERE id=?", (todo_id,)).fetchone()
    finally:
        conn.close()


def test_completed_updates_local(db):
    client = FakeClient({"t1@localdigest": _vtodo("t1@localdigest", "COMPLETED")})
    stats = service.sync_once(client=client)
    assert stats["completed"] == 1
    r = _row(db, "t1")
    assert r["done"] == 1 and r["done_at"]  # done / done_at
    assert _row(db, "t2")["removed"] == 1  # t2 远端消失 → removed


def test_deleted_remote_soft_deletes(db):
    client = FakeClient({})
    stats = service.sync_once(client=client)
    assert stats["removed"] == 2
    assert _row(db, "t1")["removed"] == 1 and _row(db, "t2")["removed"] == 1


def test_needs_action_reopens_completed(db):
    conn = sqlite3.connect(db)
    conn.execute("UPDATE todos SET done=1, done_at='2026-12-03 00:00:00', "
                 "caldav_remote_modified='2026-12-01 00:00:00' WHERE id='t1'")
    conn.commit()
    conn.close()
    client = FakeClient({"t1@localdigest": _vtodo("t1@localdigest", "NEEDS-ACTION")})
    stats = service.sync_once(client=client)
    assert stats["reopened"] == 1
    r = _row(db, "t1")
    assert r["done"] == 0 and r["done_at"] is None


def test_disabled_skips(db, monkeypatch):
    monkeypatch.setattr(settings, "load_settings", lambda: {})
    stats = service.sync_once(client=FakeClient({}))
    assert stats["skipped"] is True and stats["reason"] == "disabled"


def test_uplink_off_by_default_skips(db, monkeypatch):
    """用户明确「不要回滚」：uplink 默认关，即便总开关开也不回写手机改动。"""
    monkeypatch.setattr(settings, "load_settings", lambda: {"sync": {
        "caldav_enabled": True,
        "caldav_url": "http://100.107.240.121:5232/localdigest/events/",
        "caldav_user": "localdigest"}})  # 未写 uplink → 默认 False
    client = FakeClient({"t1@localdigest": _vtodo("t1@localdigest", "COMPLETED")})
    stats = service.sync_once(client=client)
    assert stats["skipped"] is True and stats["reason"] == "disabled"
    assert _row(db, "t1")["done"] == 0
