pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls

// LocalDigest 2.0 图标按钮：标题栏窗口控制、侧栏收起、月份翻页等。
// 状态：default / hover / pressed / active / disabled / focus。
Item {
    id: control

    property string iconName: ""
    property string tooltip: ""
    property bool active: false
    property bool danger: false
    property int iconSize: Theme.navIconSize
    property int buttonSize: Theme.touchTarget

    signal clicked()

    implicitWidth: buttonSize
    implicitHeight: buttonSize
    opacity: enabled ? 1.0 : 0.45
    activeFocusOnTab: enabled
    scale: mouse.pressed ? 0.92 : 1.0
    Behavior on scale { NumberAnimation { duration: Theme.durationPress } }

    Accessible.role: Accessible.Button
    Accessible.name: tooltip !== "" ? tooltip : iconName
    Accessible.focusable: true

    Keys.onSpacePressed: if (enabled) control.clicked()
    Keys.onReturnPressed: if (enabled) control.clicked()
    Keys.onEnterPressed: if (enabled) control.clicked()

    Rectangle {
        anchors.fill: parent
        radius: Theme.radiusSmall
        color: control.active
               ? Theme.accentSoft
               : (mouse.pressed
                  ? Theme.pressedOverlay
                  : (mouse.containsMouse ? Theme.hoverOverlay : "transparent"))
        border.width: control.activeFocus ? 1 : 0
        border.color: Theme.accent
        Behavior on color { ColorAnimation { duration: Theme.durationHover } }
    }

    AppIcon {
        anchors.centerIn: parent
        name: control.iconName
        width: control.iconSize
        height: control.iconSize
        color: control.danger ? Theme.danger
             : (control.active ? Theme.accent
                               : (mouse.containsMouse ? Theme.textMain : Theme.muted))
    }

    MouseArea {
        id: mouse
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: control.enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
        enabled: control.enabled
        onClicked: control.clicked()
    }

    Popup {
        visible: mouse.containsMouse && control.tooltip.length > 0
        x: (control.width - width) / 2
        y: control.height + 6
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
            font.pixelSize: Theme.fontSizeAux
        }
    }
}
