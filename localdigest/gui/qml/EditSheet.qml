pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import QtQuick.Window

// 新建 / 编辑任务弹层。
// 字段沿用现有数据结构：名称、类型、重要度、截止时间、描述、状态。
// 新建时状态固定为「进行中」；编辑时可切换完成状态（复用 setTodoDone）。
Item {
    id: sheet

    property var bridge
    property int row: -1
    property bool opened: false
    property bool creating: false
    property string catKey: "other"
    property string impKey: "mid"
    property string initialDue: ""
    property bool statusDone: false
    property bool initialStatusDone: false
    // P2-E：编辑/详情弹窗中的来源消息（含改期消息），打开时从 bridge 读取。
    property var sources: []
    signal closed()

    anchors.fill: parent
    z: 100

    AppDialog {
        id: dialog
        objectName: "editDialog"
        anchors.fill: parent
        opened: sheet.opened
        title: sheet.creating ? "新建任务" : "编辑任务"
        message: "带 * 的字段为必填项。"
        confirmText: "保存"
        cancelText: "取消"
        closeOnConfirm: false
        closeOnCancel: false
        maxBodyHeight: 300
        onConfirmed: sheet.save()
        onCanceled: sheet.close()

        Text {
            text: "任务名称 *"
            color: Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.fontSizeAux
        }
        AppInput {
            id: titleField
            objectName: "editTitle"
            Layout.fillWidth: true
            placeholderText: "例如：提交实验报告"
            onAccepted: sheet.save()
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: Theme.fieldGap

            ColumnLayout {
                Layout.fillWidth: true
                spacing: Theme.spacingXs

                Text {
                    text: "任务类型"
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeAux
                }
                AppSelect {
                    id: catSelect
                    Layout.fillWidth: true
                    model: sheet.bridge ? sheet.bridge.todoCategories() : []
                    onSelected: (key, label) => sheet.catKey = key
                }
            }

            ColumnLayout {
                Layout.fillWidth: true
                spacing: Theme.spacingXs

                Text {
                    text: "重要度"
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeAux
                }
                AppSelect {
                    id: impSelect
                    Layout.fillWidth: true
                    model: sheet.bridge ? sheet.bridge.todoImportances() : []
                    onSelected: (key, label) => sheet.impKey = key
                }
            }
        }

        Text {
            text: "截止时间"
            color: Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.fontSizeAux
        }
        DateTimeField {
            id: dueField
            objectName: "editDue"
            Layout.fillWidth: true
            popupAbove: true
            placeholderText: "YYYY-MM-DD HH:mm，留空表示无截止"
        }

        Text {
            text: "描述 / 要点"
            color: Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.fontSizeAux
        }
        AppTextArea {
            id: noteField
            objectName: "editNote"
            Layout.fillWidth: true
            minHeight: 84
            maxHeight: 120
            placeholderText: "补充说明、AI 摘要或需要记住的要点…"
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: Theme.fieldGap

            Text {
                text: "状态"
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSizeAux
            }

            AppCheckbox {
                visible: !sheet.creating
                text: "已完成"
                checked: sheet.statusDone
                onToggled: sheet.statusDone = checked
            }
            Text {
                visible: sheet.creating
                text: "新任务默认为「进行中」"
                color: Theme.faint
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSizeAux
            }
            Item { Layout.fillWidth: true }
        }

        Text {
            id: errorText
            visible: text.length > 0
            Layout.fillWidth: true
            text: ""
            color: Theme.danger
            font.family: Theme.fontFamily
            font.pixelSize: Theme.fontSizeAux
            wrapMode: Text.WordWrap
        }

        // P2-E：来源消息（原始 + 改期）。只列前 5 条，且区域限高可滚动；
        // 长原文不再把保存/取消按钮顶出屏幕。
        ColumnLayout {
            visible: sheet.sources.length > 0
            Layout.fillWidth: true
            spacing: Theme.spacingXs

            Text {
                Layout.fillWidth: true
                text: "来源消息（" + sheet.sources.length + " 条）"
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSizeAux
            }

            Flickable {
                id: sourcesScroll
                Layout.fillWidth: true
                Layout.preferredHeight: Math.min(sourcesContent.implicitHeight, 132)
                clip: true
                contentWidth: width
                contentHeight: sourcesContent.implicitHeight
                boundsBehavior: Flickable.StopAtBounds

                ColumnLayout {
                    id: sourcesContent
                    width: sourcesScroll.width
                    spacing: Theme.spacingXs

                    Repeater {
                        model: sheet.sources.slice(0, 5)
                        delegate: Column {
                            required property var modelData
                            Layout.fillWidth: true
                            spacing: 0

                            Text {
                                width: parent.width
                                text: (modelData.roleText || "来源消息")
                                      + (modelData.source_group ? " · " + modelData.source_group : "")
                                      + (modelData.source_sender ? " · " + modelData.source_sender : "")
                                color: Theme.faint
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.fontSizeAux
                                elide: Text.ElideRight
                            }
                            LinkText {
                                visible: !!modelData.source_text
                                width: parent.width
                                text: modelData.source_text || ""
                                color: Theme.faint
                                fontPixelSize: Theme.fontSizeAux
                                maximumLineCount: 2
                                elide: Text.ElideRight
                                onLinkActivated: (url) => { if (sheet.bridge) sheet.bridge.openUrl(url) }
                                onLinkCopied: (url) => { if (sheet.bridge) sheet.bridge.copyText(url) }
                            }
                        }
                    }

                    Text {
                        visible: sheet.sources.length > 5
                        Layout.fillWidth: true
                        text: "另有 " + (sheet.sources.length - 5) + " 条，可在待办详情中展开查看"
                        color: Theme.faint
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeAux
                    }
                }
            }
        }
    }

    function open(todoRow) {
        if (!bridge) return
        var rec = bridge.todoRecord(todoRow)
        if (!rec || !rec.todoId) return
        creating = false
        row = todoRow
        catKey = rec.category || "other"
        impKey = rec.importance || "mid"
        initialDue = rec.dueText || ""
        statusDone = !!rec.done
        initialStatusDone = statusDone
        titleField.text = rec.title || ""
        noteField.text = rec.note || ""
        dueField.text = initialDue
        catSelect.currentKey = catKey
        impSelect.currentKey = impKey
        errorText.text = ""
        sources = bridge.todoSources(todoRow) || []
        _show()
    }

    function openNew() {
        if (!bridge) return
        creating = true
        row = -1
        catKey = "other"
        impKey = "mid"
        initialDue = ""
        statusDone = false
        initialStatusDone = false
        titleField.text = ""
        noteField.text = ""
        dueField.text = ""
        catSelect.currentKey = catKey
        impSelect.currentKey = impKey
        errorText.text = ""
        sources = []
        _show()
    }

    function _show() {
        var win = Window.activeWindow
        dialog.previousFocusItem = win ? win.activeFocusItem : null
        opened = true
        Qt.callLater(function () { titleField.focusInput() })
    }

    function close() {
        opened = false
        creating = false
        row = -1
        sources = []
        errorText.text = ""
        if (dialog.previousFocusItem
                && typeof dialog.previousFocusItem.forceActiveFocus === "function") {
            dialog.previousFocusItem.forceActiveFocus()
        }
        dialog.previousFocusItem = null
        closed()
    }

    function save() {
        if (!bridge) return
        var title = titleField.text.trim()
        if (title === "") {
            errorText.text = "任务名称不能为空"
            titleField.forceActiveFocus()
            return
        }

        if (creating) {
            if (!bridge.createTodoDetailed(title, noteField.text, catKey, impKey,
                                           dueField.text)) return
            close()
            return
        }

        if (row < 0) return
        if (!bridge.editTodo(row, title, noteField.text, catKey, impKey)) return

        if (dueField.text.trim() !== initialDue.trim()) {
            if (!bridge.setTodoDueText(row, dueField.text)) return
        }
        if (statusDone !== initialStatusDone) {
            bridge.setTodoDone(row, statusDone)
        }
        close()
    }
}
