"""P0-12/13/14/15 回归：相似度阈值统一、低相关不物理丢弃、截断可观测、长通知兜底。"""
import sqlite3

from localdigest.llm import pipeline


def _conn():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    from localdigest.todos.store import SCHEMA
    conn.executescript(SCHEMA)
    return conn


# ---------------------------------------------------------------- P0-12
def test_title_similarity_threshold_reads_settings(monkeypatch):
    """三处阈值统一从 settings.batch.title_similarity 读取。"""
    monkeypatch.setattr(
        "localdigest.settings.get_batch_config",
        lambda: {"batch_enabled": False, "cluster_window": 300, "title_similarity": 0.88})
    assert pipeline.title_similarity_threshold() == 0.88


def test_title_similarity_threshold_fallback(monkeypatch):
    """配置读取异常时退回保守默认 0.60，不影响判定。"""
    def _boom():
        raise RuntimeError("settings broken")
    monkeypatch.setattr("localdigest.settings.get_batch_config", _boom)
    assert pipeline.title_similarity_threshold() == 0.60


def test_same_event_uses_configured_threshold(monkeypatch):
    """_same_event 用配置的阈值：0.88 下 0.7 相似度的标题不再视为同一件事。"""
    monkeypatch.setattr(pipeline, "title_similarity_threshold", lambda: 0.88)
    a = {"title": "毕业答辩安排", "due_at": "2026-12-01T00:00:00"}
    b = {"title": "毕业论文答辩", "due_at": "2026-12-01T00:00:00"}
    assert pipeline._same_event(a, b) is False
    monkeypatch.setattr(pipeline, "title_similarity_threshold", lambda: 0.60)
    assert pipeline._same_event(a, b) is True


# ---------------------------------------------------------------- P0-13
def test_pending_queue_filters_low_relevance_by_default(monkeypatch):
    """默认隐藏 unrelated / ignore 的审批项，但记录仍在库里。"""
    from localdigest import approval
    db = "file:p0_13_low_relevance?mode=memory&cache=shared"
    conn = sqlite3.connect(db, uri=True)
    conn.row_factory = sqlite3.Row
    from localdigest.todos.store import SCHEMA
    conn.executescript(SCHEMA)
    conn.executemany(
        "INSERT INTO analysis_log(message_key, table_name, peer, result, analyzed_at, "
        "identity_relevance, suggest_action) VALUES(?,?,?,?,?,?,?)",
        [
            ("k-normal", "group", "g1", "pending_approval", "2026-01-01", "related", "keep"),
            ("k-unrelated", "group", "g1", "pending_approval", "2026-01-02", "unrelated", "ignore"),
            ("k-ignore", "group", "g1", "pending_approval", "2026-01-03", "uncertain", "ignore"),
        ])
    conn.commit()
    def _new_conn():
        c = sqlite3.connect(db, uri=True)
        c.row_factory = sqlite3.Row
        return c
    monkeypatch.setattr(approval, "_conn", _new_conn)
    keys = [r["message_key"] for r in approval.pending_queue()]
    assert "k-normal" in keys
    assert "k-unrelated" not in keys
    assert "k-ignore" not in keys
    # 记录没被物理删除
    total = conn.execute("SELECT count(*) FROM analysis_log").fetchone()[0]
    assert total == 3
    # 开关打开后可查看
    keys_all = [r["message_key"] for r in approval.pending_queue(include_low_relevance=True)]
    assert set(keys_all) == {"k-normal", "k-unrelated", "k-ignore"}
    conn.close()


def test_pending_queue_legacy_columns(monkeypatch):
    """老库缺身份列 → 不过滤，保持旧行为。"""
    from localdigest import approval
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE analysis_log (
            message_key TEXT PRIMARY KEY, table_name TEXT, peer TEXT,
            result TEXT, analyzed_at TEXT, account TEXT DEFAULT '');
        INSERT INTO analysis_log(message_key,table_name,peer,result,analyzed_at)
            VALUES('k1','group','g1','pending_approval','2026-01-01');
    """)
    monkeypatch.setattr(approval, "_conn", lambda: conn)
    assert len(approval.pending_queue()) == 1


# ---------------------------------------------------------------- P0-14
def test_extract_json_array_reports_truncation(monkeypatch):
    """14 条通知 → 保留 12，截断 2 条且写入计数。"""
    from localdigest.llm import pipeline
    pipeline.take_truncation_stats()  # 清零
    arr = [{"title": f"事项{i}", "due_at": "2026-12-01", "note": "x"}
           for i in range(14)]
    import json
    out = pipeline.extract_json_array(json.dumps(arr, ensure_ascii=False))
    assert len(out) == 12
    stats = pipeline.take_truncation_stats()
    assert stats["llm_output"] == 2


def test_notice_to_todo_ops_reports_truncation(monkeypatch):
    """notice_to_todo_ops 侧截断也可观测。"""
    from localdigest.core.parsers.messages import Message
    from localdigest.llm import pipeline
    from localdigest.account_context import set_account
    set_account("p0_14_test")
    pipeline.take_truncation_stats()
    msg = Message(table="group", msg_id=1, time=1000, peer="g1",
                  sender_uid="u", sender_nick="n", elem_type=1,
                  text="test", raw=b"")
    notices = [{"title": f"事项{i}", "due_at": "2026-12-01", "note": "x"}
               for i in range(15)]
    ops = pipeline.notice_to_todo_ops(msg, notices, "群")
    assert len(ops) == 12
    stats = pipeline.take_truncation_stats()
    assert stats["todo_ops"] == 3


# ---------------------------------------------------------------- P0-15
def test_long_notice_key_sentences():
    """超长通知不再直接丢弃：取含时间/事项词的关键句。"""
    from localdigest.llm.fallback import key_sentences, looks_notifiable
    filler = "今天天气很好适合散步 " * 40  # >500 字噪音
    text = filler + "12月25日14:00 在会议室开全体会议，请准时参加。"
    keys = key_sentences(text)
    assert "会议" in keys and len(keys) <= 500
    assert looks_notifiable(text)


def test_rule_based_notice_marks_ambiguous_date():
    """多日期无改期词 → 标低置信。"""
    from localdigest.llm.fallback import rule_based_notice
    out = rule_based_notice("12月1日和12月25日有会议培训，请参加")
    assert out and out[0].get("time_confidence") == 0.5


def test_rule_based_notice_mentions_me():
    """@我 + 事项词 兜底算通知（即使无明确时间词）。"""
    from localdigest.llm.fallback import rule_based_notice
    assert rule_based_notice("@张三 记得参加会议", my_names=("张三",))
