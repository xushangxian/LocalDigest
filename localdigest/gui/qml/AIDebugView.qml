pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// AI 调试工作台：模型配置条 + 通知分析 / 对话双栏 + 可折叠提示词编辑器。
//
// 模型调用、Endpoint、请求参数全部沿用 Backend → facade 的既有实现；
// 本页只重排布局与视觉，不自行拼接请求，也不改提示词生效规则。
Item {
    id: root
    objectName: "aiDebugView"

    property var bridge

    // 通知表单
    property string groupName: ""
    property string senderName: ""
    property string whenText: ""
    property string contentText: ""
    property string resultText: ""
    property string analyzeStatus: ""
    property bool analyzeBusy: false
    property bool analyzeError: false

    // 附件阅读（拖放 / 选择）
    property string attachmentPath: ""
    property string attachmentName: ""
    property bool attachmentBusy: false
    property bool attachmentHot: false

    // 提示词
    property string promptText: ""
    property string promptStatus: ""
    property bool promptExpanded: false

    // 对话
    property string chatInput: ""
    property var messages: []

    // 连接检测
    property string connectionState: ""      // "" | testing | ok | fail
    property string connectionMessage: ""

    readonly property bool busy: root.bridge ? root.bridge.aiBusy : false
    readonly property bool chatPending: {
        if (root.messages.length === 0) return false
        var last = root.messages[root.messages.length - 1]
        return last && last.who === "ai" && last.pending === true
    }

    function pad(n) { return n < 10 ? "0" + n : "" + n }

    function nowWhen() {
        var d = new Date()
        var week = "一二三四五六日"[d.getDay() === 0 ? 6 : d.getDay() - 1]
        return d.getFullYear() + "-" + root.pad(d.getMonth() + 1) + "-" + root.pad(d.getDate())
             + " " + root.pad(d.getHours()) + ":" + root.pad(d.getMinutes()) + " 周" + week
    }

    function appendMessage(who, text, pending, error) {
        var list = root.messages.slice()
        list.push({ who: who, text: text, pending: pending === true, error: error === true })
        root.messages = list
    }

    function finishLastBubble(text) {
        if (root.messages.length === 0) return
        var failed = String(text).indexOf("（调用失败：") === 0
        var list = root.messages.slice()
        var last = list[list.length - 1]
        if (last.who !== "ai") return
        list[list.length - 1] = {
            who: failed ? "error" : "ai",
            text: text,
            pending: false,
            error: failed
        }
        root.messages = list
    }

    function connectionTone() {
        if (root.connectionState === "ok") return "success"
        if (root.connectionState === "fail") return "danger"
        if (root.connectionState === "testing") return "warning"
        return "neutral"
    }

    function connectionText() {
        if (root.connectionState === "testing") return "检测中…"
        if (root.connectionState === "ok") return "连接正常"
        if (root.connectionState === "fail") {
            var msg = String(root.connectionMessage || "连接失败")
            return msg.length > 22 ? (msg.slice(0, 22) + "…") : msg
        }
        return "未检测"
    }

    function clearChat() {
        root.messages = []
    }

    // 拖入或选中的附件 → 后台抽取原文（不调 LLM），结果追加到通知框。
    function readAttachment(source) {
        if (!root.bridge || !source) return
        root.attachmentPath = String(source)
        root.attachmentBusy = true
        root.analyzeError = false
        root.bridge.readAttachment(root.attachmentPath, false)
    }

    // 展开提示词后内容会向下长；自动滚到底部，避免编辑器藏在视口外。
    function togglePrompt() {
        root.promptExpanded = !root.promptExpanded
        if (root.promptExpanded) promptScrollTimer.restart()
    }

    Timer {
        id: promptScrollTimer
        interval: Theme.durationSlow + 40
        onTriggered: bodyScroll.contentY = Math.max(
            0, bodyScroll.contentHeight - bodyScroll.height)
    }

    function sendChat() {
        if (!root.bridge) return
        var text = root.chatInput.trim()
        if (text === "" || root.bridge.aiBusy) return
        root.chatInput = ""
        root.appendMessage("user", text, false, false)
        root.appendMessage("ai", "", true, false)
        root.bridge.chat(text)
    }

    Component.onCompleted: if (root.bridge) {
        root.bridge.refreshAi()
        if (root.whenText === "") root.whenText = root.nowWhen()
        if (root.promptText === "") root.promptText = root.bridge.aiPrompt()
    }
    onVisibleChanged: if (visible && root.bridge) {
        root.bridge.refreshAi()
        if (root.promptText === "") root.promptText = root.bridge.aiPrompt()
    }

    Connections {
        target: root.bridge
        function onAiAnalyzeFinished(text) {
            root.analyzeBusy = false
            root.analyzeError = false
            root.resultText = text
            var n = root.bridge ? root.bridge.analysisCount() : 0
            root.analyzeStatus = n > 0 ? ("分析完成，拆分出 " + n + " 条")
                                       : "分析完成（非通知，无需送审）"
        }
        function onAiAnalyzeFailed(msg) {
            root.analyzeBusy = false
            root.analyzeError = true
            root.analyzeStatus = msg
        }
        function onAttachmentReady(name, text) {
            root.attachmentBusy = false
            root.attachmentName = name
            if (text !== "") {
                root.contentText = root.contentText === "" ? text
                                                           : root.contentText + "\n\n" + text
            }
            root.analyzeError = false
            root.analyzeStatus = "已读取附件「" + name + "」（" + text.length + " 字），已追加到通知原文"
        }
        function onAttachmentFailed(msg) {
            root.attachmentBusy = false
            root.analyzeError = true
            root.analyzeStatus = "附件读取失败：" + msg
        }
        function onAiChatFinished(text) { root.finishLastBubble(text) }
        function onAiModelChanged() {
            if (root.promptText === "" && root.bridge) root.promptText = root.bridge.aiPrompt()
        }
        function onLlmTestFinished(ok, msg) {
            root.connectionState = ok ? "ok" : "fail"
            root.connectionMessage = msg
        }
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: Theme.spacingMd

        // ------------------------------------------------ 页头
        AppPageHeader {
            title: "AI 调试"
            description: "分析通知原文、与模型对话、调试提示词；模型调用沿用现有配置。"

            AppBadge {
                text: root.bridge ? root.bridge.aiModelBadge : ""
                tone: "accent"
                Layout.alignment: Qt.AlignVCenter
            }
        }

        // ------------------------------------------------ 模型配置条
        // 两行布局：上行模型身份/API 状态，下行 token 累计（始终可见）。
        // 窄窗口下模型名、badge、连接状态都用省略号收敛，不再互相覆盖。
        Rectangle {
            id: modelBar
            objectName: "aiModelBar"
            Layout.fillWidth: true
            Layout.preferredHeight: 82
            radius: Theme.radiusCard
            color: Theme.surface
            border.width: 1
            border.color: Theme.border

            ColumnLayout {
                anchors.fill: parent
                anchors.leftMargin: Theme.cardPadding
                anchors.rightMargin: Theme.cardPadding
                anchors.topMargin: 7
                anchors.bottomMargin: 7
                spacing: 4

                // 上行：模型身份 + 连接状态
                RowLayout {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    spacing: Theme.spacingMd

                    Rectangle {
                        Layout.preferredWidth: 28
                        Layout.preferredHeight: 28
                        radius: Theme.radiusControl
                        color: Theme.accentSoft

                        AppIcon {
                            anchors.centerIn: parent
                            name: "ai"
                            color: Theme.accent
                        }
                    }

                    ColumnLayout {
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        spacing: 1

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: Theme.spacingSm

                            Text {
                                Layout.fillWidth: true
                                Layout.minimumWidth: 0
                                text: root.bridge ? root.bridge.aiModelName : ""
                                color: Theme.textMain
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.fontSizeBody
                                font.weight: Theme.fontWeightSemibold
                                elide: Text.ElideRight
                            }
                            AppBadge {
                                visible: text !== ""
                                text: root.bridge ? root.bridge.aiModelBadge : ""
                                tone: "neutral"
                                maxTextWidth: 128
                            }
                        }

                        Text {
                            Layout.fillWidth: true
                            Layout.minimumWidth: 0
                            text: root.bridge ? ("Endpoint · " + root.bridge.aiEndpoint) : ""
                            color: Theme.faint
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.fontSizeAux
                            elide: Text.ElideMiddle
                        }
                    }

                    Rectangle {
                        Layout.preferredWidth: 1
                        Layout.preferredHeight: 28
                        color: Theme.border
                    }

                    ColumnLayout {
                        Layout.preferredWidth: 116
                        spacing: 1

                        Text {
                            text: "API 状态"
                            color: Theme.faint
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.fontSizeCaption
                        }
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 6

                            Rectangle {
                                Layout.preferredWidth: 7
                                Layout.preferredHeight: 7
                                radius: 4
                                color: root.connectionState === "ok" ? Theme.success
                                     : root.connectionState === "fail" ? Theme.danger
                                     : root.connectionState === "testing" ? Theme.warning
                                     : Theme.subtle
                            }
                            AppBadge {
                                text: root.connectionText()
                                tone: root.connectionTone()
                                maxTextWidth: 84
                            }
                        }
                    }

                    AppButton {
                        objectName: "testConnectionButton"
                        text: root.connectionState === "testing" ? "检测中…" : "检测连接"
                        variant: "secondary"
                        enabled: root.connectionState !== "testing"
                        onClicked: {
                            if (!root.bridge) return
                            root.connectionState = "testing"
                            root.connectionMessage = ""
                            root.bridge.testCurrentAiConnection()
                        }
                    }
                }

                // 下行：token 消耗（按层拆分，含后台扫描；始终显示）
                RowLayout {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 16
                    spacing: Theme.spacingSm

                    Text {
                        text: "TOKEN"
                        color: Theme.accent
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeCaption
                        font.weight: Theme.fontWeightSemibold
                    }
                    Text {
                        objectName: "aiUsageLedgerText"
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        text: root.bridge ? root.bridge.aiUsageLedgerText : ""
                        color: Theme.textMain
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeCaption
                        elide: Text.ElideRight
                        HoverHandler { id: usageHover }
                        ToolTip.text: "本地模型与网络 API 的进程累计消耗（含后台扫描）"
                        ToolTip.visible: usageHover.hovered && text !== ""
                    }
                    Text {
                        objectName: "aiUsageText"
                        Layout.maximumWidth: 220
                        text: root.bridge ? root.bridge.aiUsageText : ""
                        color: Theme.faint
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeCaption
                        elide: Text.ElideRight
                    }
                    Text {
                        objectName: "aiUsageTotalText"
                        visible: text !== ""
                        text: root.bridge ? root.bridge.aiUsageTotalText : ""
                        color: Theme.faint
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeCaption
                    }
                }
            }
        }

        // 主体放在可滚动区域：窗口较矮或展开提示词时，内容仍可完整到达，
        // 不会把左栏结果区挤出页面。
        Flickable {
            id: bodyScroll
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            contentWidth: width
            contentHeight: bodyColumn.implicitHeight
            boundsBehavior: Flickable.StopAtBounds

            ColumnLayout {
                id: bodyColumn
                width: bodyScroll.width
                spacing: Theme.spacingMd

                // ---------------------------------------- 主体双栏
                RowLayout {
                    Layout.fillWidth: true
                    Layout.preferredHeight: Math.max(300, bodyScroll.height - 62)
                    spacing: Theme.spacingMd

            // -------------------------------------------- 左：通知分析
            Rectangle {
                objectName: "aiNoticePanel"
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.preferredWidth: 440
                radius: Theme.radiusCard
                color: Theme.surface
                border.width: 1
                border.color: Theme.border

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: Theme.cardPadding
                    spacing: Theme.fieldGap

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: Theme.spacingSm

                        Text {
                            text: "通知分析"
                            color: Theme.textMain
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.fontSizeSectionTitle
                            font.weight: Theme.fontWeightSemibold
                        }
                        Item { Layout.fillWidth: true }
                        AppBadge {
                            text: "可送审"
                            tone: "neutral"
                            visible: root.bridge && root.bridge.analysisReady > 0
                        }
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: Theme.fieldGap

                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 4
                            Text {
                                text: "会话 / 群名"
                                color: Theme.faint
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.fontSizeCaption
                            }
                            AppInput {
                                objectName: "aiGroupInput"
                                Layout.fillWidth: true
                                placeholderText: "班群 / 私聊名"
                                text: root.groupName
                                onTextChanged: root.groupName = text
                            }
                        }
                        ColumnLayout {
                            Layout.preferredWidth: 96
                            spacing: 4
                            Text {
                                text: "发送者"
                                color: Theme.faint
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.fontSizeCaption
                            }
                            AppInput {
                                objectName: "aiSenderInput"
                                Layout.fillWidth: true
                                placeholderText: "可选"
                                text: root.senderName
                                onTextChanged: root.senderName = text
                            }
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 4
                            Text {
                                text: "发送时间"
                                color: Theme.faint
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.fontSizeCaption
                            }
                            DateTimeField {
                                Layout.fillWidth: true
                                placeholderText: "YYYY-MM-DD HH:mm"
                                showWeekday: false
                                text: root.whenText
                                onEdited: root.whenText = text
                            }
                        }
                    }

                    AppTextArea {
                        id: noticeArea
                        objectName: "aiNoticeContent"
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        Layout.minimumHeight: 64
                        minHeight: 64
                        placeholderText: "粘贴通知原文…"
                        text: root.contentText
                        onTextChanged: root.contentText = text
                    }

                    // 附件阅读：拖入 PDF / Word / Excel / 文本，抽取内容追加到通知框。
                    // 全部本地解析，不走网络；「AI 摘要」才调用本地模型。
                    Rectangle {
                        id: attachBar
                        objectName: "aiAttachmentBar"
                        Layout.fillWidth: true
                        Layout.preferredHeight: 38
                        radius: Theme.radiusControl
                        color: Theme.surface
                        border.width: 1
                        border.color: root.attachmentHot ? Theme.accent : Theme.border

                        DropArea {
                            anchors.fill: parent
                            onEntered: if (drag.hasUrls) root.attachmentHot = true
                            onExited: root.attachmentHot = false
                            onDropped: {
                                root.attachmentHot = false
                                if (drag.urls.length > 0) root.readAttachment(String(drag.urls[0]))
                            }
                        }

                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: 10
                            anchors.rightMargin: 8
                            spacing: Theme.spacingSm

                            Text {
                                text: "附件"
                                color: Theme.accent
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.fontSizeCaption
                                font.weight: Theme.fontWeightSemibold
                            }
                            Text {
                                Layout.fillWidth: true
                                Layout.minimumWidth: 0
                                text: root.attachmentBusy ? "正在读取附件…"
                                      : root.attachmentName !== "" ? ("已选：" + root.attachmentName)
                                      : "拖入 PDF / Word / Excel / 文本，或点「选择附件」"
                                color: root.attachmentName !== "" ? Theme.textMain : Theme.faint
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.fontSizeCaption
                                elide: Text.ElideRight
                            }
                            AppButton {
                                text: "选择附件"
                                variant: "ghost"
                                compact: true
                                enabled: !root.attachmentBusy && !root.busy
                                onClicked: {
                                    if (!root.bridge) return
                                    var p = root.bridge.chooseAttachment()
                                    if (p !== "") root.readAttachment(p)
                                }
                            }
                            AppButton {
                                text: "AI 摘要"
                                variant: "ghost"
                                compact: true
                                enabled: root.attachmentPath !== "" && !root.attachmentBusy && !root.busy
                                onClicked: if (root.bridge) {
                                    root.attachmentBusy = true
                                    root.bridge.readAttachment(root.attachmentPath, true)
                                }
                            }
                        }
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: Theme.fieldGap

                        AppButton {
                            text: root.analyzeBusy ? "分析中…" : "分析"
                            variant: "primary"
                            enabled: !root.busy && !root.analyzeBusy
                            onClicked: {
                                if (!root.bridge) return
                                root.analyzeBusy = true
                                root.analyzeError = false
                                root.analyzeStatus = "分析中…"
                                root.bridge.analyzeNotice(root.contentText, root.groupName,
                                                          root.senderName, root.whenText,
                                                          root.promptText)
                            }
                        }
                        AppButton {
                            objectName: "sendReviewButton"
                            text: "送审"
                            variant: "secondary"
                            enabled: root.bridge && root.bridge.analysisReady > 0 && !root.busy
                            onClicked: if (root.bridge) {
                                var msg = root.bridge.sendAnalysisToReview(
                                    root.groupName, root.senderName)
                                root.analyzeStatus = msg
                                root.analyzeError = msg.indexOf("失败") >= 0
                            }
                        }
                        Text {
                            Layout.fillWidth: true
                            text: root.analyzeStatus
                            color: root.analyzeError ? Theme.danger
                                 : root.analyzeBusy ? Theme.info : Theme.success
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.fontSizeCaption
                            elide: Text.ElideRight
                        }
                    }

                    // 分析结果
                    Rectangle {
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        Layout.minimumHeight: 64
                        radius: Theme.radiusControl
                        color: Theme.surface
                        border.width: 1
                        border.color: Theme.border

                        Text {
                            anchors.centerIn: parent
                            visible: root.resultText === "" && !root.analyzeBusy
                            text: root.analyzeError ? "分析失败，修改原文或提示词后重试"
                                                    : "分析结果会显示在这里"
                            color: root.analyzeError ? Theme.danger : Theme.subtle
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.fontSizeAux
                        }

                        RowLayout {
                            anchors.centerIn: parent
                            spacing: 6
                            visible: root.resultText === "" && root.analyzeBusy

                            Rectangle {
                                width: 8
                                height: 8
                                radius: 4
                                color: Theme.accent
                                SequentialAnimation on opacity {
                                    running: root.analyzeBusy
                                    loops: Animation.Infinite
                                    NumberAnimation { to: 0.3; duration: 420 }
                                    NumberAnimation { to: 1.0; duration: 420 }
                                }
                            }
                            Text {
                                text: "正在分析…"
                                color: Theme.muted
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.fontSizeAux
                            }
                        }

                        Flickable {
                            anchors.fill: parent
                            anchors.margins: 10
                            visible: root.resultText !== ""
                            contentWidth: width
                            contentHeight: resultText.implicitHeight
                            clip: true
                            boundsBehavior: Flickable.StopAtBounds

                            Text {
                                id: resultText
                                width: parent.width
                                text: root.resultText
                                color: Theme.textMain
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.fontSizeSmall
                                lineHeight: Theme.lineHeightNormal
                                wrapMode: Text.WordWrap
                                textFormat: Text.PlainText
                            }
                        }
                    }
                }
            }

            // -------------------------------------------- 右：AI 对话
            Rectangle {
                objectName: "aiChatPanel"
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.preferredWidth: 440
                radius: Theme.radiusCard
                color: Theme.surface
                border.width: 1
                border.color: Theme.border

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: Theme.cardPadding
                    spacing: Theme.fieldGap

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: Theme.spacingSm

                        Text {
                            text: "AI 对话"
                            color: Theme.textMain
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.fontSizeSectionTitle
                            font.weight: Theme.fontWeightSemibold
                        }
                        AppBadge {
                            text: "调试"
                            tone: "neutral"
                        }
                        Item { Layout.fillWidth: true }
                        AppButton {
                            text: "清空"
                            variant: "ghost"
                            compact: true
                            enabled: root.messages.length > 0
                            onClicked: root.clearChat()
                        }
                    }

                    Rectangle {
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        Layout.minimumHeight: 96
                        radius: Theme.radiusControl
                        color: Theme.surface
                        border.width: 1
                        border.color: Theme.border

                        ListView {
                            id: chatList
                            anchors.fill: parent
                            anchors.margins: 8
                            clip: true
                            spacing: 8
                            model: root.messages
                            boundsBehavior: Flickable.StopAtBounds

                            onCountChanged: if (root.messages.length) positionViewAtEnd()

                            delegate: Item {
                                id: bubbleRow
                                required property var modelData
                                width: ListView.view.width
                                height: Math.max(28, bubble.height)

                                TextMetrics {
                                    id: bubbleMetrics
                                    font: bubbleText.font
                                    text: bubbleRow.modelData.text
                                }

                                Rectangle {
                                    id: avatar
                                    visible: bubbleRow.modelData.who !== "user"
                                    width: 26
                                    height: 26
                                    radius: 13
                                    y: 0
                                    color: bubbleRow.modelData.who === "error"
                                           ? Theme.dangerBg : Theme.accentSoft

                                    Text {
                                        anchors.centerIn: parent
                                        text: bubbleRow.modelData.who === "error" ? "!" : "AI"
                                        color: bubbleRow.modelData.who === "error"
                                               ? Theme.danger : Theme.accent
                                        font.family: Theme.fontFamily
                                        font.pixelSize: bubbleRow.modelData.who === "error"
                                                        ? Theme.fontSizeBody
                                                        : Theme.fontSizeCaption
                                        font.weight: Theme.fontWeightSemibold
                                    }
                                }

                                Rectangle {
                                    id: bubble
                                    property bool isUser: bubbleRow.modelData.who === "user"
                                    property bool isError: bubbleRow.modelData.who === "error"
                                    property bool isPending: bubbleRow.modelData.pending === true

                                    width: isPending
                                           ? Math.min(bubbleRow.width * 0.7, 150)
                                           : Math.min(bubbleRow.width * 0.78,
                                                      Math.max(56, bubbleMetrics.boundingRect.width + 24))
                                    height: bubbleText.implicitHeight + 16
                                    x: isUser ? bubbleRow.width - width
                                              : (avatar.visible ? avatar.width + 8 : 0)
                                    radius: 10
                                    color: isUser ? Theme.accent
                                         : isError ? Theme.dangerBg
                                         : Theme.surface
                                    border.width: isUser ? 0 : 1
                                    border.color: isError ? Qt.rgba(Theme.danger.r, Theme.danger.g,
                                                                    Theme.danger.b, 0.35)
                                                          : Theme.border

                                    Text {
                                        id: bubbleText
                                        width: parent.width - 20
                                        anchors.centerIn: parent
                                        text: bubble.isPending ? "" : bubbleRow.modelData.text
                                        color: bubble.isUser ? Theme.accentText
                                             : bubble.isError ? Theme.danger
                                             : Theme.textMain
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.fontSizeBody
                                        lineHeight: Theme.lineHeightNormal
                                        wrapMode: Text.WordWrap
                                        textFormat: Text.PlainText
                                    }

                                    // 思考中：三点脉冲，不显示空气泡。
                                    Row {
                                        anchors.centerIn: parent
                                        spacing: 4
                                        visible: bubble.isPending

                                        Repeater {
                                            model: 3
                                            delegate: Rectangle {
                                                required property int index
                                                width: 5
                                                height: 5
                                                radius: 3
                                                color: Theme.faint
                                                opacity: 0.35

                                                SequentialAnimation on opacity {
                                                    running: bubble.isPending
                                                    loops: Animation.Infinite
                                                    PauseAnimation { duration: index * 140 }
                                                    NumberAnimation { to: 1; duration: 260 }
                                                    NumberAnimation { to: 0.35; duration: 260 }
                                                    PauseAnimation { duration: 420 - index * 140 }
                                                }
                                            }
                                        }
                                    }
                                }
                            }
                        }

                        ColumnLayout {
                            anchors.centerIn: parent
                            width: Math.min(300, parent.width - 40)
                            spacing: Theme.spacingSm
                            visible: root.messages.length === 0

                            Rectangle {
                                Layout.alignment: Qt.AlignHCenter
                                width: 34
                                height: 34
                                radius: 17
                                color: Theme.accentSoft

                                AppIcon {
                                    anchors.centerIn: parent
                                    name: "ai"
                                    color: Theme.accent
                                }
                            }
                            Text {
                                Layout.fillWidth: true
                                text: "开始一段对话"
                                color: Theme.textMain
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.fontSizeBody
                                font.weight: Theme.fontWeightMedium
                                horizontalAlignment: Text.AlignHCenter
                            }
                            Text {
                                Layout.fillWidth: true
                                text: "可用于试问模型或调试提示词效果；回车发送。"
                                color: Theme.faint
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.fontSizeAux
                                wrapMode: Text.WordWrap
                                horizontalAlignment: Text.AlignHCenter
                            }
                        }
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: Theme.fieldGap

                        AppInput {
                            objectName: "aiChatInput"
                            Layout.fillWidth: true
                            placeholderText: root.chatPending ? "模型思考中…" : "输入内容，回车发送…"
                            text: root.chatInput
                            enabled: !root.busy
                            onTextChanged: root.chatInput = text
                            onAccepted: root.sendChat()
                        }
                        AppButton {
                            objectName: "aiChatSend"
                            text: "发送"
                            variant: "primary"
                            enabled: !root.busy && root.chatInput.trim() !== ""
                            onClicked: root.sendChat()
                        }
                    }
                }
            }
        }

        // ------------------------------------------------ 提示词编辑器
        Rectangle {
            id: promptPanel
            objectName: "promptEditor"
            Layout.fillWidth: true
            Layout.preferredHeight: root.promptExpanded ? 206 : 40
            radius: Theme.radiusCard
            color: Theme.surface
            border.width: 1
            border.color: Theme.border
            clip: true
            Behavior on Layout.preferredHeight {
                NumberAnimation { duration: Theme.durationBase; easing.type: Easing.OutCubic }
            }

            ColumnLayout {
                anchors.fill: parent
                spacing: 0

                Item {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 40

                    MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: root.togglePrompt()
                    }

                    RowLayout {
                        anchors.fill: parent
                        anchors.leftMargin: Theme.cardPadding
                        anchors.rightMargin: Theme.cardPadding
                        spacing: Theme.spacingSm

                        AppIconButton {
                            objectName: "promptToggleButton"
                            iconName: root.promptExpanded ? "chevron-down" : "chevron-right"
                            tooltip: root.promptExpanded ? "收起提示词" : "展开提示词"
                            buttonSize: 26
                            iconSize: 16
                            onClicked: root.togglePrompt()
                        }
                        Text {
                            text: "提示词编辑器"
                            color: Theme.textMain
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.fontSizeBody
                            font.weight: Theme.fontWeightSemibold
                        }
                        Text {
                            Layout.fillWidth: true
                            text: "修改后保存，分析与对话立即使用"
                            color: Theme.faint
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.fontSizeAux
                            elide: Text.ElideRight
                        }
                        Text {
                            text: root.promptStatus
                            color: root.promptStatus.indexOf("已保存") === 0
                                   ? Theme.success : Theme.muted
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.fontSizeAux
                            elide: Text.ElideRight
                        }
                        Text {
                            text: root.promptExpanded ? "收起" : "展开"
                            color: Theme.accent
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.fontSizeAux
                        }
                    }
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    Layout.leftMargin: Theme.cardPadding
                    Layout.rightMargin: Theme.cardPadding
                    Layout.bottomMargin: Theme.cardPadding
                    spacing: Theme.spacingSm
                    visible: root.promptExpanded
                    opacity: root.promptExpanded ? 1 : 0

                    AppTextArea {
                        objectName: "promptTextArea"
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        Layout.minimumHeight: 96
                        placeholderText: "提示词…"
                        text: root.promptText
                        onTextChanged: root.promptText = text
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: Theme.fieldGap

                        AppButton {
                            text: "恢复默认"
                            variant: "secondary"
                            onClicked: if (root.bridge) {
                                root.promptText = root.bridge.defaultPrompt()
                                root.promptStatus = "已加载默认提示词（保存后生效）"
                            }
                        }
                        AppButton {
                            objectName: "savePromptButton"
                            text: "保存提示词"
                            variant: "primary"
                            onClicked: if (root.bridge)
                                root.promptStatus = root.bridge.saveAiPrompt(root.promptText)
                        }
                        Item { Layout.fillWidth: true }
                    }
                }
            }
            }   // promptPanel
                }   // bodyColumn
            }       // bodyScroll
        }
    }
