pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls

// LocalDigest 2.0 多行输入框。复用 Qt Quick Controls TextArea（Basic 风格），
// 只覆盖背景/边框/字号，状态与 AppInput 保持一致。
TextArea {
    id: control

    property int minHeight: 88
    // 长文本只在框内滚动，不随内容无限撑高弹窗。
    property int maxHeight: 200

    implicitHeight: Math.min(minHeight, maxHeight)
    color: Theme.textMain
    placeholderTextColor: Theme.subtle
    font.family: Theme.fontFamily
    font.pixelSize: Theme.fontSizeBody
    font.weight: Theme.fontWeightRegular
    selectByMouse: true
    wrapMode: TextArea.Wrap
    leftPadding: 10
    rightPadding: 10
    topPadding: 8
    bottomPadding: 8
    opacity: enabled ? 1.0 : 0.45

    Accessible.role: Accessible.EditableText
    Accessible.name: placeholderText

    HoverHandler { id: hover }

    background: Rectangle {
        radius: Theme.radiusControl
        color: Theme.surface
        border.width: 1
        border.color: control.activeFocus
                      ? Theme.accent
                      : (hover.hovered ? Theme.borderStrong : Theme.border)
        Behavior on border.color { ColorAnimation { duration: Theme.durationHover } }
    }
}
