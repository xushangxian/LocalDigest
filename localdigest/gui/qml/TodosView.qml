pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts

// 待办页：搜索/筛选 + 任务列表 + 新建/编辑/删除/置顶/改截止。
// 数据与操作全部经 Bridge；列表行使用 LocalDigest 2.0 的 TaskItem。
Item {
    id: root

    property var bridge
    signal openMonitorSettings()
    property string pendingSearch: ""
    property int pendingDeleteRow: -1
    property string pendingDeleteTitle: ""
    property int pendingDueRow: -1

    ColumnLayout {
        anchors.fill: parent
        spacing: Theme.spacingMd

        // ------------------------------------------------ 页头
        AppPageHeader {
            title: "待办"
            description: "管理你的任务与重要事项。"

            AppButton {
                text: "刷新"
                variant: "secondary"
                onClicked: if (root.bridge) root.bridge.refreshTodos()
            }
            AppButton {
                text: "新建任务"
                variant: "primary"
                textColor: Theme.accentText
                onClicked: sheet.openNew()
            }
        }

        // ------------------------------------------------ 统一操作栏
        RowLayout {
            Layout.fillWidth: true
            spacing: Theme.inlineGap

            Repeater {
                // 今天/本周/逾期由 store.get_todos 原生支持，这里暴露出来。
                model: [
                    { key: "today", label: "今天" },
                    { key: "week", label: "本周" },
                    { key: "overdue", label: "逾期" },
                    { key: "active", label: "未完成" },
                    { key: "all", label: "全部" },
                    { key: "done", label: "已完成" }
                ]
                delegate: AppButton {
                    id: filterButton
                    required property var modelData
                    readonly property bool isSelected: root.bridge
                                                       && root.bridge.todoView === modelData.key

                    text: modelData.label
                    variant: "ghost"
                    selected: filterButton.isSelected
                    onClicked: {
                        if (!root.bridge) return
                        root.bridge.applyTodosFilter(modelData.key, root.pendingSearch)
                    }
                }
            }

            Item { Layout.fillWidth: true }

            AppSearchInput {
                id: searchBox
                objectName: "todosSearchInput"
                Layout.preferredWidth: 280
                Layout.minimumWidth: 160
                Layout.maximumWidth: 280
                Layout.fillWidth: true
                placeholderText: "搜索标题、摘要、原文或来源…"
                onTextChanged: root.pendingSearch = text
                onSearchChanged: (text) => {
                    if (root.bridge) root.bridge.applyTodosFilter(root.bridge.todoView, text)
                }
            }
        }

        // ------------------------------------------------ 列表
        Item {
            Layout.fillWidth: true
            Layout.fillHeight: true

            ListView {
                id: list
                anchors.fill: parent
                clip: true
                // 卡片紧凑排列：2px 细间距；分组标题由 section.delegate 绘制。
                spacing: Theme.spacing2xs
                model: root.bridge ? root.bridge.todosModel : null
                boundsBehavior: Flickable.StopAtBounds
                // TaskItem 内含更多菜单 Popup；关闭复用，避免菜单状态串行。
                reuseItems: false
                cacheBuffer: 400

                // 按展示分组（逾期/今天/本周/以后/无日期/已完成）聚拢，
                // 标题后跟一条延伸横线——原稿里那种「简单线条分割」。
                section.property: "groupLabel"
                section.criteria: ViewSection.FullString
                // 只内联绘制分组标题，不 sticky 置顶：随列表内容一起滚动。
                section.labelPositioning: ViewSection.InlineLabels
                section.delegate: Item {
                    id: sectionRoot
                    width: list.width
                    height: 28
                    // Bound 模式下须把 ListView 注入的 section 声明为必需属性。
                    required property string section
                    Text {
                        id: sectionLabel
                        // 分组标题带数量，如「今天 3」；list.count 触发重算。
                        text: {
                            var tick = list.count
                            var n = root.bridge ? root.bridge.todoGroupCount(sectionRoot.section) : 0
                            return sectionRoot.section + "  " + n
                        }
                        anchors.left: parent.left
                        anchors.verticalCenter: parent.verticalCenter
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeSmall
                        font.weight: Theme.fontWeightMedium
                    }
                    // 标题后的延伸横线——简约的关键线条元素。
                    Rectangle {
                        anchors.left: sectionLabel.right
                        anchors.leftMargin: Theme.spacingSm
                        anchors.right: parent.right
                        anchors.verticalCenter: parent.verticalCenter
                        height: 1
                        color: Theme.border
                    }
                }

                displaced: Transition {
                    NumberAnimation {
                        property: "y"; duration: Theme.durationTask
                        easing.type: Easing.OutCubic
                    }
                }
                remove: Transition {
                    NumberAnimation { property: "opacity"; to: 0; duration: Theme.durationTask }
                }

                delegate: TaskItem {
                    animate: list.count <= 80
                    // 待办页 index 即 todo 列表行号，可查多对多来源；日历页语义不同不传。
                    bridge: root.bridge
                    onDoneToggled: (row, done) => {
                        if (root.bridge) root.bridge.setTodoDone(row, done)
                    }
                    onDetailToggled: (row) => {
                        if (root.bridge) root.bridge.toggleTodoDetail(row)
                    }
                    onPinToggled: (row) => {
                        if (root.bridge) root.bridge.toggleTodoPinned(row)
                    }
                    onEditRequested: (row) => { sheet.open(row) }
                    onDeleteRequested: (row) => { root.askDelete(row) }
                    onCopyRequested: (row) => { root.copyTask(row) }
                    onDuplicateRequested: (row) => { root.duplicateTask(row) }
                    onDueRequested: (row) => { root.openDue(row) }
                }
            }

            // 三种空状态：无任务 / 搜索无结果 / 已完成为空。
            AppEmptyState {
                id: emptyState
                anchors.centerIn: parent
                width: Math.min(360, parent.width - Theme.spacing3xl)
                height: implicitHeight
                visible: list.count === 0
                icon: ""
                title: root.emptyTitle()
                description: root.emptyDescription()
                actionText: root.emptyActionText()
                onActionClicked: root.handleEmptyAction()
            }
        }

        // ------------------------------------------------ 底部统计
        RowLayout {
            Layout.fillWidth: true
            spacing: Theme.spacingSm

            Text {
                text: root.bridge ? ("共 " + root.bridge.todoCount + " 项任务") : ""
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSizeAux
            }
            Item { Layout.fillWidth: true }

            AppBadge {
                visible: root.bridge && root.bridge.pendingCount > 0
                text: root.bridge ? ("待审批 " + root.bridge.pendingCount) : ""
                tone: "danger"
            }
        }
    }

    EditSheet {
        id: sheet
        bridge: root.bridge
    }

    // 删除必须二次确认。
    AppDialog {
        id: deleteDialog
        objectName: "deleteDialog"
        title: "删除任务"
        message: "确定删除「" + root.pendingDeleteTitle + "」吗？\n"
                 + "删除后 AI 不会再识别这条内容。"
        confirmText: "删除"
        cancelText: "取消"
        danger: true
        onConfirmed: {
            if (root.bridge && root.pendingDeleteRow >= 0)
                root.bridge.deleteTodo(root.pendingDeleteRow)
            root.pendingDeleteRow = -1
            root.pendingDeleteTitle = ""
        }
        onCanceled: {
            root.pendingDeleteRow = -1
            root.pendingDeleteTitle = ""
        }
    }

    // 更多菜单 → 修改截止时间。
    AppDialog {
        id: dueDialog
        objectName: "dueDialog"
        title: "修改截止时间"
        message: "留空表示清除截止时间。"
        confirmText: "保存"
        cancelText: "取消"
        closeOnConfirm: false
        onConfirmed: {
            if (!root.bridge || root.pendingDueRow < 0) return
            if (root.bridge.setTodoDueText(root.pendingDueRow, dueField.text)) {
                root.pendingDueRow = -1
                dueDialog.close()
            }
        }
        onCanceled: root.pendingDueRow = -1

        DateTimeField {
            id: dueField
            objectName: "taskDueField"
            Layout.fillWidth: true
            popupAbove: true
            placeholderText: "YYYY-MM-DD HH:mm"
        }
    }

    // ------------------------------------------------------------ 快捷键入口
    function openNewTask() {
        sheet.openNew()
    }

    function focusSearch() {
        searchBox.focusInput()
        searchBox.forceActiveFocus()
    }

    // ------------------------------------------------------------ 空状态文案
    function emptyKind() {
        if (!root.bridge) return "loading"
        if (root.bridge.monitorScopeEmpty) return "scope"
        if (root.bridge.todoSearch !== "") return "search"
        if (root.bridge.todoView === "done") return "done"
        if (root.bridge.todoView === "active") return "active"
        return "none"
    }

    function emptyTitle() {
        switch (emptyKind()) {
        case "scope": return "还没有选择要监听的会话"
        case "search": return "没有找到匹配的任务"
        case "done": return "还没有已完成的任务"
        case "active": return "篓子还空着，等消息游进来～"
        case "loading": return "小鱼正在捞消息…"
        default: return "篓子还空着，等消息游进来～"
        }
    }

    function emptyDescription() {
        switch (emptyKind()) {
        case "scope": return "勾选会话并保存后，才会开始抽取待办。"
        case "search": return "换个关键词，或清除搜索条件。"
        case "done": return "完成任务后会出现在这里。"
        case "active": return "新建一个任务，或切到「全部」查看历史。"
        case "loading": return ""
        default: return "点击右上角「新建任务」开始。"
        }
    }

    function emptyActionText() {
        switch (emptyKind()) {
        case "scope": return "去勾选会话"
        case "search": return "清除搜索"
        case "done": return "查看进行中"
        case "active": return "新建任务"
        case "loading": return ""
        default: return "新建任务"
        }
    }

    function handleEmptyAction() {
        if (!root.bridge) return
        var kind = emptyKind()
        if (kind === "scope") {
            root.openMonitorSettings()
        } else if (kind === "search") {
            searchBox.text = ""
            root.pendingSearch = ""
            root.bridge.applyTodosFilter(root.bridge.todoView, "")
        } else if (kind === "done") {
            root.bridge.applyTodosFilter("active", root.pendingSearch)
        } else {
            sheet.openNew()
        }
    }

    // ------------------------------------------------------------ 更多菜单动作
    function askDelete(row) {
        if (!root.bridge) return
        var rec = root.bridge.todoRecord(row)
        if (!rec || !rec.todoId) return
        root.pendingDeleteRow = row
        root.pendingDeleteTitle = rec.title || "未命名任务"
        deleteDialog.open()
    }

    function copyTask(row) {
        if (!root.bridge) return
        var rec = root.bridge.todoRecord(row)
        if (!rec || !rec.todoId) return
        var lines = [rec.title || "未命名任务"]
        if (rec.note) lines.push("要点：" + rec.note)
        if (rec.dueText) lines.push("截止：" + rec.dueText)
        if (rec.sourceGroup) lines.push("来源：" + rec.sourceGroup)
        if (rec.sourceText) lines.push("原文：" + rec.sourceText)
        root.bridge.copyText(lines.join("\n"))
    }

    function duplicateTask(row) {
        if (!root.bridge) return
        var rec = root.bridge.todoRecord(row)
        if (!rec || !rec.todoId) return
        root.bridge.createTodoDetailed(
            (rec.title || "未命名任务") + "（副本）",
            rec.note || "",
            rec.category || "other",
            rec.importance || "mid",
            rec.dueText || "")
    }

    function openDue(row) {
        if (!root.bridge) return
        var rec = root.bridge.todoRecord(row)
        if (!rec || !rec.todoId) return
        root.pendingDueRow = row
        dueField.text = rec.dueText || ""
        dueDialog.open()
        Qt.callLater(function () { dueField.forceActiveFocus() })
    }
}
