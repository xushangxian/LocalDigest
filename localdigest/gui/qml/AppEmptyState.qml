pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts

// LocalDigest 2.0 空状态：图标（可选文字符号）+ 标题 + 说明 + 可选操作。
// 状态由内部 AppButton 承担；本组件本身不进入焦点序列。
ColumnLayout {
    id: empty

    property string icon: ""
    property string title: "暂无内容"
    property string description: ""
    property string actionText: ""

    signal actionClicked()

    spacing: Theme.spacingSm
    Layout.alignment: Qt.AlignHCenter | Qt.AlignVCenter

    Text {
        visible: empty.icon !== ""
        Layout.alignment: Qt.AlignHCenter
        text: empty.icon
        color: Theme.subtle
        font.family: Theme.fontFamily
        font.pixelSize: Theme.fontSizeDisplay
        font.weight: Theme.fontWeightRegular
    }

    Text {
        Layout.alignment: Qt.AlignHCenter
        Layout.maximumWidth: 320
        text: empty.title
        color: Theme.textMain
        font.family: Theme.fontFamily
        font.pixelSize: Theme.fontSizeBody
        font.weight: Theme.fontWeightMedium
        horizontalAlignment: Text.AlignHCenter
        wrapMode: Text.WordWrap
    }

    Text {
        visible: empty.description !== ""
        Layout.alignment: Qt.AlignHCenter
        Layout.maximumWidth: 320
        text: empty.description
        color: Theme.muted
        font.family: Theme.fontFamily
        font.pixelSize: Theme.fontSizeAux
        lineHeight: Theme.lineHeightNormal
        horizontalAlignment: Text.AlignHCenter
        wrapMode: Text.WordWrap
    }

    AppButton {
        visible: empty.actionText !== ""
        Layout.alignment: Qt.AlignHCenter
        Layout.topMargin: Theme.spacingSm
        text: empty.actionText
        variant: "secondary"
        onClicked: empty.actionClicked()
    }
}
