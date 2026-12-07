"""钉钉消息解析（纯函数）：把明文库一行消息解析成统一 :class:`Message`。

移植自 ``dingtalk-db-decrypt-main/scripts/decrypt_dingtalk.py`` 的 extract_messages，
但拆成「无 IO 的纯解析」——读库/遍历见 :mod:`localdigest.core.adapters.dingtalk_repo`。

钉钉库结构（v3，实测）：
  - ``tbmsg_*``：消息表（按会话分片），字段 mid / cid / senderId / contentType /
    content(JSON 文本) / createdAt(毫秒) / recallStatus。
  - ``tbconversation``：cid / type(1=单聊) / title / memberCount。
  - ``tbuser_profile_v2``：uid / nick / realName / alias。

与微信一样用前缀区分平台：钉钉 peer 统一加 ``dt:`` 前缀，避免与 QQ 群号 / wxid 冲突。
"""

from __future__ import annotations

import datetime
import json
from pathlib import Path

from localdigest.core.parsers.messages import Message

DT_PREFIX = "dt:"  # peer 前缀，与 QQ（群号 / u_xxx）、微信（wx:）区分

# 钉钉 contentType → 名称（占位文本用，避免被 LLM 当通知误判）
TYPE_NAME = {
    1: "文本", 2: "图片", 4: "文档", 102: "分享链接", 202: "位置", 300: "链接",
    500: "文件", 501: "文件", 503: "文件夹", 901: "表情", 1101: "名片",
    1200: "视频", 1201: "短视频", 1202: "视频通话", 1400: "音频", 1500: "日程",
    1600: "投票", 2900: "机器人", 2950: "互动卡片", 3100: "小程序",
}

# 参与判定的媒体类型（其余类型一般不是通知，但仍产出占位 Message 供去重）
_MEDIA_KIND = {2: "image", 4: "file", 500: "file", 501: "file", 503: "file",
               1200: "video", 1201: "video", 1400: "audio"}


def _jload(s):
    try:
        return json.loads(s) if s else {}
    except Exception:  # noqa: BLE001
        return {}


def _image_local_path(cjson: str) -> tuple[str, str, str]:
    """从钉钉图片 content 提取（本地路径, 内容md5, 原文件名）。

    钉钉消息 JSON 自带 ``blurredPath`` 本地缓存绝对路径（ImageFiles/xx/xxx.webp），
    文件真实存在时直接交给 OCR，无需像 QQ 那样按 md5 扫缓存目录。
    """
    c = _jload(cjson)
    path = ""
    for key in ("blurredPath", "filepath", "thumbpath"):
        cand = c.get(key) or ""
        if cand and Path(cand).is_file():
            path = cand
            break
    md5 = ""
    ext = c.get("extension")
    if isinstance(ext, str):
        md5 = _jload(ext).get("content_md5") or ""
    return path, md5, c.get("filename") or ""


def _att_ext_field(content: dict, field: str):
    atts = content.get("attachments")
    if isinstance(atts, list) and atts:
        ext = atts[0].get("extension")
        if isinstance(ext, str):
            e = _jload(ext)
            v = e.get(field)
            if isinstance(v, str) and v:
                return v
    return None


def _inline_image_hint(cjson: str) -> tuple[int, int]:
    """探测富文本消息里内嵌图片的 (width, height)，供快照按尺寸匹配。

    名单/表格类消息是 ctype=3100/1200 富文本，正文 ``[图片]`` 本体不在附件，
    而内嵌在 extension.payloadV2 的 markdown items 里：
    ``{"type":"image","data":{"url":"@xxx"},"style":{"width":208,"height":579}}``。
    这里只取尺寸线索（无 IO），真正 OCR 文本在 enrich 阶段按尺寸查快照。
    """
    c = _jload(cjson)
    atts = c.get("attachments") or []
    if not isinstance(atts, list):
        return 0, 0
    for att in atts[:3]:
        ext = _jload(att.get("extension") or "")
        pv2 = ext.get("payloadV2")
        if not isinstance(pv2, str) or not pv2:
            continue
        try:
            obj = json.loads(pv2)
        except (TypeError, ValueError):
            continue
        contents = obj.get("contents") or []
        if not isinstance(contents, list):
            continue
        for block in contents:
            items = ((block.get("text") or {}).get("items")) or []
            if not isinstance(items, list):
                continue
            for it in items:
                if it.get("type") != "image":
                    continue
                style = it.get("style") or {}
                try:
                    w = int(style.get("width") or 0)
                    h = int(style.get("height") or 0)
                except (TypeError, ValueError):
                    continue
                if w and h:
                    return w, h
    return 0, 0


def content_text(ctype: int, cjson: str) -> str:
    """把钉钉 content(JSON) 按类型转成可读文本（纯文本消息返回原文）。"""
    c = _jload(cjson)
    if ctype == 1:
        return c.get("text", "") or ""
    if ctype == 2:
        return "[图片] " + c["filename"] if c.get("filename") else "[图片]"
    if ctype == 4:
        return "[文件] " + c["filename"] if c.get("filename") else "[文件]"
    if ctype in (500, 501):
        return "[文件] " + (_att_ext_field(c, "f_name") or "")
    if ctype == 503:
        return "[文件夹] " + (_att_ext_field(c, "f_name") or "")
    if ctype == 300:
        return "[链接] " + (_att_ext_field(c, "b_tl") or "")
    if ctype in (1200, 1202):
        return f"[{TYPE_NAME.get(ctype, '视频')}] " + (_att_ext_field(c, "title") or "")
    if ctype in (1201, 1400, 1500, 1600, 901, 1101):
        return "[" + TYPE_NAME.get(ctype, f"类型{ctype}") + "]"
    if ctype == 3100:
        return "[小程序] " + (_att_ext_field(c, "desc") or "")
    if ctype in (2900, 2950):
        v = _att_ext_field(c, "interactiveCardLastMessage")
        if v:
            return "[卡片] " + v
        for k in ("title", "text", "content"):
            if isinstance(c.get(k), str) and c.get(k):
                return "[卡片] " + c[k]
        return "[互动卡片]"
    if isinstance(c.get("text"), str) and c["text"]:
        return c["text"]
    return "[" + TYPE_NAME.get(ctype, f"类型{ctype}") + "]"


def parse_dingtalk_message(row, conv_title: str, users: dict,
                           cur_uid: int,
                           image_paths: tuple[str, ...] = ()) -> Message | None:
    """把一行钉钉消息解析成统一 Message；无法识别的返回 None。

    - ``row``：sqlite3.Row，含 mid/cid/senderId/contentType/content/createdAt。
    - ``conv_title``：会话显示名（单聊解析为对方昵称，群聊为群标题）。
    - ``users``：uid → {name, nick, real} 映射（ sender 昵称用）。
    - ``cur_uid``：当前登录用户 uid（判断 is_me / 单聊方向用）。
    - ``image_paths``：该消息在 ``im_image_info`` 中登记的本地图片路径，
      供内嵌图 OCR 直接读取（显示尺寸不等于真实像素，不能只靠尺寸猜）。
    """
    try:
        ctype = int(row["contentType"] or 0)
    except (ValueError, TypeError):
        ctype = 0
    try:
        ts = int(row["createdAt"] or 0)
    except (ValueError, TypeError):
        ts = 0
    # createdAt 为毫秒（>1e11）；兼容秒级
    if ts > 10 ** 11:
        ts = ts // 1000

    try:
        mid = int(row["mid"])
    except (ValueError, TypeError):
        # mid 不是纯数字时，用 (时间, cid 哈希) 造一个稳定 id 供判重
        mid = ts * 1_000_000 + (abs(hash(str(row["mid"]))) % 1_000_000)

    sender_id = str(row["senderId"] or "")
    u = users.get(str(row["senderId"]))
    sender_nick = u["name"] if u else ""

    text = content_text(ctype, row["content"] or "")
    if not text:
        return None

    ctype_name = TYPE_NAME.get(ctype, f"类型{ctype}")
    if ctype_name != "文本" and not text.startswith("["):
        text = f"[{ctype_name}] {text}"

    media_kind = _MEDIA_KIND.get(ctype, "")
    media_path, media_md5, image_name = "", "", ""
    if media_kind == "image":
        media_path, media_md5, image_name = _image_local_path(row["content"] or "")

    # 富文本内嵌图（名单/表格）尺寸线索：ctype 不在 _MEDIA_KIND 里，但正文含 [图片]。
    inline_w, inline_h = 0, 0
    if "[图片]" in text or "[图像]" in text:
        inline_w, inline_h = _inline_image_hint(row["content"] or "")
        if inline_w and inline_h and not media_kind:
            # 让 enrich 把它当图片处理，走「按尺寸查 OCR 快照」的分支
            media_kind = "inline_image"

    return Message(
        table="dingtalk", msg_id=mid, time=ts,
        peer=DT_PREFIX + str(row["cid"] or ""),
        sender_uid=sender_id, sender_nick=sender_nick,
        elem_type=ctype, text=text, raw=b"",
        media_kind=media_kind,
        media_md5=media_md5,
        media_name=image_name or (f"{ctype_name}" if media_kind else ""),
        media_path=media_path,
        inline_w=inline_w, inline_h=inline_h,
        media_candidates=tuple(p for p in (image_paths or ()) if p and Path(p).is_file()),
    )


def parse_cid_single(cid: str, cur_uid: int) -> str | None:
    """单聊 cid 形如 ``uid1:uid2``，返回非当前用户的那一侧 uid 字符串。"""
    parts = str(cid).split(":")
    if len(parts) == 2:
        try:
            a, b = int(parts[0]), int(parts[1])
            return str(b if a == cur_uid else a)
        except (ValueError, TypeError):
            return None
    return None


__all__ = ["DT_PREFIX", "TYPE_NAME", "content_text", "parse_dingtalk_message",
           "parse_cid_single"]
