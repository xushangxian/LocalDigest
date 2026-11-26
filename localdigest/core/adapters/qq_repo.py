"""QQ 明文库 IO 适配器：遍历消息、读最近联系人显示名、列会话。

解析逻辑全部在 :mod:`localdigest.core.parsers.messages`（纯函数）；
本模块只负责只读打开 SQLite 并把行喂给解析器。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Iterable

from localdigest.core.parsers.messages import Message, parse_message


def _ro_uri(db_path: str | Path) -> str:
    return f"file:{Path(db_path).as_posix()}?mode=ro&immutable=1"


def iter_messages(db_path: str | Path,
                  only_peers: set[str] | None = None,
                  min_time: int | None = None) -> Iterable[Message]:
    """遍历明文库消息（按时间升序）。

    - ``only_peers``：只遍历这些会话（群号 / 好友 uid）。``None`` = 全部；空集 = 都不遍历。
    - ``min_time``：只遍历时间戳 >= min_time（unix 秒）的消息，用于「从某时间点开始监听」。
    """
    conn = sqlite3.connect(_ro_uri(db_path), uri=True)
    conn.row_factory = sqlite3.Row
    sender_names = load_sender_names(db_path)
    cols = "[40001],[40020],[40021],[40050],[40093],[40800]"
    where = "[40800] IS NOT NULL"
    args: list = []
    if min_time is not None:
        where += " AND [40050] >= ?"
        args.append(min_time)
    try:
        for table in ("group_msg_table", "c2c_msg_table"):
            kind = "group" if table == "group_msg_table" else "c2c"
            try:
                cur = conn.execute(
                    f"SELECT {cols} FROM {table} WHERE {where} ORDER BY [40050]", args)
            except sqlite3.Error:
                continue
            for row in cur:
                msg = parse_message(row, kind)
                if msg is None:
                    continue
                if not msg.sender_nick and msg.sender_uid in sender_names:
                    msg.sender_nick = sender_names[msg.sender_uid]
                if only_peers is not None and msg.peer not in only_peers:
                    continue
                yield msg
    finally:
        conn.close()


def load_peer_names(msg_db_path: str | Path) -> dict[str, str]:
    """peer（群号 / 好友 uid）→ 显示名，取自最近联系表 recent_contact_v3_table。

    - 群（数字 peer）：40094 = 群名
    - 好友（u_xxx peer）：40094 = 备注，空则回退 40093 = 昵称
    """
    conn = sqlite3.connect(_ro_uri(msg_db_path), uri=True)
    names: dict[str, str] = {}
    try:
        for peer, nick, remark in conn.execute(
                "SELECT [40021],[40093],[40094] FROM recent_contact_v3_table "
                "WHERE [40021] IS NOT NULL"):
            peer = str(peer)
            if not peer:
                continue
            name = remark or ("" if peer.isdigit() else nick or "")
            if name:
                names[peer] = name
    except sqlite3.Error:
        pass
    try:
        # 匿名好友（u_xxx 加密 uid）在最近联系表里没备注/昵称，界面直接显示
        # 24 位 uid 会像"乱码"。用映射表补成数字 QQ 号，可读得多。
        for uid, uin in conn.execute(
                "SELECT [48902],[1002] FROM nt_uid_mapping_table "
                "WHERE [48902] IS NOT NULL AND [1002] IS NOT NULL"):
            uid, uin = str(uid), str(uin)
            if uid.startswith("u_") and uin and uid not in names:
                names[uid] = "好友 " + uin
    except sqlite3.Error:
        pass
    finally:
        conn.close()
    return names


def load_sender_names(msg_db_path: str | Path) -> dict[str, str]:
    """加密 uid → 可读发送者名（QQ 号），用于群消息。

    QQ 群消息的 sender_nick 恒为空，界面只能显示 ``u_xxx`` 这种随机串，
    用户会当成乱码。nt_uid_mapping_table 里能查到一部分 uid→QQ 号，
    查不到的再由界面层退化成短标签。
    """
    conn = sqlite3.connect(_ro_uri(msg_db_path), uri=True)
    names: dict[str, str] = {}
    try:
        for uid, uin in conn.execute(
                "SELECT [48902],[1002] FROM nt_uid_mapping_table "
                "WHERE [48902] IS NOT NULL AND [1002] IS NOT NULL"):
            uid, uin = str(uid), str(uin)
            if uid.startswith("u_") and uin and uid not in names:
                names[uid] = "QQ " + uin
    except sqlite3.Error:
        pass
    finally:
        conn.close()
    return names


def list_peers(msg_db_path: str | Path) -> list[dict]:
    """列出明文库里出现过的所有会话（群 + 私聊），附显示名。"""
    conn = sqlite3.connect(_ro_uri(msg_db_path), uri=True)
    names = load_peer_names(msg_db_path)
    peers: list[dict] = []
    seen: set[str] = set()
    try:
        for table, kind in (("group_msg_table", "group"), ("c2c_msg_table", "c2c")):
            try:
                cur = conn.execute(
                    f"SELECT DISTINCT [40021] FROM {table} WHERE [40021] IS NOT NULL")
                for (peer,) in cur:
                    peer = str(peer)
                    if not peer or peer in seen:
                        continue
                    seen.add(peer)
                    peers.append({"peer": peer, "kind": kind, "name": names.get(peer, "")})
            except sqlite3.Error:
                continue
    finally:
        conn.close()
    peers.sort(key=lambda p: (p["kind"] != "group", p["name"], p["peer"]))
    return peers
