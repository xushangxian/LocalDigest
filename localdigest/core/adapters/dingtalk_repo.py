"""钉钉明文库 IO 适配器：会话列表、用户名、消息遍历。

文本解析在 :mod:`localdigest.core.parsers.dingtalk_messages`（纯函数）。
明文库由 :mod:`dingtalk_decrypt` 产出（标准 SQLite），本模块只读不写。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Iterable

from localdigest.core.adapters.dingtalk_key import read_meta
from localdigest.core.parsers.dingtalk_messages import (
    DT_PREFIX, parse_cid_single, parse_dingtalk_message,
)


def _cur_uid(plain_db: str | Path) -> int:
    """从明文库旁 meta 读取当前 uid；缺失时返回 0（只能解析群聊标题）。"""
    meta = read_meta(plain_db)
    try:
        return int(meta.get("uid") or 0)
    except (ValueError, TypeError):
        return 0


def _connect(plain_db: str | Path) -> sqlite3.Connection | None:
    p = Path(plain_db)
    if not p.is_file():
        return None
    try:
        con = sqlite3.connect(p)
        con.row_factory = sqlite3.Row
        return con
    except sqlite3.Error:
        return None


def _load_image_paths(con: sqlite3.Connection) -> dict[int, tuple[str, ...]]:
    """读 ``im_image_info`` 的 mid → 本地缓存图片路径（只保留存在的文件）。

    钉钉富文本内嵌图（ctype 3100 等）本体不在附件里，payloadV2 只给显示
    尺寸；用显示尺寸去匹配缓存图片的真实像素几乎必然落空。库里这张表保存
    了 mid 与实际缓存文件的可靠关联，传给 Message.media_candidates 后 OCR
    就能直接命中，不再依赖「按尺寸猜」。老库没这张表时返回空字典。
    """
    out: dict[int, list[str]] = {}
    try:
        rows = con.execute(
            "SELECT mid, local_path FROM im_image_info "
            "WHERE local_path IS NOT NULL AND local_path <> ''"
        ).fetchall()
    except sqlite3.Error:
        return out
    for r in rows:
        try:
            mid = int(r["mid"])
        except (ValueError, TypeError):
            continue
        path = str(r["local_path"] or "")
        if not Path(path).is_file():
            continue
        out.setdefault(mid, []).append(path)
    return {mid: tuple(paths) for mid, paths in out.items()}


def _load_users(con: sqlite3.Connection) -> dict:
    users: dict = {}
    try:
        for r in con.execute("SELECT uid,nick,realName,alias FROM tbuser_profile_v2"):
            name = r["realName"] or r["nick"] or r["alias"] or str(r["uid"])
            users[str(r["uid"])] = {"name": name, "nick": r["nick"], "real": r["realName"]}
    except sqlite3.Error:
        pass
    return users


def load_dingtalk_names(plain_db: str | Path) -> dict[str, str]:
    """返回 ``cid → 显示名``（单聊解析为对方昵称，群聊为群标题）。"""
    con = _connect(plain_db)
    if con is None:
        return {}
    try:
        cur_uid = _cur_uid(plain_db)
        users = _load_users(con)
        convs: dict[str, dict] = {}
        try:
            for r in con.execute("SELECT cid,type,title FROM tbconversation"):
                convs[r["cid"]] = {"type": r["type"], "title": r["title"] or ""}
        except sqlite3.Error:
            pass

        def uname(uid):
            u = users.get(uid)
            return u["name"] if u else str(uid)

        names: dict[str, str] = {}
        for cid, c in convs.items():
            if c["type"] == 1:  # 单聊
                other = parse_cid_single(cid, cur_uid)
                names[cid] = uname(other) if other is not None else (c["title"] or cid)
            else:
                names[cid] = c["title"] or cid
        return names
    finally:
        con.close()


def list_dingtalk_peers(plain_db: str | Path) -> list[dict]:
    """列出钉钉明文库的会话，返回 ``[{"peer", "kind", "name"}]``（peer 带 dt: 前缀）。"""
    con = _connect(plain_db)
    if con is None:
        return []
    try:
        cur_uid = _cur_uid(plain_db)
        users = _load_users(con)
        peers: list[dict] = []
        try:
            rows = con.execute("SELECT cid,type,title FROM tbconversation").fetchall()
        except sqlite3.Error:
            return []

        def uname(uid):
            u = users.get(uid)
            return u["name"] if u else str(uid)

        for r in rows:
            cid = str(r["cid"] or "")
            if not cid:
                continue
            if r["type"] == 1:
                other = parse_cid_single(cid, cur_uid)
                name = uname(other) if other is not None else (r["title"] or cid)
                kind = "c2c"
            else:
                name = r["title"] or cid
                kind = "group"
            peers.append({"peer": DT_PREFIX + cid, "kind": kind, "name": name})
        peers.sort(key=lambda p: (p["kind"] != "group", p["name"], p["peer"]))
        return peers
    finally:
        con.close()


def iter_dingtalk_messages(plain_db: str | Path,
                           only_peers: set[str] | None = None) -> Iterable:
    """遍历钉钉明文消息库的消息（按时间升序），产出统一 Message。

    ``only_peers``：原生会话 cid 集合（不带 dt: 前缀，如 ``123456789``）。
    下推到 SQL 的 ``cid IN (...)`` 过滤，避免全库扫描。None = 全部；空集 = 都不遍历。
    """
    want = None
    if only_peers is not None:
        want = [str(x).removeprefix("dt:") for x in only_peers]
        if not want:
            return iter(())
    con = _connect(plain_db)
    if con is None:
        return iter(())
    cur_uid = _cur_uid(plain_db)
    users = _load_users(con)
    names = load_dingtalk_names(plain_db)
    image_paths = _load_image_paths(con)

    def _gen():
        try:
            tabs = [r[0] for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'tbmsg%'")]
            for t in tabs:
                try:
                    if want is None:
                        cur = con.execute(
                            f'SELECT mid,cid,senderId,contentType,content,createdAt,recallStatus '
                            f'FROM "{t}" ORDER BY createdAt')
                    else:
                        ph = ",".join("?" for _ in want)
                        cur = con.execute(
                            f'SELECT mid,cid,senderId,contentType,content,createdAt,recallStatus '
                            f'FROM "{t}" WHERE cid IN ({ph}) ORDER BY createdAt', want)
                except sqlite3.Error:
                    continue
                for r in cur:
                    # 撤回消息不进判定
                    if r["recallStatus"]:
                        continue
                    conv_title = names.get(r["cid"], str(r["cid"] or ""))
                    try:
                        mid_key = int(r["mid"])
                    except (ValueError, TypeError):
                        mid_key = None
                    msg = parse_dingtalk_message(
                        r, conv_title, users, cur_uid,
                        image_paths=image_paths.get(mid_key, ()))
                    if msg is not None:
                        yield msg
        finally:
            con.close()

    return _gen()


__all__ = ["load_dingtalk_names", "list_dingtalk_peers", "iter_dingtalk_messages"]
