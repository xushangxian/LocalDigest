"""会话列表业务能力：当前账号的 QQ + 微信会话（供设置页监听范围使用）。

GUI 不应自己拼「读明文库 + 判断是否存在」的逻辑；这里统一处理失败回退。
"""

from __future__ import annotations

from pathlib import Path


def current_peers() -> list[dict]:
    """当前账号已解密的全部会话。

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
