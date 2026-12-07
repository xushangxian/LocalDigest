"""WeChat 4.2 消息解析（纯函数）：文本解码 + 单行解析。

读库/遍历见 ``localdigest.core.adapters.wechat_repo``。

微信 4.2 结构（实测）：
  - ``message_0.db``：``Msg_<md5(user_name)>`` 按会话分表 + ``Name2Id``。
  - 消息行字段：``local_id`` / ``local_type``（1=文本）/ ``real_sender_id`` /
    ``create_time``（unix 秒）/ ``message_content``（文本时是字符串，其余为 BLOB）。
  - ``contact.db`` 的 ``contact`` 表有 ``username`` / ``remark`` / ``nick_name``。
"""

from __future__ import annotations

import hashlib
import re

from localdigest.core.parsers.messages import Message

WX_PREFIX = "wx:"  # peer 前缀，与 QQ 的（群号/ u_xxx）区分


def _md5(s: str) -> str:
    return hashlib.md5(s.encode("utf-8")).hexdigest()


def _content_text(content) -> str:
    """微信文本消息的 message_content 可能是 str、UTF-8 bytes，或 zstd 压缩块。

    微信 4.x 会把较长文本用 zstd 压缩（帧魔数 28 B5 2F FD）。之前把 bytes 一律
    当「非文本」跳过，导致很长的通知（缴费/答辩等）根本进不了分析链路。
    """
    if content is None:
        return ""
    if isinstance(content, str):
        return content.strip()
    if not isinstance(content, (bytes, bytearray)):
        return ""
    raw = bytes(content)
    if raw[:4] == b"\x28\xb5\x2f\xfd":  # zstd 帧魔数
        try:
            import zstandard as zstd
            try:
                raw = zstd.ZstdDecompressor().decompress(raw)
            except zstd.ZstdError:
                with zstd.ZstdDecompressor().stream_reader(raw) as r:
                    raw = r.read()
        except Exception:  # noqa: BLE001 —— 解压失败就当二进制跳过
            return ""
    try:
        return raw.decode("utf-8").strip()
    except UnicodeDecodeError:
        return ""


# 微信 local_type 粗分类（4.2 实测）
WX_TYPE_TEXT = 1
WX_TYPE_VOICE = 34              # 语音：正文是 zstd(XML 元数据)，音频本体在 media_N.plain
_WX_MEDIA_TYPES = {3, 34, 43}   # 3=图片 34=语音 43=视频
# appmsg（49）是位标志复合类型：真实值如 0x2100000031 / 0x3E00000031，
# 低 32 位恒为 0x31=49。文件(type=6)/链接/小程序等都在其中，
# 用 (local_type & 0xFFFFFFFF) == 49 判定。
WX_APPMSG_MASK = 0xFFFFFFFF
WX_TYPE_APPMSG = 49
APPMSG_TYPE_FILE = 6            # appmsg XML 的 <type>6</type> = 文件


def _xml_text(s: str, tag: str) -> str:
    """提取 XML 首个 <tag>…</tag> 的文本并反转义（appmsg 短标签，不引重型解析器）。"""
    m = re.search(rf"<{tag}>(.*?)</{tag}>", s or "", re.S)
    if not m:
        return ""
    from html import unescape
    return unescape(m.group(1)).strip()


def parse_wechat_message(row, peer: str) -> Message | None:
    """把一行微信消息解析成统一 Message。

    - 文本（含 zstd 压缩文本）→ 正常 text。
    - 媒体 BLOB（local_type in _WX_MEDIA_TYPES）→ 保留为带占位的 Message，
      占位文本刻意不像通知，避免被 LLM 误判；富化层拿到后按开关处理。
      微信 4.x 媒体内容拿不到 md5，暂无法真正富化（阶段 0 探针结论）。
    - appmsg（local_type 低 32 位 = 49）→ 文件（XML <type>6</type>）解析出
      原始文件名走附件摘要；链接/小程序等卡片给「不像通知」的占位文本，
      由规则层直接丢弃，不浪费 LLM。
    - message_content 为 None 或其他非文本且非已知媒体 → None（既有行为）。
    peer 传未加前缀的 user_name，输出统一加 wx: 前缀。
    """
    content = row["message_content"]
    if content is None:
        return None
    local_type = row["local_type"] or 1

    # 语音（local_type=34）：正文是 zstd 压缩的 XML 元数据，音频本体在 media_N.plain。
    # 这里把消息表的 server_id 记进 media_md5 字段（复用，避免改 Message 结构），
    # 富化层据此从 VoiceInfo.svr_id 取 SILK 字节。没有 server_id 列则降级为占位。
    if local_type == WX_TYPE_VOICE:
        server_id = ""
        try:
            server_id = str(row["server_id"] or "")
        except (KeyError, IndexError):
            pass
        return Message(
            table="wechat", msg_id=row["local_id"], time=row["create_time"],
            peer=WX_PREFIX + peer,
            sender_uid=str(row["real_sender_id"] or 0), sender_nick="",
            elem_type=local_type, text="[微信语音]",
            raw=content if isinstance(content, (bytes, bytearray)) else b"",
            media_kind="wechat_audio", media_md5=server_id)

    # appmsg（文件/链接/小程序等复合类型，低 32 位 = 49）：正文是 zstd 压缩的
    # appmsg XML。文件（<type>6</type>）带原始文件名（<title>），文件本体是
    # 明文存在 xwechat_files/<wxid>/msg/file/<年-月>/ 下，按文件名定位即可，
    # 不需要 md5。其余子类型（链接/小程序/转账…）给占位文本交规则层丢弃。
    if (local_type & WX_APPMSG_MASK) == WX_TYPE_APPMSG:
        xml = _content_text(content)
        atype = _xml_text(xml, "type")
        title = _xml_text(xml, "title")
        if atype == str(APPMSG_TYPE_FILE) and title:
            return Message(
                table="wechat", msg_id=row["local_id"], time=row["create_time"],
                peer=WX_PREFIX + peer,
                sender_uid=str(row["real_sender_id"] or 0), sender_nick="",
                elem_type=local_type, text=f"[文件] {title}",
                raw=content if isinstance(content, (bytes, bytearray)) else b"",
                media_kind="file", media_name=title)
        # 非文件卡片：占位刻意不像通知（"卡片"在规则层直接丢弃），保留标题
        # 仅供日志/审计辨识，不会进 LLM。
        return Message(
            table="wechat", msg_id=row["local_id"], time=row["create_time"],
            peer=WX_PREFIX + peer,
            sender_uid=str(row["real_sender_id"] or 0), sender_nick="",
            elem_type=local_type, text=f"[微信卡片] {title}"[:80],
            raw=content if isinstance(content, (bytes, bytearray)) else b"")

    text = _content_text(content)
    media_kind = ""
    candidates: tuple[str, ...] = ()
    # 媒体类型以 local_type 为准：图片 BLOB 偶尔能误解码出可读字符，
    # 不能只靠 text 为空来判断，否则会把图片当文本送进 LLM。
    if not text or local_type in _WX_MEDIA_TYPES:
        if local_type in _WX_MEDIA_TYPES:
            # 微信 4.x 图片(3)是加密 .dat，md5 藏在 packed_info_data 的
            # protobuf 里（早期探针只看 message_content 才误判「拿不到」）。
            # 这里把候选 md5 带上，交给富化层按需解密单张，不预抓。
            if local_type == 3:
                media_kind = "wechat_image"
                text = "[微信图片]"
                sources = [content]
                # 行可能带 packed_info_data（新解析路径注入），也可能是 dict-like
                try:
                    packed = row["packed_info_data"]
                    if packed:
                        sources.append(packed)
                except (KeyError, IndexError, TypeError):
                    pass
                from localdigest.media.wechat_media import extract_md5_candidates
                candidates = tuple(extract_md5_candidates(sources))
            elif local_type == 43:
                media_kind = "wechat_media"  # 视频：仍不支持，保留占位
                text = "[微信视频]"
            else:
                media_kind = "wechat_media"
                text = "[微信媒体消息]"   # 占位，非通知语义；富化层可据此跳过
        else:
            return None
    return Message(
        table="wechat", msg_id=row["local_id"], time=row["create_time"],
        peer=WX_PREFIX + peer,
        sender_uid=str(row["real_sender_id"] or 0), sender_nick="",
        elem_type=local_type, text=text,
        raw=content if isinstance(content, (bytes, bytearray)) else b"",
        media_kind=media_kind, media_candidates=candidates)
