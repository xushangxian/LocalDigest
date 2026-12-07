"""QQ NT 消息解析（纯函数）：把一行明文记录解析成结构化消息。

本模块不做任何 IO，也不依赖全局账号状态；遍历/读库见
``localdigest.core.adapters.qq_repo``。

原理
  QQ NT 消息表（group_msg_table / c2c_msg_table）的**列名就是 protobuf 字段号**，
  正文存在 40800 这个 BLOB 列里，其内层再套一层 protobuf（外层 field 40800 又包了
  field 40800），真正的正文元素在里面。

实测（QQ 9.9.30，2026-11-20 阶段0探针复核）确认的字段映射
  行级（列名 = 字段号）
    40001  msg id（时间戳雪花）
    40050  时间戳（unix 秒）
    40020  发送者 nt_uid（u_xxx；本账号自己发的消息为空字符串）
    40093  发送者昵称（群消息常带；私聊为空）
    40021  会话对象：群号（数字字符串）或好友 nt_uid（u_xxx）
  正文 40800 BLOB 内层
    45002  元素类型（见下方 ELEM_*）
    45101  文本内容（UTF-8，含 emoji；@ 消息以 @ 开头）
    45105  发送者 nt_uid（正文内冗余版，行级 40020 为主）
    45402  文件名（etype2 图片=大写md5.ext；etype3/5=原始文件名）
    45405  文件大小（字节）
    45406  媒体 md5（16 字节，对应磁盘 Pic/File 缓存的小写文件名）
    45816  图片服务器域名（multimedia.nt.qq.com.cn，云端 URL，本地 OCR 不用）

  ★ 元素类型（F45002）实测映射 —— 订正旧注释「10=语音」的错误
    1  文本        2  图片        3  文件(.pdf/.doc…)   4  语音(.amr 实为 SILK_V3)
    5  视频(.mp4)  6  ark 卡片    7  回复        8  表情/商城表情
    10 JSON 分享卡片（不是语音！）  14 未确认   16 XML 卡片
  语音 etype=4 由 2026-11-20 15:16 真实样本确认：45402=32位hex.amr、
  45406=16字节 md5、45405=字节数，磁盘缓存在 Ptt/<年月>/Ori/<小写md5>.amr。

  私聊方向：40020==40021 为「对方发来」；40020!=40021 为「本账号发出」
  （本账号 uid 实测为 u_j1_ew...，随账号而变）。

媒体字节来源（阶段 0 探针结论）
  消息的 raw 只是 protobuf 元数据，**不含图片/语音二进制**。真实媒体在磁盘
  ``Documents/Tencent Files/<QQ号>/nt_qq/nt_data/Pic|File/`` 下，按 45406 的
  小写 md5 命名。定位逻辑在 ``localdigest.media.media_locator``（不在本模块，
  以保持 parsers 无 IO 的约束）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

# 账号上下文已独立成模块；这里转出旧名字，兼容 `from core.messages import ...`
from localdigest.account_context import get_account, set_account  # noqa: F401

# 行级关键字段号
F_MSG_ID = 40001
F_TIME = 40050
F_SENDER_UID = 40020
F_SENDER_NICK = 40093
F_PEER = 40021
F_BODY = 40800

# 正文内层字段号
F_ELEM_TYPE = 45002
F_TEXT = 45101
F_SENDER_UID_IN_BODY = 45105
F_IMAGE_NAME = 45402
F_MEDIA_MD5 = 45406
F_MEDIA_SIZE = 45405

# 正文元素类型（实测，见模块顶部）
ELEM_TEXT = 1
ELEM_IMAGE = 2
ELEM_FILE = 3
ELEM_AUDIO = 4        # 语音（磁盘 .amr，实为 SILK_V3，真实样本已确认）
ELEM_VIDEO = 5
ELEM_JSON_CARD = 10   # 注意：分享卡片，不是语音（旧注释错误已订正）


@dataclass
class Message:
    table: str          # "group" 或 "c2c"
    msg_id: int
    time: int           # unix 秒
    peer: str           # 群号 / 好友 uid
    sender_uid: str     # 发送者 nt_uid（本账号发出时为空串）
    sender_nick: str    # 发送者昵称（可能为空）
    elem_type: int
    text: str           # 文本内容（非文本消息为空或占位）
    raw: bytes          # 正文 BLOB（protobuf 元数据，非媒体字节）

    # 媒体引用（阶段 13 新增，均带默认值 → 不破坏既有构造与测试）
    media_kind: str = ""     # "image" / "file" / "video" / ""(文本)
    media_md5: str = ""      # 16 字节 md5 的小写 hex（32 位），用于定位磁盘缓存
    media_name: str = ""     # 原始文件名
    media_size: int = 0      # 文件大小（字节）
    media_path: str = ""     # 已知本地媒体绝对路径（钉钉 blurredPath 等；优先于 md5 定位）
    # 钉钉富文本内嵌图尺寸线索（.payloadV2 的 style.width/height），
    # 本体不在附件里；enrich 阶段按尺寸查 OCR 快照，拿到名单/表格识别文本。
    inline_w: int = 0
    inline_h: int = 0
    # 微信 4.x 图片 md5 候选（从 packed_info_data protobuf 提取）。可能多个
    # （原图/缩略图/气泡图），enrich 按顺序逐个尝试定位 .dat 文件。带默认值
    # 不破坏既有构造与测试。
    media_candidates: tuple[str, ...] = ()

    @property
    def is_self(self) -> bool:
        """私聊：本账号发出（发送者 != 会话对象）。群聊不可用。"""
        return self.table == "c2c" and bool(self.sender_uid) and self.sender_uid != self.peer


def _read_varint(b: bytes, i: int) -> tuple[int, int]:
    r = 0
    s = 0
    while i < len(b):
        x = b[i]
        i += 1
        r |= (x & 0x7F) << s
        if not x & 0x80:
            return r, i
        s += 7
        if s > 70:
            raise ValueError("varint 过长")
    raise ValueError("varint 截断")


def body_of(blob: bytes) -> bytes:
    """40800 BLOB = 外层 field 40800 包内层 body，剥掉外层返回内层。"""
    if not blob:
        return b""
    try:
        tag, i = _read_varint(blob, 0)
        if tag >> 3 == F_BODY and tag & 7 == 2:
            ln, i = _read_varint(blob, i)
            return blob[i:i + ln]
    except (ValueError, IndexError):
        pass
    return blob  # 兜底：结构不符就直接当 body


def _fields(b: bytes) -> dict[int, list[bytes]]:
    """浅层解析 protobuf：按字段号聚合（length-delimited 不再递归）。"""
    out: dict[int, list[bytes]] = {}
    i = 0
    n = len(b)
    while i < n:
        try:
            tag, i = _read_varint(b, i)
        except ValueError:
            break
        fn = tag >> 3
        wt = tag & 7
        if wt == 0:
            v, i = _read_varint(b, i)
            out.setdefault(fn, []).append(v.to_bytes((v.bit_length() + 7) // 8 or 1, "little"))
        elif wt == 2:
            ln, i = _read_varint(b, i)
            out.setdefault(fn, []).append(b[i:i + ln])
            i += ln
        elif wt == 1:
            out.setdefault(fn, []).append(b[i:i + 8])
            i += 8
        elif wt == 5:
            out.setdefault(fn, []).append(b[i:i + 4])
            i += 4
        else:
            break
    return out


def _clean_text(raw: bytes) -> str:
    """解码消息正文并去掉控制符（保留换行/制表符/中文/emoji）。

    旧实现直接 ``decode("utf-8","replace")`` 再把 U+FFFD 删掉，遇到 GBK 编码的
    老消息会**静默丢字**，表现为「原文显示不全」。这里先按 UTF-8 严格解，
    失败再退 GB18030（覆盖 GBK/GB2312），最后才用替换字符兜底。
    """
    if not raw:
        return ""
    try:
        s = raw.decode("utf-8")
    except UnicodeDecodeError:
        try:
            s = raw.decode("gb18030")
        except UnicodeDecodeError:
            s = raw.decode("utf-8", "replace")
    s = s.replace("\ufffd", "")
    return "".join(ch for ch in s if ch.isprintable() or ch in "\n\t").strip()


def parse_message(row: Mapping[str, Any], table: str) -> Message | None:
    """把一行消息记录解析成 Message（正文缺失返回 None）。"""
    blob = row["40800"]
    if not blob:
        return None

    f = _fields(body_of(blob))
    elem_type = int.from_bytes(f.get(F_ELEM_TYPE, [b"\x00"])[0], "little")

    # 发送者：行级 40020 为主，正文 45105 兜底
    sender_uid = row["40020"] or ""
    if not sender_uid and F_SENDER_UID_IN_BODY in f:
        sender_uid = f[F_SENDER_UID_IN_BODY][0].decode("utf-8", "replace")
    # 群消息的发送者中文名在 [40090]（群名片/显示名），[40093] 通常为空；
    # 老库/私聊用 [40093]。优先 40090，其次 40093。
    sender_nick = ""
    for key in ("40090", "40093"):
        try:
            val = row[key]
        except (KeyError, IndexError):
            continue
        if val and str(val).strip():
            sender_nick = str(val).strip()
            break

    # 媒体公共字段（图片/文件/视频都有 45406 md5）
    md5_raw = f.get(F_MEDIA_MD5, [b""])[0]
    media_md5 = md5_raw.hex() if len(md5_raw) == 16 else ""
    name = f.get(F_IMAGE_NAME, [b""])[0].decode("utf-8", "replace")
    size = 0
    if F_MEDIA_SIZE in f:
        try:
            size = int.from_bytes(f[F_MEDIA_SIZE][0], "little")
        except (ValueError, IndexError):
            size = 0

    text = ""
    media_kind = ""
    if elem_type == ELEM_TEXT:
        text = _clean_text(f.get(F_TEXT, [b""])[0])
    elif elem_type == ELEM_IMAGE:
        # 图片名是「大写md5.ext」，保留原名给 UI 展示；OCR 走 media_locator 按 md5 找文件
        text = f"[图片] {name}"
        media_kind = "image"
    elif elem_type == ELEM_AUDIO:
        # 语音名是「小写md5.amr」，实为 SILK_V3；ASR 走 media_locator 定位 Ptt 缓存
        text = f"[语音] {name}"
        media_kind = "audio"
    elif elem_type == ELEM_FILE:
        text = f"[文件] {name}"
        media_kind = "file"
    elif elem_type == ELEM_VIDEO:
        text = f"[视频] {name}"
        media_kind = "video"
    # etype 10=JSON 卡片 / 16=XML 卡片 / 8=表情：text 留空，不进 LLM 判定

    return Message(
        table=table, msg_id=row["40001"] or 0, time=row["40050"] or 0,
        peer=row["40021"] or "", sender_uid=sender_uid, sender_nick=sender_nick,
        elem_type=elem_type, text=text, raw=blob,
        media_kind=media_kind, media_md5=media_md5,
        media_name=name if media_kind else "", media_size=size if media_kind else 0,
    )


def fmt_time(ts: int) -> str:
    import datetime
    return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")
