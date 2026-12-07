"""审批页「命中来源」标签：与「与我有关」结论正交，只补充证据来源。"""
from __future__ import annotations

from pathlib import Path

from localdigest.gui.qml_bridge import (
    ApprovalsModel,
    build_approval_record,
)

QML = Path(__file__).resolve().parents[1] / "localdigest" / "gui" / "qml"


def _record(**extra):
    item = {
        "message_key": "evt:image-only",
        "content": "[名单/图片文字识别]",
        "identity_relevance": "related",
        "identity_snapshot": "我是「刘雨柔」，群里也叫「小雨」，身份/职责：志愿者",
        "related_points": [],
        "name_list_result": "selected",
        "name_list_matches": ["刘雨柔"],
        "name_list_summary": "名单中出现了你的名字（刘雨柔）：刘雨柔",
    }
    item.update(extra)
    return build_approval_record(item)


def test_image_hit_keeps_original_relevance_and_adds_tag():
    rec = _record()
    assert rec["identity_text"] == "与我有关"
    assert rec["hit_source_text"] == "图片名单命中"
    assert rec["hit_source_tone"] == "success"
    assert "名单命中：刘雨柔" in rec["hit_evidence_text"]


def test_text_hit_is_tagged_separately():
    rec = _record(
        name_list_result="",
        name_list_summary="",
        content="请刘雨柔同学提交名单",
    )
    assert rec["hit_source_text"] == "正文点名"
    assert "正文点名：刘雨柔" in rec["hit_evidence_text"]


def test_both_sources_become_double_hit():
    rec = _record(content="刘雨柔请确认报名")
    assert rec["hit_source_text"] == "双重命中"


def test_group_hint_does_not_pretend_name_hit():
    rec = _record(
        name_list_result="",
        name_list_summary="",
        related_points=["全体同学参加"],
    )
    assert rec["hit_source_text"] == "群体包含"
    assert "群体包含" in rec["hit_evidence_text"]


def test_no_evidence_is_neutral():
    rec = _record(
        name_list_result="not_found",
        name_list_summary="名单中未找到你的名字",
        identity_relevance="unrelated",
    )
    assert rec["identity_text"] == "与我无关"
    assert rec["hit_source_text"] == "未命中"
    assert rec["hit_evidence_text"] == ""


def test_model_exposes_hit_source_roles():
    names = ApprovalsModel().roleNames()
    assert names[ApprovalsModel.HitSourceTextRole] == b"hitSourceText"
    assert names[ApprovalsModel.HitSourceToneRole] == b"hitSourceTone"
    assert names[ApprovalsModel.HitEvidenceTextRole] == b"hitEvidenceText"


def test_qml_shows_tag_in_card_and_detail():
    card = (QML / "ApprovalCard.qml").read_text(encoding="utf-8")
    assert "card.hitSourceText" in card
    detail = (QML / "ApprovalDetailPanel.qml").read_text(encoding="utf-8")
    assert "命中来源 · " in detail
    assert "panel.record.hitEvidenceText" in detail
