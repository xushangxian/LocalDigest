"""日历订阅服务：启动可观测、线程异常不静默、URL 日志掩码。"""
import time
from contextlib import contextmanager
from pathlib import Path

from localdigest.gui import app as guiapp
from localdigest import runlog

ROOT = Path(__file__).resolve().parent.parent


def test_mask_url_hides_token():
    url = "http://127.0.0.1:8766/calendar.ics?token=secret-value&a=1"
    masked = guiapp._mask_url(url)
    assert "secret-value" not in masked
    assert "token=***" in masked
    assert "a=1" in masked
    assert guiapp._mask_url("http://127.0.0.1:8766/calendar.ics") == \
        "http://127.0.0.1:8766/calendar.ics"


def test_spawn_writes_exception_to_runlog(monkeypatch):
    errors = []
    monkeypatch.setattr(runlog, "error", lambda msg, topic=None: errors.append(msg))

    def boom():
        raise RuntimeError("boom")

    guiapp._spawn(boom, name="测试线程")
    for _ in range(100):
        if errors:
            break
        time.sleep(0.01)
    assert errors
    assert "测试线程" in errors[0]
    assert "RuntimeError" in errors[0]


def test_probe_calendar_reports_only_after_connect():
    @contextmanager
    def ok_conn(_addr, timeout):
        yield

    def bad_conn(_addr, timeout):
        raise OSError("connection refused")

    ok, bad = [], []
    assert guiapp._probe_calendar(
        "0.0.0.0", 8766, lambda: ok.append(1), lambda: bad.append(1),
        attempts=2, interval=0, connector=ok_conn) is True
    assert ok == [1] and bad == []

    ok, bad = [], []
    assert guiapp._probe_calendar(
        "127.0.0.1", 8766, lambda: ok.append(1), lambda: bad.append(1),
        attempts=2, interval=0, connector=bad_conn) is False
    assert ok == [] and bad == [1]


def test_spec_includes_uvicorn_runtime_imports():
    spec = (ROOT / "LocalDigest.spec").read_text(encoding="utf-8")
    for name in ("uvicorn.loops.asyncio", "uvicorn.protocols.http.h11_impl",
                 "uvicorn.protocols.http.httptools_impl"):
        assert name in spec
