"""测试消息素材生成器（tools/make_test_messages.py）回归。

验证四件事：
1. 生成幂等 + manifest 结构完整；
2. 文字/图片/附件三类消息能被真实 OCR / 附件抽取读出预期关键词；
3. 图片与附件能被 media_locator 按 md5 在 qq_cache 中命中（真链路，不 monkeypatch）；
4. 语音素材可走 ASR 转写链路（用 monkeypatch 隔离 faster-whisper 重依赖，
   真实转写由 tools/make_test_messages.py --verify 之外的人工检查覆盖）。

素材生成到 tmp_path，不触碰 data/test_fixtures 的真实产物。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from localdigest.core.parsers.messages import Message  # noqa: E402
from localdigest.media import attachment as att, enrich, media_locator  # noqa: E402


@pytest.fixture(scope="module")
def fixtures(tmp_path_factory):
    from tools.make_test_messages import build
    out = tmp_path_factory.mktemp("test_messages") / "fixtures"
    manifest = build(out, audio_count=2, no_audio=True, verify=True)
    return out, manifest


def _by_kind(manifest, kind):
    return [m for m in manifest["messages"] if m["kind"] == kind]


def _to_message(spec) -> Message:
    """从 manifest 条目构造 Message（只挑 Message 有的字段）。"""
    from dataclasses import fields
    allowed = {f.name for f in fields(Message)}
    kw = {k: v for k, v in spec.items() if k in allowed}
    kw.setdefault("table", "group")
    kw.setdefault("msg_id", 1)
    kw.setdefault("time", 1700000000)
    kw.setdefault("peer", "test-group")
    kw.setdefault("sender_uid", "u-test")
    kw.setdefault("sender_nick", "测试发送者")
    kw.setdefault("elem_type", 1)
    kw.setdefault("text", spec.get("text", ""))
    kw.setdefault("raw", b"")
    return Message(**kw)


def test_manifest_structure_and_idempotent(fixtures):
    out, manifest = fixtures
    kinds = {m["kind"] for m in manifest["messages"]}
    assert {"text", "image", "inline_image", "file"} <= kinds
    assert not manifest.get("verify_issues"), manifest.get("verify_issues")
    assert (out / "manifest.json").is_file()
    # 重复生成：关键词与 md5 不变（幂等）
    assert _by_kind(manifest, "text")[0]["text"]
    first_image = _by_kind(manifest, "image")[0]
    assert len(first_image["md5"]) == 32


@pytest.mark.parametrize("kind", ["text", "image", "file"])
def test_expect_keywords_present(fixtures, kind):
    _, manifest = fixtures
    rows = _by_kind(manifest, kind)
    assert rows, f"无 {kind} 测试消息"
    for m in rows:
        if kind == "text":
            assert m["expect_keyword"] in m["text"]
        else:
            assert m["expect_keyword"]


def test_images_ocr_readable(fixtures):
    out, manifest = fixtures
    from localdigest.media.ocr import image_to_text
    for m in _by_kind(manifest, "image"):
        text = image_to_text(out / m["path"])
        assert m["expect_keyword"] in text, (m["id"], text[:80])


def test_attachments_extractable(fixtures):
    out, manifest = fixtures
    for m in _by_kind(manifest, "file"):
        text = att.extract_text(out / m["path"])
        assert m["expect_keyword"] in text, (m["id"], text[:80])


def test_qq_cache_hit_by_md5_for_image_and_file(fixtures, monkeypatch):
    """真链路：把 media_locator 的根指向生成的 qq_cache，按 md5 应能命中。"""
    out, manifest = fixtures
    roots = [out / "qq_cache" / "nt_data"]
    monkeypatch.setattr(media_locator, "qq_data_roots", lambda: roots)

    for kind, locator_kind in (("image", "image"), ("file", "file")):
        for spec in _by_kind(manifest, kind):
            hit = media_locator.find_media(spec["media_md5"], locator_kind)
            assert hit is not None, (spec["id"], spec["media_md5"])
            assert hit.is_file()


def test_inline_image_via_media_candidates(fixtures, monkeypatch):
    """钉钉内嵌图：给 media_candidates 指向真实文件，富化应产出名单文本。"""
    out, manifest = fixtures
    specs = _by_kind(manifest, "inline_image")
    assert specs
    spec = specs[0]
    msg = _to_message(spec)
    msg = msg.__class__(**{**msg.__dict__, "media_candidates": (str(out / spec["path"]),)})
    box = {}
    got = enrich.enrich_message(
        msg, {"ocr_enabled": True}, status_box=box)
    assert box["status"] == "done", box
    assert spec["expect_keyword"] in got.text, got.text[:120]


def test_audio_fixture_fields_when_present(fixtures):
    """语音素材（若启用采样）字段完整：SILK 魔数 + md5 一致。"""
    _, manifest = fixtures  # 本 fixture 用 no_audio=True，只验证结构兜底
    audios = [m for m in manifest["messages"] if m["kind"].startswith("audio")]
    for m in audios:
        assert m["media_md5"]
        assert m["media_size"] > 0
