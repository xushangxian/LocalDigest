"""P2-E 多对多溯源：一条待办可关联多条来源消息，幂等且老库兼容。"""
import sqlite3

from localdigest.todos.store import (SCHEMA, ensure_schema_sync,
                                     link_todo_message, todo_sources)


def _conn(full=True):
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    if full:
        c.executescript(SCHEMA)
    return c


def test_link_and_query():
    c = _conn()
    link_todo_message(c, "t1", "msg-original", "acct", "source")
    link_todo_message(c, "t1", "msg-correction", "acct", "correction")
    src = todo_sources(c, "t1")
    assert {r["message_key"] for r in src} == {"msg-original", "msg-correction"}
    roles = {r["message_key"]: r["role"] for r in src}
    assert roles["msg-original"] == "source"
    assert roles["msg-correction"] == "correction"


def test_link_is_idempotent():
    c = _conn()
    link_todo_message(c, "t1", "m1")
    link_todo_message(c, "t1", "m1")
    assert len(todo_sources(c, "t1")) == 1


def test_empty_key_noop():
    c = _conn()
    link_todo_message(c, "t1", None)
    link_todo_message(c, "", "m1")
    assert todo_sources(c, "t1") == []


def test_legacy_db_no_table_no_crash():
    """老库缺 todo_message_links 表：link/sources 静默跳过，不抛异常。"""
    c = _conn(full=False)
    c.execute("CREATE TABLE todos (id TEXT PRIMARY KEY, title TEXT)")
    link_todo_message(c, "t1", "m1")  # 不应抛
    assert todo_sources(c, "t1") == []


def test_ensure_schema_sync_creates_links_table():
    c = _conn(full=False)
    ensure_schema_sync(c)
    link_todo_message(c, "t1", "m1")
    assert len(todo_sources(c, "t1")) == 1


def test_approval_write_links_source(monkeypatch):
    """approval.approve 落库时写入溯源关联。"""
    from localdigest import approval
    # approve 内部会 conn.close()，用共享内存 URI 让后续查询能重开同一库
    uri = "file:approval_links_test?mode=memory&cache=shared"
    c = sqlite3.connect(uri, uri=True)
    c.row_factory = sqlite3.Row
    c.executescript(SCHEMA)
    c.execute(
        "INSERT INTO analysis_log(message_key, account, table_name, peer, content, "
        "result, analyzed_at, is_notice, title, note, category, importance) "
        "VALUES('mk1','acct','group','g1','明天开会','pending_approval','2026-01-01',1,'开会','','other','mid')")
    c.commit()
    def _new_conn():
        cc = sqlite3.connect(uri, uri=True)
        cc.row_factory = sqlite3.Row
        return cc
    monkeypatch.setattr(approval, "_conn", _new_conn)
    approval.approve("mk1")
    c2 = sqlite3.connect(uri, uri=True)
    c2.row_factory = sqlite3.Row
    src = todo_sources(c2, "agent:mk1")
    assert any(r["message_key"] == "mk1" for r in src)


def test_todo_sources_joins_message_body():
    """详情展示需要正文/发送人/群名/平台，而不是内部 message_key。"""
    c = _conn()
    c.executemany(
        "INSERT INTO analysis_log(message_key, account, table_name, peer, group_name, "
        "sender, content, result, analyzed_at) VALUES(?,?,?,?,?,?,?,?,?)",
        [
            ("m1", "acct", "group", "g1", "班级群", "张老师",
             "12月25日14:00在会议室开会", "approved", "2026-01-01"),
            ("m2", "acct", "wechat", "wx:g2", "项目群", "李老师",
             "会议改到周五", "approved", "2026-01-02"),
        ])
    link_todo_message(c, "t1", "m1", "acct", "source")
    link_todo_message(c, "t1", "m2", "acct", "correction")
    src = todo_sources(c, "t1")
    assert len(src) == 2
    by_key = {r["message_key"]: r for r in src}
    assert by_key["m1"]["source_text"] == "12月25日14:00在会议室开会"
    assert by_key["m1"]["source_sender"] == "张老师"
    assert by_key["m1"]["source_group"] == "班级群"
    assert by_key["m1"]["platform"] == "group"
    assert by_key["m1"]["roleText"] == "原始消息"
    assert by_key["m2"]["roleText"] == "改期消息"


def test_todo_sources_missing_analysis_row_is_tolerated():
    """手动建待办/老数据无对应判定记录：JOIN 为空也不崩。"""
    c = _conn()
    link_todo_message(c, "t1", "m-orphan", "acct")
    src = todo_sources(c, "t1")
    assert len(src) == 1
    assert src[0]["source_text"] is None
    assert src[0]["roleText"] == "原始消息"
