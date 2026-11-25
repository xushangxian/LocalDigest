// 步骤 4 的临时页面宿主：一个窗口壳 + 按 page 加载对应 QML 页面。
// 正式窗口壳在步骤 5/6 落地，本文件届时删除。
import QtQuick
import QtQuick.Effects
import "../../localdigest/gui/qml"

Item {
    id: shell
    width: 940
    height: 660

    property var bridge
    property string page: "todos"

    // 外观设置 → Theme 单例。Theme 属性必须可写，且只能从 QML 侧改
    // （Python 对 QML 单例的 setProperty 不生效）。
    function applyTheme() {
        if (!shell.bridge) return
        Theme.accent = shell.bridge.accentColor
        Theme.accentHover = Qt.darker(shell.bridge.accentColor, 1.12)
        Theme.accentPressed = Qt.darker(shell.bridge.accentColor, 1.25)
        Theme.panelBg = shell.bridge.bgColor
        Theme.fontSize = shell.bridge.fontSize
    }

    Connections {
        target: shell.bridge
        function onAppearanceChanged() { shell.applyTheme() }
        function onSettingsLoaded() { shell.applyTheme() }
    }

    Rectangle {
        id: panel
        anchors.fill: parent
        anchors.margins: 18
        radius: Theme.radiusPanel
        color: Qt.rgba(Theme.panelBg.r, Theme.panelBg.g, Theme.panelBg.b,
                       shell.bridge ? shell.bridge.panelOpacity : 0.97)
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
                    text: "QML 页面：" + shell.page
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

        Loader {
            id: pageLoader
            anchors.top: titleBar.bottom
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.bottom: parent.bottom

            sourceComponent: {
                switch (shell.page) {
                case "approval": return approvalComp
                case "calendar": return calendarComp
                case "settings": return settingsComp
                case "ai": return aiComp
                case "runlog": return runlogComp
                case "todos":
                default: return todosComp
                }
            }
        }

        Component {
            id: todosComp
            TodosView { bridge: shell.bridge }
        }
        Component {
            id: approvalComp
            ApprovalView { bridge: shell.bridge }
        }
        Component {
            id: calendarComp
            CalendarView { bridge: shell.bridge }
        }
        Component {
            id: settingsComp
            SettingsView { bridge: shell.bridge }
        }
        Component {
            id: aiComp
            AIDebugView { bridge: shell.bridge }
        }
        Component {
            id: runlogComp
            RunlogView { bridge: shell.bridge }
        }
    }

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

        function show(msg) {
            toastText.text = msg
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
        function onOpenAiDebugRequested() { shell.page = "ai" }
        function onToast(msg) { toastBox.show(msg) }
        function onError(msg) { toastBox.show(msg) }
    }
}
