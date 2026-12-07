"""设置读取门面：监听范围 + AI 配置 + 推送 + 窗口行为 + 审批开关。

持久化与账号上下文全部交给 :mod:`localdigest.settings_store`（唯一权威源）；
本模块只保留「业务语义读取」（带默认值、限幅、格式校验），
读取函数都是「settings 优先、.env 回退」。

注意：本模块不直接读写 JSON 文件，也不要再新增旁路写入。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from localdigest import settings_store
from localdigest.config import config


def settings_path() -> Path:
    return settings_store.settings_path()


# 文件读写统一转调 settings_store（保留旧名字，调用方零改动）
load_settings = settings_store.load_settings
save_settings = settings_store.save_settings
update_settings = settings_store.update_settings


# ---------------------------------------------------------------- 监听范围（旧版全局值）

def get_monitor_peers() -> set[str]:
    return settings_store.store.legacy_monitor_peers()


def get_start_time() -> int | None:
    return settings_store.store.legacy_start_time()


# ---------------------------------------------------------------- 审批

def get_auto_approve() -> bool:
    """AI 判定为通知后是否自动转待办。默认 False（需用户审批）。"""
    return bool(load_settings().get("auto_approve", False))


# ---------------------------------------------------------------- AI 配置

def _secret_key() -> str:
    """API Key 优先走本机凭据存储；失败降级到 .env（secret_store 内部已吞异常）。"""
    try:
        from localdigest import secret_store
        return secret_store.load_api_key()
    except Exception:  # noqa: BLE001
        return config.llm_openai_api_key or ""


def get_llm_config() -> dict:
    env = load_settings().get("llm") or {}
    return {
        "backend": env.get("backend") or config.llm_backend or "ollama",
        "ollama_endpoint": env.get("ollama_endpoint") or config.llm_ollama_endpoint,
        "ollama_model": env.get("ollama_model") or config.llm_ollama_model,
        "openai_endpoint": env.get("openai_endpoint") or config.llm_openai_endpoint,
        "openai_api_key": _secret_key(),
        "openai_model": env.get("openai_model") or config.llm_openai_model,
    }


# ---------------------------------------------------------------- 判定上下文

def get_context_config() -> dict:
    """单条判定时附带的「同会话上文」条数。

    班级群里常见「@全体成员 → [图片] → 途径：钉钉 → 截止时间27日」这种
    拆成多条的同一个通知。逐条送模型时最后一条只有「截止时间27日」，
    模型只能凭空编标题。默认带上前 3 条同会话消息作**只读语境**，
    待判定消息仍只有本条（不会把上文消息转成待办）。

    设置为 ``llm.context_neighbors``，0 = 关闭（回到旧行为），上限 8。
    """
    env = load_settings().get("llm") or {}
    try:
        n = int(env.get("context_neighbors", 3))
    except (TypeError, ValueError):
        n = 3
    return {"neighbors": max(0, min(8, n))}


# ---------------------------------------------------------------- 判定链路诊断日志

def get_log_config() -> dict:
    """日志脱敏开关（默认关，开启后掩码手机号/API key/长 hex）。

    配置在 ``diagnostics.log_redact``。关闭时日志内容与旧版字节级一致，
    不影响跨机排障的 ``grep '[TRACE msg#...]'`` 等文本契约。
    """
    env = load_settings().get("diagnostics") or {}
    return {"redact": bool(env.get("log_redact", False))}


def get_trace_config() -> dict:
    """判定链路逐条诊断日志开关（写 logs/analysis.log，不刷 GUI）。

    打开后每条消息在「收到 → 规则层 → 二分类 → 路由 → 写库/丢弃」各节点
    都会写一行 ``[TRACE msg#... <stage>]``，便于跨机排查「某条通知为什么没进审批」。
    默认开；设置 ``diagnostics.trace_enabled=false`` 可关（高频群怕日志太大时用）。
    """
    env = load_settings().get("diagnostics") or {}
    return {"enabled": bool(env.get("trace_enabled", True))}


# ---------------------------------------------------------------- 媒体富化（阶段 13）

def get_media_config() -> dict:
    """图片 OCR / 语音 ASR / 附件摘要的开关 + 语音模型档位。

    默认全关，避免没装重依赖就跑不起来。从 settings.json 的 ``media`` 分组读取；
    开关字段缺失/类型异常一律按 False 处理，模型档位缺省为 ``small``（准确率优先），
    保证旧配置（没有 media 段）行为不变。
    """
    env = load_settings().get("media") or {}
    model = str(env.get("asr_model_size") or "small")
    if model not in ("tiny", "base", "small", "medium"):
        model = "small"
    return {
        "ocr_enabled": bool(env.get("ocr_enabled", False)),
        "asr_enabled": bool(env.get("asr_enabled", False)),
        "attachment_enabled": bool(env.get("attachment_enabled", False)),
        "asr_model_size": model,
        # P0-17：微信图片(3)/视频(43)默认不扫描——微信媒体拿不到 md5，无法富化，
        # 放开会让占位文本大量进 LLM 浪费 token。P2 规则层就绪后用户显式开启。
        "wechat_media_enabled": bool(env.get("wechat_media_enabled", False)),
        # 图片/语音缓存未命中时是否降级为可读占位文本照常送判定。
        # 默认开：否则这类消息会永远停在 pending、审批页整条通知丢失。
        # 设 false 保持严格重试（等用户在 QQ 里重新打开图片后再识别）。
        "miss_fallback": bool(env.get("miss_fallback", True)),
        # 钉钉解密后立刻 OCR 全部缓存图片（预抓名单/表格）是重活：会加载
        # RapidOCR/ONNXRuntime 线程池，实测启动后多烧约 190 秒 CPU、多占 100MB。
        # 默认关：真正有钉钉内嵌图消息需要富化时再按需 OCR，后台保持休眠。
        "dt_snapshot_on_refresh": bool(env.get("dt_snapshot_on_refresh", False)),
    }


def get_llm_config_for_media() -> dict:
    """附件摘要复用主 LLM 配置。"""
    return get_llm_config()


# ---------------------------------------------------------------- 事件簇批量判定

def get_batch_config() -> dict:
    """事件簇合并判定开关。

    开启后：同一会话、时间邻近、含「补充/更正」延续语的消息合并成一条待办
    （修复「通知→补充→更正」被拆成三条的问题）。

    - batch_enabled：是否开启，默认 False（P0-11）。事件簇合并一旦误并，
      簇内第二条通知会被代表消息吞掉；规则层 + 共享词约束落地前默认关闭，
      用户在设置里显式开启才启用批量判定。
    - cluster_window：分簇时间窗口（秒），默认 300，限幅 [10, 3600]；
    - title_similarity：改期归并时标题相似度兜底阈值，默认 0.60，限幅 [0.4, 0.95]。
      从 0.75 下调是为了让「教学研讨会」与「研讨会时间调整」这类措辞漂移也能命中；
      仅在 is_correction 改期路径生效，且归一化标题长度 >=3 才用低阈值，避免误并。
    """
    env = load_settings().get("batch") or {}
    try:
        window = int(env.get("cluster_window", 300))
    except (TypeError, ValueError):
        window = 300
    try:
        sim = float(env.get("title_similarity", 0.60))
    except (TypeError, ValueError):
        sim = 0.60
    return {
        "batch_enabled": bool(env.get("batch_enabled", False)),
        "cluster_window": max(10, min(3600, window)),
        "title_similarity": max(0.4, min(0.95, sim)),
    }


# ---------------------------------------------------------------- AI 调试

def get_ai_debug_prompt() -> str:
    """AI 调试页的提示词（默认为内置 NOTICE_PROMPT，可编辑并保存）。

    旧版提示词输出单个对象（含 is_notice 字段），与现在的「JSON 数组」协议不兼容，
    检测到旧格式时自动回退到新版内置提示词。
    """
    from localdigest.llm import prompts
    saved = ((load_settings().get("ai_debug") or {}).get("notice_prompt") or "").strip()
    if saved and "【判定标准】" not in saved:
        return prompts.NOTICE_PROMPT
    return saved or prompts.NOTICE_PROMPT


def save_ai_debug_prompt(text: str) -> None:
    """保存 AI 调试页编辑后的提示词（存空串 = 回退内置默认）。"""
    update_settings({"ai_debug": {"notice_prompt": text}})


# ---------------------------------------------------------------- P2 规则层

def get_rules_config() -> dict:
    """前置规则层开关（settings.json 的 ``rules`` 分组）。

    - ``enabled``：总开关，默认 True；设 False 时规则层不丢弃任何消息，
      判定链回到 P0 行为（pipeline 内的 is_ack_only 对照门仍在），用于对照测试。
    - ``rules``：每条规则可单独开关，缺省 True。可用名见 llm.rules.RULE_NAMES：
      ack / non_text / empty / url_only / emoji_only / too_short。
    """
    env = load_settings().get("rules") or {}
    switches = env.get("rules") or {}
    return {
        "enabled": bool(env.get("enabled", True)),
        "rules": {k: bool(v) for k, v in switches.items()},
    }


# ---------------------------------------------------------------- 判重豁免

def get_dedup_config() -> dict:
    """定时重复通知的判重豁免（settings.json 的 ``dedup`` 分组）。

    ``exemptions`` 每项可填 ``peer``（群号或会话显示名）、``sender``（发送者
    昵称/UID）、``keyword``（正文关键词）、可选 ``account``；留空的维度视为
    通配。命中任一项时，该消息不参与「12 小时内同正文判重」，因此每天由
    Q 群管家发出的同一条通知可以各建一份待办；其余判重（同一条消息重复
    扫描、消息正文变更、失败退避等）完全不受影响。

    最多保留 50 条，字段长度限幅，避免手工编辑设置文件时把判重整体拖垮。
    """
    env = load_settings().get("dedup") or {}
    raw = env.get("exemptions") or []
    items: list[dict] = []
    if isinstance(raw, list):
        for entry in raw[:50]:
            if not isinstance(entry, dict):
                continue
            item = {
                "peer": str(entry.get("peer") or "").strip()[:128],
                "sender": str(entry.get("sender") or "").strip()[:64],
                "keyword": str(entry.get("keyword") or "").strip()[:200],
            }
            if entry.get("account"):
                item["account"] = str(entry["account"]).strip()[:128]
            items.append(item)
    return {"exemptions": items}


# ---------------------------------------------------------------- P1 影子落库

def get_ml_config() -> dict:
    """影子落库开关与训练样本保留期（默认开启，180 天）。

    - shadow_enabled：是否旁路写 messages / ml_training_data / pipeline_metrics；
      关闭不影响判定链，只是不再攒数据。
    - retention_days：训练样本保留天数，限幅 [30, 3650]；到期样本每轮扫描时清理。
    """
    env = load_settings().get("ml") or {}
    try:
        days = int(env.get("retention_days", 180))
    except (TypeError, ValueError):
        days = 180
    return {
        "shadow_enabled": bool(env.get("shadow_enabled", True)),
        "retention_days": max(30, min(3650, days)),
    }


def get_classifier_config() -> dict:
    """P4 分类器分流配置（settings.json 的 ``ml.classifier`` 分组）。

    - ``enabled``：默认 True。权重缺失/损坏时推理层自动降级为全量 LLM，
      所以「默认开」是安全的；设 False 可强制全量 LLM（逃生开关）。
    - ``force_all_llm``：默认 False。设 True 时无视 enabled 与权重，一律走 LLM，
      用于线上一旦怀疑分类器漏判时的紧急切回。
    - ``drop_below`` / ``direct_above``：None 时取权重 meta 校准值；可显式覆盖。
      ``direct_above`` 默认关闭：直通只能用规则兜底抽取，会牺牲结构化质量。
    """
    clf = (load_settings().get("ml") or {}).get("classifier") or {}
    try:
        drop = clf.get("drop_below")
        drop = None if drop is None else float(drop)
    except (TypeError, ValueError):
        drop = None
    try:
        direct = clf.get("direct_above")
        direct = None if direct is None else float(direct)
    except (TypeError, ValueError):
        direct = None
    return {
        "enabled": bool(clf.get("enabled", True)),
        "force_all_llm": bool(clf.get("force_all_llm", False)),
        "drop_below": drop,
        "direct_above": direct,
    }


# ---------------------------------------------------------------- 推送

def get_push_config() -> dict:
    """推送配置（settings.json 的 ``push`` 分组，旧 .env 作缺省）。

    - ``deadline_enabled``：截止前提醒推送总开关，默认开（旧行为）；
    - ``lead_minutes``：提前多少分钟推送，默认 60，限幅 [1, 1440]；
    - ``on_change_enabled``：待办新建/改期/完成时即时推送，默认关。
      变更推送不受免打扰约束——半夜来的新通知也应当立刻知道；
    - ``quiet_start/end``：只约束截止提醒推送。
    """
    env = load_settings().get("push") or {}
    try:
        lead = int(env.get("lead_minutes", 60))
    except (TypeError, ValueError):
        lead = 60
    return {
        "wxpusher_token": env.get("wxpusher_token", config.push_wxpusher_token),
        "serverchan_key": env.get("serverchan_key", config.push_serverchan_key),
        "pushplus_token": env.get("pushplus_token", config.push_pushplus_token),
        "quiet_start": env.get("quiet_start") or config.push_quiet_start,
        "quiet_end": env.get("quiet_end") or config.push_quiet_end,
        "deadline_enabled": bool(env.get("deadline_enabled", True)),
        "lead_minutes": max(1, min(1440, lead)),
        "on_change_enabled": bool(env.get("on_change_enabled", False)),
    }


# ---------------------------------------------------------------- CalDAV 双向同步

def get_sync_config() -> dict:
    """手机日历双向同步（settings.json 的 ``sync`` 分组）。

    ``caldav_enabled`` 默认关：Radicale 未部署/未配置时不启动任何同步线程。

    连接模式 ``mode``（默认 ``caldav``）：
    - ``caldav``：手机用 CalDAV 账户连 Radicale 的 **VEVENT 事件集合**；
      电脑→手机写 VEVENT，手机→电脑回写默认关（``uplink``）。
    - ``url``：手机用 URL 订阅 ``/calendar.ics``（只读，最干净）；
      此模式下不需要 Radicale 凭据，电脑侧不起同步线程。
    - ``ics``：本地 ICS 文件导入（一次性快照，电脑侧不起同步线程）。
    - ``off``：完全关闭。

    ``caldav_url`` 保留为旧的 VTODO 集合地址（兼容老配置，不再使用）；
    事件集合地址走 ``event_url``，缺省回退到 ``caldav_url``。
    ``uplink``（手机→电脑回写）默认关——用户明确「不要回滚」：手机删日程
    不写回电脑，下轮下行会把条目重新推送（"复活"）。
    ``downlink`` 单独控制「电脑→手机」写入；``poll_interval`` 限幅 [10, 600]。
    """
    env = load_settings().get("sync") or {}
    try:
        interval = int(env.get("poll_interval", 30))
    except (TypeError, ValueError):
        interval = 30
    mode = str(env.get("mode") or "caldav").strip().lower()
    if mode not in ("caldav", "url", "ics", "off"):
        mode = "caldav"
    url = str(env.get("caldav_url") or "").strip()
    event_url = str(env.get("event_url") or "").strip() or url
    return {
        "mode": mode,
        "caldav_enabled": bool(env.get("caldav_enabled", False)),
        "caldav_url": url,
        "event_url": event_url,
        "caldav_user": str(env.get("caldav_user") or "").strip(),
        "caldav_password": str(env.get("caldav_password") or "").strip(),
        "caldav_downlink": bool(env.get("caldav_downlink", True)),
        "uplink": bool(env.get("uplink", False)),
        "poll_interval": max(10, min(600, interval)),
    }


def calendar_sync_active() -> bool:
    """是否需要启动 CalDAV 同步线程：仅 caldav 模式 + 总开关开启时。

    ``url``（订阅）/``ics``（文件导入）/``off`` 都是手机侧拉取或一次性快照，
    电脑侧无需起 Radicale 同步线程（订阅由 ``calendar_only`` 的 HTTP 端点独立提供）。
    """
    cfg = get_sync_config()
    return cfg["mode"] == "caldav" and cfg["caldav_enabled"]


# ---------------------------------------------------------------- 采集间隔

def get_intervals() -> dict:
    """后台采集节奏（秒）：扫描间隔 / 重新解密刷新间隔。"""
    from localdigest.config import config
    env = load_settings().get("intervals") or {}
    try:
        scan = int(env.get("scan_interval", config.scan_interval))
    except (TypeError, ValueError):
        scan = config.scan_interval
    try:
        refresh = int(env.get("refresh_interval", config.refresh_interval))
    except (TypeError, ValueError):
        refresh = config.refresh_interval
    return {
        "scan_interval": max(5, min(3600, scan)),
        "refresh_interval": max(5, min(3600, refresh)),
    }


# ---------------------------------------------------------------- 提醒

def get_notify_config() -> dict:
    """桌面提醒配置：待审批 toast / 到期前提醒 / 提前分钟数。"""
    env = load_settings().get("notify") or {}
    try:
        minutes = int(env.get("due_minutes", 30))
    except (TypeError, ValueError):
        minutes = 30
    return {
        "pending_toast": bool(env.get("pending_toast", True)),
        "due_remind": bool(env.get("due_remind", True)),
        "due_minutes": max(5, min(240, minutes)),
    }


# ---------------------------------------------------------------- 窗口行为

def get_window_config() -> dict:
    env = load_settings().get("window") or {}
    return {
        "always_on_top": bool(env.get("always_on_top", False)),
        # 拖到屏幕边缘自动滑出。旧版有 dock_mode(sidebar/autohide) 两种模式，
        # 现在统一成「贴边自动隐藏」，老配置一律视为开启。
        "auto_hide": bool(env.get("auto_hide", True)),
    }


def get_always_on_top() -> bool:
    return bool(get_window_config()["always_on_top"])


# ---------------------------------------------------------------- 外观

#: 11 套品牌主题：前四套为原有主题，后七套取自综合.html 的主题色库 v1.1。
#: 非法/旧值一律回退晴湖蓝（默认主题），避免 QML 拿不到配色。
THEME_KEYS = (
    "blue", "bamboo", "pink", "ink",
    "dusk", "sakura", "camel", "tide", "terra", "celadon", "midnight",
)
DEFAULT_THEME = "blue"
#: 每套主题的招牌色，供设置页色块展示；与 DesignTokens.qml.themes 保持一致。
THEME_COLORS = {
    "blue": "#6E9FD6",
    "bamboo": "#4C9A8A",
    "pink": "#E98BA4",
    "ink": "#3D3A35",
    "dusk": "#6B62A6",
    "sakura": "#D9477A",
    "camel": "#A9764B",
    "tide": "#2C8AA0",
    "terra": "#C2603F",
    "celadon": "#4E7183",
    "midnight": "#4FBFAE",
}


def normalize_theme(value) -> str:
    """把任意输入规整为合法主题 key。"""
    return value if value in THEME_KEYS else DEFAULT_THEME


def get_appearance() -> dict:
    env = load_settings().get("appearance") or {}
    try:
        opacity = float(env.get("opacity", 0.97))
    except (TypeError, ValueError):
        opacity = 0.97
    try:
        font_size = int(env.get("font_size", 12))
    except (TypeError, ValueError):
        font_size = 12
    return {
        "bg_color": env.get("bg_color", "#ffffff"),
        "opacity": max(0.1, min(1.0, opacity)),
        "accent": env.get("accent", "#3A5D88"),
        "font_size": max(12, min(20, font_size)),
        "theme": normalize_theme(env.get("theme")),
    }


# ---------------------------------------------------------------- 清空数据

def reset_collected(account: str | None = None) -> dict:
    """清空已监听产出：去重台账 + 扫描进度 + agent 待办 + 判定日志（保留手建待办）。

    account 为空 = 清全部（老行为）；传账号 key = 只清该账号。
    """
    from localdigest.processing.store import SCHEMA as PROC_SCHEMA
    from localdigest.todos.store import SCHEMA as TODO_SCHEMA

    db = Path(config.data_dir) / "digest.sqlite3"
    conn = sqlite3.connect(db)
    try:
        conn.executescript(PROC_SCHEMA)
        conn.executescript(TODO_SCHEMA)
        if account:
            conn.execute("DELETE FROM processed_messages WHERE account=?", (account,))
            cur = conn.execute(
                "DELETE FROM todos WHERE id LIKE 'agent:%' AND account=?", (account,))
            conn.execute("DELETE FROM analysis_log WHERE account=?", (account,))
        else:
            conn.execute("DELETE FROM processed_messages")
            cur = conn.execute("DELETE FROM todos WHERE id LIKE 'agent:%'")
            conn.execute("DELETE FROM analysis_log")
        conn.execute("DELETE FROM scan_progress")
        agent_deleted = cur.rowcount
        conn.commit()
    finally:
        conn.close()
    return {"agent_todos_deleted": agent_deleted, "processed_cleared": True}


# ---------------------------------------------------------------- 账号作用域

# 读写入口只有 settings_store；本模块仅保留旧函数名做转发，签名不变。
load_account_settings = settings_store.load_account_settings
update_account_settings = settings_store.update_account_settings


def _account_section(platform: str) -> dict:
    key = settings_store.store.active_key(platform)
    if not key:
        return {}
    return settings_store.store.account_section(key)


def get_stored_monitor_peers(platform: str) -> set[str] | None:
    """严格读取：只返回「该平台当前账号」自己的监听范围，绝不混入别的平台。

    账号未知或尚未配置时返回 None（调用方自行决定回退策略）。
    """
    key = settings_store.store.active_key(platform)
    if not key:
        return None
    return settings_store.store.monitor_peers(key)


def get_account_monitor_peers(platform: str = "qq") -> set[str]:
    """某平台当前账号的监听范围；未配置时回退按平台拆分的全局旧值。"""
    return settings_store.store.account_peers(platform)


def save_account_monitor_peers(peers, platform: str = "qq",
                               start_time: int | None = None) -> None:
    key = settings_store.store.active_key(platform) or f"{platform}:unbound"
    settings_store.store.set_monitor_peers(key, peers, start_time)


def get_account_start_time(platform: str = "qq") -> int | None:
    """当前账号的起始时间；显式存了 null = 从头监听，不再回退旧全局值。"""
    return settings_store.store.account_start_time_effective(platform)


def get_effective_monitor_peers() -> set[str]:
    """扫描用：QQ + 微信 两个当前账号的监听范围并集。"""
    return settings_store.store.effective_peers()


def get_effective_start_time() -> int | None:
    """扫描用时间下限：取各账号中**最早**的起始时间。

    - 任一账号显式设为「从头监听」(None) → 整体不设下限；
    - 没配置该平台的账号（未登录）不参与，避免一个未登录的平台把下限清空。
    """
    return settings_store.store.effective_start_time()


def get_effective_peer_ranges() -> dict:
    """阶段二.5：扫描用，当前账号下每个会话的独立时间段 {key:{start,end}}。"""
    return settings_store.store.effective_peer_ranges()


def get_peer_range(key: str) -> tuple[int | None, int | None]:
    """单个会话的生效时间段 (start, end)；未配置回退账号全局起点。

    直接扫描各账号 section 找 key（peer key 全局唯一），不依赖 active_key，
    避免账号发现时机不同导致「刚保存就查不到」。
    """
    registry = settings_store.store._raw_registry()
    for acct, section in registry.items():
        if not isinstance(section, dict):
            continue
        ranges = section.get("peer_ranges") or {}
        if isinstance(ranges, dict) and key in ranges:
            val = ranges[key]
            if isinstance(val, dict):
                return (settings_store._as_int(val.get("start")),
                        settings_store._as_int(val.get("end")))
    # 未单独配置：回退账号全局起点
    for platform in settings_store.PLATFORMS:
        acct = settings_store.store.active_key(platform)
        if acct:
            return settings_store.store.peer_range_effective(acct, key)
    return None, None


def save_peer_ranges(ranges: dict, platform: str = "qq") -> None:
    """按平台保存每会话时间段。ranges 的 key 已含 wx: 前缀，由调用方分好组。"""
    key = settings_store.store.active_key(platform) or f"{platform}:unbound"
    settings_store.store.set_peer_ranges(key, ranges)


def get_effective_peer_identities() -> dict:
    """扫描用：当前账号下每个会话的「我的身份」配置 {key: {...}}。"""
    return settings_store.store.effective_peer_identities()


def get_peer_identity(key: str) -> dict:
    """单个会话的身份配置；直接扫各账号 section，不依赖 active_key。"""
    registry = settings_store.store._raw_registry()
    for _acct, section in registry.items():
        if not isinstance(section, dict):
            continue
        identities = section.get("peer_identities") or {}
        if isinstance(identities, dict) and key in identities:
            val = identities[key]
            return dict(val) if isinstance(val, dict) else {}
    return {}


def save_peer_identities(identities: dict, platform: str = "qq") -> None:
    """按平台保存每会话身份。key 已含 wx:/dt: 前缀，由调用方分好组。"""
    key = settings_store.store.active_key(platform) or f"{platform}:unbound"
    settings_store.store.set_peer_identities(key, identities)


def migrate_peers_to_accounts() -> dict:
    """把旧全局 monitor_peers 一次性搬进当前账号（只在账号配置里没有时执行）。"""
    return settings_store.store.migrate_legacy_peers()
