pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts

// 一行表单：左侧固定宽度标签 + 右侧 AppInput（可选右侧附加按钮）。
// 旧页面继续使用 label/placeholder/text/password/buttonText 接口，
// 控件本身已切到 LocalDigest 2.0 的统一输入框。
RowLayout {
    id: field

    property string label: ""
    property string placeholder: ""
    property alias text: input.text
    property bool password: false
    property string buttonText: ""
    property string buttonTooltip: ""
    signal buttonClicked()
    signal accepted()

    Layout.fillWidth: true
    spacing: Theme.fieldGap
    opacity: enabled ? 1.0 : 0.45

    Text {
        Layout.preferredWidth: Theme.formLabelWidth
        text: field.label
        color: Theme.muted
        font.family: Theme.fontFamily
        font.pixelSize: Theme.fontSizeAux
        elide: Text.ElideRight
        verticalAlignment: Text.AlignVCenter
    }

    AppInput {
        id: input
        Layout.fillWidth: true
        placeholderText: field.placeholder
        passwordField: field.password
        onAccepted: field.accepted()

        Accessible.name: field.label
    }

    AppButton {
        visible: field.buttonText !== ""
        text: field.buttonText
        variant: "secondary"
        compact: true
        onClicked: field.buttonClicked()
    }
}
