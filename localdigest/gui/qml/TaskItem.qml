pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts

// LocalDigest 2.0 待办任务行。
//
// 参考 Linear：默认只呈现任务本身 + 更多菜单；悬浮/聚焦才露出置顶与编辑。
// 简约风：默认 68px 行高，克制的细边框白卡（无阴影），置顶/高优先级用左侧 2px 语义色条；
// 元信息压成一行「时间 · 分类 · 高优先级 · 逾期」，11px 三级文字。
// 展开详情时行高增长，显示要点与原文。
Item {
    id: task

    required property int index
    required property string title
    required property string note
    required property string sourceText
    required property string sourceGroup
    required property string sourceSender
    required property string categoryText
    required property string importanceText
    required property string dueText
    required property bool done
    required property bool pinned
    required property bool expanded
    property bool animate: true
    // 日历页只查看/勾选/展开，不显示置顶/编辑/更多。
    property bool showActions: true
    // P2-E：来源消息列表（待办页传入 bridge；日历页 index 属于 calendarDayModel，不传）。
    property var bridge: null
    readonly property var sources: task.bridge && task.expanded
                                   ? task.bridge.todoSources(task.index) : []

    // 阶段一溯源（普通 property 带默认值，兼容未提供这些 role 的调用方）：
    // needReview=时间置信度低，timeExpr=识别到的原文时间串，timeHint=解析依据。
    property bool needReview: false
    property string timeExpr: ""
    property string timeHint: ""

    signal doneToggled(int row, bool done)
    signal detailToggled(int row)
    signal pinToggled(int row)
    signal editRequested(int row)
    signal deleteRequested(int row)
    signal copyRequested(int row)
    signal duplicateRequested(int row)
    signal dueRequested(int row)

    // 逾期按完整时刻判断，与 Python 侧 todo_group_rank 保持一致：
    // 今天但已过截止时刻（如 14:09，当前 15:15）也算逾期。
    readonly property string nowStamp: {
        var d = new Date()
        function p(n) { return n < 10 ? "0" + n : "" + n }
        return d.getFullYear() + "-" + p(d.getMonth() + 1) + "-" + p(d.getDate())
               + " " + p(d.getHours()) + ":" + p(d.getMinutes())
    }
    readonly property bool overdue: {
        if (done || dueText === "") return false
        var due = dueText.substring(0, 16)          // "YYYY-MM-DD HH:mm"
        if (due.length < 16) due = dueText.substring(0, 10) + " 23:59"
        return due < nowStamp
    }
    readonly property bool focusWithin: checkHit.activeFocus || titleText.activeFocus
                                        || pinButton.activeFocus || editButton.activeFocus
                                        || moreButton.activeFocus
    readonly property bool actionsVisible: hover.hovered || focusWithin

    width: ListView.view ? ListView.view.width : 600
    implicitHeight: Theme.taskRowHeight + detailWrap.height
    height: implicitHeight

    HoverHandler { id: hover }

    // 原稿风格：克制的细边框卡片（1px 边框 + 圆角），不用阴影。
    // 置顶/高优先级用左侧 2px 语义色条表达；焦点时边框转强调色保可访问性。
    Rectangle {
        anchors.fill: parent
        radius: Theme.radiusCard
        // 展开态不再整行铺浅蓝（遮挡正文可读性），只靠边框线条框选。
        color: hover.hovered ? Theme.surfaceHover : Theme.surface
        border.width: 1
        border.color: task.focusWithin ? Theme.accent : Theme.border
        Behavior on color { ColorAnimation { duration: Theme.durationHover } }
        Behavior on border.color { ColorAnimation { duration: Theme.durationHover } }
    }

    // 左侧语义色条：置顶优先，其次高优先级；二者皆无则不显示。
    // 高度略小于卡片、垂直居中，避免压在圆角上。
    Rectangle {
        visible: task.pinned || task.importanceText === "高"
        width: 2
        height: 20
        x: 0
        y: (Theme.taskRowHeight - 20) / 2
        radius: 1
        color: task.pinned ? Theme.accent : Theme.danger
    }

    RowLayout {
        id: row
        anchors.top: parent.top
        anchors.left: parent.left
        anchors.right: parent.right
        height: Theme.taskRowHeight
        anchors.leftMargin: Theme.spacingMd
        anchors.rightMargin: Theme.spacingSm
        spacing: Theme.spacingSm

        // 完成状态：视觉 20px，热区 32px。
        Item {
            id: checkHit
            implicitWidth: Theme.touchTarget
            implicitHeight: Theme.touchTarget
            activeFocusOnTab: enabled
            Accessible.role: Accessible.CheckBox
            Accessible.name: task.title
            Accessible.checked: task.done
            Accessible.focusable: true
            Keys.onSpacePressed: task.doneToggled(task.index, !task.done)
            Keys.onReturnPressed: task.doneToggled(task.index, !task.done)

            Rectangle {
                id: checkCircle
                anchors.centerIn: parent
                width: 20
                height: 20
                radius: 10
                color: task.done ? Theme.success
                                 : (checkArea.containsMouse ? Theme.hoverOverlay : "transparent")
                border.width: task.done ? 0 : 1.5
                border.color: checkHit.activeFocus ? Theme.accent
                            : (checkArea.containsMouse ? Theme.accent : Theme.faint)
                Behavior on color { ColorAnimation { duration: Theme.durationTask } }

                AppIcon {
                    anchors.centerIn: parent
                    name: "check"
                    width: 12
                    height: 12
                    strokeWidth: 2
                    color: Theme.accentText
                    visible: task.done
                }
            }

            MouseArea {
                id: checkArea
                anchors.fill: parent
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onClicked: task.doneToggled(task.index, !task.done)
            }
        }

        ColumnLayout {
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            spacing: Theme.spacingXs

            RowLayout {
                Layout.fillWidth: true
                spacing: Theme.spacingSm

                Text {
                    id: titleText
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    text: task.title
                    color: task.done ? Theme.faint : Theme.textMain
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeTask
                    font.weight: Theme.fontWeightMedium
                    font.strikeout: task.done
                    font.underline: titleText.activeFocus
                    elide: Text.ElideRight
                    textFormat: Text.PlainText
                    activeFocusOnTab: enabled
                    Accessible.role: Accessible.Button
                    Accessible.name: task.title
                    Accessible.description: task.expanded ? "收起详情" : "展开详情"
                    Accessible.focusable: true
                    Keys.onSpacePressed: task.detailToggled(task.index)
                    Keys.onReturnPressed: task.detailToggled(task.index)
                    Behavior on color { ColorAnimation { duration: Theme.durationTask } }

                    MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            titleText.forceActiveFocus()
                            task.detailToggled(task.index)
                        }
                    }
                }

                AppBadge {
                    visible: task.pinned
                    text: "置顶"
                    tone: "accent"
                }
            }

            // 一行式元信息（原稿风格）：时间 · 分类 · 高优先级，11px 三级文字。
            // 逾期用红、高优先级用暖色，其余用 muted；信息一条不少，只压成一行。
            Text {
                id: metaText
                Layout.fillWidth: true
                elide: Text.ElideRight
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSizeAux
                textFormat: Text.StyledText
                readonly property string highMarkup:
                    "<font color='" + Theme.warning + "'>高优先级</font>"
                readonly property string overdueMarkup:
                    "<font color='" + Theme.danger + "'>逾期</font>"
                readonly property string reviewMarkup:
                    "<font color='" + Theme.warning + "'>时间需核对</font>"
                text: {
                    var parts = []
                    parts.push(task.dueText !== "" ? task.dueText : "无截止时间")
                    if (task.categoryText !== "") parts.push(task.categoryText)
                    if (task.importanceText === "高") parts.push(highMarkup)
                    if (task.overdue) parts.push(overdueMarkup)
                    if (task.needReview) parts.push(reviewMarkup)
                    return parts.join(" · ")
                }
                color: task.done ? Theme.faint
                     : (task.overdue ? Theme.danger : Theme.muted)
            }
        }

        Row {
            visible: task.showActions
            Layout.alignment: Qt.AlignVCenter
            spacing: Theme.spacingXs

            AppIconButton {
                id: pinButton
                iconName: "pin"
                tooltip: task.pinned ? "取消置顶" : "置顶"
                active: task.pinned
                buttonSize: Theme.controlHeightCompact
                iconSize: 16
                opacity: task.actionsVisible ? 1 : 0
                enabled: task.actionsVisible
                activeFocusOnTab: task.actionsVisible
                Behavior on opacity { NumberAnimation { duration: Theme.durationHover } }
                onClicked: task.pinToggled(task.index)
            }
            AppIconButton {
                id: editButton
                iconName: "edit"
                tooltip: "编辑任务"
                buttonSize: Theme.controlHeightCompact
                iconSize: 16
                opacity: task.actionsVisible ? 1 : 0
                enabled: task.actionsVisible
                activeFocusOnTab: task.actionsVisible
                Behavior on opacity { NumberAnimation { duration: Theme.durationHover } }
                onClicked: task.editRequested(task.index)
            }
            AppIconButton {
                id: moreButton
                objectName: "moreButton"
                iconName: "more"
                tooltip: "更多操作"
                buttonSize: Theme.controlHeightCompact
                iconSize: 16
                opacity: hover.hovered || moreButton.activeFocus ? 1 : 0.55
                Behavior on opacity { NumberAnimation { duration: Theme.durationHover } }
                onClicked: menu.opened ? menu.close() : menu.open()
            }
        }
    }

    // 展开详情：默认高度 68px；展开后显示要点/原文/来源。
    Item {
        id: detailWrap
        anchors.top: row.bottom
        anchors.left: parent.left
        anchors.right: parent.right
        // 底部留 16px：最后一行文字与卡片描边拉开距离，避免贴边显脏。
        height: task.expanded ? detailColumn.implicitHeight + Theme.spacingLg : 0
        clip: true
        visible: height > 0
        Behavior on height {
            NumberAnimation { duration: Theme.durationTask; easing.type: Easing.OutCubic }
        }

        Rectangle {
            anchors.top: parent.top
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.leftMargin: Theme.spacingLg
            anchors.rightMargin: Theme.spacingLg
            height: 1
            color: Theme.border
        }

        Column {
            id: detailColumn
            anchors.top: parent.top
            anchors.topMargin: Theme.spacingMd
            anchors.left: parent.left
            anchors.leftMargin: Theme.spacingLg
            width: parent.width - Theme.spacingLg * 2
            spacing: Theme.spacingXs
            opacity: task.expanded ? 1 : 0
            Behavior on opacity { NumberAnimation { duration: Theme.durationTask } }

            Text {
                visible: task.note !== ""
                width: parent.width
                text: task.note
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSizeAux
                lineHeight: Theme.lineHeightNormal
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
            }
            // 单条来源（旧路径）：仅在尚未建立多对多关联时显示，避免与下方列表重复。
            Text {
                visible: task.sourceText !== "" && task.sources.length === 0
                width: parent.width
                text: (task.sourceSender !== "" ? task.sourceSender + "：" : "") + task.sourceText
                color: Theme.faint
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSizeAux
                lineHeight: Theme.lineHeightNormal
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
            }
            Text {
                visible: task.sourceGroup !== "" && task.sources.length === 0
                width: parent.width
                text: "来源  " + task.sourceGroup
                color: Theme.faint
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSizeAux
                textFormat: Text.PlainText
            }
            // P2-E：一条待办可能由原始消息 + 多条改期消息共同派生，逐条列出。
            Text {
                visible: task.sources.length > 0
                width: parent.width
                text: "关联消息  " + task.sources.length + " 条"
                color: Theme.faint
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSizeAux
                textFormat: Text.PlainText
            }
            Repeater {
                model: task.sources
                delegate: Column {
                    id: sourceItem
                    required property var modelData
                    width: detailColumn.width
                    spacing: 0

                    Text {
                        width: parent.width
                        text: (modelData.roleText || "来源消息")
                              + (modelData.source_group ? " · " + modelData.source_group : "")
                              + (modelData.source_sender ? " · " + modelData.source_sender : "")
                        color: Theme.faint
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeAux
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                    }
                    Text {
                        visible: !!modelData.source_text
                        width: parent.width
                        text: modelData.source_text || ""
                        color: Theme.faint
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeAux
                        lineHeight: Theme.lineHeightNormal
                        wrapMode: Text.WordWrap
                        maximumLineCount: 3
                        elide: Text.ElideRight
                        textFormat: Text.PlainText
                    }
                }
            }
            // 阶段一溯源：AI 摘录的时间原文 + 解析依据（低置信时用暖色提示核对）
            Text {
                visible: task.timeExpr !== ""
                width: parent.width
                text: "时间原文  " + task.timeExpr
                color: task.needReview ? Theme.warning : Theme.faint
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSizeAux
                textFormat: Text.PlainText
            }
            Text {
                visible: task.needReview && task.timeHint !== ""
                width: parent.width
                text: "⚠ " + task.timeHint + "，请回原消息核对"
                color: Theme.warning
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSizeAux
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
            }
        }
    }

    AppDropdownMenu {
        id: menu
        objectName: "taskMenu"
        visible: task.showActions
        width: 184
        x: task.width - width - Theme.cardPadding
        y: Theme.taskRowHeight - Theme.spacingXs
        model: [
            { key: "due", label: "修改截止时间" },
            { key: "duplicate", label: "复制为副本" },
            { key: "copy", label: "复制任务信息" },
            { key: "edit", label: "编辑任务" },
            { key: "delete", label: "删除任务", danger: true }
        ]
        onTriggered: (key) => {
            if (key === "due") task.dueRequested(task.index)
            else if (key === "duplicate") task.duplicateRequested(task.index)
            else if (key === "copy") task.copyRequested(task.index)
            else if (key === "edit") task.editRequested(task.index)
            else if (key === "delete") task.deleteRequested(task.index)
        }
        onClosed: moreButton.forceActiveFocus()
    }
}
