# -*- coding: utf-8 -*-
"""微信文件消息（appmsg type=6）解析 + 按文件名定位附件 + 卡片占位规则。

背景（2026-12-06 用户实测反馈）：微信附件功能完全没实现——采集 SQL 白名单
只有 local_type IN (1,34,3,43)，文件消息（低 32 位 = 49 的 appmsg 复合类型）
根本不进链路。本文件锁定三条修复：
  1. parse：appmsg XML <type>6</type> → media_kind=file + 原始文件名；
     非文件卡片 → [微信卡片] 占位（不像通知）。
  2. repo：SQL 用 (local_type & 4294967295)=49 纳入 appmsg（位标志复合值）。
  3. 规则层：卡片/媒体占位文本前置丢弃，不浪费 LLM；富化目标占位不误伤。
"""
import sqlite3
import zstandard as zstd

from localdigest.core.adapters.wechat_repo import iter_wechat_messages
from localdigest.core.parsers.messages import Message
from localdigest.core.parsers.wechat_messages import parse_wechat_message
from localdigest.llm.rules import evaluate


def _zstd(b: bytes) -> bytes:
    return zstd.ZstdCompressor().compress(b)


# ---------------------------------------------------------------- parse
def _row(local_type, content, server_id=None):
    class R(dict):
        def __getitem__(self, k):
            return self.get(k)
    r = R(local_id=55, local_type=local_type, real_sender_id=9,
          create_time=1765000000, message_content=content)
    if server_id:
        r["server_id"] = server_id
    return r


def test_appmsg_file_message_parsed():
    xml = ("<appmsg><title>期末考核安排通知.docx</title>"
           "<type>6</type><appattach><totalsize>123</totalsize></appmsg>")
    m = parse_wechat_message(_row(49, xml), "room123@chatroom")
    assert m is not None
    assert m.media_kind == "file"
    assert m.media_name == "期末考核安排通知.docx"
    assert m.text == "[文件] 期末考核安排通知.docx"
    assert m.peer == "wx:room123@chatroom"


def test_appmsg_file_message_zstd_blob():
    xml = ("<appmsg><title>补考安排通知.pdf</title><type>6</type></appmsg>")
    m = parse_wechat_message(_row(0x2100000031, _zstd(xml.encode("utf-8"))),
                             "wxid_x")
    assert m is not None and m.media_kind == "file"
    assert m.media_name == "补考安排通知.pdf"


def test_appmsg_card_message_is_placeholder():
    # 小程序（type=33）/链接（type=5）不是文件：占位文本刻意不像通知
    xml = "<appmsg><title>XX小程序</title><type>33</type></appmsg>"
    m = parse_wechat_message(_row(49, xml), "wxid_x")
    assert m is not None
    assert m.media_kind == ""
    assert m.text.startswith("[微信卡片]")


def test_appmsg_masked_localtype_without_title():
    # 位标志复合类型但没有 title → 占位，不抛异常
    xml = "<appmsg><type>6</type></appmsg>"
    m = parse_wechat_message(_row(0x3E00000031, xml), "wxid_x")
    assert m is not None and m.media_kind == ""


def test_plain_text_still_works():
    m = parse_wechat_message(_row(1, "明天下午四点开会"), "wxid_x")
    assert m is not None and m.media_kind == ""
    assert m.text == "明天下午四点开会"


# ---------------------------------------------------------------- repo SQL
def test_repo_sql_includes_appmsg(tmp_path):
    """白名单 SQL 必须把位标志复合 appmsg（0x2100000031 等）筛出来，
    且 include_media=False（图片/视频默认关）时文件消息仍然可用。
    注意 Msg_ 表名必须是 md5(user_name) 才会被识别为该会话。"""
    import hashlib
    uname = "abc@chatroom"
    db = tmp_path / "msg_0.plain"
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE Msg_%s (local_id, local_type, real_sender_id, "
                 "create_time, message_content)" % hashlib.md5(
                     uname.encode()).hexdigest())
    conn.executemany(
        "INSERT INTO Msg_%s VALUES (?,?,?,?,?)" % hashlib.md5(
            uname.encode()).hexdigest(), [
            (1, 1, 5, 1765000000, "文本"),
            (2, 0x2100000031, 5, 1765000100,
             "<appmsg><title>a.pdf</title><type>6</type></appmsg>"),
            (3, 47, 5, 1765000200, "表情"),
        ])
    conn.execute("CREATE TABLE Name2Id (user_name)")
    conn.execute("INSERT INTO Name2Id VALUES (?)", (uname,))
    conn.commit()
    conn.close()

    got = list(iter_wechat_messages(str(db), only_peers={uname},
                                    include_media=False))
    kinds = {m.msg_id: m.media_kind for m in got}
    assert kinds.get(1) == ""          # 文本
    assert kinds.get(2) == "file"      # appmsg 复合类型 → 文件
    assert 3 not in kinds              # 表情(local_type=47) 不在白名单


# ---------------------------------------------------------------- 规则层
def test_card_placeholder_dropped():
    for t in ("[微信卡片] XX小程序",
              "[小程序] 校园迎新",
              "[链接] https://a.b/c",
              "[视频] 会议录像.mp4",
              "[文件夹] 课程资料"):
        assert evaluate(t).drop is True, t


def test_enrich_targets_not_dropped():
    # 富化目标占位与富化成功文本绝不能被占位规则误杀
    for t in ("[文件] 期末考核安排通知.docx",
              "[图片] ABC.png",
              "[语音] abc.amr",
              "[文件] a.pdf\n[附件/媒体摘要] 12月20日截止提交"):
        assert evaluate(t).drop is False, t
