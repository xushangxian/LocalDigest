"""钉钉富文本内嵌图 OCR：mid → 缓存图片直接命中，不再只靠显示尺寸猜快照。"""
from __future__ import annotations

import json
import sqlite3

from localdigest.core.adapters import dingtalk_repo
from localdigest.core.messages import Message
from localdigest.core.parsers.dingtalk_messages import parse_dingtalk_message
from localdigest.media import dt_media_snapshot as snap
from localdigest.media import enrich, ocr

NAME_TEXT = "姓名\n1、张大炜  Z25计算机2班\n2、张三  Z25计算机1班\n3、李四  Z25计算机2班\n"


def _rich_row(mid: str = "27859520679279", width: int = 718, height: int = 1081) -> dict:
    payload = {"contents": [{"text": {"items": [
        {"type": "image", "style": {"width": width, "height": height},
         "data": {"authMediaId": "$iwExxx", "url": "@lQDPxxx"}}
    ]}}]}
    ext = json.dumps({"desc": "请以下同学进群 [图片]", "payloadV2": json.dumps(payload)})
    return {"mid": mid, "cid": "cid1", "senderId": "u1", "contentType": 3100,
            "content": json.dumps({"attachments": [{"extension": ext}]}),
            "createdAt": 1760000000000, "recallStatus": 0}


def test_parser_injects_mid_linked_image_candidates(tmp_path):
    img = tmp_path / "real.webp"
    img.write_bytes(b"x")
    missing = tmp_path / "missing.webp"
    msg = parse_dingtalk_message(
        _rich_row(), "志愿者群", {"u1": {"name": "Y0ungtian1"}}, 0,
        image_paths=(str(img), str(missing)))
    assert msg is not None
    assert msg.media_kind == "inline_image"
    assert (msg.inline_w, msg.inline_h) == (718, 1081)
    assert msg.media_candidates == (str(img),)


def test_repo_reads_mid_to_local_path_map(tmp_path):
    img = tmp_path / "a.webp"
    img.write_bytes(b"x")
    db = tmp_path / "plain.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE im_image_info (mid INTEGER, local_path TEXT)")
    con.execute("INSERT INTO im_image_info VALUES (?,?)", (123, str(img)))
    con.execute("INSERT INTO im_image_info VALUES (?,?)", (456, str(tmp_path / "none.webp")))
    con.commit()
    con.close()
    repo_con = sqlite3.connect(db)
    repo_con.row_factory = sqlite3.Row
    assert dingtalk_repo._load_image_paths(repo_con) == {123: (str(img),)}
    repo_con.close()


def test_enrich_prefers_mid_candidate_over_size_snapshot(monkeypatch, tmp_path):
    img = tmp_path / "candidate.webp"
    img.write_bytes(b"x")
    seen: list[str] = []

    def fake_ocr(path):
        seen.append(str(path))
        return NAME_TEXT

    monkeypatch.setattr(ocr, "image_to_text", fake_ocr)
    monkeypatch.setattr(snap, "find_by_size", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("mid 候选命中后不应再按尺寸猜快照")))

    msg = Message(table="group", msg_id=1, time=1760000000, peer="dt:cid1",
                  sender_uid="u1", sender_nick="Y0ungtian1", elem_type=3100,
                  text="[小程序] 请以下同学进群 [图片]", raw=b"",
                  media_kind="inline_image", inline_w=718, inline_h=1081,
                  media_candidates=(str(img),))
    status: dict = {}
    out = enrich.enrich_message(msg, {"ocr_enabled": True}, status_box=status)
    assert seen == [str(img)]
    assert status["status"] == "done" and status["reason"] == ""
    assert "[名单/图片文字识别]" in out.text and "张大炜" in out.text
    assert out.media_path == str(img)


def test_enrich_candidate_failure_falls_back_to_snapshot(monkeypatch, tmp_path):
    img = tmp_path / "bad.webp"
    img.write_bytes(b"x")
    monkeypatch.setattr(ocr, "image_to_text", lambda p: (_ for _ in ()).throw(RuntimeError("bad")))
    monkeypatch.setattr(snap, "find_by_size", lambda w, h: [
        {"ocr_text": NAME_TEXT, "snapshot_path": str(tmp_path / "snap.png")}])
    msg = Message(table="group", msg_id=2, time=1760000000, peer="dt:cid1",
                  sender_uid="u1", sender_nick="余凤娇", elem_type=3100,
                  text="[小程序] [图片] 请以上同学进群", raw=b"",
                  media_kind="inline_image", inline_w=662, inline_h=632,
                  media_candidates=(str(img),))
    status: dict = {}
    out = enrich.enrich_message(msg, {"ocr_enabled": True}, status_box=status)
    assert status["status"] == "done"
    assert "张大炜" in out.text


def test_enrich_all_misses_still_failed(monkeypatch):
    monkeypatch.setattr(snap, "find_by_size", lambda w, h: [])
    monkeypatch.setattr(snap, "find_in_cache_by_size", lambda w, h: None)
    msg = Message(table="group", msg_id=3, time=1760000000, peer="dt:cid1",
                  sender_uid="u1", sender_nick="苏晴", elem_type=3100,
                  text="[小程序] 请以下同学进群[图片]", raw=b"",
                  media_kind="inline_image", inline_w=239, inline_h=1691)
    status: dict = {}
    out = enrich.enrich_message(msg, {"ocr_enabled": True}, status_box=status)
    assert out is msg
    assert status["status"] == "failed" and status["reason"] == "inline_snapshot_miss"
