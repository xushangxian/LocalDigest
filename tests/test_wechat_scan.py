"""P0-17/18 回归：微信媒体类型默认关闭 + min_time 下推 + 区间左闭右开。"""
import hashlib
import sqlite3


def _make_db(path):
    conn = sqlite3.connect(path)
    uname = "528686@chatroom"
    h = hashlib.md5(uname.encode()).hexdigest()
    conn.execute("CREATE TABLE Name2Id (user_name TEXT, is_session INTEGER)")
    conn.execute("INSERT INTO Name2Id VALUES (?,1)", (uname,))
    conn.execute(f"""CREATE TABLE Msg_{h} (
        local_id INTEGER, local_type INTEGER, real_sender_id TEXT,
        create_time INTEGER, message_content BLOB, server_id TEXT)""")
    rows = [
        (1, 1, "u1", 1000, "文本通知".encode(), None),       # 文本
        (2, 34, "u1", 2000, b"voice-meta", "svr1"),          # 语音
        (3, 3, "u1", 3000, b"img", None),                    # 图片
        (4, 43, "u1", 4000, b"video", None),                 # 视频
    ]
    conn.executemany(f"INSERT INTO Msg_{h} VALUES (?,?,?,?,?,?)", rows)
    conn.commit()
    conn.close()
    return uname


def test_media_types_default_off(tmp_path):
    from localdigest.core.adapters.wechat_repo import iter_wechat_messages
    db = tmp_path / "msg_0.db"
    _make_db(db)
    msgs = list(iter_wechat_messages(db))
    types = {m.elem_type for m in msgs}
    assert types == {1, 34}


def test_media_types_on(tmp_path):
    from localdigest.core.adapters.wechat_repo import iter_wechat_messages
    db = tmp_path / "msg_0.db"
    _make_db(db)
    msgs = list(iter_wechat_messages(db, include_media=True))
    types = {m.elem_type for m in msgs}
    assert types == {1, 34, 3, 43}


def test_min_time_pushed_down(tmp_path):
    from localdigest.core.adapters.wechat_repo import iter_wechat_messages
    db = tmp_path / "msg_0.db"
    _make_db(db)
    # 默认媒体关闭 → 只有文本(1)/语音(34)，min_time=2000 下只剩语音 msg_id=2
    msgs = list(iter_wechat_messages(db, min_time=2000))
    assert all(m.time >= 2000 for m in msgs)
    assert {m.msg_id for m in msgs} == {2}
    # 开启媒体后同样下推 min_time
    msgs_all = list(iter_wechat_messages(db, min_time=2000, include_media=True))
    assert {m.msg_id for m in msgs_all} == {2, 3, 4}


def test_range_is_left_closed_right_open():
    """P0-18：区间 [start, end)——start 含、end 不含。"""
    from localdigest.pipeline.collect import in_time_range
    cfg = {"start": 1000, "end": 3000}
    assert in_time_range(1000, cfg) is True    # 左端含
    assert in_time_range(2999, cfg) is True
    assert in_time_range(3000, cfg) is False   # 右端不含（旧实现会误收）
    assert in_time_range(999, cfg) is False
    # 起始留空 → 继承全局 min_time
    assert in_time_range(500, {"end": 3000}, global_min_time=600) is False
    assert in_time_range(600, {"end": 3000}, global_min_time=600) is True


def test_source_paths_report_message_db_count(monkeypatch):
    """跨机日志：根目录存在但 0 个消息库时，界面必须说清，而不是「已找到」。"""
    from localdigest import accounts, settings_store
    from localdigest import facade as facade_mod

    monkeypatch.setattr(settings_store.store, "update", lambda *a, **k: None)
    monkeypatch.setattr(accounts, "refresh_registry", lambda: {})
    monkeypatch.setattr(accounts, "qq_db_candidates", lambda: [])
    monkeypatch.setattr(accounts, "_wechat_root_dirs", lambda: ["xwechat_files"])
    monkeypatch.setattr(accounts, "detect_wechat_accounts", lambda: [
        {"key": "wechat:a", "message_dbs": ["a/message_0.db"]},
        {"key": "wechat:b", "message_dbs": []},
    ])
    monkeypatch.setattr(facade_mod, "_dingtalk_bases", lambda a: [])

    res = facade_mod.LocalFacade().set_source_paths("", r"C:\files\xwechat_files")
    assert res["wechat_ok"] is True          # 根目录确实存在
    assert len(res["wechat_dbs"]) == 1       # 但只有 1 个账号真有库
