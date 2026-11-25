pragma ComponentBehavior: Bound
import QtQuick

// LocalDigest 2.0 统一搜索框：AppInput + 清空按钮 + 防抖信号。
// 页面只接 searchChanged(text)，不要在每个页面重复写 Timer。
AppInput {
    id: control

    property int debounceMs: 180
    signal searchChanged(string text)

    placeholderText: "搜索…"
    rightContentInset: text.length > 0 ? 26 : 0

    Timer {
        id: debounce
        interval: control.debounceMs
        onTriggered: control.searchChanged(control.text)
    }

    onTextChanged: debounce.restart()

    Keys.onEscapePressed: {
        if (control.text.length > 0) {
            control.text = ""
            control.searchChanged("")
        }
    }

    // 清空按钮：叠在输入框右侧，不进入 Tab 序列（Esc 已可清空）。
    Text {
        anchors.right: parent.right
        anchors.rightMargin: 9
        anchors.verticalCenter: parent.verticalCenter
        text: "×"
        color: clearArea.containsMouse ? Theme.textMain : Theme.faint
        font.family: Theme.fontFamily
        font.pixelSize: Theme.fontSizeBody
        visible: control.text.length > 0

        MouseArea {
            id: clearArea
            anchors.fill: parent
            anchors.margins: -4
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: {
                control.text = ""
                control.focusInput()
                control.searchChanged("")
            }
        }
    }
}
