# -*- coding: utf-8 -*-
"""附件按文件名定位兜底（QQ FileRecv / 微信 msg/file）+ 未设置身份的提醒展示。

背景（2026-12-06 用户实测反馈）：
  - QQ 附件读不到：接收文件只有点「下载」才落到 FileRecv（原始文件名存储），
    与 nt_data/File 的 md5 布局无关 → md5 定位 miss 后需按名兜底。
  - 名单图在未设置身份时 silent 出现在审批里，没有引导 → UI 需醒目提示。
"""
from pathlib import Path
from urllib.parse import quote

from localdigest.media.enrich import enrich_message
from localdigest.media.media_locator import find_file_by_name
from localdigest.gui.qml_bridge import _name_list_display


# ---------------------------------------------------------------- locator
def _mk(root: Path, rel: str) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"payload")
    return p


def test_find_by_name_qq_filerecv(tmp_path):
    recv = tmp_path / "acc1" / "nt_qq" / "FileRecv"
    hit = _mk(recv, "2026-12/补考安排通知.pdf")
    assert find_file_by_name("补考安排通知.pdf", roots=[recv]) == hit


def test_find_by_name_wechat_urlencoded(tmp_path):
    fdir = tmp_path / "wxid_x" / "msg" / "file"
    name = "志愿者排班表.xlsx"
    hit = _mk(fdir, "2026-12/" + quote(name))
    assert find_file_by_name(name, roots=[fdir]) == hit


def test_find_by_name_prefers_newest_dir(tmp_path):
    fdir = tmp_path / "wxid_x" / "msg" / "file"
    _mk(fdir, "2026-11/a.pdf")
    newer = _mk(fdir, "2026-12/a.pdf")
    assert find_file_by_name("a.pdf", roots=[fdir]) == newer


def test_find_by_name_no_match_or_empty(tmp_path):
    fdir = tmp_path / "w" / "msg" / "file"
    fdir.mkdir(parents=True)
    assert find_file_by_name("不存在.docx", roots=[fdir]) is None
    assert find_file_by_name("", roots=[fdir]) is None


def test_enrich_file_uses_name_fallback(tmp_path, monkeypatch):
    """md5 定位 miss 时，file 分支应按 media_name 兜底找到附件并摘要。"""
    import localdigest.media.attachment as att
    import localdigest.media.media_locator as loc
    f = tmp_path / "2026-12" / "讲座改期通知.txt"
    f.parent.mkdir(parents=True)
    f.write_text("讲座调整为12月10日晚上19:00举行，地点改为图书馆报告厅，请相互转告。",
                 encoding="utf-8")
    monkeypatch.setattr(loc, "find_media", lambda md5, kind: None)
    monkeypatch.setattr(loc, "find_file_by_name", lambda name, roots=None: f)
    monkeypatch.setattr(att, "file_to_summary",
                        lambda path, llm_cfg=None: "12月10日19:00讲座改期")

    from localdigest.core.parsers.messages import Message
    msg = Message(table="wechat", msg_id=1, time=1765000000,
                  peer="wx:room@chatroom", sender_uid="9", sender_nick="n",
                  elem_type=49, text="[文件] 讲座改期通知.txt", raw=b"",
                  media_kind="file", media_name="讲座改期通知.txt")
    status_box: dict = {}
    out = enrich_message(msg, {"attachment_enabled": True},
                         llm_cfg={"backend": "fake"}, status_box=status_box)
    assert status_box["status"] == "done"
    # 占位文本以 [ 开头 → 富化文本整体替换为摘要（既有 _append_rich_text 行为）
    assert out.text == "12月10日19:00讲座改期"
