"""多账号识别与隔离。

QQ / 微信 换号后，本地库、密钥、监听范围都会变；如果仍用全局一份设置，
就会出现「A 账号勾的群出现在 B 账号里」「用 A 的密钥去解 B 的库」这类混乱。

本模块负责：
- 自动识别本机登录过的账号（QQ 按 Tencent Files 子目录，微信按 xwechat_files 子目录）；
- 记录「当前账号」（data/accounts.json），并把每个账号的数据/密钥落在独立目录；
- 提供账号级作用域查询，供 settings / worker / GUI 使用。

注意：待办与判定台账仍然放在同一个 ``digest.sqlite3``，但带 ``account`` 列，
查询时按账号过滤——这样既能隔离，又不用在多个库之间做 UNION。
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Callable

from localdigest import settings_store
from localdigest.config import config

PLATFORMS = ("qq", "wechat", "dingtalk")


# ---------------------------------------------------------------- 基础路径

def _home() -> Path:
    return Path(os.path.expanduser("~"))


def _documents_dirs() -> list[Path]:
    """「文档」目录的所有可能位置。

    微信 4.x 默认把 ``xwechat_files`` 放在系统的「文档」里，而「文档」在不同机器上
    可能是：
    - ``%USERPROFILE%\\Documents``（常规）；
    - ``%OneDrive%\\Documents`` 或 ``%OneDrive%\\文档``（开了 OneDrive 备份）；
    - ``D:\\Documents`` 等被用户改过位置的（读注册表 ``User Shell Folders``）；
    - 中文系统上 ``文档`` / ``我的文档`` 字面目录。
    只认第一种会导致「明明登录了微信，却显示未检测到」。
    """
    seen: list[Path] = []

    def add(p: Path | str | None) -> None:
        if not p:
            return
        try:
            pp = Path(os.path.expandvars(str(p))).expanduser()
        except (TypeError, ValueError):
            return
        if pp.is_dir() and pp not in seen:
            seen.append(pp)

    # 注册表里的真实「文档」位置（用户改过保存路径时唯一可靠来源）
    try:
        import winreg
        with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
            for name in ("Personal", "{F42EE2D3-909F-4907-8871-4C22FC0BF756}"):
                try:
                    value, _ = winreg.QueryValueEx(k, name)
                except OSError:
                    continue
                add(value)
    except (OSError, ImportError):
        pass

    home = _home()
    for name in ("Documents", "文档", "我的文档"):
        add(home / name)
    for env in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        base = os.environ.get(env)
        if base:
            for name in ("Documents", "文档", "我的文档"):
                add(Path(base) / name)
    add(home / "OneDrive" / "Documents")
    return seen


def _manual_wechat_roots() -> list[Path]:
    """手工指定的微信数据根目录（支持 ``;`` 分隔）。

    ``LOCALDIGEST_WECHAT_DB`` 历史上指向单个消息库；这里兼容三种写法：
    - ``D:\\WeChat\\xwechat_files``      （根目录）
    - ``D:\\WeChat\\xwechat_files\\wxid_x``（账号目录）
    - ``...\\wxid_x\\db_storage\\message\\message_0.db``（消息库文件）
    """
    raw = _configured_value("wechat")
    if not raw.strip():
        return []
    out: list[Path] = []
    for p in [q for q in _split_configured(raw) if q.exists()]:
        if p.is_file():                  # .../message_0.db → .../message/
            p = p.parent
        if p.name == "message":          # .../message/ → 账号目录
            p = p.parent
        if p.name == "db_storage":       # 防御：直接指到 db_storage
            p = p.parent
        # 如果拿到的是账号目录（含 db_storage 或 wxid_ 前缀），上溯到根目录
        if (p / "db_storage").is_dir() or p.name.startswith("wxid_"):
            p = p.parent
        if p.is_dir() and p not in out:
            out.append(p)
    return out


def _wechat_candidate_roots() -> list[Path]:
    """所有「可能」是微信数据根目录的位置（不判断是否存在）。

    常规位置之外的兜底：用户可能在微信设置里把保存路径改到 ``D:\\WeChat``、
    ``D:\\xwechat_files`` 等；这里只探测盘符根目录的几种常见命名，
    **不递归遍历**，开销可忽略。
    """
    cands: list[Path] = []
    seen: set[Path] = set()

    def add(p: Path) -> None:
        if p not in seen:
            seen.add(p)
            cands.append(p)

    for p in _manual_wechat_roots():
        add(p)
    docs = _documents_dirs() + [_home()]
    for d in docs:
        for name in ("xwechat_files", "WeChat Files"):
            add(d / name)
    # 各盘符根目录的常见布局
    for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        root = Path(f"{letter}:\\")
        if not root.is_dir():
            continue
        for rel in ("xwechat_files", "WeChat Files",
                    "Tencent/xwechat_files", "Tencent/WeChat Files",
                    "WeChat/xwechat_files", "WeChat/WeChat Files",
                    "Documents/xwechat_files", "Documents/WeChat Files"):
            add(root / rel)
    return cands


def _wechat_root_dirs() -> list[Path]:
    """实际存在的微信数据根目录。"""
    return [p for p in _wechat_candidate_roots() if p.is_dir()]


def _safe(key: str) -> str:
    return re.sub(r"[^0-9A-Za-z_.-]+", "_", key.replace(":", "_"))


def account_dir(key: str) -> Path:
    """某账号的独立数据目录（快照 / 密钥 / 微信明文）。"""
    return Path(config.data_dir) / "accounts" / _safe(key)


def account_key_path(key: str) -> Path:
    return account_dir(key) / "key.dpapi"


def qq_snapshot_path(key: str) -> Path:
    return account_dir(key) / "nt_msg.plain"


def wechat_plain_dir(key: str) -> Path:
    return account_dir(key) / "plain"


def dingtalk_snapshot_path(key: str) -> Path:
    """钉钉账号的明文快照（解密后的 dingtalk.db）。"""
    return account_dir(key) / "dingtalk.plain"


def _mtime(p: Path | None) -> float:
    try:
        return p.stat().st_mtime if p else 0.0
    except OSError:
        return 0.0


# ---------------------------------------------------------------- 手动指定路径

def _split_configured(raw: str) -> list[Path]:
    out: list[Path] = []
    for part in (raw or "").split(";"):
        part = part.strip()
        if not part:
            continue
        p = Path(os.path.expandvars(part)).expanduser()
        if p not in out:
            out.append(p)
    return out


def _configured_value(kind: str) -> str:
    """读取设置页保存的手动路径；兼容旧 `.env` 配置。"""
    settings_value = ""
    try:
        settings_value = str(
            (settings_store.store.section("paths") or {}).get(kind) or "")
    except Exception:  # noqa: BLE001 —— 设置文件损坏时退回 .env
        settings_value = ""
    env_value = {"qq": config.qq_db_source,
                 "wechat": config.wechat_db_source,
                 "dingtalk": config.dingtalk_base}.get(kind, "") or ""
    if settings_value.strip() and env_value.strip():
        return settings_value + ";" + env_value
    return settings_value or env_value


def dingtalk_base_candidates(raw: str | None = None) -> list[Path]:
    """把手动路径展开成含 ``DBFiles/dingtalk.db`` 的钉钉用户目录列表。

    兼容三种填法：用户目录（含 ``DBFiles``）、``DBFiles`` 目录本身、
    以及直接指向 ``dingtalk.db``；``;`` 可分隔多个。
    """
    value = raw if raw is not None else _configured_value("dingtalk")
    out: list[Path] = []
    for p in _split_configured(value):
        if p.is_file() and p.name.lower() == "dingtalk.db":
            p = p.parent.parent          # .../DBFiles/dingtalk.db → .../<base>
        elif p.name.lower() == "dbfiles":
            p = p.parent
        if (p / "DBFiles" / "dingtalk.db").is_file() and p not in out:
            out.append(p)
    return out


def _qq_account_id(p: Path) -> str:
    """从路径推断 QQ 号（兼容标准布局与自定义目录）。"""
    parts = p.parts
    for i, part in enumerate(parts):
        if part.lower() == "tencent files" and i + 1 < len(parts):
            return parts[i + 1]
    # .../<QQ号>/nt_qq/nt_db/nt_msg.db
    if p.parent.name.lower() == "nt_db" and p.parent.parent.name.lower() == "nt_qq":
        return p.parents[2].name
    return p.parent.name or "default"


def qq_db_candidates(raw: str | None = None) -> list[Path]:
    """把手动路径展开成实际的 ``nt_msg.db`` 文件列表。

    支持三种填法：消息库文件、账号目录（含 ``nt_qq/nt_db``）、
    ``Tencent Files`` 根目录（含多个账号子目录）；``;`` 可分隔多个。
    """
    value = raw if raw is not None else _configured_value("qq")
    out: list[Path] = []
    for p in _split_configured(value):
        if p.is_file():
            if p.name.lower().endswith(".db") and p not in out:
                out.append(p)
            continue
        if not p.is_dir():
            continue
        direct = p / "nt_qq" / "nt_db" / "nt_msg.db"
        if direct.is_file():
            if direct not in out:
                out.append(direct)
            continue
        if (p / "nt_msg.db").is_file():          # 直接指向 nt_db 目录
            cand = p / "nt_msg.db"
            if cand not in out:
                out.append(cand)
            continue
        for child in sorted(p.iterdir()):
            if not child.is_dir():
                continue
            cand = child / "nt_qq" / "nt_db" / "nt_msg.db"
            if cand.is_file() and cand not in out:
                out.append(cand)
    return out


# ---------------------------------------------------------------- 自动识别

def detect_qq_accounts(log: Callable[[str], None] | None = None) -> list[dict]:
    """所有 QQ 账号：标准目录 + 设置页/`.env` 手动指定的位置。"""
    emit = log or (lambda _m: None)
    out: list[dict] = []
    seen_keys: set[str] = set()

    def add(p: Path) -> None:
        acct = _qq_account_id(p)
        key = f"qq:{acct}"
        if key in seen_keys:
            return
        seen_keys.add(key)
        acct_dir = (p.parents[2] if p.parent.name.lower() == "nt_db"
                    and p.parent.parent.name.lower() == "nt_qq" else p.parent)
        out.append({
            "key": key, "platform": "qq", "id": acct,
            "label": f"QQ {acct}", "source": str(p),
            "dir": str(acct_dir), "mtime": _mtime(p),
        })

    base = _home() / "Documents" / "Tencent Files"
    if base.is_dir():
        for d in sorted(base.iterdir()):
            p = d / "nt_qq" / "nt_db" / "nt_msg.db"
            if p.is_file():
                add(p)

    configured = qq_db_candidates()
    if configured:
        emit(f"QQ 探测：手动路径解析出 {len(configured)} 个消息库")
        for p in configured:
            emit(f"  {p}")
            add(p)
    elif _configured_value("qq").strip():
        emit("QQ 探测：手动路径没有解析出 nt_msg.db，请检查层级"
             "（可填 nt_msg.db、账号目录或 Tencent Files 根目录）")
    return out


def detect_wechat_accounts(log: Callable[[str], None] | None = None) -> list[dict]:
    """所有微信账号：``<文档>/xwechat_files/<账号>/db_storage/message/message_*.db``。

    「文档」位置见 :func:`_documents_dirs`（含 OneDrive、本地化目录、注册表自定义路径）。
    旧版 ``WeChat Files`` 下的 ``msg_*.db`` 也兼容。账号 id 取目录名。

    ``log``：诊断输出（查了哪些根目录、每个子目录为什么没被采纳）。
    """
    emit = log or (lambda _m: None)
    out: list[dict] = []
    seen_keys: set[str] = set()

    roots = _wechat_root_dirs()
    if not roots:
        emit("微信探测：没有找到 xwechat_files / WeChat Files 目录，检查过：")
        candidates = _wechat_candidate_roots()
        for d in candidates:
            emit(f"  候选目录 {d}（存在={d.is_dir()}）")
        if not candidates:
            emit("  未能解析出任何「文档」目录（注册表与常见路径均未命中）")
        else:
            emit("  如果微信把数据保存在别处，请把该目录加入 LOCALDIGEST_WECHAT_DB "
                 "或反馈日志以便补充探测规则")
        return out

    for base in roots:
        emit(f"微信探测：扫描 {base}")
        try:
            children = sorted(base.iterdir())
        except OSError as e:
            emit(f"  无法枚举：{e}")
            continue
        for d in children:
            if not d.is_dir() or d.name in ("all_users", "Backup", "Applet"):
                continue
            dbs: list[Path] = []
            msg_dir = d / "db_storage" / "message"
            if msg_dir.is_dir():
                dbs.extend(p for p in msg_dir.glob("message_*.db")
                           if "fts" not in p.name and "resource" not in p.name)
            dbs.extend(p for p in d.glob("msg_*.db") if p.is_file())
            if not dbs:
                emit(f"  跳过 {d.name}：没有 message_*.db（可能未登录/未建库）")
                continue
            key = f"wechat:{d.name}"
            if key in seen_keys:
                emit(f"  跳过 {d.name}：同名账号已从其它根目录发现")
                continue
            seen_keys.add(key)
            contact = d / "db_storage" / "contact" / "contact.db"
            out.append({
                "key": key, "platform": "wechat", "id": d.name,
                "label": f"微信 {d.name}", "source": str(d),
                "dir": str(d), "message_dbs": [str(p) for p in dbs],
                "contact_db": str(contact) if contact.is_file() else "",
                "mtime": max((_mtime(p) for p in dbs), default=0.0),
            })
    emit(f"微信探测：共识别 {len(out)} 个账号")
    return out


def detect_dingtalk_accounts(log: Callable[[str], None] | None = None) -> list[dict]:
    """所有钉钉账号：``%APPDATA%\\DingTalk\\<hash>_v3\\DBFiles\\dingtalk.db``。

    一个用户目录对应一个登录账号；account id 取目录名（如 ``a1b2c3_v3``），
    uid 在取钥阶段从日志解析并写入明文库旁 meta。手动路径
    ``LOCALDIGEST_DINGTALK_BASE`` 优先。
    """
    emit = log or (lambda _m: None)
    out: list[dict] = []
    seen_keys: set[str] = set()

    bases: list[Path] = []
    manual = _configured_value("dingtalk")
    for mb in dingtalk_base_candidates(manual):
        if mb not in bases:
            bases.append(mb)
    if (manual or "").strip() and not bases:
        emit(f"钉钉探测：手动路径未找到 DBFiles/dingtalk.db：{manual}")
    try:
        from localdigest.core.adapters.dingtalk_key import iter_dingtalk_bases
        for b in iter_dingtalk_bases():
            if b not in bases:
                bases.append(b)
    except Exception as e:  # noqa: BLE001 —— 探测失败只跳过钉钉
        emit(f"钉钉探测：iter_dingtalk_bases 失败：{e}")

    for base in bases:
        key = f"dingtalk:{base.name}"
        if key in seen_keys:
            continue
        seen_keys.add(key)
        db = base / "DBFiles" / "dingtalk.db"
        out.append({
            "key": key, "platform": "dingtalk", "id": base.name,
            "label": f"钉钉 {base.name}", "source": str(db),
            "dir": str(base), "base_dir": str(base),
            "mtime": _mtime(db),
        })
    emit(f"钉钉探测：共识别 {len(out)} 个账号")
    return out


def detect_accounts(log: Callable[[str], None] | None = None) -> list[dict]:
    # 钉钉诊断单独收集，避免污染「微信未检测到」的排障文案
    return (detect_qq_accounts() + detect_wechat_accounts(log)
            + detect_dingtalk_accounts(None))


_last_wechat_diag: list[str] = []
_last_wechat_diag_sig: tuple[str, ...] = ()


def last_wechat_diagnosis() -> list[str]:
    """最近一次微信探测的诊断文本（设置页展示/排障用）。"""
    return list(_last_wechat_diag)


# ---------------------------------------------------------------- 注册表

def _load_registry() -> dict:
    # 注册表读写只走 settings_store（唯一权威源），避免 settings ↔ accounts 循环依赖
    return settings_store.store.registry()


def _save_registry(data: dict) -> dict:
    return settings_store.store.save_registry(data)


def refresh_registry() -> dict:
    """重新扫描并更新注册表；当前账号失效时自动切到最近使用的那个。"""
    global _last_wechat_diag, _last_wechat_diag_sig

    reg = _load_registry()
    diag: list[str] = []
    detected = detect_accounts(diag.append)
    _last_wechat_diag = diag
    wx_found = [a for a in detected if a.get("platform") == "wechat"]
    sig = tuple(diag)
    if not wx_found and sig != _last_wechat_diag_sig:
        # 只在诊断结果变化时落日志，避免每次刷新刷屏
        _last_wechat_diag_sig = sig
        try:
            from localdigest import runlog
            runlog.warn("未检测到微信账号，探测诊断如下：", topic="wechat")
            for line in diag[-40:]:
                runlog.warn(line, topic="wechat")
        except Exception:  # noqa: BLE001 —— 日志失败不影响账号识别
            pass
    known = {a["key"]: a for a in reg.get("known", []) if a.get("key")}
    for a in detected:
        known[a["key"]] = a
    active = reg.get("active") or {}

    present_keys = {a["key"] for a in detected}
    for platform in PLATFORMS:
        cands = [a for a in detected if a["platform"] == platform]
        if not cands:
            continue  # 该平台当前未登录：保留上次的 active，只标成不可用
        if active.get(platform) not in present_keys:
            active[platform] = max(cands, key=lambda a: a.get("mtime", 0))["key"]

    reg = {"active": active, "known": list(known.values())}
    _save_registry(reg)
    try:
        seed_legacy_assets()
    except Exception:  # noqa: BLE001 —— 迁移失败不影响启动
        pass
    return reg


def known_accounts(platform: str | None = None) -> list[dict]:
    items = _load_registry().get("known", [])
    if platform:
        items = [a for a in items if a.get("platform") == platform]
    return items


def active_key(platform: str) -> str | None:
    # 缺失时由 settings_store 触发一次 refresh_registry（首次运行自动识别）
    return settings_store.store.active_key(platform)


def active_keys() -> list[str]:
    return settings_store.store.active_keys()


def active_account(platform: str) -> dict | None:
    key = active_key(platform)
    if not key:
        return None
    for a in known_accounts():
        if a.get("key") == key:
            return a
    return None


def set_active(platform: str, key: str | None) -> None:
    settings_store.store.set_active(platform, key)


_label_cache: dict[str, str] = {}


def _wechat_id_candidates(acct_id: str) -> list[str]:
    """由账号目录名推测可能的 contact.username 候选（按可信度排序）。

    微信 4.x 目录名常见 ``wxid_xxx_yyyy``（末段 4 位短哈希），真正的 wxid
    是去掉末段；也有纯 ``wxid_xxx`` 或自定义目录名。这里一次性给出多个候选，
    让查名逻辑对随机目录名与旧格式都兼容。去重且保持顺序。
    """
    cands: list[str] = []

    def add(v: str) -> None:
        v = v.strip()
        if v and v not in cands:
            cands.append(v)

    add(acct_id)
    # 去末段哈希：wxid_xxx_be06 -> wxid_xxx（仅当形如 ..._xxxx 且前缀像 id）
    if "_" in acct_id:
        head, tail = acct_id.rsplit("_", 1)
        if head and 2 <= len(tail) <= 8 and tail.isalnum():
            add(head)
    # 去掉 wxid_ 前缀的形式（部分版本库里未必带前缀）
    if acct_id.startswith("wxid_"):
        add(acct_id[len("wxid_"):])
        if len(cands) >= 2 and "_" in cands[1]:
            add(cands[1][len("wxid_"):] if cands[1].startswith("wxid_") else cands[1])
    return cands


def _query_wechat_name(contact_plain: Path, acct_id: str) -> tuple[str, str]:
    """在单个 contact.db 明文库里查 acct_id 对应的昵称与微信号（alias）。"""
    import sqlite3

    if not contact_plain.is_file():
        return "", ""
    cands = _wechat_id_candidates(acct_id)
    conn = sqlite3.connect(str(contact_plain))
    conn.row_factory = sqlite3.Row
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(contact)")}
        for cand in cands:
            # 先精确匹配 username，再前缀 LIKE（应对库里带后缀存储的情况）
            for sql, arg in (
                ("SELECT remark, nick_name, alias FROM contact WHERE username=?", cand),
                ("SELECT remark, nick_name, alias FROM contact WHERE username LIKE ?", cand + "%"),
            ):
                try:
                    row = conn.execute(sql, (arg,)).fetchone()
                except sqlite3.Error:
                    continue
                if row is None:
                    continue
                name = (row["remark"] or row["nick_name"] or "").strip()
                alias = (row["alias"] or "").strip() if "alias" in cols else ""
                if name or alias:
                    return name, alias
        return "", ""
    except sqlite3.Error:
        return "", ""
    finally:
        conn.close()


def _wechat_self_names(contact_plain: Path, acct_id: str) -> tuple[str, str]:
    """从 contact.db 找出「本账号自己」的昵称与微信号（alias）。

    保留此函数供外部/测试调用；内部等价于在单个库里查名。
    """
    return _query_wechat_name(contact_plain, acct_id)


def _all_contact_plain_files() -> list[Path]:
    """所有已解密的微信联系人明文库（含当前账号、其它账号、全局旧目录）。

    微信的 contact.db 通常含本机注册过的多数联系人；只要任意一个账号
    解密成功，就能给其它账号补上显示名。按：当前账号 → 其它账号 →
    全局目录 的顺序，命中即止。
    """
    out: list[Path] = []
    seen: set[Path] = set()

    def add(p: Path | str) -> None:
        try:
            q = Path(p).resolve()
        except OSError:
            return
        if q.is_file() and q not in seen:
            seen.add(q)
            out.append(q)

    cur = active_account("wechat")
    if cur:
        add(wechat_plain_dir(cur["key"]) / "contact.plain")
    for acct in known_accounts("wechat"):
        add(wechat_plain_dir(acct.get("key", "")) / "contact.plain")
    add(Path(config.wechat_plain_dir) / "contact.plain")
    add(Path(config.wechat_contact_plain))
    # 兜底：accounts 目录下任何账号的 plain/contact.plain
    try:
        base = Path(config.data_dir) / "accounts"
        if base.is_dir():
            for p in sorted(base.glob("*/plain/contact.plain")):
                add(p)
    except OSError:
        pass
    return out


def _wechat_friendly_fallback(acct: dict, key: str) -> str:
    """彻底读不到昵称时的降级名：带可辨识片段 + 状态提示。

    随机目录名（如 wxid_gi1iab6798bt22_90f0）截前 8 位会得到 gi1iab679
    这类难以分辨、且看着像乱码的串。这里保留去掉末段哈希后的完整 wxid 主体，
    并显式标注「未解析」，让用户知道这是「尚未解密出通讯录」而非账号真名。
    """
    raw = str(acct.get("id") or key)
    cands = _wechat_id_candidates(raw)
    # 优先展示「去掉 wxid_ 前缀、去掉末段哈希」后的主体，长度适中便于分辨
    short_id = raw
    for c in cands:
        body = c[len("wxid_"):] if c.startswith("wxid_") else c
        if body and body != raw:
            short_id = body
            break
    if len(short_id) > 16:
        short_id = short_id[:16] + "…"
    return f"微信 · {short_id}（未解析，需解密通讯录）"


def wechat_account_label(key: str) -> str:
    """友好名：微信 · 许上仙（Chao_yuyuyuyu）。

    查名策略：遍历本机**所有已解密的 contact.plain**（当前账号、其它账号、
    全局旧目录），任一库里查到该账号 id 的昵称即采用。因为微信通讯录是跨
    账号共享的，只要有一个账号解密成功，就能给其余账号补上真名——这解决
    了「移植到新机器后多个账号都显示随机目录名」的问题。
    实在查不到才降级为带「未解析」提示的可辨识标识。
    """
    if key in _label_cache:
        return _label_cache[key]
    acct = next((a for a in known_accounts("wechat") if a.get("key") == key), None)
    if acct is None:
        return key
    acct_id = str(acct.get("id") or "")
    name = alias = ""
    for contact in _all_contact_plain_files():
        name, alias = _query_wechat_name(contact, acct_id)
        if name or alias:
            break
    if name:
        label = "微信 · " + name + (f"（{alias}）" if alias and alias != name else "")
    else:
        label = _wechat_friendly_fallback(acct, key)
    _label_cache[key] = label
    return label


def account_label(key: str | None) -> str:
    if not key:
        return "未检测到"
    if key.startswith("wechat:"):
        return wechat_account_label(key)
    if key.startswith("dingtalk:"):
        # 钉钉若已解密，优先用明文库 meta 里的 uid 显示得更友好
        try:
            from localdigest.core.adapters.dingtalk_key import read_meta
            meta = read_meta(dingtalk_snapshot_path(key))
            uid = str(meta.get("uid") or "").strip()
            if uid:
                return f"钉钉 {uid}"
        except Exception:  # noqa: BLE001
            pass
    for a in known_accounts():
        if a.get("key") == key:
            return a.get("label") or key
    return key


# ---------------------------------------------------------------- 路径解析（worker 用）

def qq_source_and_paths() -> tuple[Path | None, Path, Path]:
    """返回（当前 QQ 源库, 密钥缓存, 明文快照）。一律按「当前账号」解析。

    多账号时，.env 里的 LOCALDIGEST_QQ_DB 只对它所指向的那个账号有效：
    当前账号正是它指定的账号才使用，否则忽略（否则换号后会一直解错库）。
    只有一个账号时保留 .env 覆盖语义（老用户显式配置仍然生效）。
    """
    detected = detect_qq_accounts()
    acct = active_account("qq")
    configured = qq_db_candidates()

    # 手动路径优先，但仍按账号作用域：只有当前账号命中时才用它
    def _pick(cands: list[Path]) -> Path | None:
        if not cands:
            return None
        if acct:
            for c in cands:
                if f"qq:{_qq_account_id(c)}" == acct["key"]:
                    return c
            return None
        return cands[0]

    if acct:
        chosen = _pick(configured)
        if chosen is not None:
            return (chosen, account_key_path(acct["key"]),
                    qq_snapshot_path(acct["key"]))
        src = Path(acct.get("source", ""))
        if src.is_file():
            return src, account_key_path(acct["key"]), qq_snapshot_path(acct["key"])
        # 账号目录存在但库暂不可用（未登录）→ 仍然绑定该账号，不串到别人
        return None, account_key_path(acct["key"]), qq_snapshot_path(acct["key"])

    chosen = _pick(configured)
    if chosen is not None:
        key = f"qq:{_qq_account_id(chosen)}"
        return chosen, account_key_path(key), qq_snapshot_path(key)
    return None, Path(config.qq_key_dpapi), Path(config.msg_db_path)


def wechat_paths() -> tuple[list[Path], list[Path], Path, Path, Path]:
    """返回（消息库, 联系人库, 密钥缓存, 明文目录）。

    未识别账号时回退全局 discovery + config。
    """
    acct = active_account("wechat")
    if acct:
        dbs = [Path(p) for p in acct.get("message_dbs", []) if Path(p).is_file()]
        contacts = [Path(acct["contact_db"])] if acct.get("contact_db") else []
        return (dbs, contacts, account_key_path(acct["key"]),
                wechat_plain_dir(acct["key"]))
    from localdigest.core.discovery import (
        discover_wechat_contact_db, discover_wechat_message_db)

    return (discover_wechat_message_db(), discover_wechat_contact_db(),
            Path(config.wechat_key_dpapi), Path(config.wechat_plain_dir))


def dingtalk_paths() -> tuple[Path | None, Path, Path]:
    """返回（当前钉钉密文库, 密钥缓存, 明文快照）。按「当前账号」解析。"""
    acct = active_account("dingtalk")
    if acct:
        src = Path(acct.get("source", ""))
        key = acct["key"]
        return (src if src.is_file() else None,
                account_key_path(key), dingtalk_snapshot_path(key))
    # 未识别账号：自动挑一个钉钉目录，用全局 key/明文路径
    try:
        from localdigest.core.adapters.dingtalk_key import find_dingtalk_dir, DB_REL
        base = find_dingtalk_dir()
        src = base / DB_REL
        return (src if src.is_file() else None,
                Path(config.data_dir) / "dingtalk_key.dpapi",
                Path(config.dingtalk_plain_db))
    except Exception:  # noqa: BLE001
        return None, Path(config.data_dir) / "dingtalk_key.dpapi", \
            Path(config.dingtalk_plain_db)


# ---------------------------------------------------------------- 读取路径（带旧数据回退）

def qq_plain_for_reading() -> Path:
    """当前账号的 QQ 明文快照；账号快照还没生成时回退全局旧快照。

    回退只是为了让设置页/首轮扫描能立刻看到会话；worker 刷新时仍会写入
    账号目录，生成后自动切过去。
    """
    acct = active_account("qq")
    if acct:
        p = qq_snapshot_path(acct["key"])
        if p.exists():
            return p
    # 只有「当前账号恰好是本机唯一账号」时才允许回退旧快照；
    # 多账号、或切到一个没登录的账号时，绝不能拿别的账号数据充数。
    detected = detect_qq_accounts()
    if acct and len(detected) == 1 and detected[0]["key"] == acct["key"]:
        return Path(config.msg_db_path)
    return qq_snapshot_path(acct["key"]) if acct else Path(config.msg_db_path)


def wechat_plain_for_reading() -> Path:
    """当前账号的微信明文目录；账号目录为空时回退全局旧目录。"""
    acct = active_account("wechat")
    if acct:
        d = wechat_plain_dir(acct["key"])
        if d.is_dir() and any(d.glob("msg_*.plain")):
            return d
    detected = detect_wechat_accounts()
    if acct and len(detected) == 1 and detected[0]["key"] == acct["key"]:
        return Path(config.wechat_plain_dir)
    return wechat_plain_dir(acct["key"]) if acct else Path(config.wechat_plain_dir)


def dingtalk_plain_for_reading() -> Path:
    """当前钉钉账号的明文快照路径（读取用；是否存在由调用方判断）。"""
    acct = active_account("dingtalk")
    if acct:
        return dingtalk_snapshot_path(acct["key"])
    return Path(config.dingtalk_plain_db)


# ---------------------------------------------------------------- 旧数据一次性迁移

def seed_legacy_assets() -> None:
    """把旧的全局快照/密钥复制进账号目录。

    只在「该平台恰好只有一个账号」时执行——只有一个账号才不存在归属歧义。
    多账号时不猜，交给用户在设置页选账号后点「解密当前账号」。
    """
    import shutil

    qq_accts = detect_qq_accounts()
    if len(qq_accts) == 1:
        key = qq_accts[0]["key"]
        legacy_snap = Path(config.msg_db_path)
        dst_snap = qq_snapshot_path(key)
        if legacy_snap.is_file() and not dst_snap.exists():
            dst_snap.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(legacy_snap, dst_snap)
        legacy_key = Path(config.qq_key_dpapi)
        dst_key = account_key_path(key)
        if legacy_key.is_file() and not dst_key.exists():
            dst_key.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(legacy_key, dst_key)

    wx_accts = detect_wechat_accounts()
    if len(wx_accts) == 1:
        key = wx_accts[0]["key"]
        legacy_key = Path(config.wechat_key_dpapi)
        dst_key = account_key_path(key)
        if legacy_key.is_file() and not dst_key.exists():
            dst_key.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(legacy_key, dst_key)
        legacy_dir = Path(config.wechat_plain_dir)
        dst_dir = wechat_plain_dir(key)
        if legacy_dir.is_dir() and not (dst_dir.is_dir() and any(dst_dir.glob("msg_*.plain"))):
            dst_dir.mkdir(parents=True, exist_ok=True)
            for f in legacy_dir.glob("*.plain"):
                target = dst_dir / f.name
                if target.exists():
                    continue
                try:
                    os.link(f, target)  # 同盘硬链接，几乎零成本
                except OSError:
                    shutil.copy2(f, target)
