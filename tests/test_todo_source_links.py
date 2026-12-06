"""待办/审批/编辑弹窗中的原文链接：单击打开默认浏览器，右键复制。"""
from __future__ import annotations

from pathlib import Path

from localdigest.gui.qml_bridge import Backend

QML = Path(__file__).resolve().parents[1] / "localdigest" / "gui" / "qml"


def _segment(filename: str, needle: str, size: int = 520) -> str:
    text = (QML / filename).read_text(encoding="utf-8")
    start = text.index(needle)
    return text[start:start + size]


def test_todo_card_source_text_uses_link_text():
    seg = _segment("TodoCard.qml", 'text: "原文  "')
    assert "onLinkActivated" in seg
    assert "bridge.openUrl(url)" in seg
    assert "bridge.copyText(url)" in seg
    assert "Text.PlainText" not in seg


def test_approval_detail_content_uses_link_text():
    seg = _segment("ApprovalDetailPanel.qml", "text: panel.record.content")
    assert "onLinkActivated" in seg
    assert "panel.bridge.openUrl(url)" in seg
    panel = (QML / "ApprovalDetailPanel.qml").read_text(encoding="utf-8")
    assert "property var bridge" in panel


def test_approval_view_passes_bridge_to_detail():
    seg = _segment("ApprovalView.qml", "ApprovalDetailPanel {", 600)
    assert "bridge: root.bridge" in seg


def test_edit_sheet_source_text_uses_link_text():
    seg = _segment("EditSheet.qml", "text: modelData.source_text")
    assert "onLinkActivated" in seg
    assert "sheet.bridge.openUrl(url)" in seg


class _FakeFacade:
    pass


def test_open_url_rejects_non_http_schemes(monkeypatch):
    """富文本 href 只来自 http(s) 正则，但槽本身也要守住协议白名单。"""
    from PySide6 import QtGui

    opened: list[str] = []
    monkeypatch.setattr(QtGui.QDesktopServices, "openUrl",
                        lambda url: opened.append(url.toString()))
    bridge = Backend(_FakeFacade())  # type: ignore[arg-type]

    bridge.openUrl("javascript:alert(1)")
    bridge.openUrl("file:///C:/Windows/win.ini")
    assert opened == []

    bridge.openUrl(" https://example.com/form ")
    assert opened == ["https://example.com/form"]
