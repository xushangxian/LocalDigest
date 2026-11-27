"""设置存储的唯一权威源：``settings.json`` + ``accounts.json``。

为什么单独一层：
- 以前 ``config.py`` / ``settings.py`` / ``accounts.py`` 三方都持有账号上下文，
  ``settings`` 与 ``accounts`` 还互相 ``import``，出现「监听范围保存后没勾上」这类
  写错作用域的问题。
- 现在所有账号作用域的读写都从这里走：外部只调本模块，不允许旁路读写这两个 JSON。

存储格式保持不变（老库/老配置无需迁移）：
- ``settings.json``：全局设置（AI、推送、外观、窗口、间隔、旧版全局监听范围）。
- ``accounts.json``：账号注册表 ``{"active": {...}, "known": [...]}``，
  外加每个账号自己的 ``{"monitor_peers": [...], "start_time": ...}``。
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path

from localdigest.config import config

PLATFORMS = ("qq", "wechat", "dingtalk")


# ---------------------------------------------------------------- 路径与原子读写

def settings_path() -> Path:
    return Path(config.data_dir) / "settings.json"


def accounts_path() -> Path:
    return Path(config.data_dir) / "accounts.json"


# 配置读取缓存：一轮扫描会 get_intervals / effective_peers / effective_start_time /
# effective_peer_ranges / media / llm / batch / context 十几次，原先每次都 read_text
# + json.loads 两个文件，冷启动和每轮都白做十几遍磁盘 IO。用 (mtime_ns, size) 做
# 指纹：文件被外部改动会立即失效；本进程写入时由 _write_json 主动清缓存。
_json_cache: dict[str, tuple[tuple[int, int], dict]] = {}


def _clear_json_cache(p: Path | None = None) -> None:
    if p is None:
        _json_cache.clear()
    else:
        _json_cache.pop(str(p), None)


def _read_json(p: Path) -> dict:
    key = str(p)
    try:
        st = p.stat()
        sig = (st.st_mtime_ns, st.st_size)
    except OSError:
        _json_cache.pop(key, None)
        return {}
    cached = _json_cache.get(key)
    if cached is not None and cached[0] == sig:
        return cached[1]
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        _json_cache.pop(key, None)
        return {}
    result = data if isinstance(data, dict) else {}
    _json_cache[key] = (sig, result)
    # 必须返回深拷贝：registry() 会 setdefault、set_active() 会改 active，
    # 直接交出缓存对象会让「未落盘的临时改动」污染后续所有读取。
    return copy.deepcopy(result)


def _write_json(p: Path, data: dict) -> dict:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)
    # os.replace 后 mtime 会变，但同一次调用内紧接着读可能落在同一时间片；
    # 主动失效，保证「刚保存就生效」。
    _clear_json_cache(p)
    return data


def _merge(base: dict, patch: dict) -> None:
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v


def _as_peers(value) -> set[str] | None:
    """``None``（显式/缺失）与空列表语义不同，必须保留区别。"""
    if value is None:
        return None
    return {str(p) for p in value}


def _as_int(value) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def peer_platform(peer: str) -> str:
    """按 peer 前缀判定所属平台：``wx:``→微信、``dt:``→钉钉、其余→QQ。"""
    p = str(peer)
    if p.startswith("wx:"):
        return "wechat"
    if p.startswith("dt:"):
        return "dingtalk"
    return "qq"


def _split_platform(peers: set[str], platform: str) -> set[str]:
    """把 peer 集合按平台三分（QQ / 微信 wx: / 钉钉 dt:）。"""
    return {p for p in peers if peer_platform(p) == platform}


# ---------------------------------------------------------------- 存储对象

class SettingsStore:
    """全局设置 + 账号注册表的统一读写入口。"""

    # ---------------- 全局 settings.json

    def load(self) -> dict:
        return _read_json(settings_path())

    def save(self, data: dict) -> dict:
        return _write_json(settings_path(), data)

    def update(self, partial: dict) -> dict:
        data = self.load()
        _merge(data, partial)
        return self.save(data)

    def get(self, key: str, default=None):
        return self.load().get(key, default)

    def section(self, name: str) -> dict:
        value = self.load().get(name) or {}
        return value if isinstance(value, dict) else {}

    # ---------------- 全局旧版监听范围（兼容老配置）

    def legacy_monitor_peers(self) -> set[str]:
        return _as_peers(self.load().get("monitor_peers")) or set()

    def legacy_start_time(self) -> int | None:
        return _as_int(self.load().get("start_time"))

    # ---------------- accounts.json

    def _raw_registry(self) -> dict:
        return _read_json(accounts_path())

    def _write_registry(self, data: dict) -> dict:
        return _write_json(accounts_path(), data)

    def registry(self) -> dict:
        """规范化的注册表视图（只读语义）：总是含 ``active`` / ``known``。"""
        data = self._raw_registry()
        data.setdefault("active", {})
        data.setdefault("known", [])
        return data

    def update_registry(self, partial: dict) -> dict:
        """合并写入注册表（与旧 ``update_account_settings`` 语义一致）。"""
        data = self._raw_registry()
        _merge(data, partial)
        return self._write_registry(data)

    def save_registry(self, data: dict) -> dict:
        """整份注册表落盘（刷新识别结果时用；合并语义保留旧键）。"""
        return self.update_registry(data)

    def known(self, platform: str | None = None) -> list[dict]:
        items = self.registry().get("known") or []
        if platform:
            items = [a for a in items if a.get("platform") == platform]
        return items

    def active_map(self) -> dict:
        active = self.registry().get("active") or {}
        return active if isinstance(active, dict) else {}

    def active(self, platform: str) -> str | None:
        """只读当前激活账号，不做任何自动识别。"""
        return self.active_map().get(platform) or None

    def active_key(self, platform: str, refresh: bool = True) -> str | None:
        """当前激活账号；缺失时（首次运行）触发一次账号识别。

        ``refresh=False`` 供内部迁移逻辑使用，避免与 ``accounts.refresh_registry``
        互相递归。

        注意：注册表已存在但该平台没有 active 时，表示「该平台没有登录账号」，
        不能每次读都重新扫描——否则用户手动切换（或测试屏蔽）的意图会被覆盖。
        这里只在本机识别确实发现了该平台账号时才自动激活（首次运行场景），
        其余情况与旧 ``active_key`` 行为一致：返回 None。
        """
        key = self.active(platform)
        if key or not refresh:
            return key
        from localdigest import accounts

        before = self.active_map()
        if platform in before:
            return None
        found = accounts.detect_accounts()
        if not any(a.get("platform") == platform for a in found):
            return None
        accounts.refresh_registry()
        return self.active(platform)

    def active_keys(self, refresh: bool = True) -> list[str]:
        return [k for k in (self.active_key(p, refresh) for p in PLATFORMS) if k]

    def set_active(self, platform: str, key: str | None) -> None:
        data = self._raw_registry()
        active = data.setdefault("active", {})
        known = data.get("known") or []
        if key and any(a.get("key") == key for a in known):
            active[platform] = key
        else:
            active.pop(platform, None)
        self._write_registry(data)

    # ---------------- 账号作用域

    def account_section(self, account: str) -> dict:
        section = self._raw_registry().get(account) or {}
        return section if isinstance(section, dict) else {}

    def get_account_scoped(self, key: str, account: str, default=None):
        return self.account_section(account).get(key, default)

    def set_account_scoped(self, key: str, value, account: str) -> None:
        self.update_registry({account: {key: value}})

    def monitor_peers(self, account: str) -> set[str] | None:
        """严格读取某账号的监听范围；未配置 → ``None``（调用方决定回退）。"""
        section = self.account_section(account)
        if "monitor_peers" not in section:
            return None
        return _as_peers(section.get("monitor_peers")) or set()

    def set_monitor_peers(self, account: str, peers,
                          start_time: int | None = None) -> None:
        self.update_registry({
            account: {"monitor_peers": list(peers), "start_time": start_time},
        })

    def account_start_time(self, account: str) -> tuple[bool, int | None]:
        """返回 ``(是否显式配置, 值)``；显式 ``null`` = 从头监听。"""
        section = self.account_section(account)
        if "start_time" in section:
            return True, _as_int(section.get("start_time"))
        return False, None

    # ---------------- 每会话独立时间段（阶段二.5）
    # 存储于账号 section 的 peer_ranges: {peerKey: {"start": ts|null, "end": ts|null}}
    # peerKey 与 qml_bridge.build_peer_record 的 key 一致（微信带 wx: 前缀）。
    # 兼容：老数据无 peer_ranges → 回退到账号全局 start_time。

    def peer_ranges(self, account: str) -> dict:
        raw = self.get_account_scoped("peer_ranges", account, default={})
        return raw if isinstance(raw, dict) else {}

    def set_peer_ranges(self, account: str, ranges: dict) -> None:
        clean: dict = {}
        for key, val in (ranges or {}).items():
            if not isinstance(val, dict):
                continue
            clean[str(key)] = {
                "start": _as_int(val.get("start")),
                "end": _as_int(val.get("end")),
            }
        self.set_account_scoped("peer_ranges", clean, account)

    def peer_range_effective(self, account: str, key: str) -> tuple[int | None, int | None]:
        """单个会话的生效时间段，返回 (start, end)。

        回退链：peer_ranges[key] → 账号全局 start_time → 无上限。
        ``start`` 为 None 表示从头监听；``end`` 为 None 表示无上限。
        """
        cfg = self.peer_ranges(account).get(key)
        if isinstance(cfg, dict):
            return cfg.get("start"), cfg.get("end")
        # 老数据 / 未单独配置：沿用账号全局起点
        _, acct_start = self.account_start_time(account)
        return acct_start, None

    def effective_peer_ranges(self) -> dict:
        """扫描用：当前所有激活账号的会话时间段合并（key → {start,end}）。"""
        merged: dict = {}
        for platform in PLATFORMS:
            key = self.active_key(platform)
            if not key:
                continue
            for peer, val in self.peer_ranges(key).items():
                merged[peer] = val
        return merged

    # ---------------- 每会话「我的身份」（账号 × peer）
    # 存储于账号 section 的 peer_identities:
    #   {peerKey: {"display": str, "aliases": str, "role": str, "note": str}}
    # peerKey 与 peer_ranges 共用同一套 wx:/dt: 前缀规则。
    # 老数据无该键 → 返回空字典；不写入默认值以免污染旧配置。

    def peer_identities(self, account: str) -> dict:
        raw = self.get_account_scoped("peer_identities", account, default={})
        return raw if isinstance(raw, dict) else {}

    def set_peer_identities(self, account: str, identities: dict) -> None:
        clean: dict = {}
        for key, val in (identities or {}).items():
            if not isinstance(val, dict):
                continue
            item = {
                "display": str(val.get("display") or "").strip(),
                "aliases": str(val.get("aliases") or "").strip(),
                "role": str(val.get("role") or "").strip(),
                "note": str(val.get("note") or "").strip(),
            }
            if not any(item.values()):
                continue
            clean[str(key)] = item
        self.set_account_scoped("peer_identities", clean, account)

    def effective_peer_identities(self) -> dict:
        """扫描用：当前所有激活账号的会话身份配置合并（peerKey → 配置）。"""
        merged: dict = {}
        for platform in PLATFORMS:
            key = self.active_key(platform)
            if not key:
                continue
            merged.update(self.peer_identities(key))
        return merged

    # ---------------- 生效范围（QQ + 微信）

    def account_peers(self, platform: str) -> set[str]:
        key = self.active_key(platform)
        if key:
            strict = self.monitor_peers(key)
            if strict is not None:
                return strict
        # 老数据兼容：账号尚未配置时按平台前缀拆全局旧值
        return _split_platform(self.legacy_monitor_peers(), platform)

    def effective_peers(self) -> set[str]:
        """扫描用：当前 QQ + 微信账号监听范围的并集。"""
        # 先确保注册表已识别（与旧行为一致），再做一次性旧值迁移
        for platform in PLATFORMS:
            self.active_key(platform)
        self.migrate_legacy_peers()
        return (self.account_peers("qq") | self.account_peers("wechat")
                | self.account_peers("dingtalk"))

    def account_start_time_effective(self, platform: str) -> int | None:
        key = self.active_key(platform)
        if key:
            explicit, value = self.account_start_time(key)
            if explicit:
                return value
        return self.legacy_start_time()

    def effective_start_time(self) -> int | None:
        """取各激活账号中最早的起点；任一从头监听 → 不设下限。"""
        vals: list[int] = []
        for platform in PLATFORMS:
            if not self.active_key(platform):
                continue
            value = self.account_start_time_effective(platform)
            if value is None:
                return None
            vals.append(value)
        return min(vals) if vals else None

    def migrate_legacy_peers(self) -> dict:
        """把全局旧监听范围按平台拆进「尚未配置」的当前账号。

        幂等：账号已有配置（哪怕显式空）时绝不覆盖。
        """
        data = self._raw_registry()
        old = self.legacy_monitor_peers()
        start = self.legacy_start_time()
        active = data.get("active") or {}
        migrated: list[str] = []
        for platform in PLATFORMS:
            key = active.get(platform)
            if not key or key in data:
                continue
            data[key] = {
                "monitor_peers": sorted(_split_platform(old, platform)),
                "start_time": start,
            }
            migrated.append(key)
        if migrated:
            self._write_registry(data)
        return data if migrated else {}


store = SettingsStore()


# ---------------------------------------------------------------- 模块级便捷函数

# 供 worker / GUI / tests 直接使用；内部实现只有一份 ``store``。
def load_settings() -> dict:
    return store.load()


def save_settings(data: dict) -> dict:
    return store.save(data)


def update_settings(partial: dict) -> dict:
    return store.update(partial)


def load_account_settings() -> dict:
    return store.registry()


def update_account_settings(partial: dict) -> dict:
    return store.update_registry(partial)


def get_active_account(platform: str | None = None):
    """不带参数返回 ``{"qq": key|None, "wechat": key|None}``。"""
    if platform:
        return store.active_key(platform)
    return {p: store.active_key(p) for p in PLATFORMS}


def get_monitor_peers(account: str) -> set[str] | None:
    return store.monitor_peers(account)


def set_monitor_peers(account: str, peers,
                      start_time: int | None = None) -> None:
    store.set_monitor_peers(account, peers, start_time)


def get_effective_monitor_peers() -> set[str]:
    return store.effective_peers()


def get_effective_start_time() -> int | None:
    return store.effective_start_time()


def get_account_scoped(key: str, account: str, default=None):
    return store.get_account_scoped(key, account, default)


def set_account_scoped(key: str, value, account: str) -> None:
    store.set_account_scoped(key, value, account)
