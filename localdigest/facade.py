"""GUI 与业务层之间的唯一接口（AppFacade）。

为什么需要：
- 以前 GUI 直接 import ``store_sync`` / ``approval`` / ``settings`` / ``accounts`` /
  ``runlog`` 的具体函数，还直接调 core 解密；再加上 ``service/remote.install()``
  在运行时替换模块属性，依赖关系静态不可分析。
- 现在 GUI 只依赖本文件的 Protocol，由构造参数注入实现；同进程调用，不走 HTTP。

新增 GUI 能力时：先在这里加方法，再在 :class:`LocalFacade` 里实现。
"""

from __future__ import annotations

from typing import Callable, Protocol


def _dingtalk_bases(accounts) -> list:
    """钉钉存储位置：手动路径优先，未填时回退到自动探测到的账号目录。"""
    bases = accounts.dingtalk_base_candidates()
    if bases:
        return bases
    from pathlib import Path
    return [Path(a["base_dir"]) for a in accounts.known_accounts("dingtalk")
            if a.get("base_dir")]


class AppFacade(Protocol):
    # ---------------------------------------------------------- 待办
    def list_todos(self, view: str = "all", limit: int = 500,
                   offset: int = 0) -> list[dict]: ...
    def create_todo(self, data: dict) -> dict: ...
    def update_todo(self, todo_id: str, data: dict) -> dict | None: ...
    def edit_todo(self, todo_id: str, data: dict) -> dict | None: ...
    def set_todo_done(self, todo_id: str, done: bool) -> dict | None: ...
    def set_todo_pinned(self, todo_id: str, pinned: bool) -> dict | None: ...
    def delete_todo(self, todo_id: str) -> None: ...
    def dedupe_todos(self) -> int: ...

    # ---------------------------------------------------------- 审批
    def pending_approvals(self, limit: int = 200,
                          include_low_relevance: bool = False) -> list[dict]: ...
    def needs_review_queue(self, limit: int = 200) -> list[dict]: ...
    def filtered_records(self, limit: int = 200) -> list[dict]: ...
    def pending_count(self) -> int: ...
    def approve(self, message_key: str, title: str | None = None) -> dict: ...
    def reject(self, message_key: str) -> dict: ...
    def submit_review(self, content: str, group_name: str, sender: str,
                      analysis: dict, sub_index: int = 0) -> dict: ...

    # ---------------------------------------------------------- 设置
    def settings(self) -> dict: ...
    def update_settings(self, partial: dict) -> dict: ...
    def appearance(self) -> dict: ...
    def window_config(self) -> dict: ...
    def notify_config(self) -> dict: ...
    def intervals(self) -> dict: ...
    def llm_config(self) -> dict: ...
    def push_config(self) -> dict: ...
    def sync_config(self) -> dict: ...
    def auto_approve(self) -> bool: ...
    def classifier_config(self) -> dict: ...
    def dedup_config(self) -> dict: ...
    def media_config(self) -> dict: ...
    def media_availability(self) -> dict: ...
    def save_ai_prompt(self, text: str) -> None: ...
    def ai_prompt(self) -> str: ...
    def reset_collected(self) -> dict: ...

    # ---------------------------------------------------------- 账号 / 监听
    def accounts(self) -> dict: ...
    def known_accounts(self, platform: str | None = None) -> list[dict]: ...
    def account_label(self, key: str | None) -> str: ...
    def account_present(self, account: dict) -> bool: ...
    def account_diagnosis(self, platform: str = "wechat") -> list[str]: ...
    def source_paths(self) -> dict: ...
    def set_source_paths(self, qq: str = "", wechat: str = "",
                         dingtalk: str | None = None) -> dict: ...
    def resolved_source_paths(self) -> dict: ...
    def active_account(self, platform: str) -> str | None: ...
    def set_active_account(self, platform: str, key: str | None) -> None: ...
    def monitor_peers(self) -> set[str]: ...
    def monitor_start_time(self) -> int | None: ...
    def save_monitor_peers(self, peers, start_time: int | None = None) -> None: ...
    def monitor_peer_ranges(self) -> dict: ...
    def peer_range(self, key: str) -> tuple[int | None, int | None]: ...
    def save_monitor_ranges(self, ranges: dict) -> None: ...
    def peer_identities(self) -> dict: ...
    def save_peer_identities(self, identities: dict) -> None: ...
    def migrate_peers(self) -> dict: ...

    # ---------------------------------------------------------- 会话 / 解密
    def list_peers(self) -> list[dict]: ...
    def decrypt_platform(self, platform: str,
                         progress: Callable[[str], None] | None = None) -> dict: ...
    def decrypt_current_account(self, progress: Callable[[str], None] | None = None
                                ) -> dict: ...

    # ---------------------------------------------------------- AI
    def default_prompt(self) -> str: ...
    def render_prompt(self, prompt: str, group_name: str, sender: str,
                      content: str, when: str) -> str: ...
    def analyze(self, prompt: str, content: str, group_name: str, sender: str,
                when: str, when_dt) -> tuple[list[dict], str]: ...
    def chat(self, prompt: str) -> str: ...
    def llm_usage(self) -> dict: ...

    # ---------------------------------------------------------- 其它能力
    def test_llm(self, kind: str, ollama_endpoint: str, ollama_model: str,
                 openai_endpoint: str, openai_model: str,
                 openai_key: str) -> tuple[bool, str]: ...
    def test_push(self) -> dict: ...
    def scan(self) -> dict: ...
    def subscription_url(self) -> str: ...
    def ensure_dirs(self) -> None: ...
    def host(self) -> str: ...
    def port(self) -> int: ...
    def start_background(self) -> None: ...
    def log(self, message: str) -> None: ...
    def log_session_header(self) -> None: ...

    # ---------------------------------------------------------- 运行日志
    def runlog_seq(self) -> int: ...
    def runlog_since(self, seq: int) -> tuple[list[str], int]: ...
    def runlog_tail(self, n: int = 300) -> list[str]: ...


def _reset_usage(backend):
    """兼容自定义/第三方后端：没有用量记录器就原样返回。"""
    reset = getattr(backend, "reset_usage", None)
    if callable(reset):
        reset()
    return backend


def _usage_of(backend) -> dict:
    usage = getattr(backend, "usage", None)
    if isinstance(usage, dict):
        return dict(usage)
    return {}


class LocalFacade:
    """同进程实现：薄转发到现有业务模块（阶段 3 不改变业务语义）。

    之所以做成薄转发而不是重写：阶段 3 的目标是「依赖方向」而不是「业务改造」，
    业务拆分（pipeline / runtime）留给阶段 4。
    """

    # ---------------------------------------------------------- 待办
    def list_todos(self, view="all", limit=500, offset=0):
        from localdigest.todos import store_sync
        return store_sync.get_todos(view=view, limit=limit, offset=offset)

    def create_todo(self, data):
        from localdigest.todos import store_sync
        return store_sync.create_todo(data)

    def update_todo(self, todo_id, data):
        from localdigest.todos import store_sync
        return store_sync.update_todo(todo_id, data)

    def edit_todo(self, todo_id, data):
        from localdigest.todos import store_sync
        return store_sync.edit_todo(todo_id, data)

    def set_todo_done(self, todo_id, done):
        from localdigest.todos import store_sync
        return store_sync.mark_done(todo_id) if done else store_sync.mark_undone(todo_id)

    def set_todo_pinned(self, todo_id, pinned):
        from localdigest.todos import store_sync
        return store_sync.update_todo(todo_id, {"pinned": 1 if pinned else 0})

    def delete_todo(self, todo_id):
        from localdigest.todos import store_sync
        return store_sync.delete_todo(todo_id)

    def dedupe_todos(self):
        from localdigest.todos import store_sync
        return store_sync.dedupe_agent_todos()

    # ---------------------------------------------------------- 审批
    def pending_approvals(self, limit=200, include_low_relevance=False):
        from localdigest import approval
        return approval.pending_queue(
            limit=limit, include_low_relevance=include_low_relevance)

    def pending_count(self):
        from localdigest import approval
        return approval.pending_count()

    def needs_review_queue(self, limit=200):
        """P0-6：变更待人工恢复列表（曾拒绝/屏蔽且正文变化）。"""
        from localdigest import approval
        return approval.needs_review_queue(limit=limit)

    def filtered_records(self, limit=200):
        """规则层丢弃的审计记录（只读，不可审批）。"""
        from localdigest import approval
        return approval.filtered_queue(limit=limit)

    def approve(self, message_key, title=None):
        from localdigest import approval
        return approval.approve(message_key, title)

    def reject(self, message_key):
        from localdigest import approval
        return approval.reject(message_key)

    def submit_review(self, content, group_name, sender, analysis, sub_index=0):
        from localdigest import approval
        return approval.submit_manual_review(
            content, group_name, sender, analysis, sub_index=sub_index)

    # ---------------------------------------------------------- 设置
    def settings(self):
        from localdigest import settings
        return settings.load_settings()

    def update_settings(self, partial):
        from localdigest import settings
        return settings.update_settings(partial)

    def appearance(self):
        from localdigest import settings
        return settings.get_appearance()

    def window_config(self):
        from localdigest import settings
        return settings.get_window_config()

    def notify_config(self):
        from localdigest import settings
        return settings.get_notify_config()

    def intervals(self):
        from localdigest import settings
        return settings.get_intervals()

    def llm_config(self):
        from localdigest import settings
        return settings.get_llm_config()

    def push_config(self):
        from localdigest import settings
        return settings.get_push_config()

    def sync_config(self):
        from localdigest import settings
        return settings.get_sync_config()

    def auto_approve(self):
        from localdigest import settings
        return settings.get_auto_approve()

    def classifier_config(self):
        from localdigest import settings
        return settings.get_classifier_config()

    def dedup_config(self):
        from localdigest import settings
        return settings.get_dedup_config()

    def media_config(self):
        from localdigest import settings
        return settings.get_media_config()

    def media_availability(self):
        from localdigest.media.enrich import availability
        return availability()

    def save_ai_prompt(self, text):
        from localdigest import settings
        return settings.save_ai_debug_prompt(text)

    def ai_prompt(self):
        from localdigest import settings
        return settings.get_ai_debug_prompt()

    def reset_collected(self):
        from localdigest import settings
        return settings.reset_collected()

    # ---------------------------------------------------------- 账号 / 监听
    def accounts(self):
        from localdigest import accounts
        return accounts.refresh_registry()

    def known_accounts(self, platform=None):
        from localdigest import accounts
        return accounts.known_accounts(platform)

    def account_label(self, key):
        from localdigest import accounts
        return accounts.account_label(key)

    def account_present(self, account):
        """账号目录/源库当前是否存在（设置页显示「当前未登录」用）。"""
        from pathlib import Path

        present = account.get("present")
        if present is not None:
            return bool(present)
        return Path(account.get("source", "")).exists()

    def account_diagnosis(self, platform="wechat"):
        from localdigest import accounts

        if platform == "wechat":
            return accounts.last_wechat_diagnosis()
        return []

    def source_paths(self):
        """设置页「聊天记录存储位置」里用户填写的内容（空 = 自动探测）。"""
        from localdigest import settings_store
        from localdigest.config import config

        section = settings_store.store.section("paths")
        return {
            "qq": str(section.get("qq") or ""),
            "wechat": str(section.get("wechat") or ""),
            # .env 兼容值：只展示，不覆盖用户保存的设置
            "qq_env": config.qq_db_source or "",
            "wechat_env": config.wechat_db_source or "",
            "dingtalk": str(section.get("dingtalk") or ""),
            "dingtalk_env": config.dingtalk_base or "",
        }

    def set_source_paths(self, qq="", wechat="", dingtalk=None):
        """保存手动路径并立即重扫账号。返回解析结果摘要（供界面提示）。"""
        from localdigest import accounts, runlog, settings_store

        paths = {"qq": (qq or "").strip(), "wechat": (wechat or "").strip()}
        if dingtalk is not None:  # 旧版界面两参数调用时保留原钉钉路径
            paths["dingtalk"] = dingtalk.strip()
        settings_store.store.update({"paths": paths})
        runlog.log(f"聊天记录存储位置已更新：QQ={qq or '自动'}；微信={wechat or '自动'}；"
                   f"钉钉={dingtalk or '自动'}", topic="paths")
        # 路径变了，旧的「源库无变化」签名必须作废，否则下一次扫描会直接
        # unchanged 跳过、永远读旧库——这就是「保存并重新识别」没反应的根因。
        try:
            from localdigest.runtime.snapshots import invalidate_source_signatures
            invalidate_source_signatures()
        except Exception:  # noqa: BLE001 —— 缓存清理失败不阻断保存
            pass
        # 账号显示名/会话列表缓存也随路径失效
        try:
            from localdigest.decrypt_service import clear_label_cache
            clear_label_cache()
        except Exception:  # noqa: BLE001
            pass
        accounts.refresh_registry()
        qq_dbs = accounts.qq_db_candidates()
        wx_roots = accounts._wechat_root_dirs()
        # 旧实现只看根目录是否存在 → 路径填对但目录下没有 message_*.db 时
        # 界面仍显示「已找到」，用户只能逐个账号点解密去试。
        wx_dbs: list[str] = []
        try:
            for a in accounts.detect_wechat_accounts():
                wx_dbs.extend(str(p) for p in (a.get("message_dbs") or []))
        except Exception:  # noqa: BLE001 —— 探测失败退回根目录判断
            pass
        dt_bases = _dingtalk_bases(accounts)
        return {
            "qq": [str(p) for p in qq_dbs],
            "wechat": [str(p) for p in wx_roots],
            "wechat_dbs": wx_dbs,
            "dingtalk": [str(p) for p in dt_bases],
            "qq_ok": bool(qq_dbs),
            "wechat_ok": bool(wx_roots),
            "dingtalk_ok": bool(dt_bases),
        }

    def resolved_source_paths(self):
        """当前实际会使用的源路径（界面回显 + 排障用）。"""
        from localdigest import accounts

        qq_dbs = accounts.qq_db_candidates()
        return {
            "qq": [str(p) for p in qq_dbs],
            "wechat": [str(p) for p in accounts._wechat_root_dirs()],
            "dingtalk": [str(p) for p in _dingtalk_bases(accounts)],
        }

    def active_account(self, platform):
        from localdigest import accounts
        return accounts.active_key(platform)

    def set_active_account(self, platform, key):
        from localdigest import account_context, accounts
        accounts.set_active(platform, key)
        # GUI 切号是唯一的账号切换入口：同步采集上下文，避免待办/台账仍按旧账号
        # 计算 message_key。set_active 可能因 key 不在注册表而清除激活标记，
        # 因此这里读回实际生效值而不是直接用入参。
        effective = accounts.active_key(platform, refresh=False) or ""
        account_context.set_account(effective)

    def monitor_peers(self):
        from localdigest import settings
        return settings.get_effective_monitor_peers()

    def monitor_start_time(self):
        from localdigest import settings
        return settings.get_effective_start_time()

    def save_monitor_peers(self, peers, start_time=None):
        """按账号落盘：按 peer 前缀三分（QQ / wx: 微信 / dt: 钉钉）。"""
        from localdigest import settings
        from localdigest.settings_store import peer_platform
        buckets = {"qq": [], "wechat": [], "dingtalk": []}
        for p in peers:
            buckets[peer_platform(p)].append(p)
        settings.save_account_monitor_peers(buckets["qq"], "qq", start_time)
        settings.save_account_monitor_peers(buckets["wechat"], "wechat", start_time)
        settings.save_account_monitor_peers(buckets["dingtalk"], "dingtalk", start_time)

    def monitor_peer_ranges(self):
        """阶段二.5：所有会话的独立时间段 {key:{start,end}}。"""
        from localdigest import settings
        return settings.get_effective_peer_ranges()

    def peer_range(self, key):
        """单个会话生效时间段 (start, end)；未配置回退账号全局起点。"""
        from localdigest import settings
        return settings.get_peer_range(key)

    def save_monitor_ranges(self, ranges):
        """按 peer 前缀三分平台保存每会话时间段。"""
        from localdigest import settings
        from localdigest.settings_store import peer_platform
        buckets = {"qq": {}, "wechat": {}, "dingtalk": {}}
        for k, v in (ranges or {}).items():
            buckets[peer_platform(k)][k] = v
        settings.save_peer_ranges(buckets["qq"], "qq")
        settings.save_peer_ranges(buckets["wechat"], "wechat")
        settings.save_peer_ranges(buckets["dingtalk"], "dingtalk")

    def peer_identities(self):
        """当前账号下每个会话的「我的身份」配置 {key: {...}}。"""
        from localdigest import settings
        return settings.get_effective_peer_identities()

    def save_peer_identities(self, identities):
        """按 peer 前缀三分平台保存每会话身份配置。"""
        from localdigest import settings
        from localdigest.settings_store import peer_platform
        buckets = {"qq": {}, "wechat": {}, "dingtalk": {}}
        for k, v in (identities or {}).items():
            buckets[peer_platform(k)][k] = v
        settings.save_peer_identities(buckets["qq"], "qq")
        settings.save_peer_identities(buckets["wechat"], "wechat")
        settings.save_peer_identities(buckets["dingtalk"], "dingtalk")

    def migrate_peers(self):
        from localdigest import settings
        return settings.migrate_peers_to_accounts()

    # ---------------------------------------------------------- 会话 / 解密
    def list_peers(self):
        from localdigest.peers_service import current_peers
        return current_peers()

    def decrypt_platform(self, platform, progress=None):
        """单平台取钥+解密（设置页 QQ / 微信 / 钉钉 三按钮入口）。"""
        from localdigest.decrypt_service import clear_label_cache, refresh_platform
        result = refresh_platform(platform, progress)
        if not result.get("errors"):
            clear_label_cache()
        return result

    def decrypt_current_account(self, progress=None):
        from localdigest.decrypt_service import clear_label_cache, refresh_current_account
        result = refresh_current_account(progress)
        if not result.get("errors"):
            clear_label_cache()
        return result

    # ---------------------------------------------------------- AI
    def default_prompt(self):
        from localdigest.llm import prompts
        return prompts.NOTICE_PROMPT

    def render_prompt(self, prompt, group_name, sender, content, when):
        """必须走 prompts.render_prompt（不变量 7：不得用 str.format）。"""
        from localdigest.llm import prompts
        return prompts.render_prompt(
            prompt, group_name=group_name,
            context=prompts.build_context(
                [{"sender_name": sender, "content": content, "time": when}]))

    def analyze(self, prompt, content, group_name, sender, when, when_dt):
        from localdigest.llm import prompts
        from localdigest.llm.pipeline import analyze_prompt
        from localdigest.worker import make_backend

        backend = _reset_usage(make_backend())
        retry = prompts.build_retry_prompt(content, group_name, when)
        try:
            return analyze_prompt(backend, prompt, retry,
                                  source_text=content, when=when_dt)
        finally:
            self._llm_usage = _usage_of(backend)

    def chat(self, prompt):
        from localdigest.worker import make_backend

        backend = _reset_usage(make_backend())
        try:
            return backend.complete(prompt)
        finally:
            self._llm_usage = _usage_of(backend)

    def llm_usage(self):
        """最近一次 analyze/chat 的 token 用量（见 llm.backends.empty_usage）。"""
        return dict(getattr(self, "_llm_usage", None) or {})

    # ---------------------------------------------------------- 其它能力
    def test_llm(self, kind, ollama_endpoint, ollama_model,
                 openai_endpoint, openai_model, openai_key):
        from localdigest.llm.backends import build_backend, test_backend
        backend = build_backend(kind, ollama_endpoint, ollama_model,
                                openai_endpoint, openai_model, openai_key)
        return test_backend(backend)

    def test_push(self):
        from localdigest.push import channels
        return channels.push("LocalDigest 测试", "这是一条测试推送。")

    def scan(self):
        from localdigest.worker import refresh_all_and_scan
        return refresh_all_and_scan()

    def subscription_url(self):
        from urllib.parse import urlencode

        from localdigest.config import config
        base = config.subscription_base_url() + "/calendar.ics"
        # token 走 query：空值时 URL 与旧版完全一致（兼容现有订阅与 endswith 断言）。
        return base + "?" + urlencode({"token": config.token}) if config.token else base

    def ensure_dirs(self):
        from localdigest.config import config
        config.ensure_dirs()

    def host(self):
        from localdigest.config import config
        return config.host

    def port(self):
        from localdigest.config import config
        return config.port

    def start_background(self):
        """启动后台采集与自动取钥（daemon 线程，生命周期与 GUI 进程一致）。

        两个线程都先经历一段启动宽限期，且取钥线程比采集线程更晚：冷启动时
        QML 编译 + 三平台解密 + frida 挂进程若挤在同一秒，CPU 会瞬间跑满、
        首屏卡顿。错峰后界面先可用，重活依次铺开。
        """
        import threading

        from localdigest import runlog
        from localdigest.config import config
        from localdigest.worker import auto_capture_qq_key, collect_loop

        threading.Thread(target=collect_loop, daemon=True).start()
        runlog.log(f"后台采集线程已启动（宽限期 {config.startup_delay:.0f}s）")

        def _delayed_key_capture():
            if config.key_capture_delay > 0:
                time.sleep(config.key_capture_delay)
            auto_capture_qq_key()

        import time
        threading.Thread(target=_delayed_key_capture, daemon=True).start()
        runlog.log(f"自动取钥线程已启动（宽限期 {config.key_capture_delay:.0f}s）")

        # 手机日历同步：仅 caldav 模式 + 总开关开启时起线程（订阅/ICS 模式无需）。
        # 导入 service 即注册待办写库钩子；未启用时钩子内部自行空转。
        from localdigest import settings
        from localdigest.sync import service as sync_service
        sync_cfg = settings.get_sync_config()
        if settings.calendar_sync_active():
            threading.Thread(target=sync_service.run_loop, daemon=True).start()
            runlog.log(
                f"CalDAV 同步线程已启动（轮询 {sync_cfg['poll_interval']}s，"
                f"下行 {'开' if sync_cfg['caldav_downlink'] else '关'}，"
                f"上行 {'开' if sync_cfg['uplink'] else '关'}）")
        else:
            runlog.log(
                f"CalDAV 同步未启用（连接模式 {sync_cfg['mode']}）——"
                "设置→推送渠道→手机日历")

    def log_session_header(self):
        """启动时把排障必需的环境信息写进日志（换机器取钥失败时先看这里）。"""
        import os
        import platform
        import sys
        from pathlib import Path

        from localdigest import runlog
        from localdigest.config import config

        frozen = bool(getattr(sys, "frozen", False))
        exe = Path(sys.executable) if frozen else Path(sys.argv[0]).resolve()
        try:
            import ctypes
            admin = bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:  # noqa: BLE001
            admin = False
        # 只探可用性不真 import：冷启动首屏阶段加载 frida（含原生扩展）要
        # 几十毫秒，取钥线程稍后会自己 import。find_spec 足够回答「装没装」。
        try:
            import importlib.util
            frida_ver = "已安装" if importlib.util.find_spec("frida") else "未安装"
        except Exception as e:  # noqa: BLE001
            frida_ver = f"不可用（{type(e).__name__}: {e}）"
        runlog.log("=" * 60)
        from localdigest import __version__
        runlog.log(f"LocalDigest {__version__} 启动 | frozen={frozen} | exe={exe}")
        runlog.log(f"系统：{platform.platform()} | Python {sys.version.split()[0]}")
        runlog.log(f"管理员权限：{admin} | frida：{frida_ver}")
        runlog.log(f"数据目录：{config.data_dir} | 日志目录：{config.log_dir}")
        runlog.log(f"日志文件：{Path(config.log_dir) / 'localdigest.log'}")
        runlog.log("=" * 60)

    def log(self, message):
        from localdigest import runlog
        runlog.log(message)

    # ---------------------------------------------------------- 运行日志
    def runlog_seq(self):
        from localdigest import runlog
        return runlog.current_seq()

    def runlog_since(self, seq):
        from localdigest import runlog
        return runlog.since(seq)

    def runlog_tail(self, n=300):
        from localdigest import runlog
        return runlog.tail(n)

    def runlog_since_struct(self, seq):
        """结构化增量（带真实 topic/level），供 GUI 准确分组。"""
        from localdigest import runlog
        return runlog.since_struct(seq)

    def runlog_tail_struct(self, n=300):
        from localdigest import runlog
        return runlog.tail_struct(n)

    def runlog_dir(self):
        from localdigest.config import config
        return str(config.log_dir)
