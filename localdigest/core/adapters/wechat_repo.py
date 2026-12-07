"""微信明文库 IO 适配器：联系人、会话列表、消息遍历。

文本解码（zstd/bytes/str）与单行解析在
:mod:`localdigest.core.parsers.wechat_messages`（纯函数）。
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from typing import Iterable

from localdigest.core.parsers.messages import Message
from localdigest.core.parsers.wechat_messages import (
    WX_PREFIX, _md5, parse_wechat_message,
)


def load_wechat_names(contact_plain: str | Path) -> dict[str, str]:
    """从 contact.db 明文库读 username → 显示名（备注优先，其次昵称）。key 不带前缀。

    无名群（contact 里无 remark/nick_name）用 ``chat_room.ext_buffer`` 里的成员 wxid
    反查昵称拼接兜底（微信本身对无名群也是显示成员名拼接）。
    """
    p = Path(contact_plain)
    if not p.exists():
        return {}
    conn = sqlite3.connect(p)
    conn.row_factory = sqlite3.Row
    names: dict[str, str] = {}
    try:
        for r in conn.execute(
                "SELECT username, remark, nick_name FROM contact WHERE username IS NOT NULL"):
            name = (r["remark"] or r["nick_name"] or "").strip()
            if name:
                names[r["username"]] = name

        # 无名群兜底：成员昵称拼接
        try:
            for r in conn.execute(
                    "SELECT username, ext_buffer FROM chat_room "
                    "WHERE username LIKE '%@chatroom' AND ext_buffer IS NOT NULL"):
                if names.get(r["username"]):
                    continue
                wxids = re.findall(rb"wxid_[A-Za-z0-9_-]+", r["ext_buffer"] or b"")
                shown: list[str] = []
                for w in wxids:
                    n = names.get(w.decode("utf-8", "replace"))
                    if n and n not in shown:
                        shown.append(n)
                    if len(shown) >= 4:
                        break
                if shown:
                    names[r["username"]] = "、".join(shown)
        except sqlite3.Error:
            pass
    except sqlite3.Error:
        pass
    finally:
        conn.close()
    return names


def _plain_files(path: str | Path) -> list[Path]:
    """接受单文件或目录：返回其中的 msg_*.plain 明文库列表。"""
    p = Path(path)
    if p.is_dir():
        return sorted(p.glob("msg_*.plain"))
    return [p] if p.is_file() else []


def list_wechat_peers(msg_plain: str | Path,
                      contact_plain: str | Path | None = None) -> list[dict]:
    """列出微信明文库（文件或目录）里的所有会话，返回 [{"peer","kind","name"}]（带 wx: 前缀）。"""
    names = load_wechat_names(contact_plain) if contact_plain else {}
    peers: list[dict] = []
    seen: set[str] = set()
    for f in _plain_files(msg_plain):
        conn = sqlite3.connect(str(f))
        conn.row_factory = sqlite3.Row
        try:
            # is_session=1 才是当前会话；0 是已删除好友/群成员/陌生人，不列出
            for r in conn.execute("SELECT user_name FROM Name2Id WHERE is_session = 1"):
                u = r["user_name"]
                if not u or u in seen:
                    continue
                seen.add(u)
                kind = "group" if ("@chatroom" in u or "@openim" in u) else "c2c"
                peers.append({"peer": WX_PREFIX + u, "kind": kind, "name": names.get(u, "")})
        except sqlite3.Error:
            pass
        finally:
            conn.close()
    peers.sort(key=lambda p: (p["kind"] != "group", p["name"], p["peer"]))
    return peers


def iter_wechat_messages(msg_plain: str | Path,
                         only_peers: set[str] | None = None,
                         min_time: int | None = None,
                         include_media: bool = False) -> Iterable[Message]:
    """遍历微信明文消息库（文件或目录）里的文本消息（按时间升序）。

    ``only_peers``：原生会话名集合（不带 wx: 前缀，如 ``528686...@chatroom``）。
    只遍历这些会话对应的 ``Msg_<md5>`` 表——把会话过滤下推到「选表」层面，
    避免每轮全量解析十几万条无关消息（性能关键：实测占单轮耗时 70%+）。
    ``None`` = 全部；空集 = 都不遍历。

    ``min_time``（P0-18）：时间下限（unix 秒）下推到 SQL，减少无关行解析；
    区间左闭右开由调用方 collect._in_range 统一把关，这里用 ``>=`` 与之一致。

    ``include_media``（P0-17）：是否纳入图片(3)/视频(43)。默认 False 只取
    文本(1)+语音(34)；微信媒体拿不到 md5 无法富化，默认放开会浪费大量 token，
    需用户在设置里显式开启（``media.wechat_media_enabled``）。
    """
    want = None
    if only_peers is not None:
        want = set(str(x).removeprefix("wx:") for x in only_peers)
        if not want:
            return
    for f in _plain_files(msg_plain):
        conn = sqlite3.connect(str(f))
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute("SELECT user_name FROM Name2Id").fetchall()
            hash_to_name = {_md5(r["user_name"]): r["user_name"] for r in rows}
            tables = [r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'Msg_%'")]

            for t in tables:
                h = t[len("Msg_"):]
                uname = hash_to_name.get(h)
                if uname is None:
                    continue
                if want is not None and uname not in want:
                    continue
                # 语音（local_type=34）也纳入：正文只是元数据，音频本体由富化层
                # 从 media_N.plain 取。server_id 是语音关联 VoiceInfo.svr_id 的键。
                # P0-17：图片(3)/视频(43)默认不取，include_media=True 时才纳入。
                # appmsg(49) 是位标志复合类型（0x2100000031 等），文件消息在其中
                # （XML <type>6</type>），附件摘要依赖它 → 始终纳入；解析层把
                # 非文件卡片转成规则层可丢弃的占位文本，不会进 LLM。
                types = "(1, 34, 3, 43)" if include_media else "(1, 34)"
                # 注意括号：AND 优先于 OR，漏括号会让 min_time 对 IN 白名单失效
                where = (f"(local_type IN {types} "
                         f"OR (local_type & 4294967295) = 49)")
                args: list = []
                if min_time is not None:
                    where += " AND create_time >= ?"  # 左闭，与 collect._in_range 一致
                    args.append(int(min_time))
                try:
                    cols = {r[1] for r in conn.execute(f'PRAGMA table_info("{t}")')}
                    sel = ("local_id, local_type, real_sender_id, create_time, message_content"
                           + (", server_id" if "server_id" in cols else "")
                           # 微信 4.x 图片的 md5 藏在 packed_info_data protobuf 里，
                           # 早期探针只读 message_content 才误判「拿不到 md5」。
                           + (", packed_info_data" if "packed_info_data" in cols else ""))
                    cur = conn.execute(
                        f"SELECT {sel} FROM \"{t}\" WHERE {where} "
                        f"ORDER BY create_time, local_id", args)
                except sqlite3.Error:
                    continue
                for r in cur:
                    msg = parse_wechat_message(r, uname)
                    if msg is None:
                        continue  # 图片/语音等真正的非文本消息
                    yield msg
        finally:
            conn.close()
