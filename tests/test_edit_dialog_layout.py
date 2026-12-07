"""编辑弹窗长原文不得超过窗口高度，底部按钮必须始终可见。"""
from __future__ import annotations

from pathlib import Path

QML = Path(__file__).resolve().parents[1] / "localdigest" / "gui" / "qml"


def _read(name: str) -> str:
    return (QML / name).read_text(encoding="utf-8")


def test_app_dialog_caps_height_and_scrolls_body():
    text = _read("AppDialog.qml")
    assert "property int maxBodyHeight" in text
    assert "readonly property int maxPanelHeight" in text
    assert "height: Math.min(content.implicitHeight + Theme.cardPadding * 2," in text
    assert "id: bodyScroll" in text
    assert "Flickable {" in text
    assert "default property alias content: body.data" in text
    # 按钮行与正文滚动区同级，位于 Flickable 之外。
    footer = text[text.index("id: bodyScroll"):text.index("// 固定关闭入口")]
    assert footer.count("AppButton {") >= 2


def test_app_dialog_has_pinned_close_entry():
    text = _read("AppDialog.qml")
    seg = text[text.index("// 固定关闭入口"):]
    assert "anchors.top: parent.top" in seg
    assert "anchors.right: parent.right" in seg
    assert "dialog.canceled()" in seg
    assert "dialog.close()" in seg


def test_text_area_does_not_grow_with_content():
    text = _read("AppTextArea.qml")
    assert "property int maxHeight" in text
    assert "implicitHeight: Math.min(minHeight, maxHeight)" in text


def test_edit_sheet_limits_note_and_source_list():
    text = _read("EditSheet.qml")
    assert "maxBodyHeight: 300" in text
    assert "maxHeight: 120" in text
    assert "id: sourcesScroll" in text
    assert "Layout.preferredHeight: Math.min(sourcesContent.implicitHeight, 132)" in text
    assert "maximumLineCount: 2" in text
