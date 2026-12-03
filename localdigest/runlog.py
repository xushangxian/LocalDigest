"""运行日志：进程内环形缓冲 + 文件落盘，供 GUI 日志栏实时查看。

设计要点：
- 任意线程都能写（后台 worker / 刷新线程 / GUI 主线程）；
- 内存里只保留最近 N 条，GUI 轮询增量拉取，不会因为日志变长而卡；
- 同时追加到 logs/localdigest.log，程序崩溃也能事后查；
- 写失败绝不影响业务（整个写入包在 try 里）。
"""

from __future__ import annotations

import threading
from collections import deque
from datetime import datetime
from pathlib import Path

from localdigest.config import config

MAX_LINES = 2000
MAX_BYTES = 10 * 1024 * 1024   # single-file cap (analysis.log once reached 6.8MB)
BACKUP_COUNT = 5

_lines: deque[tuple[int, str]] = deque(maxlen=MAX_LINES)
_seq = 0
_lock = threading.Lock()


def _log_path() -> Path:
    return Path(config.log_dir) / "localdigest.log"


def _topic_path(topic: str) -> Path:
    return Path(config.log_dir) / f"{topic}.log"


def _append(stamped: str, topic: str | None) -> None:
    """Rotate-by-size append; write failures never affect business."""
    path = _topic_path(topic) if topic else _log_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        incoming = len(stamped.encode("utf-8"))
        if path.exists() and path.stat().st_size + incoming > MAX_BYTES:
            for i in range(BACKUP_COUNT - 1, 0, -1):
                src, dst = Path(str(path) + f".{i}"), Path(str(path) + f".{i + 1}")
                if src.exists():
                    if dst.exists():
                        dst.unlink()
                    src.rename(dst)
            path.rename(str(path) + ".1")
        with path.open("a", encoding="utf-8") as f:
            f.write(stamped)
    except OSError:
        pass


def log(message: str, level: str = "INFO", topic: str | None = None) -> None:
    """写一条运行日志。level: INFO / WARN / ERROR。

    ``topic``：额外再写一份 ``logs/<topic>.log``（如取钥过程写 ``qqkey.log``），
    方便只看某一子系统的完整时间线，而不用在总日志里翻找。
    """
    global _seq
    now = datetime.now()
    ts = now.strftime("%H:%M:%S")
    line = f"{ts} [{level}] {message}"
    with _lock:
        _seq += 1
        _lines.append((_seq, line))
    stamped = now.strftime("%Y-%m-%d ") + line + "\n"
    _append(stamped, None)
    if topic:
        _append(stamped, topic)


def warn(message: str, topic: str | None = None) -> None:
    log(message, "WARN", topic)


def error(message: str, topic: str | None = None) -> None:
    log(message, "ERROR", topic)


def detail(content: str, topic: str) -> None:
    """只把大块明细写进 ``logs/<topic>.log``，不进主日志/GUI 日志栏。

    ``log(..., topic=..)`` 是「主日志 + topic 双写」，适合既要在界面看到、
    又要留档的短消息。而 LLM 的完整 prompt / 原始返回动辄上千字，刷进 GUI
    日志栏会把真正的流程信息淹没。这里只落 topic 文件，供事后逐步核对。
    写入失败同样不影响业务。
    """
    stamped = datetime.now().strftime("%Y-%m-%d %H:%M:%S") + " " + content.rstrip() + "\n"
    _append(stamped, topic)


def progress(topic: str, emit=None):
    """把 ``capture_qq_key`` 之类的进度回调同时写进 GUI 日志与 ``logs/<topic>.log``。

    返回一个可直接当 ``progress=`` 传进去的回调。
    """
    from localdigest import runlog as _self

    def _emit(message: str) -> None:
        _self.log(message, "INFO", topic)
        if emit is not None:
            emit(message)

    return _emit


def since(seq: int) -> tuple[list[str], int]:
    """返回序号大于 seq 的日志与最新序号（GUI 增量拉取）。"""
    with _lock:
        items = [line for s, line in _lines if s > seq]
        return items, _seq


def current_seq() -> int:
    with _lock:
        return _seq


def tail(n: int = 300) -> list[str]:
    with _lock:
        return [line for _, line in list(_lines)[-n:]]
