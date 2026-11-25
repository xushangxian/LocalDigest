pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls

// 搜索框：显式背景 + 聚焦描边 + 清空按钮。
TextField {
    id: field

    property string placeholder: "搜索…"
    property int fontSize: Theme.fontSize

    placeholderText: placeholder
    placeholderTextColor: Theme.subtle
    color: Theme.textMain
    font.family: Theme.fontFamily
    font.pixelSize: fontSize
    font.weight: Theme.fontWeightRegular
    selectByMouse: true
    implicitHeight: Theme.controlHeight
    leftPadding: 12
    rightPadding: 30
    opacity: enabled ? 1.0 : 0.45

    Accessible.role: Accessible.EditableText
    Accessible.name: placeholder

    HoverHandler { id: hoverHandler }

    background: Rectangle {
        radius: Theme.radiusControl
        color: Theme.surface
        border.width: 1
        border.color: field.activeFocus
                      ? Theme.accent
                      : (hoverHandler.hovered ? Theme.borderStrong : Theme.border)
        Behavior on border.color { ColorAnimation { duration: Theme.durationHover } }
    }

    Text {
        anchors.right: parent.right
        anchors.rightMargin: 10
        anchors.verticalCenter: parent.verticalCenter
        text: "×"
        color: hoverHandler.hovered ? Theme.textMain : Theme.faint
        font.pixelSize: Theme.fontSize
        visible: field.text.length > 0
        MouseArea {
            anchors.fill: parent
            anchors.margins: -4
            cursorShape: Qt.PointingHandCursor
            onClicked: {
                field.clear()
                field.forceActiveFocus()
            }
        }
    }
}
