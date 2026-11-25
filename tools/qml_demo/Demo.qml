// 步骤 1 最小 QML 验证：待办列表 + 搜索/筛选 + 点击反馈 + 入退场动画。
// 只依赖 PySide6 自带的 QtQuick / Controls / Effects，不引入皮肤库。
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Effects

Item {
    id: root
    width: 940
    height: 660

    // 设计 token（与 Widgets 版 theme.py 的色板保持一致，后续会抽成单例）
    readonly property color accent: "#4F6EF7"
    readonly property color textMain: "#202636"
    readonly property color muted: "#6F7791"
    readonly property color faint: "#9AA1B5"
    readonly property color surface: "#FFFFFF"
    readonly property color border: "#E6E9F2"
    readonly property color panelBg: "#F6F7FB"
    property string currentView: "active"

    // ---------------------------------------------------------------- 窗口壳
    // 外层 18px 透明留白：给投影 + Python 侧 WM_NCHITTEST 缩放命中区。
    Rectangle {
        id: panel
        anchors.fill: parent
        anchors.margins: 18
        radius: 20
        color: root.panelBg
        border.width: 1
        border.color: Qt.rgba(0.12, 0.14, 0.19, 0.07)
    }

    // GPU 投影：替代 Widgets 的 QGraphicsDropShadowEffect（重绘闪烁）。
    MultiEffect {
        source: panel
        anchors.fill: panel
        z: -1
        shadowEnabled: true
        shadowColor: "#172038"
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

        // ------------------------------------------------------------ 标题栏
        Rectangle {
            id: titleBar
            width: parent.width
            height: 56
            color: "transparent"

            // 原生拖动：startSystemMove 由 Python 侧调用，系统接管吸附/平铺。
            MouseArea {
                id: dragArea
                anchors.fill: parent
                anchors.rightMargin: winControls.width + 16
                acceptedButtons: Qt.LeftButton
                onPressed: backend.startMove()
                onDoubleClicked: backend.toggleMaximized()
            }

            Rectangle {
                id: brand
                anchors.left: parent.left
                anchors.leftMargin: 18
                anchors.verticalCenter: parent.verticalCenter
                width: 30; height: 30; radius: 9
                color: root.accent
                Text {
                    anchors.centerIn: parent
                    text: "L"
                    color: "white"
                    font.pixelSize: 15
                    font.weight: Font.Bold
                }
            }

            Column {
                anchors.left: brand.right
                anchors.leftMargin: 10
                anchors.verticalCenter: parent.verticalCenter
                spacing: 0
                Text {
                    text: "LocalDigest"
                    color: root.textMain
                    font.pixelSize: 16
                    font.weight: Font.DemiBold
                }
                Text {
                    text: "本地聊天摘要助手 · QML 验证"
                    color: root.muted
                    font.pixelSize: 11
                }
            }

            Row {
                id: winControls
                anchors.right: parent.right
                anchors.rightMargin: 12
                anchors.verticalCenter: parent.verticalCenter
                spacing: 4

                SoftButton {
                    text: "置顶"
                    active: backend.alwaysOnTop
                    tooltip: "置顶 / 取消置顶"
                    onClicked: backend.alwaysOnTop = !backend.alwaysOnTop
                }
                SoftButton {
                    text: "—"
                    tooltip: "最小化"
                    onClicked: backend.minimize()
                }
                SoftButton {
                    text: "□"
                    tooltip: "最大化 / 还原"
                    onClicked: backend.toggleMaximized()
                }
                SoftButton {
                    text: "×"
                    danger: true
                    tooltip: "关闭"
                    onClicked: backend.closeWindow()
                }
            }
        }

        // ------------------------------------------------------------ 正文
        ColumnLayout {
            id: body
            anchors.top: titleBar.bottom
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.bottom: parent.bottom
            anchors.leftMargin: 16
            anchors.rightMargin: 16
            anchors.bottomMargin: 14
            spacing: 10

            // 新建待办
            RowLayout {
                Layout.fillWidth: true
                spacing: 8

                TextField {
                    id: addField
                    Layout.fillWidth: true
                    placeholderText: "新建待办…"
                    color: root.textMain
                    placeholderTextColor: root.faint
                    font.pixelSize: 13
                    leftPadding: 12
                    rightPadding: 12
                    topPadding: 8
                    bottomPadding: 8
                    background: Rectangle {
                        radius: 9
                        color: root.surface
                        border.width: 1
                        border.color: addField.activeFocus ? root.accent : root.border
                        Behavior on border.color { ColorAnimation { duration: 120 } }
                    }
                    onAccepted: if (backend.addTodo(text)) { text = ""; }
                }

                SoftButton {
                    text: "添加"
                    primary: true
                    onClicked: if (backend.addTodo(addField.text)) { addField.text = ""; }
                }
            }

            // 筛选 + 搜索
            RowLayout {
                Layout.fillWidth: true
                spacing: 6

                SoftButton {
                    text: "进行中"
                    active: root.currentView === "active"
                    onClicked: { root.currentView = "active"; backend.applyFilter(root.currentView, searchField.text); }
                }
                SoftButton {
                    text: "已完成"
                    active: root.currentView === "done"
                    onClicked: { root.currentView = "done"; backend.applyFilter(root.currentView, searchField.text); }
                }
                SoftButton {
                    text: "全部"
                    active: root.currentView === "all"
                    onClicked: { root.currentView = "all"; backend.applyFilter(root.currentView, searchField.text); }
                }

                Item { Layout.fillWidth: true }

                TextField {
                    id: searchField
                    Layout.preferredWidth: 260
                    placeholderText: "搜索标题 / 摘要 / 原文 / 来源…"
                    color: root.textMain
                    placeholderTextColor: root.faint
                    font.pixelSize: 13
                    leftPadding: 12
                    rightPadding: 12
                    topPadding: 7
                    bottomPadding: 7
                    background: Rectangle {
                        radius: 9
                        color: root.surface
                        border.width: 1
                        border.color: searchField.activeFocus ? root.accent : root.border
                        Behavior on border.color { ColorAnimation { duration: 120 } }
                    }
                    // QML 侧 160ms 防抖：每敲一个字不立刻打业务层，但体感仍是即时。
                    onTextChanged: searchTimer.restart()
                }
            }

            // -------------------------------------------------------- 列表
            Item {
                Layout.fillWidth: true
                Layout.fillHeight: true

                ListView {
                    id: list
                    anchors.fill: parent
                    clip: true
                    spacing: 8
                    model: todosModel
                    reuseItems: true
                    boundsBehavior: Flickable.StopAtBounds

                    // 入场/退场/重排：ListView 的声明式 Transition，GPU 合成。
                    add: Transition {
                        ParallelAnimation {
                            NumberAnimation { property: "opacity"; from: 0; to: 1; duration: 200; easing.type: Easing.OutCubic }
                            NumberAnimation { property: "scale"; from: 0.96; to: 1; duration: 220; easing.type: Easing.OutBack }
                            NumberAnimation { property: "x"; from: 18; to: 0; duration: 200; easing.type: Easing.OutCubic }
                        }
                    }
                    displaced: Transition {
                        NumberAnimation { property: "y"; duration: 180; easing.type: Easing.OutCubic }
                    }
                    remove: Transition {
                        ParallelAnimation {
                            NumberAnimation { property: "opacity"; to: 0; duration: 140 }
                            NumberAnimation { property: "scale"; to: 0.96; duration: 140 }
                        }
                    }

                    delegate: Rectangle {
                        id: card
                        width: ListView.view.width
                        implicitHeight: cardCol.implicitHeight + 20
                        radius: 12
                        color: hover.hovered ? root.surface : Qt.rgba(1, 1, 1, 0.92)
                        border.width: 1
                        border.color: model.pinned ? root.accent : root.border
                        transformOrigin: Item.Center
                        Behavior on color { ColorAnimation { duration: 140 } }
                        Behavior on border.color { ColorAnimation { duration: 160 } }

                        HoverHandler { id: hover }

                        // 置顶标记条
                        Rectangle {
                            visible: model.pinned
                            width: 3
                            height: parent.height - 16
                            radius: 1.5
                            color: root.accent
                            anchors.left: parent.left
                            anchors.leftMargin: 5
                            anchors.verticalCenter: parent.verticalCenter
                            opacity: 0.85
                        }

                        Column {
                            id: cardCol
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.top: parent.top
                            anchors.leftMargin: 14
                            anchors.rightMargin: 12
                            anchors.topMargin: 10
                            spacing: 4

                            Row {
                                width: parent.width
                                spacing: 10

                                // 勾选圈：颜色/缩放过渡 + 点击回弹
                                Item {
                                    id: checkHit
                                    width: 22; height: 22
                                    anchors.verticalCenter: titleText.verticalCenter

                                    Rectangle {
                                        id: circle
                                        anchors.fill: parent
                                        radius: 11
                                        color: model.done ? root.accent : "transparent"
                                        border.width: model.done ? 0 : 1.5
                                        border.color: hover.hovered ? root.accent : root.faint
                                        Behavior on color { ColorAnimation { duration: 150 } }
                                        Behavior on border.color { ColorAnimation { duration: 150 } }

                                        Text {
                                            anchors.centerIn: parent
                                            text: "✓"
                                            color: "white"
                                            font.pixelSize: 12
                                            font.weight: Font.Bold
                                            opacity: model.done ? 1 : 0
                                            Behavior on opacity { NumberAnimation { duration: 150 } }
                                        }
                                    }

                                    SequentialAnimation {
                                        id: pop
                                        NumberAnimation { target: checkHit; property: "scale"; to: 0.82; duration: 70 }
                                        NumberAnimation { target: checkHit; property: "scale"; to: 1.0; duration: 160; easing.type: Easing.OutBack }
                                    }

                                    MouseArea {
                                        anchors.fill: parent
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: {
                                            pop.restart()
                                            backend.setDone(index, !model.done)
                                        }
                                    }
                                }

                                Column {
                                    width: parent.width - checkHit.width - 10 - actions.width - 10
                                    spacing: 2

                                    Text {
                                        id: titleText
                                        width: parent.width
                                        text: model.title
                                        color: model.done ? root.faint : root.textMain
                                        font.pixelSize: 14
                                        font.weight: model.pinned ? Font.DemiBold : Font.Normal
                                        elide: Text.ElideRight
                                        textFormat: Text.PlainText
                                        Behavior on color { ColorAnimation { duration: 160 } }
                                        MouseArea {
                                            anchors.fill: parent
                                            cursorShape: Qt.PointingHandCursor
                                            onClicked: backend.toggleDetail(index)
                                        }
                                    }

                                    Text {
                                        visible: model.dueText !== ""
                                        text: model.dueText
                                        color: root.muted
                                        font.pixelSize: 11
                                    }
                                }

                                Row {
                                    id: actions
                                    anchors.top: parent.top
                                    spacing: 2

                                    SoftButton {
                                        text: "置顶"
                                        active: model.pinned
                                        onClicked: backend.togglePin(index)
                                    }
                                    SoftButton {
                                        text: "删除"
                                        danger: true
                                        onClicked: backend.deleteTodo(index)
                                    }
                                }
                            }

                            // 详情：高度 + 透明度过渡（clip 防止文字溢出卡片）
                            Item {
                                width: parent.width
                                height: model.expanded ? detailCol.implicitHeight : 0
                                clip: true
                                Behavior on height { NumberAnimation { duration: 180; easing.type: Easing.OutCubic } }

                                Column {
                                    id: detailCol
                                    width: parent.width
                                    topPadding: 2
                                    spacing: 3
                                    opacity: model.expanded ? 1 : 0
                                    Behavior on opacity { NumberAnimation { duration: 180 } }

                                    Text {
                                        visible: model.note !== ""
                                        width: parent.width
                                        text: "要点  " + model.note
                                        color: root.muted
                                        font.pixelSize: 12
                                        wrapMode: Text.WordWrap
                                        textFormat: Text.PlainText
                                    }
                                    Text {
                                        visible: model.sourceText !== ""
                                        width: parent.width
                                        text: "原文  " + model.sourceSender + "：" + model.sourceText
                                        color: root.faint
                                        font.pixelSize: 12
                                        wrapMode: Text.WordWrap
                                        textFormat: Text.PlainText
                                    }
                                    Text {
                                        visible: model.sourceGroup !== ""
                                        width: parent.width
                                        text: "来源  " + model.sourceGroup
                                        color: root.faint
                                        font.pixelSize: 11
                                        wrapMode: Text.WordWrap
                                        textFormat: Text.PlainText
                                    }
                                }
                            }
                        }
                    }
                }

                // 空状态
                Column {
                    anchors.centerIn: parent
                    spacing: 6
                    visible: list.count === 0
                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter
                        text: root.currentView === "active" ? "暂无进行中的待办"
                              : root.currentView === "done" ? "暂无已完成的待办" : "暂无待办"
                        color: root.muted
                        font.pixelSize: 13
                    }
                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter
                        text: "在上面输入标题即可新建"
                        color: root.faint
                        font.pixelSize: 11
                    }
                }
            }

            // 底栏：Property 绑定 + @Slot 调用
            RowLayout {
                Layout.fillWidth: true
                spacing: 8

                Rectangle {
                    width: 8; height: 8; radius: 4
                    color: root.accent
                    opacity: 0.9
                }
                Text {
                    Layout.fillWidth: true
                    text: backend.lastAction
                    color: root.muted
                    font.pixelSize: 11
                    elide: Text.ElideRight
                }
                Rectangle {
                    visible: backend.pendingCount > 0
                    implicitWidth: pendingText.implicitWidth + 14
                    implicitHeight: 20
                    radius: 10
                    color: Qt.rgba(0.96, 0.42, 0.42, 0.14)
                    Text {
                        id: pendingText
                        anchors.centerIn: parent
                        text: "待审批 " + backend.pendingCount
                        color: "#D9534F"
                        font.pixelSize: 11
                    }
                }
                SoftButton {
                    text: "刷新"
                    onClicked: backend.refresh()
                }
            }
        }
    }

    // ---------------------------------------------------------------- Toast
    Rectangle {
        id: toastBox
        z: 100
        anchors.horizontalCenter: panel.horizontalCenter
        y: panel.y + 18
        width: toastText.implicitWidth + 36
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
            font.pixelSize: 12
        }

        SequentialAnimation {
            id: toastAnim
            NumberAnimation { target: toastBox; property: "opacity"; to: 1; duration: 120 }
            PauseAnimation { duration: 1400 }
            NumberAnimation { target: toastBox; property: "opacity"; to: 0; duration: 260 }
        }
    }

    Connections {
        target: backend
        function onToast(msg) { toastBox.show(msg) }
    }

    Timer {
        id: searchTimer
        interval: 160
        onTriggered: backend.applyFilter(root.currentView, searchField.text)
    }

    // ------------------------------------------------------------ 通用按钮
    component SoftButton: Rectangle {
        id: btn
        property string text: ""
        property string tooltip: ""
        property bool danger: false
        property bool primary: false
        property bool active: false
        signal clicked()

        implicitWidth: btnLabel.implicitWidth + (primary ? 26 : 18)
        implicitHeight: primary ? 34 : 26
        radius: primary ? 9 : 8
        color: btn.active ? root.accent
             : primary ? (ma.pressed ? "#3F5BE0" : root.accent)
             : ma.containsMouse ? Qt.rgba(0.31, 0.36, 0.54, 0.10)
             : "transparent"
        border.width: btn.active || btn.primary ? 0 : 1
        border.color: root.border
        scale: ma.pressed ? 0.94 : 1.0
        Behavior on scale { NumberAnimation { duration: 90; easing.type: Easing.OutCubic } }
        Behavior on color { ColorAnimation { duration: 120 } }

        Text {
            id: btnLabel
            anchors.centerIn: parent
            text: btn.text
            color: (btn.active || btn.primary) ? "white" : (btn.danger ? "#D9534F" : root.muted)
            font.pixelSize: btn.primary ? 13 : 11
            font.weight: btn.primary ? Font.DemiBold : Font.Normal
        }

        MouseArea {
            id: ma
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: btn.clicked()
        }

        ToolTip.visible: ma.containsMouse && btn.tooltip.length > 0
        ToolTip.text: btn.tooltip
    }
}
