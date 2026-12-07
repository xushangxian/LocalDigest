"""运行日志：进程内环形缓冲 + 文件落盘，供 GUI 日志栏实时查看。

设计要点：
- 任意线程都能写（后台 worker / 刷新线程 / GUI 主线程）；
- 内存里只保留最近 N 条，GUI 轮询增量拉取，不会因为日志变长而卡；
- 同时追加到 logs/localdigest.log，程序崩溃也能事后查；
- 写失败绝不影响业务（整个写入包在 try 里）。

记录格式：内存与落盘统一为 ``YYYY-MM-DD HH:MM:SS [LEVEL] 内容``。
``detail()`` 写不进 GUI 的大块明细（如完整 prompt），格式同样是带日期的一行块。
主题文件仍按 topic 名落盘，文件名与 ``[TRACE msg#...]`` 文本形态保持不变。
"""

from __future__ import annotations

import re
import sys
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path

from localdigest.config import config

MAX_LINES = 3000                   # 与 GUI RunlogModel(max_rows=3000) 对齐
MAX_BYTES = 10 * 1024 * 1024       # 单文件上限（保留旧默认值）
BACKUP_COUNT = 5                   # 同目录 .1..5 备份（保留旧契约）
RETENTION_DAYS = 14                # 备份/归档保留天数
TOTAL_BUDGET = 200 * 1024 * 1024   # 全部日志总容量上限
ARCHIVE_DIR = "archive"

# 层级标签：按调用方模块绑定，日志正文完全不变（兼容既有 grep）。
# 没绑定的模块归「通用」；模块名来自 sys._getframe，不遍历完整栈，开销可忽略。
LAYER_BY_MODULE = {
    "localdigest.accounts": "账号",
    "localdigest.approval": "审批",
    "localdigest.core.adapters.qq_key": "解密",
    "localdigest.decrypt_service": "解密",
    "localdigest.facade": "界面",
    "localdigest.gui.app": "界面",
    "localdigest.gui.qml_bridge": "界面",
    "localdigest.llm.backends": "AI",
    "localdigest.llm.pipeline": "判定",
    "localdigest.media.enrich": "富化",
    "localdigest.pipeline.collect": "采集",
    "localdigest.processing.store": "判重",
    "localdigest.push": "推送",
    "localdigest.runtime.collector_loop": "采集",
    "localdigest.runtime.snapshots": "解密",
    "localdigest.secret_store": "配置",
    "localdigest.shadow": "影子库",
    "localdigest.todos.store_sync": "写库",
}

# 少数跨模块的强特征前缀，优先于模块绑定（如 pipeline 里的富化/审批日志）。
_LAYER_PREFIXES = (
    ("[富化", "富化"), ("[判重", "判重"), ("[重复", "判重"),
    ("[审批", "审批"), ("[写库", "写库"), ("[推送", "推送"),
    ("[LLM-CALL", "AI"), ("[AI", "AI"),
    ("手动刷新", "采集"), ("扫描完成", "采集"), ("采集轮次", "采集"),
)


def _caller_module() -> str:
    """跳过本模块内的包装函数（warn/error/exception/progress），取真正调用方。"""
    frame = sys._getframe(1)
    while frame is not None and frame.f_globals.get("__name__") == __name__:
        frame = frame.f_back
    return str(frame.f_globals.get("__name__", "")) if frame else ""


def _resolve_layer(module: str, message: str, explicit: str | None) -> str:
    if explicit:
        return str(explicit)
    head = str(message).lstrip()[:24]
    for prefix, layer in _LAYER_PREFIXES:
        if head.startswith(prefix):
            return layer
    return LAYER_BY_MODULE.get(module, "通用")


_lines: deque[tuple[int, str, dict]] = deque(maxlen=MAX_LINES)
_seq = 0
_lock = threading.RLock()          # 内存缓冲 + 文件写入共用，消除轮转竞态
_limit_lock = threading.Lock()
_limited: dict[tuple, list] = {}   # key -> [窗口起点(monotonic), 计数]
_redact_enabled = False
_redact_checked_at = 0.0


def _log_path() -> Path:
    return Path(config.log_dir) / "localdigest.log"


def _topic_path(topic: str) -> Path:
    return Path(config.log_dir) / f"{topic}.log"


def _redaction_on() -> bool:
    """脱敏默认关；开启时从 settings.json 的 diagnostics.log_redact 读取。"""
    global _redact_enabled, _redact_checked_at
    now = time.monotonic()
    if now - _redact_checked_at < 5.0:
        return _redact_enabled
    _redact_checked_at = now
    try:
        from localdigest import settings
        _redact_enabled = bool(settings.get_log_config().get("redact", False))
    except Exception:  # noqa: BLE001 —— 配置异常时保持上次状态，绝不因日志失败影响业务
        pass
    return _redact_enabled


_REDACT_PATTERNS = (
    (re.compile(r"1[3-9]\d{9}"), "1**********"),
    (re.compile(r"sk-[A-Za-z0-9_\-]{16,}"), "sk-***"),
    (re.compile(r"\b[0-9a-fA-F]{32,}\b"), "<HEX>"),
)


def redact(text: str) -> str:
    """按配置掩码手机号/API key/长 hex；关闭时原样返回（字节级兼容）。"""
    if not _redaction_on():
        return text
    out = str(text)
    for pattern, replacement in _REDACT_PATTERNS:
        out = pattern.sub(replacement, out)
    return out


def _cleanup(path: Path, stem: str) -> None:
    """过期备份/归档清理 + 200MB 总预算；绝不删当前活动文件。"""
    try:
        logdir = path.parent
        cutoff = time.time() - RETENTION_DAYS * 86400
        candidates: list[Path] = []
        for p in logdir.iterdir():
            if not p.is_file():
                continue
            name = p.name
            if name == f"{stem}.log" or not name.startswith(stem + ".log"):
                continue
            if p.stat().st_mtime < cutoff:
                try:
                    p.unlink()
                except OSError:
                    pass
                continue
            candidates.append(p)
        archive = logdir / ARCHIVE_DIR / stem
        if archive.is_dir():
            for p in archive.iterdir():
                if p.is_file() and p.stat().st_mtime < cutoff:
                    try:
                        p.unlink()
                    except OSError:
                        pass
                elif p.is_file():
                    candidates.append(p)
        total = sum(p.stat().st_size for p in candidates)
        if total > TOTAL_BUDGET:
            for p in sorted(candidates, key=lambda x: x.stat().st_mtime):
                if total <= TOTAL_BUDGET:
                    break
                try:
                    size = p.stat().st_size
                    p.unlink()
                    total -= size
                except OSError:
                    pass
    except OSError:
        pass


def _append(stamped: str, topic: str | None) -> None:
    """Rotate-by-size append; write failures never affect business."""
    path = _topic_path(topic) if topic else _log_path()
    with _lock:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            stem = path.stem
            incoming = len(stamped.encode("utf-8"))
            if path.exists():
                # 跨天先归档到 logs/archive/<topic>/，当天文件保持固定主文件名，
                # 外部排障文档依赖的 localdigest.log / <topic>.log 契约不变。
                old_day = datetime.fromtimestamp(path.stat().st_mtime).date()
                if old_day != datetime.now().date():
                    archive = path.parent / ARCHIVE_DIR / stem
                    archive.mkdir(parents=True, exist_ok=True)
                    target = archive / f"{stem}_{old_day.isoformat()}.log"
                    if not target.exists():
                        path.rename(target)
                    else:
                        with target.open("a", encoding="utf-8") as f:
                            f.write(path.read_text(encoding="utf-8"))
                        path.unlink()
            if path.exists() and path.stat().st_size + incoming > MAX_BYTES:
                for i in range(BACKUP_COUNT - 1, 0, -1):
                    src, dst = Path(str(path) + f".{i}"), Path(str(path) + f".{i + 1}")
                    if src.exists():
                        if dst.exists():
                            dst.unlink()
                        src.rename(dst)
                path.rename(str(path) + ".1")
                _cleanup(path, stem)
            with path.open("a", encoding="utf-8") as f:
                f.write(stamped)
        except OSError:
            pass


def log(message: str, level: str = "INFO", topic: str | None = None,
        layer: str | None = None) -> None:
    """写一条运行日志。level: INFO / WARN / ERROR。

    ``topic``：额外再写一份 ``logs/<topic>.log``（如取钥过程写 ``qqkey.log``），
    方便只看某一子系统的完整时间线，而不用在总日志里翻找。
    ``layer``：GUI 展示用的处理层级（采集/判重/判定/审批/写库…）；不写进
    落盘文本，保留 ``[TRACE msg#...]`` 等既有文本契约。缺省按调用模块推断。
    """
    global _seq
    now = datetime.now()
    message = redact(str(message))
    ts = now.strftime("%Y-%m-%d %H:%M:%S")
    line = f"{ts} [{level}] {message}"
    layer_name = _resolve_layer(_caller_module(), message, layer)
    with _lock:
        _seq += 1
        _lines.append((_seq, line, {
            "seq": _seq, "time": ts[11:19], "date": ts[:10],
            "level": level, "topic": topic or "", "layer": layer_name,
            "message": message, "line": line,
        }))
    _append(line + "\n", None)                 # 主日志
    if topic:
        _append(line + "\n", topic)            # topic 双写（保持旧行为）


def warn(message: str, topic: str | None = None,
         layer: str | None = None) -> None:
    log(message, "WARN", topic, layer)


def error(message: str, topic: str | None = None,
          layer: str | None = None) -> None:
    log(message, "ERROR", topic, layer)


def exception(message: str, topic: str | None = None,
              layer: str | None = None) -> None:
    """记录异常并附完整堆栈。只在 except 块里调用，普通 error() 不变。"""
    import traceback
    log(f"{message}\n{traceback.format_exc().rstrip()}", "ERROR", topic, layer)


def detail(content: str, topic: str) -> None:
    """只把大块明细写进 ``logs/<topic>.log``，不进主日志/GUI 日志栏。

    ``log(..., topic=..)`` 是「主日志 + topic 双写」，适合既要在界面看到、
    又要留档的短消息。而 LLM 的完整 prompt / 原始返回动辄上千字，刷进 GUI
    日志栏会把真正的流程信息淹没。这里只落 topic 文件，供事后逐步核对。
    写入失败同样不影响业务。
    """
    stamped = datetime.now().strftime("%Y-%m-%d %H:%M:%S") + " " + redact(str(content)).rstrip() + "\n"
    _append(stamped, topic)


def progress(topic: str, emit=None, *, limit_window: float = 0.0,
             layer: str | None = None):
    """把 ``capture_qq_key`` 之类的进度回调同时写进 GUI 日志与 ``logs/<topic>.log``。

    返回一个可直接当 ``progress=`` 传进去的回调。``limit_window>0`` 时对
    相同进度文本限速（仅影响日志，``emit`` 回调仍每次收到，UI 进度不丢）。
    """
    from localdigest import runlog as _self

    def _emit(message: str) -> None:
        if limit_window > 0:
            _self.log_limited(message, "INFO", topic,
                              key=("progress", topic, message), window=limit_window,
                              layer=layer)
        else:
            _self.log(message, "INFO", topic, layer)
        if emit is not None:
            emit(message)

    return _emit


def log_limited(message: str, level: str = "INFO", topic: str | None = None,
                *, key=None, window: float = 60.0,
                layer: str | None = None) -> bool:
    """高频重复日志限速：窗口内只写首次，到期写一条「重复 N 次」摘要。

    返回 True 表示本次实际落盘。``key`` 缺省用 (level, topic, message) 自身。
    """
    ident = key or (level, topic, str(message))
    now = time.monotonic()
    with _limit_lock:
        rec = _limited.get(ident)
        if rec is None:
            _limited[ident] = [now, 0]
            log(message, level, topic, layer)
            return True
        rec[1] += 1
        if now - rec[0] >= window:
            count = rec[1]
            _limited[ident] = [now, 0]
            log(f"[重复 {count} 次 / {int(window)}s] {message}", level, topic, layer)
            return True
        return False


def log_recovered(key, message: str, level: str = "INFO",
                  topic: str | None = None,
                  layer: str | None = None) -> None:
    """状态恢复时调用：若之前限速过，记一条恢复并清除计数。"""
    with _limit_lock:
        rec = _limited.pop(key, None)
    if rec is not None:
        log(message, level, topic, layer)


def since(seq: int) -> tuple[list[str], int]:
    """返回序号大于 seq 的日志与最新序号（GUI 增量拉取）。"""
    with _lock:
        items = [line for s, line, _ctx in _lines if s > seq]
        return items, _seq


def since_struct(seq: int) -> tuple[list[dict], int]:
    """结构化增量：返回 dict（带真实 topic/level/time），供 GUI 准确分组。"""
    with _lock:
        items = [dict(ctx) for s, _line, ctx in _lines if s > seq]
        return items, _seq


def current_seq() -> int:
    with _lock:
        return _seq


def tail(n: int = 300) -> list[str]:
    with _lock:
        return [line for _, line, _ctx in list(_lines)[-n:]]


def tail_struct(n: int = 300) -> list[dict]:
    """结构化尾部，供 GUI 首屏建立基线。"""
    with _lock:
        return [dict(ctx) for _, _line, ctx in list(_lines)[-n:]]
