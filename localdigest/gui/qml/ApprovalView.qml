pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts

// 审批工作区：左侧审批队列 + 右侧详情面板。
//
// 队列只包含 result='pending_approval' 的真实数据；approved/rejected 等终态
// 目前没有历史查询接口，因此不做伪造的「已通过/已拒绝」列表。
// 搜索与类型筛选都只作用于当前待审批队列，不改变审批状态或业务规则。
Item {
    id: root

    property var bridge
    property int selectedRow: -1
    property var selectedRecord: ({})
    property string actionFeedback: ""
    property string actionTone: "success"

    readonly property bool filtersActive: (root.bridge && root.bridge.approvalSearch !== "")
                                           || (root.bridge && root.bridge.approvalCategory !== "")
                                           || (root.bridge && root.bridge.showLowRelevance)

    Timer {
        interval: 8000
        running: root.visible && root.bridge
        repeat: true
        onTriggered: if (root.bridge) root.bridge.refreshApprovals()
    }

    Timer {
        id: feedbackTimer
        interval: 2400
        onTriggered: root.actionFeedback = ""
    }

    Connections {
        target: root.bridge
        function onApprovalsChanged() { root.syncSelection() }
    }

    Component.onCompleted: Qt.callLater(root.syncSelection)

    ColumnLayout {
        anchors.fill: parent
        spacing: Theme.spacingMd

        // ------------------------------------------------ 页头
        AppPageHeader {
            title: "审批"
            description: "核对 AI 判定为通知的消息；批准后生成待办，拒绝后忽略。"

            Item {
                width: feedbackBadge.implicitWidth
                height: Theme.controlHeight
                visible: root.actionFeedback !== ""

                AppBadge {
                    id: feedbackBadge
                    anchors.centerIn: parent
                    text: root.actionFeedback
                    tone: root.actionTone
                }
            }
            AppButton {
                text: "刷新"
                variant: "secondary"
                onClicked: if (root.bridge) root.bridge.refreshApprovals()
            }
        }

        // ------------------------------------------------ 搜索 + 类型筛选
        RowLayout {
            Layout.fillWidth: true
            spacing: Theme.inlineGap

            Repeater {
                model: [
                    { key: "", label: "全部类型" },
                    { key: "homework", label: "作业" },
                    { key: "exam", label: "考试" },
                    { key: "activity", label: "活动" },
                    { key: "other", label: "其他" }
                ]
                delegate: AppButton {
                    id: categoryButton
                    required property var modelData
                    readonly property bool isSelected: root.bridge
                                                       && root.bridge.approvalCategory === modelData.key

                    text: modelData.label
                    variant: "ghost"
                    selected: categoryButton.isSelected
                    onClicked: if (root.bridge) root.bridge.applyApprovalsCategory(modelData.key)
                }
            }

            // P0-13：低相关项默认过滤；点此切换显示（仅影响展示，不改审批状态）
            // 显示 LLM 判定为「与我无关/建议忽略」的审批项（默认隐藏）。
            AppButton {
                text: root.bridge && root.bridge.showLowRelevance ? "低相关✓" : "低相关"
                variant: "ghost"
                selected: root.bridge && root.bridge.showLowRelevance
                onClicked: if (root.bridge)
                               root.bridge.setShowLowRelevance(!root.bridge.showLowRelevance)
            }
            AppButton {
                text: root.bridge && root.bridge.showFiltered ? "已过滤✓" : "已过滤"
                variant: "ghost"
                selected: root.bridge && root.bridge.showFiltered
                onClicked: if (root.bridge)
                               root.bridge.setShowFiltered(!root.bridge.showFiltered)
            }

            Item { Layout.fillWidth: true }

            AppSearchInput {
                id: searchBox
                objectName: "approvalSearchInput"
                Layout.preferredWidth: 280
                Layout.minimumWidth: 160
                Layout.maximumWidth: 280
                Layout.fillWidth: true
                placeholderText: "搜索标题 / 原文 / 摘要 / 群名 / 发送者…"
                onSearchChanged: (text) => {
                    if (root.bridge) root.bridge.applyApprovalsSearch(text)
                }
            }
        }

        // ------------------------------------------------ 队列 + 详情
        RowLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            spacing: Theme.spacingMd

            Item {
                Layout.fillWidth: true
                Layout.fillHeight: true

                ListView {
                    id: list
                    anchors.fill: parent
                    clip: true
                    spacing: Theme.spacing2xs
                    model: root.bridge ? root.bridge.approvalsModel : null
                    boundsBehavior: Flickable.StopAtBounds
                    cacheBuffer: 400

                    displaced: Transition {
                        NumberAnimation {
                            property: "y"; duration: Theme.durationTask
                            easing.type: Easing.OutCubic
                        }
                    }
                    remove: Transition {
                        NumberAnimation { property: "opacity"; to: 0; duration: Theme.durationTask }
                    }

                    delegate: ApprovalCard {
                        selected: root.selectedRow === index
                        onRowSelected: (row) => root.selectRow(row)
                        onApproveRequested: (row, title) => root.approveRow(row, title)
                        onRejectRequested: (row) => root.rejectRow(row)
                    }
                }

                AppEmptyState {
                    anchors.centerIn: parent
                    width: Math.min(360, parent.width - Theme.spacing3xl)
                    height: implicitHeight
                    visible: list.count === 0
                    icon: ""
                    title: root.filtersActive ? "没有匹配的待审批通知" : "暂无待审批的通知"
                    description: root.filtersActive
                                 ? "换个关键词或类型，或清除筛选条件。"
                                 : "后台扫描到通知后会出现在这里。"
                    actionText: root.filtersActive ? "清除筛选" : ""
                    onActionClicked: root.clearFilters()
                }
            }

            ApprovalDetailPanel {
                objectName: "approvalDetail"
                visible: root.selectedRow >= 0
                         && root.selectedRecord
                         && root.selectedRecord.messageKey !== undefined
                Layout.fillHeight: true
                Layout.preferredWidth: Math.max(300, Math.min(420, root.width * 0.46))
                row: root.selectedRow
                record: root.selectedRecord
                bridge: root.bridge
                onApproveRequested: (row, title) => root.approveRow(row, title)
                onRejectRequested: (row) => root.rejectRow(row)
            }
        }

        // ------------------------------------------------ 底部统计
        RowLayout {
            Layout.fillWidth: true
            spacing: Theme.spacingSm

            Text {
                text: root.bridge
                      ? ("当前显示 " + list.count + " 条 · 待审批总数 " + root.bridge.pendingCount)
                      : ""
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSizeAux
            }
            Item { Layout.fillWidth: true }
        }
    }

    function focusSearch() {
        searchBox.focusInput()
        searchBox.forceActiveFocus()
    }

    // ------------------------------------------------------------ 选中态
    function selectRow(row) {
        if (!root.bridge) return
        var count = root.bridge.approvalsModel.rowCount()
        if (row < 0 || row >= count) {
            clearSelection()
            return
        }
        root.selectedRow = row
        root.selectedRecord = root.bridge.approvalRecord(row)
    }

    function clearSelection() {
        root.selectedRow = -1
        root.selectedRecord = ({})
    }

    function syncSelection() {
        if (!root.bridge) {
            clearSelection()
            return
        }
        var count = root.bridge.approvalsModel.rowCount()
        if (count === 0) {
            clearSelection()
            return
        }
        var row = root.selectedRow
        if (row < 0 || row >= count) row = Math.min(Math.max(row, 0), count - 1)
        selectRow(row)
    }

    // ------------------------------------------------------------ 审批操作
    function approveRow(row, title) {
        if (!root.bridge) return
        var before = root.bridge.approvalsModel.rowCount()
        root.bridge.approve(row, title || "")
        var after = root.bridge.approvalsModel.rowCount()
        if (after < before) {
            root.actionFeedback = "已处理"
            root.actionTone = "success"
            feedbackTimer.restart()
            if (after === 0) clearSelection()
            else selectRow(Math.min(row, after - 1))
        } else {
            syncSelection()
        }
    }

    function rejectRow(row) {
        if (!root.bridge) return
        var before = root.bridge.approvalsModel.rowCount()
        root.bridge.reject(row)
        var after = root.bridge.approvalsModel.rowCount()
        if (after < before) {
            root.actionFeedback = "已拒绝"
            root.actionTone = "danger"
            feedbackTimer.restart()
            if (after === 0) clearSelection()
            else selectRow(Math.min(row, after - 1))
        } else {
            syncSelection()
        }
    }

    function clearFilters() {
        if (!root.bridge) return
        root.bridge.applyApprovalsCategory("")
        if (root.bridge.showLowRelevance)
            root.bridge.setShowLowRelevance(false)
        searchBox.text = ""
        root.bridge.applyApprovalsSearch("")
    }
}
