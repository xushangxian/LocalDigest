// 步骤 3 的临时窗口壳：只用于独立运行/截图待办页。
// 正式窗口壳（原生缩放、托盘、置顶持久化）在步骤 5/6 落地，届时本文件删除。
import QtQuick
import QtQuick.Effects
import "../../localdigest/gui/qml"

Item {
    id: shell
    width: 940
    height: 660

    property var bridge

    Rectangle {
        id: panel
        anchors.fill: parent
        anchors.margins: 18
        radius: Theme.radiusPanel
        color: Theme.panelBg
        border.width: 1
        border.color: Qt.rgba(0.12, 0.14, 0.19, 0.07)
    }

    MultiEffect {
        source: panel
        anchors.fill: panel
        z: -1
        shadowEnabled: true
        shadowColor: Theme.shadow
        shadowOpacity: 0.22
        shadowBlur: 0.8
        blurMax: 48
        shadowVerticalOffset: 5
        autoPaddingEnabled: true
    }

    Item {
        id: pane
        anchors.fill: panel
        anchors.margins: 1

        Rectangle {
            id: titleBar
            width: parent.width
            height: Theme.titleBarHeight
            color: "transparent"

            MouseArea {
                id: dragArea
                anchors.fill: parent
                anchors.rightMargin: winControls.width + 16
                acceptedButtons: Qt.LeftButton
                onPressed: if (shell.bridge) shell.bridge.startMove()
                onDoubleClicked: if (shell.bridge) shell.bridge.toggleMaximized()
            }

            Rectangle {
                anchors.left: parent.left
                anchors.leftMargin: 18
                anchors.verticalCenter: parent.verticalCenter
                width: 30
                height: 30
                radius: 9
                color: Theme.accent
                Text {
                    anchors.centerIn: parent
                    text: "L"
                    color: "white"
                    font.pixelSize: 15
                    font.weight: Font.Bold
                }
            }

            Column {
                anchors.left: parent.left
                anchors.leftMargin: 58
                anchors.verticalCenter: parent.verticalCenter
                spacing: 0
                Text {
                    text: "LocalDigest"
                    color: Theme.textMain
                    font.family: Theme.fontFamilyDisplay
                    font.pixelSize: 16
                    font.weight: Font.DemiBold
                }
                Text {
                    text: "待办 · QML 垂直切片"
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeSmall
                }
            }

            Row {
                id: winControls
                anchors.right: parent.right
                anchors.rightMargin: 12
                anchors.verticalCenter: parent.verticalCenter
                spacing: 4

                PressButton {
                    text: "置顶"
                    compact: true
                    active: shell.bridge ? shell.bridge.alwaysOnTop : false
                    onClicked: if (shell.bridge) shell.bridge.alwaysOnTop = !shell.bridge.alwaysOnTop
                }
                PressButton {
                    text: "—"
                    compact: true
                    onClicked: if (shell.bridge) shell.bridge.minimize()
                }
                PressButton {
                    text: "□"
                    compact: true
                    onClicked: if (shell.bridge) shell.bridge.toggleMaximized()
                }
                PressButton {
                    text: "×"
                    compact: true
                    danger: true
                    onClicked: if (shell.bridge) shell.bridge.closeToTrayRequested()
                }
            }
        }

        TodosView {
            id: todosPage
            anchors.top: titleBar.bottom
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.bottom: parent.bottom
            bridge: shell.bridge
        }
    }

    // ------------------------------------------------------------ Toast
    Rectangle {
        id: toastBox
        z: 200
        anchors.horizontalCenter: panel.horizontalCenter
        y: panel.y + 18
        width: Math.min(panel.width - 120, toastText.implicitWidth + 36)
        height: 34
        radius: 17
        color: Qt.rgba(0.13, 0.15, 0.21, 0.92)
        opacity: 0
        property bool errorStyle: false

        function show(msg, isError) {
            toastText.text = msg
            toastBox.errorStyle = !!isError
            toastAnim.restart()
        }

        Text {
            id: toastText
            anchors.centerIn: parent
            color: "white"
            font.family: Theme.fontFamily
            font.pixelSize: 12
            elide: Text.ElideRight
            width: parent.width - 28
            horizontalAlignment: Text.AlignHCenter
        }

        SequentialAnimation {
            id: toastAnim
            NumberAnimation { target: toastBox; property: "opacity"; to: 1; duration: 120 }
            PauseAnimation { duration: 1600 }
            NumberAnimation { target: toastBox; property: "opacity"; to: 0; duration: 260 }
        }
    }

    Connections {
        target: shell.bridge
        function onToast(msg) { toastBox.show(msg, false) }
        function onError(msg) { toastBox.show(msg, true) }
    }
}
