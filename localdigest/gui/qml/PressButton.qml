pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls

// 旧版按钮接口 → LocalDigest 2.0 AppButton。
//
// 保留 text / primary / danger / active / compact / clicked 这些旧调用方式，
// 让历史页面不用逐个改属性名也能得到统一的按钮视觉；新页面直接用 AppButton。
AppButton {
    id: control

    property string tooltip: ""
    property bool primary: false
    property bool danger: false
    property bool active: false

    text: ""
    variant: danger ? "danger" : (primary ? "primary" : "ghost")
    selected: active

    HoverHandler { id: hover }

    // 旧版提示同样用自绘 Popup，避免半透明窗口上的平台样式。
    Popup {
        visible: hover.hovered && control.tooltip.length > 0
        x: (control.width - width) / 2
        y: -height - 8
        padding: 6
        closePolicy: Popup.NoAutoClose
        background: Rectangle {
            color: Theme.surface
            radius: Theme.radiusSmall
            border.width: 1
            border.color: Theme.border
        }
        contentItem: Text {
            text: control.tooltip
            color: Theme.textMain
            font.family: Theme.fontFamily
            font.pixelSize: Theme.fontSizeSmall
        }
    }
}
