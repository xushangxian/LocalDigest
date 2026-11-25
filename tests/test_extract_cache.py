"""P2-D 提取缓存：同一 md5 第二次不再跑 OCR/ASR；失败不缓存。"""
import sqlite3
from pathlib import Path

from localdigest.core.parsers.messages import Message
from localdigest.media import enrich, extract_cache


def _msg(kind="image", md5="a" * 32):
    return Message(table="group", msg_id=1, time=1000, peer="g1",
                   sender_uid="u", sender_nick="n", elem_type=2,
                   text="[图片]", raw=b"", media_kind=kind, media_md5=md5)


def _conn():
    c = sqlite3.connect(":memory:")
    extract_cache.ensure_schema(c)
    return c


def test_cache_basic_roundtrip():
    c = _conn()
    assert extract_cache.get(c, "ocr", "md5-1") is None
    extract_cache.put(c, "ocr", "md5-1", "明天开会")
    assert extract_cache.get(c, "ocr", "md5-1") == "明天开会"
    assert extract_cache.get(c, "asr", "md5-1") is None  # 不同 extractor 隔离
    row = c.execute("SELECT hits FROM extract_cache").fetchone()
    assert row[0] == 1


def test_empty_text_not_cached():
    c = _conn()
    extract_cache.put(c, "ocr", "md5-1", "   ")
    assert extract_cache.get(c, "ocr", "md5-1") is None


def test_invalidate_and_clear():
    c = _conn()
    extract_cache.put(c, "ocr", "m1", "x")
    extract_cache.put(c, "asr", "m2", "y")
    extract_cache.invalidate(c, "ocr", "m1")
    assert extract_cache.get(c, "ocr", "m1") is None
    assert extract_cache.clear_all(c) == 1


def test_same_md5_second_time_skips_ocr(monkeypatch, tmp_path):
    img = tmp_path / "x.jpg"
    img.write_bytes(b"fake")
    monkeypatch.setattr(enrich._locator, "find_media", lambda *a, **k: img)
    calls = []

    def _ocr(p):
        calls.append(p)
        return "12月25日开会"

    monkeypatch.setattr(enrich._ocr, "image_to_text", _ocr)
    c = _conn()
    out1 = enrich.enrich_message(_msg(), {"ocr_enabled": True}, cache_conn=c)
    out2 = enrich.enrich_message(_msg(), {"ocr_enabled": True}, cache_conn=c)
    assert "开会" in out1.text and "开会" in out2.text
    assert len(calls) == 1, "第二次应命中提取缓存，不再跑 OCR"


def test_failed_extraction_not_cached(monkeypatch, tmp_path):
    """模型异常 → failed 态，且不写缓存（让退避重试能重新跑）。"""
    img = tmp_path / "x.jpg"
    img.write_bytes(b"fake")
    monkeypatch.setattr(enrich._locator, "find_media", lambda *a, **k: img)

    def _boom(p):
        raise RuntimeError("model error")

    monkeypatch.setattr(enrich._ocr, "image_to_text", _boom)
    c = _conn()
    box = {}
    enrich.enrich_message(_msg(), {"ocr_enabled": True}, status_box=box, cache_conn=c)
    assert box["status"] == "failed"
    assert extract_cache.get(c, "ocr", "a" * 32) is None


def test_cache_conn_none_is_noop(monkeypatch, tmp_path):
    """不传 cache_conn 时行为与旧版一致（兼容纯单测）。"""
    img = tmp_path / "x.jpg"
    img.write_bytes(b"fake")
    monkeypatch.setattr(enrich._locator, "find_media", lambda *a, **k: img)
    monkeypatch.setattr(enrich._ocr, "image_to_text", lambda p: "开会")
    enrich.enrich_message(_msg(), {"ocr_enabled": True})
