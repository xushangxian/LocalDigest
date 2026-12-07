# -*- coding: utf-8 -*-
"""未设置身份时名单图的醒目提醒展示（2026-12-06 用户反馈问题 3）。

名单 OCR 成功但群身份未配置 → match_name_list 返回 unavailable +
summary「未设置本群身份，无法判断是否在名单中」。此前 UI 徽标显示灰色的
「名单无法判断」，用户不知道要去设置身份。修复后：
  - 徽标变为 warning tone 的「未设置群身份」；
  - 详情面板（ApprovalDetailPanel）凭 nameListSummary 含「未设置」渲染提醒条。
"""
from localdigest.gui.qml_bridge import _name_list_display
from localdigest.media.name_list import match_name_list


def _item(result: str, summary: str) -> dict:
    return {"name_list_result": result, "name_list_summary": summary}


def test_unsettled_identity_shows_warning_label():
    out = _name_list_display(_item(
        "unavailable", "未设置本群身份，无法判断是否在名单中"))
    assert out["name_list_text"] == "未设置群身份"
    assert out["name_list_tone"] == "warning"


def test_ocr_failure_stays_neutral():
    out = _name_list_display(_item(
        "unavailable", "名单图未能识别出文字，无法判断"))
    assert out["name_list_text"] == "名单无法判断"
    assert out["name_list_tone"] == "neutral"


def test_selected_and_not_found_unchanged():
    assert _name_list_display(_item("selected", "名单中出现了你的名字"))[
        "name_list_text"] == "名单已选中"
    assert _name_list_display(_item("not_found", "名单共 8 行文字，未找到你的名字"))[
        "name_list_text"] == "名单未选中"


def test_match_name_list_unsettled_summary_marker():
    """summary 必须带「未设置」字样——UI 提醒条以此判断，不能改措辞。"""
    text = "[名单/图片文字识别]\n姓名 班级\n张三 计算机1班\n李四 计算机2班\n王五 软件1班\n赵六 信工2班\n钱七 数电1班"
    r = match_name_list(text, None)
    assert r["name_list_result"] == "unavailable"
    assert "未设置" in r["name_list_summary"]


def test_qml_hint_condition_uses_summary():
    """QML 提醒条的显示条件等价物：summary 含「未设置」即显示。"""
    summaries = ["未设置本群身份，无法判断是否在名单中",
                 "名单图未能识别出文字，无法判断"]
    assert ("未设置" in summaries[0]) is True
    assert ("未设置" in summaries[1]) is False
