"""P3 历史样本回填：只落脱敏样本，不建待办/推送/台账。"""
import importlib.util
import sqlite3
import time
from pathlib import Path

import pytest

from localdigest import account_context, shadow
from localdigest.core.parsers.messages import Message
from localdigest.llm.backends import FakeBackend
from localdigest.todos.store import SCHEMA

# tools/ 不是包，用文件路径加载模块
_TOOL = Path(__file__).resolve().parents[1] / "tools" / "backfill_samples.py"
_spec = importlib.util.spec_from_file_location("backfill_samples", _TOOL)
bf = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bf)


@pytest.fixture(autouse=True)
def _restore_account():
    """回填会 set_account，测试结束恢复，避免污染其它模块（approval 等）。"""
    before = account_context.get_account()
    yield
    account_context.set_account(before)


class FakeNames:
    def qq_names(self):
        return {"g1": "测试群"}

    def wechat_names(self):
        return {}

    def dingtalk_names(self):
        return {}


def _conn():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.executescript(SCHEMA)
    shadow.ensure_schema(c)
    return c


def _msg(mid, text, ts=None):
    return Message(table="group", msg_id=mid, time=ts or int(time.time()),
                   peer="g1", sender_uid="u1", sender_nick="张三",
                   elem_type=1, text=text, raw=b"")


class _Judge:
    """跳过真实后端，直接返回给定判定（模拟 analyze_message）。"""
    def __init__(self, notices):
        self.notices = notices

    def analyze(self, msg, gname, prompt_tpl=None, my_identity=None):
        return self.notices


def test_backfill_rule_negative_and_llm_sample(monkeypatch):
    """规则命中落负样本；其余走判定落样本；都不建待办。"""
    c = _conn()
    msgs = [_msg(1, "收到"), _msg(2, "明天下午3点在会议室开会，请准时参加")]
    monkeypatch.setattr(bf, "_connect", lambda _p: c)
    monkeypatch.setattr(bf, "build_pipeline_ports", lambda: {
        "source": _FakeSource([("qq", m) for m in msgs]),
        "group_names": FakeNames(), "identities": {},
        "qq_account": "q1", "wechat_account": "", "dingtalk_account": "",
    })
    monkeypatch.setattr(bf, "analyze_message",
                        lambda backend, msg, gname, tpl, my_identity=None: [
                            {"is_notice": True, "title": "开会", "time_expr": "明天下午3点"}])
    monkeypatch.setattr(bf, "prompts", _FakePrompts())
    monkeypatch.setattr(bf, "make_backend", lambda: object())

    stats = bf.run(days=30, limit=0, max_llm=0, dry_run=False, peers=None,
                   db_path=":memory:")
    assert stats["rule_negative"] == 1, "收到 → 规则负样本"
    assert stats["llm_calls"] == 1 and stats["llm_positive"] == 1
    rows = c.execute("SELECT * FROM ml_training_data").fetchall()
    assert len(rows) == 2
    assert {r["source"] for r in rows} == {"rule", "llm"}
    # 没有建任何待办
    assert c.execute("SELECT count(*) FROM todos").fetchone()[0] == 0
    # 脱敏：发送者昵称不落原文
    assert all("张三" not in r["window_text"] for r in rows)


def test_backfill_is_idempotent(monkeypatch):
    """同一批消息重复跑不叠加样本。"""
    c = _conn()
    msgs = [_msg(1, "收到")]
    monkeypatch.setattr(bf, "_connect", lambda _p: c)
    monkeypatch.setattr(bf, "build_pipeline_ports", lambda: {
        "source": _FakeSource([("qq", m) for m in msgs]),
        "group_names": FakeNames(), "identities": {},
        "qq_account": "q1", "wechat_account": "", "dingtalk_account": "",
    })
    for _ in range(2):
        bf.run(days=30, limit=0, max_llm=0, dry_run=False, peers=None,
               db_path=":memory:")
    assert c.execute("SELECT count(*) FROM ml_training_data").fetchone()[0] == 1


def test_dry_run_writes_nothing(monkeypatch):
    c = _conn()
    msgs = [_msg(1, "收到"), _msg(2, "明天下午3点开会")]
    monkeypatch.setattr(bf, "_connect", lambda _p: c)
    monkeypatch.setattr(bf, "build_pipeline_ports", lambda: {
        "source": _FakeSource([("qq", m) for m in msgs]),
        "group_names": FakeNames(), "identities": {},
        "qq_account": "q1", "wechat_account": "", "dingtalk_account": "",
    })
    stats = bf.run(days=30, limit=0, max_llm=0, dry_run=True, peers=None,
                   db_path=":memory:")
    assert stats["rule_negative"] == 1
    assert stats["llm_calls"] == 1
    assert c.execute("SELECT count(*) FROM ml_training_data").fetchone()[0] == 0


class _FakeSource:
    def __init__(self, items):
        self._items = items

    def peers(self, only_peers=None, min_time=None):
        items = [m for p, m in self._items if p == "qq"]
        if min_time:
            items = [m for m in items if int(getattr(m, "time", 0) or 0) >= min_time]
        return items

    def wechat_messages(self, only_peers=None, min_time=None):
        return [m for p, m in self._items if p == "wechat"]

    def dingtalk_messages(self, only_peers=None):
        return None


class _FakePrompts:
    def effective_prompt(self):
        return "prompt"
