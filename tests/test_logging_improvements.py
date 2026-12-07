"""日志改进：统一格式、结构化字段、异常堆栈、限速、脱敏、轮转清理与路径。"""
import os
import time
from pathlib import Path

from localdigest import config as cfgmod
from localdigest import runlog
from localdigest import settings
from localdigest.gui.qml_bridge import Backend, parse_runlog_fields


def test_memory_and_file_share_full_date_format(monkeypatch, tmp_path):
    monkeypatch.setattr(cfgmod.config, "log_dir", str(tmp_path))
    seq = runlog.current_seq()
    runlog.log("格式检查", "WARN", topic="qqkey")
    items, _ = runlog.since_struct(seq)
    assert len(items) >= 1
    row = items[-1]
    assert len(row["time"]) == 8 and row["date"]
    assert row["level"] == "WARN" and row["topic"] == "qqkey"
    assert row["line"].startswith(row["date"] + " " + row["time"] + " [WARN] ")
    text = (tmp_path / "localdigest.log").read_text(encoding="utf-8")
    assert row["line"] in text
    assert row["line"] in (tmp_path / "qqkey.log").read_text(encoding="utf-8")


def test_exception_records_traceback(monkeypatch, tmp_path):
    monkeypatch.setattr(cfgmod.config, "log_dir", str(tmp_path))
    seq = runlog.current_seq()
    try:
        raise ValueError("堆栈标记-xyz")
    except ValueError:
        runlog.exception("采集轮次异常：ValueError: 堆栈标记-xyz")
    items, _ = runlog.since(seq)
    assert any("Traceback" in line and "堆栈标记-xyz" in line for line in items)


def test_log_limited_dedups_and_recovers(monkeypatch, tmp_path):
    monkeypatch.setattr(cfgmod.config, "log_dir", str(tmp_path))
    key = ("test", "limited", "key")
    runlog._limited.pop(key, None)
    seq = runlog.current_seq()
    assert runlog.log_limited("重复检查", "ERROR", key=key) is True
    assert runlog.log_limited("重复检查", "ERROR", key=key) is False
    runlog._limited[key][0] -= 120
    assert runlog.log_limited("重复检查", "ERROR", key=key) is True
    items, _ = runlog.since(seq)
    assert any("重复 2 次" in line for line in items)
    runlog.log_recovered(key, "重复检查已恢复")
    assert runlog.log_recovered(key, "不应再记") is None
    items, _ = runlog.since(seq)
    assert any("已恢复" in line for line in items)


def test_redaction_default_off_and_toggle(monkeypatch):
    monkeypatch.setattr(settings, "get_log_config", lambda: {"redact": False})
    monkeypatch.setattr(runlog, "_redact_checked_at", 0.0)
    raw = "手机 13800138000 sk-" + "a" * 24
    assert runlog.redact(raw) == raw
    monkeypatch.setattr(settings, "get_log_config", lambda: {"redact": True})
    monkeypatch.setattr(runlog, "_redact_checked_at", 0.0)
    out = runlog.redact(raw)
    assert "13800138000" not in out and "a" * 24 not in out
    assert "1**********" in out and "sk-***" in out


def test_cleanup_removes_old_backups_keeps_active(monkeypatch, tmp_path):
    logdir = tmp_path / "logs"
    logdir.mkdir()
    active = logdir / "localdigest.log"
    active.write_text("now", encoding="utf-8")
    old = Path(str(active) + ".1")
    old.write_text("old", encoding="utf-8")
    past = time.time() - 20 * 86400
    os.utime(old, (past, past))
    runlog._cleanup(active, "localdigest")
    assert active.exists() and not old.exists()


def test_cleanup_enforces_total_budget(monkeypatch, tmp_path):
    logdir = tmp_path / "logs"
    logdir.mkdir()
    active = logdir / "localdigest.log"
    active.write_text("now", encoding="utf-8")
    for i in range(1, 4):
        p = Path(str(active) + f".{i}")
        p.write_bytes(b"x" * 60)
        now = time.time() - i
        os.utime(p, (now, now))
    monkeypatch.setattr(runlog, "TOTAL_BUDGET", 100)
    runlog._cleanup(active, "localdigest")
    assert active.exists()
    assert sum(p.stat().st_size for p in logdir.glob("localdigest.log.*")) <= 100


def test_relative_log_dir_resolves_under_base():
    assert cfgmod._under_base("logs").is_absolute()
    assert cfgmod._under_base("logs").parent == cfgmod.BASE_DIR
    assert cfgmod._under_base(str(Path("C:/tmp/logs"))).is_absolute()


def test_parse_runlog_fields_prefers_real_topic():
    row = {"line": "2026-12-06 14:00:00 [WARN] QQ 密钥缺失", "time": "14:00:00",
           "level": "WARN", "topic": "qqkey", "message": "QQ 密钥缺失"}
    out = parse_runlog_fields(row)
    assert out["source"] == "QQ" and out["level"] == "WARN"
    assert out["time"] == "14:00:00"
    legacy = parse_runlog_fields("2026-12-06 14:00:00 [ERROR] 采集轮次异常：x")
    assert legacy["level"] == "ERROR" and legacy["time"] == "14:00:00"


def test_daily_rotation_archives_previous_day(monkeypatch, tmp_path):
    logdir = tmp_path / "logs"
    logdir.mkdir()
    active = logdir / "localdigest.log"
    active.write_text("昨天的日志", encoding="utf-8")
    past = time.time() - 86400
    os.utime(active, (past, past))
    monkeypatch.setattr(cfgmod.config, "log_dir", str(logdir))
    runlog.log("今天的日志")
    archives = list((logdir / "archive" / "localdigest").glob("*.log"))
    assert archives
    assert "昨天的日志" in archives[0].read_text(encoding="utf-8")
    assert "今天的日志" in active.read_text(encoding="utf-8")


def test_layer_resolution_module_prefix_and_explicit():
    assert runlog._resolve_layer("localdigest.llm.pipeline", "判定完成", None) == "判定"
    assert runlog._resolve_layer("localdigest.llm.pipeline", "[富化 msg#1] 图片", None) == "富化"
    assert runlog._resolve_layer("unknown.module", "普通消息", None) == "通用"
    assert runlog._resolve_layer("localdigest.llm.pipeline", "任意", "审批") == "审批"


def test_structured_layer_is_generated_and_parsed(monkeypatch, tmp_path):
    monkeypatch.setattr(cfgmod.config, "log_dir", str(tmp_path))
    seq = runlog.current_seq()
    runlog.log("跨模块层级显式指定", "INFO", layer="写库")
    items, _ = runlog.since_struct(seq)
    assert items[-1]["layer"] == "写库"
    assert parse_runlog_fields(items[-1])["layer"] == "写库"
    # 落盘文本不带层级，保持既有 grep 契约
    assert "写库" not in (tmp_path / "localdigest.log").read_text(encoding="utf-8")


def test_backend_filters_by_layer():
    class _Facade:
        def appearance(self):
            return {}

        def runlog_tail(self, n=300):
            return []

        def runlog_seq(self):
            return 0

    b = Backend(_Facade())  # type: ignore[arg-type]
    rows = [
        {"line": "2026-12-06 14:00:00 [INFO] 开始采集", "time": "14:00:00",
         "level": "INFO", "topic": "", "layer": "采集", "message": "开始采集"},
        {"line": "2026-12-06 14:00:01 [INFO] 判定完成", "time": "14:00:01",
         "level": "INFO", "topic": "", "layer": "判定", "message": "判定完成"},
    ]
    assert len(b._filter_runlog(rows)) == 2
    b.setRunlogLayer("判定")
    assert b.runlogLayer == "判定"
    assert [r["message"] for r in b._filter_runlog(rows)] == ["判定完成"]
    b.setRunlogLayer("")
    assert len(b._filter_runlog(rows)) == 2
