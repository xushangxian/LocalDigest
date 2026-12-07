"""采集生命周期：互斥、定时循环、单轮容错、密钥补抓。

不变量 6（「修改 collect_once 的并发必须保留互斥锁」）在本模块兑现：
互斥锁由 :class:`CollectorLock` 显式持有，纯管道 ``pipeline.collect`` 不加锁。
"""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from localdigest import runlog, settings
from localdigest.config import config
from localdigest.pipeline.adapters import (
    BackendJudge, EmptySource, NamesAdapter, ProcessingLedger, PushAdapter,
    QQWechatSource, SqlTodoRepo,
)
from localdigest.pipeline.collect import CollectResult, collect_once
from localdigest.runtime.snapshots import (
    auto_capture_qq_key, refresh_dingtalk_snapshot, refresh_snapshot,
    refresh_wechat_snapshot,
)


class CollectorLock:
    """非阻塞互斥：抢不到锁直接返回 busy，而不是排队（轮询场景如此更合理）。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()

    @contextmanager
    def try_acquire(self) -> Iterator[bool]:
        got = self._lock.acquire(blocking=False)
        try:
            yield got
        finally:
            if got:
                self._lock.release()

    def acquire(self, timeout: float | None = None) -> bool:
        return self._lock.acquire(timeout=timeout) if timeout is not None \
            else self._lock.acquire(blocking=False)

    def release(self) -> None:
        self._lock.release()


# 进程级单例锁：GUI 托盘「立即扫描」与服务端各自调用也共享同一把锁
COLLECT_LOCK = CollectorLock()


# ---------------------------------------------------------------- 数据源组装

def make_backend():
    """按设置造 LLM 后端。

    转发到 ``worker.make_backend`` 以保留「测试 monkeypatch worker.make_backend
    即可替换后端」的既有约定（否则 runtime 里会绕过补丁、真去打网络）。
    """
    from localdigest import worker

    if worker.make_backend is not make_backend:
        return worker.make_backend()

    from localdigest.llm import backends

    cfg = settings.get_llm_config()
    return backends.build_backend(
        cfg["backend"],
        cfg["ollama_endpoint"], cfg["ollama_model"],
        cfg["openai_endpoint"], cfg["openai_model"], cfg["openai_api_key"],
    )


def _load_group_names(msg_db_path: str | Path) -> dict[str, str]:
    import json

    from localdigest.core.adapters.qq_repo import load_peer_names

    names = load_peer_names(msg_db_path)
    gj = Path(config.group_names_file)
    if gj.exists():
        try:
            names.update(json.loads(gj.read_text(encoding="utf-8")))
        except (json.JSONDecodeError, OSError):
            pass
    return names


def _wechat_names(plain_dir: Path) -> dict[str, str]:
    from localdigest.core.adapters.wechat_repo import load_wechat_names

    contact = plain_dir / "contact.plain"
    return load_wechat_names(contact) if contact.exists() else {}


def build_pipeline_ports(backend=None):
    """按当前账号与设置组装一轮采集所需的端口（数据源缺失时用空源）。"""
    from localdigest import accounts

    qq_key = accounts.active_key("qq")
    wx_key = accounts.active_key("wechat")
    dt_key = accounts.active_key("dingtalk")

    data_dir = Path(config.data_dir)
    db = data_dir / "digest.sqlite3"

    path = Path(accounts.qq_plain_for_reading())
    wdir = Path(accounts.wechat_plain_for_reading())
    dt_plain = Path(accounts.dingtalk_plain_for_reading())
    has_wx = wdir.is_dir() and any(wdir.glob("msg_*.plain"))
    has_dt = dt_plain.is_file()

    # 任一平台明文库存在就用真实数据源（不能只看 QQ：钉钉/微信单独解密时也要能扫）
    if path.exists() or has_wx or has_dt:
        # QQ 未解密时传 None，避免任何路径误开不存在的 mode=ro 库；
        # 微信/钉钉各自也被 adapters 守卫，缺失同理。
        source = QQWechatSource(path if path.is_file() else None,
                                wdir if has_wx else None,
                                dt_plain if has_dt else None)
    else:
        source = EmptySource()
    if backend is None:
        backend = make_backend()

    dt_names: dict[str, str] = {}
    if has_dt:
        try:
            from localdigest.core.adapters.dingtalk_repo import load_dingtalk_names
            dt_names = load_dingtalk_names(dt_plain)
        except Exception:  # noqa: BLE001 —— 钉钉会话名读取失败不影响其它平台
            pass

    return {
        "source": source,
        "ledger": ProcessingLedger(db),
        "judge": BackendJudge(backend),
        "todo_repo": SqlTodoRepo(db),
        "group_names": NamesAdapter(
            _load_group_names(path) if path.exists() else {},
            _wechat_names(wdir) if has_wx else {},
            dt_names),
        "identities": settings.get_effective_peer_identities(),
        "qq_account": qq_key or "",
        "wechat_account": wx_key or "",
        "dingtalk_account": dt_key or "",
        "qq_plain_exists": path.exists(),
    }


# ---------------------------------------------------------------- 单轮

def _log_media_switches(media_config: dict) -> None:
    """每轮打印三个富化开关的实际状态与依赖可用性，回答「开关到底生效没」。"""
    def _flag(on: bool, ready: bool) -> str:
        return ("开" if on else "关") + ("/依赖就绪" if ready else "/依赖缺失")

    try:
        from localdigest.media.enrich import availability
        av = availability()
    except Exception:  # noqa: BLE001 —— 日志不能拖垮采集
        av = {"ocr": False, "asr": False, "attachment": False}
    ocr_on = bool(media_config.get("ocr_enabled"))
    asr_on = bool(media_config.get("asr_enabled"))
    att_on = bool(media_config.get("attachment_enabled"))
    runlog.log(
        "媒体富化开关：图片OCR=" + _flag(ocr_on, av.get("ocr", False))
        + "　语音转写=" + _flag(asr_on, av.get("asr", False))
        + "　附件摘要=" + _flag(att_on, av.get("attachment", False))
        + (f"（ASR 模型={media_config.get('asr_model_size') or 'small'}）" if asr_on else "")
        + "　缓存未命中=" + ("降级送判定" if media_config.get("miss_fallback", True) else "严格重试")
    )
    # 开关开了但依赖缺失 —— 明确告知用户「开了也没效果」，避免误以为程序坏了
    for name, on, ready in (("图片OCR", ocr_on, av.get("ocr", False)),
                            ("语音转写", asr_on, av.get("asr", False))):
        if on and not ready:
            runlog.warn(f"{name} 开关已开启，但本机缺少依赖库，本轮将降级为占位文本")


def ensure_todo_schema(data_dir: str | Path | None = None) -> None:
    """确保 todos/analysis_log 表存在（GUI/审批同步连接可能抢跑）。"""
    import sqlite3

    from localdigest.todos.store import ensure_schema_sync

    conn = sqlite3.connect(Path(data_dir or config.data_dir) / "digest.sqlite3")
    try:
        ensure_schema_sync(conn)
        # P1 影子表：老库自动补齐，失败只告警不影响采集
        from localdigest import shadow
        shadow.ensure_schema(conn)
    finally:
        conn.close()


def _log_token_summary(before: dict | None) -> None:
    """把本轮 token 消耗写进主日志（本地 / 网络 API 分开）。

    逐次明细已在 analysis.log 的 ``[LLM-CALL]`` 行；这里给一个每轮可读的
    「本轮新增 + 进程累计」摘要，网络 API 的花费一眼可见。
    """
    try:
        from localdigest.llm.backends import usage_ledger
        now = usage_ledger()
    except Exception:  # noqa: BLE001
        return

    def _fmt(layer: str, label: str) -> str:
        cur = now.get(layer) or {}
        if before is None:
            calls, tok = int(cur.get("calls") or 0), int(cur.get("total_tokens") or 0)
        else:
            b = (before.get(layer) or {})
            calls = int(cur.get("calls") or 0) - int(b.get("calls") or 0)
            tok = int(cur.get("total_tokens") or 0) - int(b.get("total_tokens") or 0)
        total_calls, total_tok = int(cur.get("calls") or 0), int(cur.get("total_tokens") or 0)
        if not cur.get("reported") and not total_calls:
            return f"{label}：未调用"
        return (f"{label}：本轮 +{calls} 次 / +{tok} tokens，"
                f"累计 {total_calls} 次 / {total_tok} tokens")

    runlog.log("Token 消耗｜" + _fmt("local", "本地模型") + "｜" + _fmt("api", "网络API"))


def run_round(backend=None, *, lock: CollectorLock = COLLECT_LOCK) -> CollectResult:
    """带互斥的一轮采集：抢不到锁返回 ``busy=True``。"""
    with lock.try_acquire() as got:
        if not got:
            runlog.log("上一轮采集还在执行，跳过本轮")
            return CollectResult(busy=True)
        return _run_round_unlocked(backend)


def _run_round_unlocked(backend=None) -> CollectResult:
    ensure_todo_schema()
    runlog.log("开始一轮扫描")
    runlog.log("使用的判定提示词：" +
               ("自定义（AI 调试页保存）" if settings.get_ai_debug_prompt() != "" else "内置"))

    ports = build_pipeline_ports(backend)
    # 明确告知本轮「送哪一层」：本地 Ollama / 网络 API / 测试。
    # 之前只有「开始一轮扫描」，跨机排障只能靠 UnsupportedProtocol 反推。
    try:
        from localdigest.llm.backends import usage_ledger
        _judge = ports.get("judge")
        _be = getattr(_judge, "backend", None)
        _layer = getattr(_be, "layer_label", None)
        _kind = getattr(_be, "kind", None)
        _model = getattr(_be, "model", "")
        if _layer:
            runlog.log(f"判定后端层：{_layer}（{_kind} · 模型={_model or '-'}）")
        # 本轮开始时把台账里的调用数记下来，结束时算差值写「本轮新增」。
        _ledger_before = usage_ledger()
    except Exception:  # noqa: BLE001
        _ledger_before = None
    qq_path = ports.pop("qq_plain_exists")
    peers = settings.get_effective_monitor_peers()
    # 把本轮实际生效的起始时间写进日志：用户设置「只看某时间之后」却看到老消息时，
    # 一眼就能判断是设置没保存、还是生效值被另一个账号的「从头监听」拉平了。
    min_time = settings.get_effective_start_time()
    # 阶段二.5：每会话独立时间段；未配置会话仍走 min_time 兜底
    peer_ranges = settings.get_effective_peer_ranges()
    if peer_ranges:
        runlog.log(f"每群独立时间段：已配置 {len(peer_ranges)} 个会话")
    # 阶段 13：每轮读取媒体富化开关（下一轮即生效，无需重启程序）
    media_config = settings.get_media_config()
    llm_config = settings.get_llm_config_for_media()
    _log_media_switches(media_config)
    # 事件簇批量判定开关（下一轮即生效）
    batch_cfg = settings.get_batch_config()
    runlog.log("消息合并判定：" + ("开启" if batch_cfg["batch_enabled"] else "关闭（逐条）")
               + f"，分簇窗口 {batch_cfg['cluster_window']}s")
    ctx_neighbors = settings.get_context_config()["neighbors"]
    runlog.log("判定上下文：" + (f"附加上文 {ctx_neighbors} 条（只读，不转待办）"
                                 if ctx_neighbors else "关闭（单条判定）"))
    if min_time is None:
        runlog.log("起始时间限制：无（从头监听全部历史）")
    else:
        from datetime import datetime as _dt
        runlog.log("起始时间限制：" + _dt.fromtimestamp(min_time).strftime("%Y-%m-%d %H:%M"))

    # 任一平台明文库存在就算「有数据」：钉钉/微信单独解密时不应被 QQ 缺失挡住。
    from localdigest import accounts
    any_plain = bool(qq_path or peers or
                     Path(accounts.dingtalk_plain_for_reading()).is_file() or
                     any(Path(accounts.wechat_plain_for_reading()).glob("msg_*.plain")))
    if not qq_path:
        runlog.log_limited("QQ 明文库不存在（QQ 部分将跳过；微信/钉钉不受影响）",
                           "WARN", key="qq-plain-missing")
    else:
        runlog.log_recovered("qq-plain-missing", "QQ 明文库已就绪")

    if not any_plain:
        # 三个平台明文库都没有、也未勾选监听：只跑一轮到期推送（与旧行为一致）
        result = collect_once(
            **ports, now=time.time(), push=PushAdapter(), only_peers=None,
            min_time=min_time, peer_ranges=peer_ranges,
            auto_approve=settings.get_auto_approve(),
            media_config=media_config, llm_config=llm_config,
            on_log=runlog.log, on_warn=runlog.warn, on_error=runlog.error,
            batch_enabled=batch_cfg["batch_enabled"],
            cluster_window=batch_cfg["cluster_window"],
        )
        result.msg_db_missing = True
        _log_token_summary(_ledger_before)
        return result

    result = collect_once(
        **ports,
        now=time.time(),
        push=PushAdapter(),
        only_peers=peers,
        min_time=min_time,
        peer_ranges=peer_ranges,
        # 每条消息处理前重读监听范围：扫描中途清空/取消监听 → 立即中止本轮，
        # 不再把剩余历史消息送 LLM（省 token，也不再产生新审批）。
        scope_provider=settings.get_effective_monitor_peers,
        auto_approve=settings.get_auto_approve(),
        media_config=media_config, llm_config=llm_config,
        on_log=runlog.log, on_warn=runlog.warn, on_error=runlog.error,
        batch_enabled=batch_cfg["batch_enabled"],
        cluster_window=batch_cfg["cluster_window"],
    )
    result.msg_db_missing = not any_plain

    if result.found or result.monitor_none:
        runlog.log(f"扫描完成：共 {result.found} 条，本次需处理 {result.new} 条"
                   + ("（监听范围被清空，本轮已中止）" if result.scope_aborted else ""))
    _log_token_summary(_ledger_before)
    if result.failed:
        runlog.warn(f"本轮有 {result.failed} 条判定/写库失败，下轮重试")
    return result


# ---------------------------------------------------------------- 循环

def collect_loop(interval: int | None = None,
                 refresh_interval: int | None = None,
                 *, startup_delay: float | None = None) -> None:
    """阻塞式周期循环；单轮失败不中断。每轮重读设置里的间隔。

    ``startup_delay``：冷启动宽限期。GUI 首屏要编译 QML、构建场景图，此时
    若立刻跑三平台解密 + 全量扫描会把 CPU 占满、界面卡住数秒。宽限期内只
    休眠不干活，让界面先响应。传 0 可关闭（测试/无界面脚本用）。
    """
    delay = config.startup_delay if startup_delay is None else startup_delay
    if delay and delay > 0:
        time.sleep(delay)
        runlog.log(f"启动宽限期 {delay:.0f}s 结束，开始首轮采集")
    last_refresh = 0.0
    while True:
        iv = settings.get_intervals()
        interval = interval or iv["scan_interval"]
        refresh_interval = refresh_interval or iv["refresh_interval"]
        if time.time() - last_refresh >= refresh_interval:
            last_refresh = time.time()   # 先记时间，避免刷新失败时高频重试
            try:
                refresh_snapshot()
            except Exception as e:  # noqa: BLE001
                runlog.exception(f"刷新 QQ 快照异常：{type(e).__name__}: {e}")
            try:
                refresh_wechat_snapshot()
            except Exception as e:  # noqa: BLE001
                runlog.exception(f"刷新微信快照异常：{type(e).__name__}: {e}")
            try:
                refresh_dingtalk_snapshot()
            except Exception as e:  # noqa: BLE001
                runlog.exception(f"刷新钉钉快照异常：{type(e).__name__}: {e}")
        try:
            run_round()
        except Exception as e:  # noqa: BLE001 —— 单轮失败不打断常驻循环
            runlog.exception(f"采集轮次异常：{type(e).__name__}: {e}")
        time.sleep(interval)


def refresh_all_and_scan() -> dict:
    """重新解密 QQ + 微信快照，再跑一轮扫描（托盘「立即扫描/刷新数据」共用）。"""
    runlog.log("手动刷新：重新解密 QQ 与微信快照")
    try:
        refresh_snapshot()
    except Exception as e:  # noqa: BLE001
        runlog.error(f"刷新 QQ 失败：{type(e).__name__}: {e}")
    try:
        refresh_wechat_snapshot()
    except Exception as e:  # noqa: BLE001
        runlog.error(f"刷新微信失败：{type(e).__name__}: {e}")
    try:
        refresh_dingtalk_snapshot()
    except Exception as e:  # noqa: BLE001
        runlog.error(f"刷新钉钉失败：{type(e).__name__}: {e}")
    try:
        return run_round().as_dict()
    except Exception as e:  # noqa: BLE001 —— 手动扫描失败要留明确结果，不能冒成笼统的后台线程异常
        runlog.exception(f"手动扫描失败：{type(e).__name__}: {e}")
        return {"found": 0, "new": 0, "scanned": 0, "pending": 0,
                "errors": [f"{type(e).__name__}: {e}"]}


__all__ = [
    "COLLECT_LOCK", "CollectorLock", "auto_capture_qq_key", "build_pipeline_ports",
    "collect_loop", "ensure_todo_schema", "load_group_names", "make_backend",
    "refresh_all_and_scan", "refresh_dingtalk_snapshot", "refresh_snapshot",
    "refresh_wechat_snapshot", "run_round",
]


# 旧名字保留（worker.py 兼容层转出）
load_group_names = _load_group_names
