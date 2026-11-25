pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls

// LocalDigest 2.0 下拉菜单：卡片“更多操作”、批量操作等。
//
// 用法：把本组件放在触发按钮附近，调用 open()。
// model: [{ key, label, danger?, enabled? }] 或字符串数组。
// 状态：item default / hover / focus / disabled / danger。
Item {
    id: control

    property var model: []
    property string labelRole: "label"
    property string keyRole: "key"
    property string dangerRole: "danger"
    property string enabledRole: "enabled"
    readonly property bool opened: popup.opened

    signal triggered(string key)
    signal closed()

    implicitWidth: 184
    implicitHeight: 0

    function _label(item) {
        if (item === null || item === undefined) return ""
        return typeof item === "string" ? item : String(item[labelRole] || "")
    }
    function _key(item) {
        if (item === null || item === undefined) return ""
        return typeof item === "string" ? item : String(item[keyRole] || "")
    }
    function _danger(item) {
        return typeof item === "object" && item !== null && item[dangerRole] === true
    }
    function _enabled(item) {
        return !(typeof item === "object" && item !== null && item[enabledRole] === false)
    }

    function open() { popup.open() }
    function close() { popup.close() }

    function _trigger(i) {
        if (i < 0 || i >= model.length) return
        var item = model[i]
        if (!_enabled(item)) return
        triggered(_key(item))
        popup.close()
    }

    Popup {
        id: popup
        x: 0
        y: 0
        width: control.implicitWidth
        padding: Theme.spacingXs
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
        focus: true
        enter: Transition {
            NumberAnimation { property: "opacity"; from: 0; to: 1; duration: Theme.durationDialog }
        }
        exit: Transition {
            NumberAnimation { property: "opacity"; to: 0; duration: Theme.durationDialog }
        }

        onOpened: Qt.callLater(function () { list.forceActiveFocus() })
        onClosed: control.closed()

        background: Rectangle {
            radius: Theme.radiusControl
            color: Theme.surface
            border.width: 1
            border.color: Theme.borderStrong
        }

        contentItem: ListView {
            id: list
            implicitHeight: Math.min(contentHeight, 320)
            clip: true
            model: control.model
            currentIndex: 0
            spacing: 2

            Keys.onDownPressed: if (currentIndex < count - 1) currentIndex++
            Keys.onUpPressed: if (currentIndex > 0) currentIndex--
            Keys.onReturnPressed: control._trigger(currentIndex)
            Keys.onEnterPressed: control._trigger(currentIndex)
            Keys.onEscapePressed: popup.close()

            delegate: Rectangle {
                id: row
                required property int index
                required property var modelData

                readonly property bool itemEnabled: control._enabled(row.modelData)
                readonly property bool itemDanger: control._danger(row.modelData)

                width: ListView.view.width
                height: Theme.controlHeight - 2
                radius: Theme.radiusSmall
                color: row.index === list.currentIndex && row.itemEnabled
                       ? Theme.hoverOverlay
                       : (rowHover.hovered && row.itemEnabled ? Theme.hoverOverlay : "transparent")
                opacity: row.itemEnabled ? 1.0 : 0.45
                Behavior on color { ColorAnimation { duration: Theme.durationHover } }

                HoverHandler { id: rowHover }

                Text {
                    anchors.fill: parent
                    anchors.leftMargin: 10
                    anchors.rightMargin: 10
                    verticalAlignment: Text.AlignVCenter
                    text: control._label(row.modelData)
                    color: row.itemDanger ? Theme.danger : Theme.textMain
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeBody
                    font.weight: Theme.fontWeightRegular
                    elide: Text.ElideRight
                }

                MouseArea {
                    anchors.fill: parent
                    enabled: row.itemEnabled
                    cursorShape: row.itemEnabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                    onClicked: control._trigger(row.index)
                }
            }
        }
    }
}
