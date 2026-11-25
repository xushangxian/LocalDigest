pragma ComponentBehavior: Bound
import QtQuick

// LocalDigest 2.0 状态徽标：置顶 / 已完成 / AI 建议 / 审批角标。
// 只做展示，不进入焦点序列。
Rectangle {
    id: badge

    property string text: ""
    property string tone: "neutral"   // neutral | accent | success | warning | danger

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

    implicitWidth: label.implicitWidth + Theme.spacingMd
    implicitHeight: 20
    radius: Theme.radiusSmall
    color: _bg

    Text {
        id: label
        anchors.centerIn: parent
        text: badge.text
        color: badge._fg
        font.family: Theme.fontFamily
        font.pixelSize: Theme.fontSizeSmall
        font.weight: Theme.fontWeightMedium
    }
}
