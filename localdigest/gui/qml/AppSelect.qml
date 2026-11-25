pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls

// LocalDigest 2.0 统一下拉选择。
//
// 不复用 EvolveUI EDropdown：它的默认高度 52、圆角 20、缺少键盘导航，
// 与当前桌面密度和可访问性要求不一致。这里按同一套 token 自绘，
// 但模型格式保持简单：[{ key, label }] 或字符串数组。
// 状态：default / hover / open / focus / disabled。
Item {
    id: control

    property var model: []
    property int currentIndex: -1
    property string currentKey: ""
    property string labelRole: "label"
    property string keyRole: "key"
    property string placeholder: "请选择…"

    readonly property var currentItem: (currentIndex >= 0 && currentIndex < model.length)
                                        ? model[currentIndex] : null
    readonly property string currentLabel: currentItem === null
                                          ? "" : _label(currentItem)

    signal selected(string key, string label)

    implicitWidth: 200
    implicitHeight: Theme.controlHeight
    opacity: enabled ? 1.0 : 0.45
    activeFocusOnTab: enabled

    Accessible.role: Accessible.ComboBox
    Accessible.name: currentLabel !== "" ? currentLabel : placeholder
    Accessible.focusable: true

    function _label(item) {
        if (item === null || item === undefined) return ""
        if (typeof item === "string") return item
        return String(item[labelRole] || "")
    }

    function _key(item) {
        if (item === null || item === undefined) return ""
        if (typeof item === "string") return item
        return String(item[keyRole] || "")
    }

    function _find(key) {
        for (var i = 0; i < model.length; i++) {
            if (_key(model[i]) === key) return i
        }
        return -1
    }

    function selectIndex(i) {
        if (i < 0 || i >= model.length) return
        currentIndex = i
        currentKey = _key(model[i])
        selected(currentKey, _label(model[i]))
        popup.close()
        control.forceActiveFocus()
    }

    function open() {
        if (!enabled || popup.opened) return
        popup.open()
    }

    function close() { popup.close() }

    onCurrentKeyChanged: {
        if (currentKey === "") return
        var i = _find(currentKey)
        if (i >= 0 && i !== currentIndex) currentIndex = i
    }

    onCurrentIndexChanged: {
        if (currentIndex >= 0 && currentIndex < model.length) {
            var k = _key(model[currentIndex])
            if (k !== currentKey) currentKey = k
        }
    }

    onModelChanged: {
        if (currentKey !== "") {
            var i = _find(currentKey)
            if (i >= 0) currentIndex = i
        } else if (currentIndex >= model.length) {
            currentIndex = -1
        }
    }

    Keys.onDownPressed: {
        if (!popup.opened) open()
        else if (popupList.currentIndex < model.length - 1) popupList.currentIndex++
    }
    Keys.onUpPressed: {
        if (popup.opened && popupList.currentIndex > 0) popupList.currentIndex--
    }
    Keys.onReturnPressed: {
        if (popup.opened) selectIndex(popupList.currentIndex)
        else open()
    }
    Keys.onEnterPressed: if (popup.opened) selectIndex(popupList.currentIndex)
                         else open()
    Keys.onSpacePressed: if (!popup.opened) open()

    HoverHandler { id: hover }

    Rectangle {
        id: box
        anchors.fill: parent
        radius: Theme.radiusControl
        color: Theme.surface
        border.width: 1
        border.color: popup.opened || control.activeFocus
                      ? Theme.accent
                      : (hover.hovered ? Theme.borderStrong : Theme.border)
        Behavior on border.color { ColorAnimation { duration: Theme.durationHover } }
    }

    Text {
        anchors.left: parent.left
        anchors.leftMargin: 10
        anchors.right: chevron.left
        anchors.rightMargin: 8
        anchors.verticalCenter: parent.verticalCenter
        text: control.currentLabel !== "" ? control.currentLabel : control.placeholder
        color: control.currentLabel !== "" ? Theme.textMain : Theme.subtle
        font.family: Theme.fontFamily
        font.pixelSize: Theme.fontSizeBody
        font.weight: Theme.fontWeightRegular
        elide: Text.ElideRight
    }

    Text {
        id: chevron
        anchors.right: parent.right
        anchors.rightMargin: 10
        anchors.verticalCenter: parent.verticalCenter
        text: "▾"
        color: Theme.faint
        font.pixelSize: Theme.fontSizeAux
    }

    MouseArea {
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: control.enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
        enabled: control.enabled
        onClicked: popup.opened ? popup.close() : popup.open()
    }

    Popup {
        id: popup
        x: 0
        y: control.height + Theme.spacingXs
        width: control.width
        padding: Theme.spacingXs
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
        focus: true
        enter: Transition {
            NumberAnimation { property: "opacity"; from: 0; to: 1; duration: Theme.durationDialog }
        }
        exit: Transition {
            NumberAnimation { property: "opacity"; to: 0; duration: Theme.durationDialog }
        }

        onOpened: {
            popupList.currentIndex = control.currentIndex
            popupList.forceActiveFocus()
        }
        onClosed: control.forceActiveFocus()

        background: Rectangle {
            radius: Theme.radiusControl
            color: Theme.surface
            border.width: 1
            border.color: Theme.borderStrong
        }

        contentItem: ListView {
            id: popupList
            implicitHeight: Math.min(contentHeight, 240)
            clip: true
            model: control.model
            currentIndex: control.currentIndex
            spacing: 2

            Keys.onDownPressed: if (currentIndex < count - 1) currentIndex++
            Keys.onUpPressed: if (currentIndex > 0) currentIndex--
            Keys.onReturnPressed: control.selectIndex(currentIndex)
            Keys.onEnterPressed: control.selectIndex(currentIndex)
            Keys.onEscapePressed: popup.close()

            delegate: Rectangle {
                id: option
                required property int index
                required property var modelData

                width: ListView.view.width
                height: Theme.controlHeight - 2
                radius: Theme.radiusSmall
                color: option.index === popupList.currentIndex
                       ? Theme.accentSoft
                       : (optionHover.hovered ? Theme.hoverOverlay : "transparent")
                Behavior on color { ColorAnimation { duration: Theme.durationHover } }

                HoverHandler { id: optionHover }

                Text {
                    anchors.fill: parent
                    anchors.leftMargin: 10
                    anchors.rightMargin: 10
                    verticalAlignment: Text.AlignVCenter
                    text: control._label(option.modelData)
                    color: option.index === popupList.currentIndex
                           ? Theme.accent : Theme.textMain
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeBody
                    font.weight: option.index === popupList.currentIndex
                                 ? Theme.fontWeightMedium : Theme.fontWeightRegular
                    elide: Text.ElideRight
                }

                MouseArea {
                    anchors.fill: parent
                    cursorShape: Qt.PointingHandCursor
                    onClicked: control.selectIndex(option.index)
                }
            }
        }
    }
}
