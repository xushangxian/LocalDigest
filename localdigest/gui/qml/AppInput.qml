pragma ComponentBehavior: Bound
import QtQuick
import "evolveui/components" as Components

// LocalDigest 2.0 统一输入框。
// 复用 EvolveUI EInput 的输入/密码/回车能力，收敛高度、圆角、字号与状态色。
// 状态：default / hover / focus / disabled。
Components.EInput {
    id: control

    // 派生组件在 QML 里对“基类的基类”属性暴露不稳定，这里显式转发。
    property int rightContentInset: 0
    contentRightInset: rightContentInset

    implicitHeight: Theme.controlHeight
    radius: Theme.radiusControl
    fontSize: Theme.fontSizeBody
    fontWeight: Theme.fontWeightRegular
    fontFamily: Theme.fontFamily

    textColor: Theme.textMain
    backgroundColor: Theme.surface
    borderColor: Theme.border
    hoverBorderColor: Theme.borderStrong
    focusBorderColor: Theme.accent
    placeholderColor: Theme.subtle
    shadowEnabled: false
    hoverDuration: Theme.durationHover
}
