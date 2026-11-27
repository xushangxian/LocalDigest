pragma ComponentBehavior: Bound
import QtQuick

// LocalDigest 2.0 状态徽标：置顶 / 已完成 / AI 建议 / 审批角标。
// 只做展示，不进入焦点序列。
Rectangle {
    id: badge

    property string text: ""
    property string tone: "neutral"   // neutral | accent | success | warning | danger
    // >0 时文字超出该宽度显示省略号；-1 表示不限制（保持原有行为）
    property int maxTextWidth: -1

    readonly property int _textWidth: maxTextWidth > 0
        ? Math.min(label.implicitWidth, maxTextWidth) : label.implicitWidth

    readonly property color _fg: {
        switch (tone) {
        case "accent": return Theme.accent
        case "success": return Theme.success
        case "warning": return Theme.warning
        case "danger": return Theme.danger
        default: return Theme.muted
        }
    }
    readonly property color _bg: {
        switch (tone) {
        case "accent": return Theme.accentSoft
        case "success": return Theme.successBg
        case "warning": return Theme.warningBg
        case "danger": return Theme.dangerBg
        default: return Theme.surfaceSunken
        }
    }

    implicitWidth: badge._textWidth + Theme.spacingMd
    implicitHeight: 20
    radius: Theme.radiusSmall
    color: _bg
    clip: true

    Text {
        id: label
        anchors.centerIn: parent
        width: badge._textWidth
        text: badge.text
        color: badge._fg
        font.family: Theme.fontFamily
        font.pixelSize: Theme.fontSizeSmall
        font.weight: Theme.fontWeightMedium
        elide: badge.maxTextWidth > 0 ? Text.ElideRight : Text.ElideNone
    }
}
