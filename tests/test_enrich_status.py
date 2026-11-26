"""P0-16 回归：富化失败写 failed 态，不让占位文本被判 ignored 后永久 analyzed。"""
from localdigest.core.parsers.messages import Message
from localdigest.media import enrich


def _media_msg(kind="image"):
    return Message(table="group", msg_id=1, time=1000, peer="g1",
                   sender_uid="u", sender_nick="n", elem_type=2,
                   text="[图片]", raw=b"", media_kind=kind,
                   media_md5="a" * 32)


def test_text_message_status_none():
    msg = Message(table="group", msg_id=1, time=1000, peer="g1",
                  sender_uid="u", sender_nick="n", elem_type=1,
                  text="明天开会", raw=b"")
    box = {}
    enrich.enrich_message(msg, {"ocr_enabled": True}, status_box=box)
    assert box["status"] == "none"


def test_ocr_disabled_is_skipped_not_failed(monkeypatch):
    monkeypatch.setattr(enrich._locator, "find_media", lambda *a, **k: None)
    box = {}
    enrich.enrich_message(_media_msg(), {"ocr_enabled": False}, status_box=box)
    assert box["status"] == "skipped"


def test_cache_miss_degrades_by_default(monkeypatch):
    """跨机日志：未命中若永远 pending，审批页会整条漏掉该通知。"""
    monkeypatch.setattr(enrich._locator, "find_media", lambda *a, **k: None)
    box = {}
    out = enrich.enrich_message(_media_msg(), {"ocr_enabled": True}, status_box=box)
    assert box["status"] == "done"
    assert box["reason"] == "image_cache_miss_degraded"
    assert out.text == "[图片内容未能读取]"


def test_cache_miss_can_stay_failed_in_strict_mode(monkeypatch):
    monkeypatch.setattr(enrich._locator, "find_media", lambda *a, **k: None)
    box = {}
    enrich.enrich_message(_media_msg(),
                          {"ocr_enabled": True, "miss_fallback": False},
                          status_box=box)
    assert box["status"] == "failed"
    assert box["reason"] == "image_cache_miss"


def test_ocr_success_is_done(monkeypatch, tmp_path):
    from pathlib import Path
    img = tmp_path / "x.jpg"
    img.write_bytes(b"fake")
    monkeypatch.setattr(enrich._locator, "find_media", lambda *a, **k: img)
    monkeypatch.setattr(enrich._ocr, "image_to_text", lambda p: "12月25日开会")
    box = {}
    out = enrich.enrich_message(_media_msg(), {"ocr_enabled": True}, status_box=box)
    assert box["status"] == "done"
    assert "开会" in out.text


def test_ocr_exception_is_failed(monkeypatch, tmp_path):
    from pathlib import Path
    img = tmp_path / "x.jpg"
    img.write_bytes(b"fake")
    monkeypatch.setattr(enrich._locator, "find_media", lambda *a, **k: img)
    def _boom(p):
        raise RuntimeError("model error")
    monkeypatch.setattr(enrich._ocr, "image_to_text", _boom)
    box = {}
    enrich.enrich_message(_media_msg(), {"ocr_enabled": True}, status_box=box)
    assert box["status"] == "failed"
    assert "RuntimeError" in box["reason"]
