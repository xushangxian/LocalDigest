pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import "evolveui/components" as Components

// LocalDigest 2.0 任务卡片（展示组件，不依赖 Backend）。
//
// 业务数据由调用方传入，操作通过信号回传；这样待办页、日历页、未来的
// “今日聚焦”都能复用同一张卡片，而不用各自复制一份 TodoCard。
// 视觉：默认只有 1px 边框分层，悬浮时才出现轻投影，避免满屏阴影。
Item {
    id: card

    property string title: ""
    property string metaText: ""
    property string note: ""
    property string sourceText: ""
    property string sourceGroup: ""
    property string sourceSender: ""
    property bool done: false
    property bool pinned: false
    property bool expanded: false
    property bool showActions: true
    property bool animate: true

    signal doneToggled(bool done)
    signal pinnedToggled(bool pinned)
    signal editRequested()
    signal deleteRequested()
    signal detailToggled()

    width: ListView.view ? ListView.view.width : 480
    implicitHeight: content.implicitHeight + Theme.cardPadding * 2
    height: implicitHeight
    opacity: enabled ? 1.0 : 0.45

    // 入场动画由委托自己驱动；列表很长时由调用方关掉。
    scale: animate ? 0.98 : 1
    transformOrigin: Item.Center
    Component.onCompleted: if (animate) enterAnim.start()

    ParallelAnimation {
        id: enterAnim
        NumberAnimation {
            target: card; property: "scale"; from: 0.98; to: 1.0
            duration: Theme.durationEnter; easing.type: Easing.OutCubic
        }
    }

    HoverHandler { id: hover }

    Components.ECard {
        anchors.fill: parent
        padding: 0
        radius: Theme.radiusCard
        cardColor: Theme.surface
        borderWidth: 1
        borderColor: hover.hovered ? Theme.borderStrong : Theme.border
        shadowEnabled: hover.hovered
        shadowColor: Theme.shadowMid
        Behavior on borderColor { ColorAnimation { duration: Theme.durationHover } }
    }

    Column {
        id: content
        x: Theme.cardPadding
        y: Theme.cardPadding
        width: Math.max(0, card.width - Theme.cardPadding * 2)
        spacing: Theme.spacingSm

        RowLayout {
            width: parent.width
            spacing: Theme.spacingSm

            // 勾选：视觉 18px，热区 32px。
            Item {
                id: checkHit
                implicitWidth: Theme.touchTarget
                implicitHeight: Theme.touchTarget
                Layout.alignment: Qt.AlignTop
                activeFocusOnTab: enabled
                Accessible.role: Accessible.CheckBox
                Accessible.name: card.title
                Accessible.checked: card.done
                Accessible.focusable: true
                Keys.onSpacePressed: card.doneToggled(!card.done)
                Keys.onReturnPressed: card.doneToggled(!card.done)

                Rectangle {
                    id: circle
                    anchors.centerIn: parent
                    width: 18
                    height: 18
                    radius: Theme.radiusSmall
                    color: card.done ? Theme.accent
                                     : (checkArea.containsMouse ? Theme.hoverOverlay : "transparent")
                    border.width: card.done ? 0 : 1.5
                    border.color: checkHit.activeFocus ? Theme.accent
                                : (checkArea.containsMouse ? Theme.borderStrong : Theme.faint)
                    Behavior on color { ColorAnimation { duration: Theme.durationTask } }

                    Text {
                        anchors.centerIn: parent
                        text: "✓"
                        color: Theme.accentText
                        font.pixelSize: Theme.fontSizeSmall
                        font.weight: Theme.fontWeightSemibold
                        opacity: card.done ? 1 : 0
                    }
                }

                MouseArea {
                    id: checkArea
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: card.doneToggled(!card.done)
                }
            }

            ColumnLayout {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                Layout.alignment: Qt.AlignTop
                spacing: Theme.spacingXs

                Text {
                    id: titleText
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    text: card.title
                    color: card.done ? Theme.faint : Theme.textMain
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeTask
                    font.weight: card.pinned ? Theme.fontWeightSemibold
                                             : Theme.fontWeightMedium
                    font.strikeout: card.done
                    font.underline: titleText.activeFocus
                    elide: Text.ElideRight
                    textFormat: Text.PlainText
                    activeFocusOnTab: enabled
                    Accessible.role: Accessible.Button
                    Accessible.name: card.title
                    Accessible.description: card.expanded ? "收起详情" : "展开详情"
                    Accessible.focusable: true
                    Keys.onSpacePressed: card.detailToggled()
                    Keys.onReturnPressed: card.detailToggled()
                    Behavior on color { ColorAnimation { duration: Theme.durationTask } }

                    MouseArea {
                        id: titleArea
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            titleText.forceActiveFocus()
                            card.detailToggled()
                        }
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: Theme.spacingXs

                    Text {
                        visible: card.metaText !== ""
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        text: card.metaText
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeAux
                        elide: Text.ElideRight
                        textFormat: Text.PlainText
                    }

                    AppBadge {
                        visible: card.pinned
                        text: "置顶"
                        tone: "accent"
                    }

                    AppBadge {
                        visible: card.done
                        text: "已完成"
                        tone: "success"
                    }
                }
            }

            Row {
                visible: card.showActions
                Layout.alignment: Qt.AlignTop
                spacing: Theme.spacingXs
                width: visible ? implicitWidth : 0

                AppButton {
                    text: card.pinned ? "取消置顶" : "置顶"
                    variant: "ghost"
                    compact: true
                    selected: card.pinned
                    onClicked: card.pinnedToggled(!card.pinned)
                }
                AppButton {
                    text: "编辑"
                    variant: "ghost"
                    compact: true
                    onClicked: card.editRequested()
                }
                AppButton {
                    text: "删除"
                    variant: "danger"
                    compact: true
                    onClicked: card.deleteRequested()
                }
            }
        }

        // 展开详情：高度 + 透明度过渡。
        Item {
            width: parent.width
            height: card.expanded ? detailCol.implicitHeight : 0
            clip: true
            Behavior on height {
                NumberAnimation { duration: Theme.durationTask; easing.type: Easing.OutCubic }
            }

            Column {
                id: detailCol
                width: parent.width
                spacing: Theme.spacingXs
                opacity: card.expanded ? 1 : 0
                Behavior on opacity { NumberAnimation { duration: Theme.durationTask } }

                Text {
                    visible: card.note !== ""
                    width: parent.width
                    text: card.note
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeAux
                    lineHeight: Theme.lineHeightNormal
                    wrapMode: Text.WordWrap
                    textFormat: Text.PlainText
                }
                Text {
                    visible: card.sourceText !== ""
                    width: parent.width
                    text: (card.sourceSender !== "" ? card.sourceSender + "：" : "") + card.sourceText
                    color: Theme.faint
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeAux
                    lineHeight: Theme.lineHeightNormal
                    wrapMode: Text.WordWrap
                    textFormat: Text.PlainText
                }
                Text {
                    visible: card.sourceGroup !== ""
                    width: parent.width
                    text: "来源  " + card.sourceGroup
                    color: Theme.faint
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeAux
                    textFormat: Text.PlainText
                }
            }
        }
    }
}
