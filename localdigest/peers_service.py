"""会话列表业务能力：当前账号的 QQ + 微信会话（供设置页监听范围使用）。

GUI 不应自己拼「读明文库 + 判断是否存在」的逻辑；这里统一处理失败回退。

性能：切到「监听范围」页会触发枚举，三平台明文库枚举是磁盘密集操作。
按源文件签名缓存——文件 (路径, mtime_ns, size) 均未变时直接复用上次结果，
解密成功后由 decrypt_service.clear_label_cache() 主动失效。
"""

from __future__ import annotations

import threading
from pathlib import Path

# 缓存：签名不变则复用会话列表。返回给调用方的是副本，避免外部改动污染缓存。
_CACHE_LOCK = threading.Lock()
_PEERS_CACHE: dict = {"sig": None, "rows": None}


def _stat_sig(path: Path) -> tuple:
    """单条路径的 (mtime_ns, size)；不存在/不可读时返回哨兵值。"""
    try:
        st = path.stat()
        return (int(st.st_mtime_ns), st.st_size)
    except OSError:
        return (-1, -1)


def _source_signature() -> tuple:
    """三平台明文库签名；任一文件增改都会改变它，从而让缓存失效。"""
    from localdigest import accounts

    sig: list = []
    qq = Path(accounts.qq_plain_for_reading() or "")
    sig.append(("qq", str(qq), _stat_sig(qq) if str(qq) else (-1, -1)))
    wdir = Path(accounts.wechat_plain_for_reading() or "")
    sig.append(("wx", str(wdir), _stat_sig(wdir) if str(wdir) else (-1, -1)))
    if wdir.is_dir():
        sig.append(("wx_contact", "", _stat_sig(wdir / "contact.plain")))
        for db in sorted(wdir.glob("message_*.db")):
            sig.append(("wx_db", db.name, _stat_sig(db)))
    dt = Path(accounts.dingtalk_plain_for_reading() or "")
    sig.append(("dt", str(dt), _stat_sig(dt) if str(dt) else (-1, -1)))
    return tuple(sig)


def invalidate_peers_cache() -> None:
    """解密成功 / 账号切换后调用，强制下次枚举重新读库。"""
    with _CACHE_LOCK:
        _PEERS_CACHE["sig"] = None
        _PEERS_CACHE["rows"] = None


def _scan_peers() -> list[dict]:
    """真正读库的部分。

    返回 ``[{"peer", "kind", "name", "source": "qq"|"wechat"}]``；
    任一平台读取失败只跳过该平台（页面显示「暂无会话」而不是报错）。
    """
    peers: list[dict] = []

    try:
        from localdigest import accounts
        from localdigest.core.adapters.qq_repo import list_peers as qq_list_peers

        qq_plain = accounts.qq_plain_for_reading()
        if Path(qq_plain).exists():
            for p in qq_list_peers(qq_plain):
                p["source"] = "qq"
                peers.append(p)
    except Exception:  # noqa: BLE001 —— 没解密/库损坏时页面照常展示
        pass

    try:
        from localdigest import accounts
        from localdigest.core.adapters.wechat_repo import list_wechat_peers

        wdir = Path(accounts.wechat_plain_for_reading())
        wcontact = wdir / "contact.plain"
        if wdir.is_dir():
            for p in list_wechat_peers(wdir, wcontact if wcontact.exists() else None):
                p["source"] = "wechat"
                peers.append(p)
    except Exception:  # noqa: BLE001
        pass

    try:
        from localdigest import accounts
        from localdigest.core.adapters.dingtalk_repo import list_dingtalk_peers

        dt_plain = Path(accounts.dingtalk_plain_for_reading())
        if dt_plain.is_file():
            for p in list_dingtalk_peers(dt_plain):
                p["source"] = "dingtalk"
                peers.append(p)
    except Exception:  # noqa: BLE001
        pass

    return peers


def current_peers() -> list[dict]:
    """当前账号已解密的全部会话（按源文件签名缓存）。

    签名未变直接返回缓存副本；这样反复切到监听页不再重复全量枚举数据库。
    """
    try:
        sig = _source_signature()
    except Exception:  # noqa: BLE001 —— 取签名失败就退化为每次重扫
        sig = None
    if sig is not None:
        with _CACHE_LOCK:
            cached = _PEERS_CACHE["rows"]
            if _PEERS_CACHE["sig"] == sig and cached is not None:
                return [dict(r) for r in cached]
    rows = _scan_peers()
    if sig is not None:
        with _CACHE_LOCK:
            _PEERS_CACHE["sig"] = sig
            _PEERS_CACHE["rows"] = [dict(r) for r in rows]
    return rows
