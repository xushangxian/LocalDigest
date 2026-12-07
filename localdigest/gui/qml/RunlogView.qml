pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import QtQuick.Dialogs

// 运行日志：时间 / 级别 / 来源 / 层级 / 正文分层显示，支持搜索、级别与
// 层级筛选、长行展开与复制。数据仍由 Bridge 增量追加，本页只做展示与筛选。
Item {
    id: root

    property var bridge
    property bool autoScroll: true

    readonly property bool filtersActive: root.bridge
                                         && (root.bridge.runlogSearch !== ""
                                             || root.bridge.runlogLevel !== ""
                                             || root.bridge.runlogLayer !== ""
                                             || root.bridge.runlogOnlyErrors)

    readonly property var layerOptions: [
        { key: "", label: "全部层级" },
        { key: "采集", label: "采集" },
        { key: "富化", label: "富化" },
        { key: "判重", label: "判重" },
        { key: "判定", label: "判定" },
        { key: "AI", label: "AI" },
        { key: "审批", label: "审批" },
        { key: "写库", label: "写库" },
        { key: "推送", label: "推送" },
        { key: "解密", label: "解密" },
        { key: "账号", label: "账号" },
        { key: "配置", label: "配置" },
        { key: "界面", label: "界面" }
    ]

    Timer {
        interval: 800
        running: root.visible && root.bridge
        repeat: true
        onTriggered: if (root.bridge) root.bridge.refreshRunlog()
    }

    Component.onCompleted: if (root.bridge) root.bridge.refreshRunlog()
    onVisibleChanged: if (visible && root.bridge) root.bridge.refreshRunlog()

    function levelColor(level) {
        if (level === "ERROR") return Theme.danger
        if (level === "WARN") return Theme.warning
        return Theme.muted
    }

    function levelBg(level) {
        if (level === "ERROR") return Theme.dangerBg
        if (level === "WARN") return Theme.warningBg
        return Theme.surface
    }

    function focusSearch() {
        searchBox.focusInput()
        searchBox.forceActiveFocus()
    }

    function clearFilters() {
        if (!root.bridge) return
        root.bridge.setRunlogOnlyErrors(false)
        root.bridge.setRunlogLevel("")
        root.bridge.setRunlogLayer("")
        searchBox.text = ""
        root.bridge.applyRunlogSearch("")
    }

    function levelFilterText() {
        if (!root.bridge) return ""
        if (root.bridge.runlogOnlyErrors) return "警告 + 错误"
        return root.bridge.runlogLevel
    }

    function copyAll() {
        if (!root.bridge) return
        var text = root.bridge.runlogText()
        if (text !== "") root.bridge.copyText(text)
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: Theme.spacingMd

        // ------------------------------------------------ 页头
        AppPageHeader {
            title: "运行日志"
            description: "后台采集 / 解密 / 推送的实时进度与报错，按级别着色显示。"

            AppCheckbox {
                text: "自动滚动"
                height: Theme.controlHeight
                checked: root.autoScroll
                onToggled: root.autoScroll = checked
            }
            AppButton {
                text: "复制全部"
                variant: "secondary"
                onClicked: root.copyAll()
            }
            AppButton {
                text: "清空显示"
                variant: "ghost"
                onClicked: if (root.bridge) root.bridge.clearRunlog()
            }
            AppCheckbox {
                text: "暂停刷新"
                height: Theme.controlHeight
                checked: root.bridge && root.bridge.runlogPaused
                onToggled: if (root.bridge) root.bridge.setRunlogPaused(checked)
            }
            AppButton {
                text: "导出日志"
                variant: "secondary"
                onClicked: exportDialog.open()
            }
            AppButton {
                text: "日志目录"
                variant: "ghost"
                onClicked: if (root.bridge) root.bridge.openLogDir()
            }
        }

        FileDialog {
            id: exportDialog
            title: "导出运行日志（当前筛选）"
            fileMode: FileDialog.SaveFile
            defaultSuffix: "log"
            nameFilters: ["日志文件 (*.log *.txt)"]
            // 不预填 currentFile：Qt 6.3+ 已废弃该属性，且要求指向真实存在的
            // 文件；预填相对文件名会在启动时产生 "Cannot set ... as a selected
            // file because it doesn't exist" 警告。defaultSuffix 仍会自动补 .log。
            onAccepted: if (root.bridge) root.bridge.exportRunlog(String(selectedFile))
        }

        // ------------------------------------------------ 筛选栏
        RowLayout {
            Layout.fillWidth: true
            spacing: Theme.inlineGap

            Repeater {
                model: [
                    { key: "", label: "全部级别" },
                    { key: "INFO", label: "信息" },
                    { key: "WARN+ERROR", label: "警告+错误" },
                    { key: "WARN", label: "警告" },
                    { key: "ERROR", label: "错误" }
                ]
                delegate: AppButton {
                    id: levelButton
                    required property var modelData
                    readonly property bool isSelected: root.bridge
                        && (modelData.key === "WARN+ERROR"
                            ? root.bridge.runlogOnlyErrors
                            : (!root.bridge.runlogOnlyErrors
                               && root.bridge.runlogLevel === modelData.key))

                    objectName: "runlogLevel_"
                                + (modelData.key === "" ? "ALL"
                                   : modelData.key === "WARN+ERROR" ? "WARN_ERROR"
                                   : modelData.key)
                    text: modelData.label
                    variant: "ghost"
                    selected: levelButton.isSelected
                    onClicked: {
                        if (!root.bridge) return
                        if (modelData.key === "WARN+ERROR") {
                            root.bridge.setRunlogLevel("")
                            root.bridge.setRunlogOnlyErrors(true)
                        } else {
                            root.bridge.setRunlogOnlyErrors(false)
                            root.bridge.setRunlogLevel(modelData.key)
                        }
                    }
                }
            }

            Item { Layout.fillWidth: true }

            AppSearchInput {
                id: searchBox
                objectName: "runlogSearchInput"
                Layout.preferredWidth: 280
                Layout.minimumWidth: 150
                Layout.maximumWidth: 300
                Layout.fillWidth: true
                placeholderText: "搜索日志内容…"
                onSearchChanged: (text) => {
                    if (root.bridge) root.bridge.applyRunlogSearch(text)
                }
            }

            AppSelect {
                id: layerSelect
                objectName: "runlogLayerSelect"
                Layout.preferredWidth: 140
                Layout.minimumWidth: 110
                model: root.layerOptions
                currentKey: root.bridge ? root.bridge.runlogLayer : ""
                onSelected: (key, label) => {
                    if (root.bridge) root.bridge.setRunlogLayer(key)
                }
            }
        }

        // ------------------------------------------------ 日志列表
        Rectangle {
            Layout.fillWidth: true
            Layout.fillHeight: true
            radius: Theme.radiusCard
            color: Theme.surface
            border.width: 1
            border.color: Theme.border
            clip: true

            ListView {
                id: logList
                objectName: "runlogList"
                anchors.fill: parent
                anchors.margins: 2
                clip: true
                model: root.bridge ? root.bridge.runlogModel : null
                boundsBehavior: Flickable.StopAtBounds
                spacing: 0
                reuseItems: true
                cacheBuffer: 600

                onCountChanged: if (root.autoScroll && count > 0) positionViewAtEnd()
                onHeightChanged: if (root.autoScroll && count > 0) positionViewAtEnd()

                delegate: Rectangle {
                    id: logRow
                    required property int index
                    required property string level
                    required property string time
                    required property string source
                    required property string stage
                    required property string message
                    required property string line

                    property bool expanded: false

                    width: ListView.view.width
                    height: contentRow.implicitHeight + 8
                    color: activeFocus ? Theme.accentSoft
                                       : (hoverHandler.hovered ? Theme.surfaceHover : "transparent")
                    border.width: activeFocus ? 1 : 0
                    border.color: Theme.accent
                    activeFocusOnTab: true

                    onLineChanged: expanded = false

                    Accessible.role: Accessible.Button
                    Accessible.name: logRow.message
                    Accessible.description: logRow.expanded ? "收起日志" : "展开日志"
                    Accessible.focusable: true

                    Keys.onSpacePressed: expanded = !expanded
                    Keys.onReturnPressed: expanded = !expanded
                    Keys.onEnterPressed: expanded = !expanded

                    HoverHandler { id: hoverHandler }
                    Behavior on color { ColorAnimation { duration: Theme.durationHover } }

                    // 级别色条：不抢正文的注意力，但能快速扫出错误行。
                    Rectangle {
                        width: 2
                        height: parent.height
                        color: logRow.level === "ERROR" ? Theme.danger
                             : logRow.level === "WARN" ? Theme.warning
                             : "transparent"
                    }

                    MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: logRow.expanded = !logRow.expanded
                    }

                    RowLayout {
                        id: contentRow
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.leftMargin: Theme.spacingMd
                        anchors.rightMargin: Theme.spacingSm
                        anchors.verticalCenter: parent.verticalCenter
                        spacing: Theme.spacingSm

                        Text {
                            Layout.preferredWidth: 54
                            text: logRow.time !== "" ? logRow.time : "—"
                            color: Theme.faint
                            font.family: Theme.fontFamilyMono
                            font.pixelSize: Theme.fontSizeCaption
                            elide: Text.ElideRight
                            verticalAlignment: Text.AlignTop
                        }

                        Rectangle {
                            Layout.preferredWidth: 50
                            Layout.preferredHeight: 18
                            radius: Theme.radiusSmall
                            color: root.levelBg(logRow.level)
                            visible: logRow.level !== ""

                            Text {
                                anchors.centerIn: parent
                                text: logRow.level
                                color: root.levelColor(logRow.level)
                                font.family: Theme.fontFamilyMono
                                font.pixelSize: 10
                                font.weight: Theme.fontWeightMedium
                            }
                        }

                        Rectangle {
                            Layout.preferredWidth: sourceLabel.implicitWidth + 12
                            Layout.preferredHeight: 18
                            radius: Theme.radiusSmall
                            color: Theme.accentSoft

                            Text {
                                id: sourceLabel
                                anchors.centerIn: parent
                                text: logRow.source
                                color: Theme.accent
                                font.family: Theme.fontFamily
                                font.pixelSize: 10
                                font.weight: Theme.fontWeightMedium
                            }
                        }

                        Rectangle {
                            Layout.preferredWidth: layerLabel.implicitWidth + 12
                            Layout.preferredHeight: 18
                            radius: Theme.radiusSmall
                            color: Theme.surfaceHover
                            visible: logRow.stage !== "" && logRow.stage !== "通用"

                            Text {
                                id: layerLabel
                                anchors.centerIn: parent
                                text: logRow.stage
                                color: Theme.muted
                                font.family: Theme.fontFamily
                                font.pixelSize: 10
                                font.weight: Theme.fontWeightMedium
                            }
                        }

                        Text {
                            id: messageText
                            Layout.fillWidth: true
                            text: logRow.message
                            color: logRow.level === "ERROR" ? Theme.danger
                                 : logRow.level === "WARN" ? Theme.warning
                                 : Theme.textMain
                            font.family: Theme.fontFamilyMono
                            font.pixelSize: Theme.fontSizeSmall
                            lineHeight: Theme.lineHeightNormal
                            wrapMode: Text.Wrap
                            maximumLineCount: logRow.expanded ? 1000 : 2
                            elide: logRow.expanded ? Text.ElideNone : Text.ElideRight
                            textFormat: Text.PlainText
                        }

                        AppIconButton {
                            visible: logRow.expanded || messageText.lineCount > 2
                                     || logRow.message.length > 110
                            iconName: logRow.expanded ? "chevron-down" : "chevron-right"
                            tooltip: logRow.expanded ? "收起" : "展开"
                            buttonSize: 22
                            iconSize: 14
                            opacity: logRow.expanded || hoverHandler.hovered ? 1 : 0.5
                            onClicked: logRow.expanded = !logRow.expanded
                        }

                        AppIconButton {
                            iconName: "copy"
                            tooltip: "复制这一行"
                            buttonSize: 22
                            iconSize: 14
                            opacity: hoverHandler.hovered ? 1 : 0.55
                            onClicked: if (root.bridge) root.bridge.copyText(logRow.line)
                        }
                    }

                    Rectangle {
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.bottom: parent.bottom
                        height: 1
                        color: Theme.border
                        opacity: 0.6
                    }
                }
            }

            AppEmptyState {
                anchors.centerIn: parent
                width: Math.min(360, parent.width - Theme.spacing3xl)
                height: implicitHeight
                visible: logList.count === 0
                icon: ""
                title: root.filtersActive ? "没有匹配的日志" : "暂无运行日志"
                description: root.filtersActive
                             ? "换个关键词或级别，或清除筛选条件。"
                             : "后台开始采集后，这里会实时显示进度。"
                actionText: root.filtersActive ? "清除筛选" : ""
                onActionClicked: root.clearFilters()
            }
        }

        // ------------------------------------------------ 底部统计
        RowLayout {
            Layout.fillWidth: true
            spacing: Theme.spacingSm

            Text {
                text: root.bridge
                      ? ("显示 " + logList.count + " 条"
                         + (root.levelFilterText() !== ""
                            ? " · 级别 " + root.levelFilterText() : "")
                         + (root.bridge.runlogLayer !== ""
                            ? " · 层级 " + root.bridge.runlogLayer : "")
                         + (root.bridge.runlogSearch !== ""
                            ? " · 搜索“" + root.bridge.runlogSearch + "”" : ""))
                      : ""
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSizeAux
                elide: Text.ElideRight
                Layout.fillWidth: true
            }
            Text {
                text: "点击日志展开 / 收起"
                color: Theme.faint
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSizeCaption
            }
        }
    }
}
