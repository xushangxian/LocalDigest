pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts

// 审批队列单行：Linear 风格的紧凑条目。
//
// 默认展示：状态、AI 建议标题、类型/重要度/截止、原文摘要、来源。
// Hover/选中时露出「批准 / 拒绝」；详细核对在右侧 ApprovalDetailPanel 完成。
// 批准/拒绝只发出请求信号，由页面统一调用 Bridge 并处理选中态推进。
Item {
    id: card

    required property int index
    required property string messageKey
    required property string group
    required property string sender
    required property string content
    required property string suggestTitle
    required property string note
    required property string dueText
    required property string categoryText
    required property string importanceText
    required property string when
    required property string identityText
    required property string identityTone
    required property string relatedText
    required property string unrelatedText
    required property string reasonText
    required property string suggestText
    required property string identitySnapshot
    required property string nameListText
    required property string nameListTone
    required property string hitSourceText
    required property string hitSourceTone
    required property string hitEvidenceText
    required property string changeType
    property var bridge
    property bool animate: true
    property bool selected: false
    property bool expanded: false

    signal rowSelected(int row)
    signal approveRequested(int row, string title)
    signal rejectRequested(int row)

    width: ListView.view ? ListView.view.width : 600
    implicitHeight: body.implicitHeight + Theme.spacingMd * 2
    height: implicitHeight
    activeFocusOnTab: true

    HoverHandler { id: hover }

    Keys.onSpacePressed: card.rowSelected(card.index)
    Keys.onReturnPressed: card.rowSelected(card.index)
    Keys.onEnterPressed: card.rowSelected(card.index)

    Rectangle {
        anchors.fill: parent
        radius: Theme.radiusCard
        color: card.selected
               ? Theme.accentSoft
               : (hover.hovered ? Theme.surfaceSunken : Theme.surface)
        border.width: 1
        border.color: card.activeFocus
                      ? Theme.accent
                      : card.selected
                        ? Theme.accent
                        : (hover.hovered ? Theme.borderStrong : Theme.border)
        Behavior on color { ColorAnimation { duration: Theme.durationHover } }
        Behavior on border.color { ColorAnimation { duration: Theme.durationHover } }
    }

    // 与待办卡一致的左侧语义色条：只有高优先级才着色，保持列表安静。
    Rectangle {
        visible: card.importanceText === "高"
        width: 2
        height: 20
        x: 0
        y: (card.height - 20) / 2
        radius: 1
        color: Theme.danger
    }

    // 行点击放到底层；按钮在 body 内，位于上层，不会误触选中。
    MouseArea {
        anchors.fill: parent
        cursorShape: Qt.PointingHandCursor
        onClicked: card.rowSelected(card.index)
    }

    Column {
        id: body
        x: Theme.spacingMd
        y: Theme.spacingSm
        width: Math.max(0, card.width - Theme.spacingMd * 2)
        spacing: Theme.spacingXs

        RowLayout {
            width: parent.width
            spacing: Theme.spacingSm

            ApprovalStatusBadge {
                status: "pending_approval"
                Layout.alignment: Qt.AlignVCenter
            }

            Text {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                text: card.suggestTitle !== "" ? card.suggestTitle : "（无标题）"
                color: Theme.textMain
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSizeTask
                font.weight: Theme.fontWeightMedium
                elide: Text.ElideRight
                textFormat: Text.PlainText
            }

            Row {
                Layout.alignment: Qt.AlignVCenter
                spacing: Theme.spacingXs
                opacity: card.selected || hover.hovered ? 1 : 0
                enabled: card.selected || hover.hovered
                Behavior on opacity { NumberAnimation { duration: Theme.durationHover } }

                AppButton {
                    objectName: "approveButton"
                    text: "批准"
                    variant: "primary"
                    compact: true
                    onClicked: card.approveRequested(card.index, card.suggestTitle)
                }
                AppButton {
                    objectName: "rejectButton"
                    text: "拒绝"
                    variant: "secondary"
                    compact: true
                    onClicked: card.rejectRequested(card.index)
                }
            }
        }

        RowLayout {
            width: parent.width
            spacing: Theme.spacingSm

            AppBadge {
                visible: card.categoryText !== ""
                text: card.categoryText
                tone: "neutral"
            }
            AppBadge {
                visible: card.importanceText === "高"
                text: "高优先级"
                tone: "warning"
            }
            AppBadge {
                visible: card.identityText !== ""
                text: card.identityText
                tone: card.identityTone !== "" ? card.identityTone : "neutral"
            }
            AppBadge {
                visible: card.nameListText !== ""
                text: card.nameListText
                tone: card.nameListTone !== "" ? card.nameListTone : "neutral"
            }
            AppBadge {
                visible: card.hitSourceText !== ""
                text: card.hitSourceText
                tone: card.hitSourceTone !== "" ? card.hitSourceTone : "neutral"
            }
            AppBadge {
                visible: card.changeType === "modification"
                text: "修改"
                tone: "warning"
            }
            Text {
                text: card.dueText !== "" ? ("截止 " + card.dueText) : "无截止时间"
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSizeAux
                elide: Text.ElideRight
            }
            Item { Layout.fillWidth: true }
        }

        Text {
            id: previewText
            width: parent.width
            // 列表卡片默认 2 行；长通知点一下展开全文，避免「原文显示不全」。
            text: (card.sender ? card.sender + "：" : "") + card.content
                  + (card.content.length <= 60 ? "" : card.expanded ? "  （点击收起）" : "  …（点击展开）")
            color: Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.fontSizeAux
            lineHeight: Theme.lineHeightNormal
            wrapMode: Text.WordWrap
            maximumLineCount: card.expanded ? 0 : 2
            elide: card.expanded ? Text.ElideNone : Text.ElideRight
            textFormat: Text.PlainText
            MouseArea {
                anchors.fill: parent
                enabled: card.content.length > 60
                cursorShape: Qt.PointingHandCursor
                onClicked: function(mouse) { card.expanded = !card.expanded; mouse.accepted = true }
            }
        }

        Text {
            width: parent.width
            text: "来源：" + (card.group !== "" ? card.group : "未知群")
                 + (card.when !== "" ? "　·　" + card.when.substring(0, 16) : "")
            color: Theme.faint
            font.family: Theme.fontFamily
            font.pixelSize: Theme.fontSizeCaption
            elide: Text.ElideRight
            textFormat: Text.PlainText
        }
    }

    Accessible.role: Accessible.Button
    Accessible.name: card.suggestTitle !== "" ? card.suggestTitle : "待审批通知"
    Accessible.description: "点击查看审批详情"
    Accessible.focusable: true
}
