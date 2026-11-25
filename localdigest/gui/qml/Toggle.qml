pragma ComponentBehavior: Bound
import QtQuick

// 自绘勾选框：不依赖 Controls.CheckBox 的平台样式（约束 4）
Item {
    id: toggle

    property string text: ""
    property bool checked: false
    property int fontSize: Theme.fontSizeBody
    property int fontWeight: Theme.fontWeightRegular
    signal toggled(bool checked)

    implicitHeight: Theme.controlHeightCompact
    implicitWidth: label.implicitWidth + 28
    opacity: enabled ? 1.0 : 0.45

    Accessible.role: Accessible.CheckBox
    Accessible.name: toggle.text
    Accessible.checked: toggle.checked
    Accessible.focusable: true

    // 键盘可达：Tab 聚焦后空格切换
    activeFocusOnTab: enabled
    Keys.onSpacePressed: toggle.toggled(!toggle.checked)
    Keys.onReturnPressed: toggle.toggled(!toggle.checked)
    Keys.onEnterPressed: toggle.toggled(!toggle.checked)

    Rectangle {
        id: box
        width: 18
        height: 18
        radius: Theme.radiusSmall
        anchors.verticalCenter: parent.verticalCenter
        color: toggle.checked
               ? (ma.pressed ? Theme.accentPressed : Theme.accent)
               : (ma.containsMouse ? Theme.hoverOverlay : "transparent")
        border.width: toggle.checked ? (toggle.activeFocus ? 2 : 0) : 1.5
        border.color: toggle.activeFocus ? Theme.accentPressed
                      : (ma.containsMouse ? Theme.accent : Theme.faint)
        Behavior on color { ColorAnimation { duration: Theme.durationHover } }

        Text {
            anchors.centerIn: parent
            text: "✓"
            color: "white"
            font.pixelSize: 11
            font.weight: Font.Bold
            opacity: toggle.checked ? 1 : 0
            Behavior on opacity { NumberAnimation { duration: Theme.durationHover } }
        }
    }

    Text {
        id: label
        anchors.left: box.right
        anchors.leftMargin: 8
        anchors.verticalCenter: parent.verticalCenter
        text: toggle.text
        color: Theme.textMain
        font.family: Theme.fontFamily
        font.pixelSize: toggle.fontSize
        font.weight: toggle.fontWeight
        elide: Text.ElideRight
        width: Math.max(0, toggle.width - 28)
    }

    MouseArea {
        id: ma
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        onClicked: toggle.toggled(!toggle.checked)
    }
}
