"""日志轮转：文件有上限、内存环形缓冲与 GUI 增量拉取不受影响。"""
from pathlib import Path

from localdigest import config as cfgmod
from localdigest import runlog


def test_rotation_creates_backup(monkeypatch, tmp_path):
    logdir = tmp_path / "logs"
    monkeypatch.setattr(cfgmod.config, "log_dir", str(logdir))
    monkeypatch.setattr(runlog, "MAX_BYTES", 80)
    monkeypatch.setattr(runlog, "BACKUP_COUNT", 2)
    for _ in range(8):
        runlog.log("0123456789")
    main = logdir / "localdigest.log"
    assert main.exists()
    assert Path(str(main) + ".1").exists()


def test_memory_buffer_and_since_unchanged(monkeypatch, tmp_path):
    monkeypatch.setattr(cfgmod.config, "log_dir", str(tmp_path))
    seq = runlog.current_seq()
    runlog.log("hello", "WARN")
    items, new_seq = runlog.since(seq)
    assert any("hello" in line for line in items)
    assert new_seq > seq
    assert "hello" in runlog.tail(1)[0]


def test_switch_log_dir_writes_new_file(monkeypatch, tmp_path):
    first, second = tmp_path / "a", tmp_path / "b"
    monkeypatch.setattr(cfgmod.config, "log_dir", str(first))
    runlog.log("one")
    monkeypatch.setattr(cfgmod.config, "log_dir", str(second))
    runlog.log("two")
    assert "one" in (first / "localdigest.log").read_text(encoding="utf-8")
    assert "two" in (second / "localdigest.log").read_text(encoding="utf-8")
    assert "two" not in (first / "localdigest.log").read_text(encoding="utf-8")
