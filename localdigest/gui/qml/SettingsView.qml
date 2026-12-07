pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls

// 设置页：账号 / 监听范围 / 存储位置 / AI / 推送 / 间隔 / 提醒 / 外观 / 日历。
// 所有读写都经 Bridge → AppFacade；解密走线程池，进度用 signal 回传。
Item {
    id: root

    property var bridge
    property var snapshot: ({})
    property string accountInfoText: ""
    property string pathStatus: ""
    property bool sourcePathsBusy: false
    property string llmTestText: ""
    property string decryptProgressText: ""
    property string startTimeText: ""
    property bool hasStart: false
    property bool showMaintenanceOptions: false  // 监听页「维护操作」折叠开关（默认收起，防误触）

    // 表单状态（由 snapshot 回填）
    property string qqPath: ""
    property string wxPath: ""
    property string dtPath: ""
    property string qqAccountKey: ""
    property string wxAccountKey: ""
    property string dingtalkAccountKey: ""
    property string llmKind: "ollama"
    property string ollamaEndpoint: ""
    property string ollamaModel: ""
    property string openaiEndpoint: ""
    property string openaiModel: ""
    property string openaiKey: ""
    property bool autoApprove: false
    property bool forceAllLlm: false
    // 阶段 13：媒体富化三个开关 + 依赖可用性（var 便于放 bool 状态）
    property bool mediaOcr: false
    property bool mediaAsr: false
    property string asrModelSize: "small"
    property bool mediaAttachment: false
    property bool mediaWechat: false
    property var mediaAvailability: ({})
    property string wxpusher: ""
    property string serverchan: ""
    property string pushplus: ""
    property string quietStart: ""
    property string quietEnd: ""
    property bool deadlinePush: true
    property string pushLeadMinutes: "60"
    property bool changePush: false
    // 手机日历同步（连接模式：caldav 账户 / url 订阅 / ics 文件 / off）
    property string syncMode: "caldav"
    property bool syncEnabled: false
    property string syncUrl: ""
    property string syncUser: ""
    property string syncPassword: ""
    property string syncEventUrl: ""
    property bool syncDownlink: true
    property bool syncUplink: false
    property string syncInterval: "30"
    property string connectionTestResult: ""
    property var calendarInfo: ({})
    property string scanInterval: "60"
    property string refreshInterval: "600"
    property bool pendingToast: true
    property bool dueRemind: true
    property string dueMinutes: "30"
    // 定时通知判重豁免（设置页可增删，存 settings.json 的 dedup.exemptions）
    property var dedupExemptions: []
    property string dedupPeer: ""
    property string dedupSender: ""
    property string dedupKeyword: ""
    property string bgColor: "#ffffff"
    property string accent: "#3A5D88"
    property int fontSizeValue: 12
    property real opacityValue: 0.97
    property string peerSearch: ""
    property string subscriptionUrl: ""
    property var qqAccounts: []
    property var wxAccounts: []
    property var dtAccounts: []
    property string dtAccountKey: ""
    // 取钥解密：待确认的平台（qq/wechat 需要先弹「退出重登」确认框）
    property string pendingDecryptPlatform: ""
    property string decryptPlatformText: ""

    // 请求切到 AI 调试页：直接由 Main 的 settingsComponent 接，绕开 Python
    // 信号中间层（Loader 懒加载偶发时序下 Python 信号收不到的兜底）。
    signal openAiDebugRequested()

    // 设置页二级导航：0=账号与存储 1=监听范围 2=AI配置 3=扫描提醒 4=推送渠道 5=日历订阅 6=外观主题
    property int settingsSection: 0
    property string peerSource: ""   // "" 全部 / "qq" / "wechat"
    property var themeOptions: []
    readonly property var settingsSections: [
        { title: "账号与存储", hint: "账号、解密与聊天记录位置" },
        { title: "监听范围", hint: "选择要监听的会话" },
        { title: "AI 本地配置", hint: "模型、端点与提示词" },
        { title: "扫描与提醒", hint: "扫描间隔与托盘提醒" },
        { title: "推送渠道", hint: "把提醒转发到手机" },
        { title: "手机日历", hint: "CalDAV / URL 订阅看截止日期" },
        { title: "外观主题", hint: "界面配色与品牌 logo" }
    ]

    // 导航序号 → StackLayout 物理页序号（物理顺序：账号/监听/AI/推送/扫描提醒/日历）
    function sectionToPage(i) {
        if (i === 3) return 4   // 扫描与提醒
        if (i === 4) return 3   // 推送渠道
        return i
    }

    function selectSettingsSection(i) {
        settingsSection = i
        if (i === 1 && bridge) bridge.refreshPeers()
    }

    function fillFromSnapshot() {
        if (!bridge) return
        var s = bridge.settingsSnapshot()
        snapshot = s
        accountInfoText = bridge.accountInfo
        subscriptionUrl = s.subscription_url || ""
        var p = s.paths || {}
        if (p.qq) qqPath = p.qq
        if (p.wechat) wxPath = p.wechat
        if (p.dingtalk) dtPath = p.dingtalk
        var iv = s.intervals || {}
        scanInterval = "" + (iv.scan_interval || 60)
        refreshInterval = "" + (iv.refresh_interval || 600)
        var n = s.notify || {}
        pendingToast = n.pending_toast !== false
        dueRemind = n.due_remind !== false
        dueMinutes = "" + (n.due_minutes || 30)
        dedupExemptions = ((s.dedup || {}).exemptions || [])
        var l = s.llm || {}
        llmKind = (l.backend === "openai") ? "openai" : "ollama"
        ollamaEndpoint = l.ollama_endpoint || ""
        ollamaModel = l.ollama_model || ""
        openaiEndpoint = l.openai_endpoint || ""
        openaiModel = l.openai_model || ""
        openaiKey = l.openai_api_key ? "\u2022\u2022\u2022\u2022\u2022\u2022\u2022\u2022" : ""
        autoApprove = s.auto_approve === true
        var cf = s.classifier || {}
        forceAllLlm = cf.force_all_llm === true
        var md = s.media || {}
        mediaOcr = md.ocr_enabled === true
        mediaAsr = md.asr_enabled === true
        asrModelSize = md.asr_model_size || "small"
        mediaAttachment = md.attachment_enabled === true
        mediaWechat = md.wechat_media_enabled === true
        mediaAvailability = s.media_availability || ({})
        var pu = s.push || {}
        wxpusher = pu.wxpusher_token || ""
        serverchan = pu.serverchan_key || ""
        pushplus = pu.pushplus_token || ""
        quietStart = pu.quiet_start || ""
        quietEnd = pu.quiet_end || ""
        deadlinePush = pu.deadline_enabled !== false
        pushLeadMinutes = String(pu.lead_minutes || 60)
        changePush = pu.on_change_enabled === true
        var sy = s.sync || {}
        syncMode = sy.mode || "caldav"
        syncEnabled = sy.caldav_enabled === true
        syncUrl = sy.caldav_url || ""
        syncUser = sy.caldav_user || ""
        syncPassword = sy.caldav_password || ""
        syncEventUrl = sy.event_url || sy.caldav_url || ""
        syncDownlink = sy.caldav_downlink !== false
        syncUplink = sy.uplink === true
        syncInterval = String(sy.poll_interval || 30)
        refreshCalendarInfo()
        var a = s.appearance || {}
        bgColor = a.bg_color || "#ffffff"
        accent = a.accent || "#3A5D88"
        fontSizeValue = a.font_size || 12
        opacityValue = a.opacity || 0.97
        // 主题选项从 bridge 读，避免 QML 侧重复一份配色常量
        themeOptions = bridge.themeList()
        hasStart = (s.monitor_start || "") !== ""
        startTimeText = hasStart ? s.monitor_start : ""
        pathStatus = root.pathLines(p)
        loadAccounts()
    }

    function pathLines(p) {
        var hints = []
        if (p.resolved_qq && p.resolved_qq.length)
            hints.push("QQ 实际使用：" + p.resolved_qq.join("；"))
        if (p.resolved_wechat && p.resolved_wechat.length)
            hints.push("微信实际使用：" + p.resolved_wechat.join("；"))
        return hints.join("\n")
    }

    function loadAccounts() {
        if (!bridge) return
        var opts = bridge.accountOptions()
        var qq = []
        var wx = []
        var dt = []
        for (var i = 0; i < opts.length; i++) {
            var grp = opts[i]
            for (var j = 0; j < grp.items.length; j++) {
                var it = grp.items[j]
                if (grp.platform === "qq") qq.push(it)
                else if (grp.platform === "dingtalk") dt.push(it)
                else wx.push(it)
                if (it.active) {
                    if (grp.platform === "qq") qqAccountKey = it.key
                    else if (grp.platform === "dingtalk") dtAccountKey = it.key
                    else wxAccountKey = it.key
                }
            }
        }
        qqAccounts = qq
        wxAccounts = wx
        dtAccounts = dt
    }

    // 取钥解密按钮：QQ/微信先弹「退出重登」确认框，钉钉直接取钥
    function requestDecrypt(platform) {
        if (!bridge) return
        decryptProgressText = ""
        if (platform === "dingtalk") {
            bridge.decryptPlatform("dingtalk")
        } else {
            pendingDecryptPlatform = platform
            decryptDialog.open()
        }
    }
    function confirmDecrypt() {
        var p = pendingDecryptPlatform
        pendingDecryptPlatform = ""
        if (p && bridge) bridge.decryptPlatform(p)
    }

    // 保存起始监听时间：勾了却不填时间不能静默当成「从头监听」，
    // 否则用户看到的勾选会在下一次读取设置时「自己取消」。
    function saveMonitorRange() {
        if (!bridge) return
        if (hasStart && startTimeText.trim() === "") {
            showFeedback("勾选后请填写起始时间（YYYY-MM-DD HH:mm）", false)
            return
        }
        bridge.saveMonitorStart(hasStart ? startTimeText : "")
    }

    // 保存后回读实际生效值，让勾选框永远等于真实状态
    function resyncMonitorRange() {
        if (!bridge) return
        var t = bridge.monitorStartText()
        hasStart = t !== ""
        if (t !== "") startTimeText = t
    }

    function focusSearch() {
        selectSettingsSection(1)
        peerSearchInput.focusInput()
        peerSearchInput.forceActiveFocus()
    }

    function showFeedback(msg, ok) {
        feedback.text = msg
        feedback.color = ok ? Theme.muted : Theme.danger
        feedbackTimer.restart()
    }

    // 各分区保存：每个需要保存的页面都有自己的按钮；页头「保存设置」
    // 是这三个函数的并集（一键保存全部表单），两者保存的是同一份数据。
    function saveAiSettings() {
        if (!bridge) return
        bridge.saveLlm(llmKind, ollamaEndpoint, ollamaModel,
                       openaiEndpoint, openaiModel, openaiKey)
    }
    function savePushSettings() {
        if (!bridge) return
        bridge.savePush(wxpusher, serverchan, pushplus, quietStart, quietEnd,
                        deadlinePush, parseInt(pushLeadMinutes) || 60, changePush)
    }
    function saveSyncSettings() {
        if (!bridge) return
        bridge.saveSync(syncMode, syncEnabled, syncUrl, syncUser, syncPassword,
                        syncEventUrl, syncDownlink, syncUplink,
                        parseInt(syncInterval) || 30)
        refreshCalendarInfo()
    }
    function refreshCalendarInfo() {
        if (!bridge) return
        var raw = bridge.calendarInfo()
        if (!raw) return
        try { calendarInfo = JSON.parse(raw) } catch (e) { calendarInfo = {} }
    }
    function testCalendarConnection() {
        if (!bridge) return
        connectionTestResult = bridge.testCalendarConnection(syncEventUrl || syncUrl)
    }
    function saveScanSettings() {
        if (!bridge) return
        bridge.saveIntervals(parseInt(scanInterval) || 60,
                             parseInt(refreshInterval) || 600)
        bridge.saveNotify(pendingToast, dueRemind, parseInt(dueMinutes) || 30)
    }
    // 页头「保存设置」= 上面三组一次性全存（账号/路径/监听/外观各有自己的即时按钮）。
    function saveSharedSettings() {
        saveAiSettings()
        savePushSettings()
        saveScanSettings()
    }

    Component.onCompleted: if (bridge) { bridge.loadSettings(); bridge.refreshPeers() }
    onVisibleChanged: if (visible && bridge) { bridge.loadSettings() }

    Connections {
        target: root.bridge
        function onSettingsLoaded() { root.fillFromSnapshot() }
        function onAccountInfoChanged() { root.accountInfoText = root.bridge.accountInfo }
        function onSettingsSaved(ok, msg) {
            root.showFeedback(msg, ok)
            // 监听范围的保存结果以磁盘为准回读一次，避免勾选框与实际生效值不一致
            if (msg.indexOf("监听") >= 0) root.resyncMonitorRange()
        }
        function onLlmTestFinished(ok, msg) {
            root.llmTestText = (ok ? "连接成功：" : "连接失败：") + msg
        }
        function onPushTestFinished(msg) { root.llmTestText = msg }
        function onDecryptProgress(text) {
            root.decryptProgressText += text + "\n"
            decryptView.scrollToEnd()
        }
        function onDecryptFinished(result) {
            var errs = result.errors || []
            root.decryptProgressText += errs.length ? ("错误：" + errs.join("；") + "\n")
                                                    : "解密完成\n"
            decryptView.scrollToEnd()
            root.loadAccounts()
        }
        function onDecryptPlatformProgress(platform, text) {
            var label = platform === "qq" ? "QQ" : (platform === "dingtalk" ? "钉钉" : "微信")
            root.decryptProgressText += "[" + label + "] " + text + "\n"
            decryptView.scrollToEnd()
        }
        function onDecryptPlatformFinished(platform, result) {
            var label = platform === "qq" ? "QQ" : (platform === "dingtalk" ? "钉钉" : "微信")
            var errs = result.errors || []
            root.decryptProgressText += "[" + label + "] "
                                        + (errs.length ? ("错误：" + errs.join("；")) : "完成") + "\n"
            decryptView.scrollToEnd()
            root.loadAccounts()
        }
        function onSourcePathsStarted(summary) {
            root.sourcePathsBusy = true
            root.pathStatus = summary
        }
        function onSourcePathsFinished(ok, summary) {
            root.sourcePathsBusy = false
            root.pathStatus = summary
            root.showFeedback(summary, ok)
        }
        function onToast(msg) { feedback.text = msg }
    }

    Timer {
        id: feedbackTimer
        interval: 3200
        onTriggered: feedback.text = ""
    }

    // 页头固定在顶部，不跟着表单滚：设置页很长，保存按钮沉底的话
    // 改完上方的项还要一路滚到最底部才能存。
    AppPageHeader {
        id: header
        anchors.top: parent.top
        anchors.left: parent.left
        anchors.right: parent.right
        height: Theme.pageHeaderHeight
        title: "设置"
        description: "账号与数据源 · AI 与分析 · 输出与集成"

        Text {
            id: feedback
            text: ""
            color: Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.fontSizeAux
            elide: Text.ElideRight
            width: 240
            height: Theme.controlHeight
            verticalAlignment: Text.AlignVCenter
        }

        // 页头「保存全部设置」按钮已按用户要求移除：
        // AI 配置 / 推送渠道 / 扫描提醒三组现在各有本页保存按钮，
        // 账号/路径/监听/外观本就是即时生效，无需全局保存入口。
    }

    // 二级导航容器：左侧分组列表 + 右侧对应页面
    Row {
        anchors.top: header.bottom
        anchors.topMargin: Theme.spacingLg
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        // 左右不再额外留白：Main 的 contentFrame 已统一提供 28px 边距，
        // 别处页面都是贴 contentFrame 的，这里多留 16px 会显得离侧栏偏远。
        anchors.leftMargin: 0
        anchors.rightMargin: 0
        anchors.bottomMargin: 0
        spacing: Theme.spacingLg

        // ------------------------------------------------ 左侧二级导航
        Rectangle {
            id: sectionNav
            width: 168
            height: parent.height
            radius: Theme.radiusControl
            color: Theme.surface
            border.width: 1
            border.color: Theme.border

            ListView {
                id: sectionList
                anchors.fill: parent
                anchors.margins: 6
                clip: true
                model: root.settingsSections
                delegate: Item {
                    id: sectionItem
                    required property int index
                    required property var modelData
                    width: sectionList.width
                    height: 56

                    Rectangle {
                        anchors.fill: parent
                        anchors.margins: 2
                        radius: Theme.radiusControl
                        color: sectionItem.index === root.settingsSection
                               ? Theme.accentSoft
                               : (secHover.hovered ? Theme.hoverOverlay : "transparent")
                        Behavior on color { ColorAnimation { duration: Theme.durationHover } }
                    }
                    Rectangle {
                        visible: sectionItem.index === root.settingsSection
                        width: 3
                        height: 20
                        radius: Theme.radiusPill
                        color: Theme.accent
                        anchors.left: parent.left
                        anchors.leftMargin: 2
                        anchors.verticalCenter: parent.verticalCenter
                    }
                    HoverHandler { id: secHover }
                    Column {
                        anchors.left: parent.left
                        anchors.leftMargin: Theme.spacingMd
                        anchors.right: parent.right
                        anchors.rightMargin: Theme.spacingSm
                        anchors.verticalCenter: parent.verticalCenter
                        spacing: 2
                        Text {
                            text: sectionItem.modelData.title
                            color: sectionItem.index === root.settingsSection ? Theme.accent : Theme.textMain
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.fontSizeSmall
                            font.weight: sectionItem.index === root.settingsSection
                                         ? Theme.fontWeightSemibold : Theme.fontWeightMedium
                            elide: Text.ElideRight
                            width: parent.width
                        }
                        Text {
                            text: sectionItem.modelData.hint
                            color: Theme.faint
                            font.family: Theme.fontFamily
                            font.pixelSize: 10
                            elide: Text.ElideRight
                            width: parent.width
                        }
                    }
                    MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: root.selectSettingsSection(sectionItem.index)
                    }
                    Accessible.role: Accessible.Button
                    Accessible.name: sectionItem.modelData.title
                    Accessible.focusable: true
                    Keys.onReturnPressed: root.selectSettingsSection(sectionItem.index)
                    Keys.onSpacePressed: root.selectSettingsSection(sectionItem.index)
                }
            }
        }

        // ------------------------------------------------ 右侧页面区
        StackLayout {
            id: sections
            width: parent.width - sectionNav.width - parent.spacing
            height: parent.height
            currentIndex: root.sectionToPage(root.settingsSection)

            // 二级导航切换过渡：与主页面一致的上移淡入，避免生硬跳变。
            transform: Translate { id: sectionShift; y: 0 }
            onCurrentIndexChanged: {
                sectionFadeAnim.restart()
                sectionShiftAnim.restart()
            }
            NumberAnimation {
                id: sectionFadeAnim
                target: sections
                property: "opacity"
                from: 0.4; to: 1.0
                duration: Theme.durationTask
                easing.type: Easing.OutCubic
            }
            NumberAnimation {
                id: sectionShiftAnim
                target: sectionShift
                property: "y"
                from: 10; to: 0
                duration: Theme.durationTask
                easing.type: Easing.OutCubic
            }

            // ============ 页 0：账号与存储（原登录账号 + 存储位置）============
            Flickable {
                id: pageAccount
                contentWidth: width
                contentHeight: accountForm.implicitHeight + Theme.spacingSm
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                ColumnLayout {
                    id: accountForm
                    width: pageAccount.width
                    spacing: Theme.spacingMd

            SettingsGroup {
                title: "账号与解密"
                hint: "换号后数据按账号分开存储；解密只影响当前选中的账号。"
                Text {
                    Layout.fillWidth: true
                    text: root.accountInfoText
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeSmall
                    wrapMode: Text.WordWrap
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    Text {
                        Layout.preferredWidth: 108
                        text: "QQ 账号"
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeSmall
                    }
                    AppSelect {
                        objectName: "qqAccountSelect"
                        Layout.fillWidth: true
                        model: root.qqAccounts
                        currentKey: root.qqAccountKey
                        placeholder: "未检测到 QQ 账号"
                        onSelected: (key, label) => {
                            if (root.bridge) root.bridge.setActiveAccount("qq", key)
                            root.qqAccountKey = key
                        }
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    Text {
                        Layout.preferredWidth: 108
                        text: "微信账号"
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeSmall
                    }
                    AppSelect {
                        objectName: "wxAccountSelect"
                        Layout.fillWidth: true
                        model: root.wxAccounts
                        currentKey: root.wxAccountKey
                        placeholder: "未检测到微信账号"
                        onSelected: (key, label) => {
                            if (root.bridge) root.bridge.setActiveAccount("wechat", key)
                            root.wxAccountKey = key
                        }
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    Text {
                        Layout.preferredWidth: 108
                        text: "钉钉账号"
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeSmall
                    }
                    AppSelect {
                        objectName: "dtAccountSelect"
                        Layout.fillWidth: true
                        model: root.dtAccounts
                        currentKey: root.dtAccountKey
                        placeholder: "未检测到钉钉账号"
                        onSelected: (key, label) => {
                            if (root.bridge) root.bridge.setActiveAccount("dingtalk", key)
                            root.dtAccountKey = key
                        }
                    }
                }

                // 三个独立取钥解密按钮：QQ / 微信点后弹「退出重登」确认框；钉钉离线直接取钥。
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    PressButton {
                        objectName: "decryptQQButton"
                        text: "取钥解密 QQ"
                        primary: true
                        enabled: !(root.bridge && root.bridge.busy)
                        onClicked: root.requestDecrypt("qq")
                    }
                    PressButton {
                        objectName: "decryptWechatButton"
                        text: "取钥解密 微信"
                        primary: true
                        enabled: !(root.bridge && root.bridge.busy)
                        onClicked: root.requestDecrypt("wechat")
                    }
                    PressButton {
                        objectName: "decryptDingtalkButton"
                        text: "取钥解密 钉钉"
                        primary: true
                        enabled: !(root.bridge && root.bridge.busy)
                        onClicked: root.requestDecrypt("dingtalk")
                    }
                    Text {
                        Layout.fillWidth: true
                        text: root.bridge && root.bridge.busy ? "正在解密…" : ""
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeSmall
                    }
                }

                // 进度日志：显式背景 + 可滚动（约束 4）
                Rectangle {
                    Layout.fillWidth: true
                    implicitHeight: 110
                    radius: Theme.radiusControl
                    color: Theme.surface
                    border.width: 1
                    border.color: Theme.border

                    Flickable {
                        id: decryptView
                        anchors.fill: parent
                        anchors.margins: 8
                        contentWidth: width
                        contentHeight: decryptText.implicitHeight
                        clip: true
                        boundsBehavior: Flickable.StopAtBounds

                        // Flickable 没有 positionViewAtEnd（那是 ListView 的方法），
                        // 这里只读文本流用 contentY 直接滚到底。
                        function scrollToEnd() {
                            contentY = Math.max(0, contentHeight - height)
                        }
                        Text {
                            id: decryptText
                            width: parent.width
                            text: root.decryptProgressText !== "" ? root.decryptProgressText
                                  : "点上方任一「取钥解密」按钮后，这里显示进度与报错。\n"
                                    + "QQ / 微信：点按钮后请先退出并重新登录对应客户端，再在弹窗里点确认（密钥只在登录/打开库时进入内存，成功率高）。\n"
                                    + "钉钉：密钥纯离线派生，无需重新登录，点按钮即开始。"
                            color: Theme.muted
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.fontSizeSmall
                            wrapMode: Text.WordWrap
                        }
                    }
                }
            }

            // ------------------------------------------------ 存储位置
            SettingsGroup {
                title: "聊天记录存储位置"
                hint: "自动探测不到时手动指定。QQ 可填 nt_msg.db、账号目录或 Tencent Files 根目录；微信可填 xwechat_files 根目录或某个账号目录；钉钉可填含 DBFiles/dingtalk.db 的用户目录。多个路径用 ; 分隔。"
                FormField {
                    label: "QQ 路径"
                    placeholder: "留空 = 自动"
                    text: root.qqPath
                    onTextChanged: root.qqPath = text
                    buttonText: "浏览…"
                    onButtonClicked: {
                        var p = root.bridge.chooseDirectory("选择 QQ 数据目录", root.qqPath)
                        if (p) root.qqPath = p
                    }
                }
                FormField {
                    label: "微信路径"
                    placeholder: "留空 = 自动"
                    text: root.wxPath
                    onTextChanged: root.wxPath = text
                    buttonText: "浏览…"
                    onButtonClicked: {
                        var p = root.bridge.chooseDirectory("选择微信数据目录", root.wxPath)
                        if (p) root.wxPath = p
                    }
                }
                FormField {
                    objectName: "dingtalkPathField"
                    label: "钉钉路径"
                    placeholder: "留空 = 自动"
                    text: root.dtPath
                    onTextChanged: root.dtPath = text
                    buttonText: "浏览…"
                    onButtonClicked: {
                        var p = root.bridge.chooseDirectory("选择钉钉数据目录", root.dtPath)
                        if (p) root.dtPath = p
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    PressButton {
                        text: root.sourcePathsBusy ? "识别中…" : "保存并重新识别"
                        primary: true
                        enabled: !root.sourcePathsBusy && !!root.bridge
                        onClicked: {
                            root.sourcePathsBusy = true
                            root.pathStatus = "正在保存路径并重新识别…"
                            root.bridge.applySourcePaths(root.qqPath, root.wxPath, root.dtPath)
                        }
                    }
                    Item { Layout.fillWidth: true }
                }
                Text {
                    Layout.fillWidth: true
                    visible: root.pathStatus !== ""
                    text: root.pathStatus
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeSmall
                    wrapMode: Text.WordWrap
                }
            }
                }  // accountForm
            }      // pageAccount

            // ============ 页 1：监听范围（QQ / 微信分栏 + 搜索过滤）============
            Flickable {
                id: pageMonitor
                contentWidth: width
                contentHeight: monitorForm.implicitHeight + Theme.spacingSm
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                ColumnLayout {
                    id: monitorForm
                    width: pageMonitor.width
                    spacing: Theme.spacingMd

            SettingsGroup {
                title: "监听范围"
                hint: "勾选要监听的会话即可，默认监听全部历史。若只想听某段时间的消息：可用下方「全局起始时间」给所有会话设统一起点；个别会话需要不同范围时，再点该行「时段」单独设置——单独设置只覆盖你填了的项：起始留空＝沿用全局起点，结束留空＝一直听到现在。改完点「保存监听范围」。"
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    PressButton {
                        text: "全部"
                        active: root.peerSource === ""
                        onClicked: { root.peerSource = ""; if (root.bridge) root.bridge.setPeerSourceFilter("") }
                    }
                    PressButton {
                        text: "QQ"
                        active: root.peerSource === "qq"
                        onClicked: { root.peerSource = "qq"; if (root.bridge) root.bridge.setPeerSourceFilter("qq") }
                    }
                    PressButton {
                        text: "微信"
                        active: root.peerSource === "wechat"
                        onClicked: { root.peerSource = "wechat"; if (root.bridge) root.bridge.setPeerSourceFilter("wechat") }
                    }
                    PressButton {
                        objectName: "peerSourceDingtalkButton"
                        text: "钉钉"
                        active: root.peerSource === "dingtalk"
                        onClicked: { root.peerSource = "dingtalk"; if (root.bridge) root.bridge.setPeerSourceFilter("dingtalk") }
                    }
                    Item { Layout.fillWidth: true }
                }
                AppSearchInput {
                    id: peerSearchInput
                    objectName: "peerSearchInput"
                    Layout.fillWidth: true
                    placeholderText: "搜索群名 / 私聊 …"
                    onTextChanged: { root.peerSearch = text; if (root.bridge) root.bridge.setPeerKeyword(text) }
                }
                Rectangle {
                    Layout.fillWidth: true
                    implicitHeight: Math.min(320, peersList.contentHeight + 2)
                    radius: Theme.radiusControl
                    color: Theme.surface
                    border.width: 1
                    border.color: Theme.border

                    ListView {
                        id: peersList
                        anchors.fill: parent
                        anchors.margins: 1
                        clip: true
                        model: root.bridge ? root.bridge.peersModel : null
                        spacing: 2
                        delegate: Rectangle {
                            id: peerRow
                            required property int index
                            required property string peerKey
                            required property string peerName
                            required property string kindText
                            required property string sourceText
                            required property bool checked
                            // 每会话独立时间段：必须是 required property 才会绑定到
                            // PeersModel 的 startText/endText/hasRange 角色。写成普通 property
                            // 会遮蔽角色——保存后重开仍是空值，看起来就是"无法保存"。
                            required property string startText
                            required property string endText
                            required property bool hasRange
                            required property string myNames
                            required property string myRole
                            required property bool hasIdentity
                            property bool rangeExpanded: false
                            property bool identityExpanded: false
                            width: ListView.view.width
                            height: (rangeExpanded || identityExpanded) ? 116 : 28
                            radius: 6
                            color: hover.hovered ? Qt.rgba(0.31, 0.36, 0.54, 0.08) : "transparent"
                            Behavior on height { NumberAnimation { duration: Theme.durationTask } }
                            HoverHandler { id: hover }
                            ColumnLayout {
                                anchors.fill: parent
                                anchors.leftMargin: 8
                                anchors.rightMargin: 8
                                spacing: 2
                                RowLayout {
                                    Layout.fillWidth: true
                                    Layout.preferredHeight: 28
                                    spacing: 8
                                    AppCheckbox {
                                        checked: peerRow.checked
                                        onToggled: if (root.bridge) root.bridge.togglePeer(peerRow.index)
                                    }
                                    Text {
                                        Layout.fillWidth: true
                                        text: peerRow.peerName
                                        color: Theme.textMain
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.fontSizeSmall
                                        elide: Text.ElideRight
                                    }
                                    Text {
                                        visible: peerRow.hasRange
                                        text: "独立时段"
                                        color: Theme.accent
                                        font.family: Theme.fontFamily
                                        font.pixelSize: 10
                                    }
                                    Text {
                                        visible: peerRow.hasIdentity
                                        text: "已设身份"
                                        color: Theme.accent
                                        font.family: Theme.fontFamily
                                        font.pixelSize: 10
                                    }
                                    PressButton {
                                        text: "时段"
                                        compact: true
                                        onClicked: peerRow.rangeExpanded = !peerRow.rangeExpanded
                                    }
                                    PressButton {
                                        text: "身份"
                                        compact: true
                                        onClicked: peerRow.identityExpanded = !peerRow.identityExpanded
                                    }
                                    Text {
                                        text: peerRow.sourceText + " · " + peerRow.kindText
                                        color: Theme.faint
                                        font.family: Theme.fontFamily
                                        font.pixelSize: 10
                                    }
                                }
                                RowLayout {
                                    Layout.fillWidth: true
                                    visible: peerRow.rangeExpanded
                                    spacing: 6
                                    DateTimeField {
                                        Layout.fillWidth: true
                                        placeholderText: "起始留空 = 沿用全局起点"
                                        text: peerRow.startText
                                        onEdited: {
                                            // 不再写 peerRow.startText：它是绑定模型角色的 required property。
                                            // 只更新模型，dataChanged 会刷新委托；text 输入框本身已显示所敲内容。
                                            if (root.bridge) root.bridge.setPeerRange(peerRow.index, text, peerRow.endText)
                                        }
                                    }
                                    Text { text: "→"; color: Theme.faint; font.pixelSize: 11 }
                                    DateTimeField {
                                        Layout.fillWidth: true
                                        placeholderText: "结束留空 = 一直听到现在"
                                        text: peerRow.endText
                                        onEdited: {
                                            if (root.bridge) root.bridge.setPeerRange(peerRow.index, peerRow.startText, text)
                                        }
                                    }
                                }
                                RowLayout {
                                    Layout.fillWidth: true
                                    visible: peerRow.identityExpanded
                                    spacing: 6
                                    AppInput {
                                        objectName: "peerIdentityNamesInput"
                                        Layout.fillWidth: true
                                        placeholderText: "我在本群的名字/别名，逗号分隔（如：班长,三哥）"
                                        text: peerRow.myNames
                                        onTextChanged: {
                                            if (root.bridge && text !== peerRow.myNames)
                                                root.bridge.setPeerIdentity(peerRow.index, text, peerRow.myRole)
                                        }
                                    }
                                    AppInput {
                                        objectName: "peerIdentityRoleInput"
                                        Layout.fillWidth: true
                                        placeholderText: "身份/职责一句话（如：负责收作业和发通知）"
                                        text: peerRow.myRole
                                        onTextChanged: {
                                            if (root.bridge && text !== peerRow.myRole)
                                                root.bridge.setPeerIdentity(peerRow.index, peerRow.myNames, text)
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    PressButton {
                        text: "全选"
                        compact: true
                        onClicked: if (root.bridge) root.bridge.setAllPeers(true)
                    }
                    PressButton {
                        text: "全不选"
                        compact: true
                        onClicked: if (root.bridge) root.bridge.setAllPeers(false)
                    }
                    Item { Layout.fillWidth: true }
                }
                AppCheckbox {
                    objectName: "monitorStartToggle"
                    text: "只从该时间之后开始监听（不勾选 = 从头监听全部历史）"
                    checked: root.hasStart
                    onToggled: root.hasStart = checked
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    Text {
                        Layout.preferredWidth: 108
                        text: "起始时间"
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeSmall
                        elide: Text.ElideRight
                        verticalAlignment: Text.AlignVCenter
                    }
                    DateTimeField {
                        objectName: "startTimeField"
                        Layout.fillWidth: true
                        placeholderText: "YYYY-MM-DD HH:mm"
                        enabled: root.hasStart
                        text: root.startTimeText
                        onEdited: root.startTimeText = text
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    PressButton {
                        objectName: "saveMonitorButton"
                        text: "保存监听范围"
                        primary: true
                        onClicked: root.saveMonitorRange()
                    }
                    PressButton {
                        objectName: "maintenanceToggleButton"
                        text: root.showMaintenanceOptions ? "维护操作 ▴" : "维护操作 ▾"
                        onClicked: root.showMaintenanceOptions = !root.showMaintenanceOptions
                    }
                    Item { Layout.fillWidth: true }
                }
                // 清空数据/清理重复属于低频维护操作，默认收起，避免与保存并列造成误触与视觉杂乱。
                ColumnLayout {
                    Layout.fillWidth: true
                    visible: root.showMaintenanceOptions
                    spacing: Theme.spacingXs
                    Text {
                        Layout.fillWidth: true
                        text: "维护操作（一般不常用，操作前请确认）"
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeSmall
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        PressButton {
                            objectName: "clearCollectedButton"
                            text: "清空已监听数据"
                            compact: true
                            danger: true
                            onClicked: clearCollectedDialog.open()
                        }
                        PressButton {
                            objectName: "dedupeTodosButton"
                            text: "清理重复待办"
                            compact: true
                            onClicked: dedupeDialog.open()
                        }
                        Item { Layout.fillWidth: true }
                    }
                }
            }
                }  // monitorForm
            }      // pageMonitor

            // ============ 页 2：AI 本地配置 ============
            Flickable {
                id: pageAi
                contentWidth: width
                contentHeight: aiForm.implicitHeight + Theme.spacingSm
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                ColumnLayout {
                    id: aiForm
                    width: pageAi.width
                    spacing: Theme.spacingMd

            SettingsGroup {
                title: "AI 本地配置"
                hint: "本地 Ollama 或 OpenAI 兼容接口；测试连接使用当前表单值，不会自动保存。"
                RowLayout {
                    spacing: 8
                    PressButton {
                        text: "本地 Ollama"
                        active: root.llmKind === "ollama"
                        onClicked: root.llmKind = "ollama"
                    }
                    PressButton {
                        text: "大模型 API（OpenAI 兼容）"
                        active: root.llmKind === "openai"
                        onClicked: root.llmKind = "openai"
                    }
                    Item { Layout.fillWidth: true }
                }
                FormField {
                    label: "Ollama 地址"
                    placeholder: "http://127.0.0.1:11434"
                    text: root.ollamaEndpoint
                    onTextChanged: root.ollamaEndpoint = text
                }
                FormField {
                    label: "Ollama 模型"
                    placeholder: "qwen2.5:7b"
                    text: root.ollamaModel
                    onTextChanged: root.ollamaModel = text
                }
                FormField {
                    label: "API Base URL"
                    placeholder: "https://api.siliconflow.cn/v1"
                    text: root.openaiEndpoint
                    onTextChanged: root.openaiEndpoint = text
                }
                FormField {
                    label: "API Key"
                    password: true
                    text: root.openaiKey
                    onTextChanged: root.openaiKey = text
                }
                FormField {
                    label: "API 模型"
                    placeholder: "deepseek-ai/DeepSeek-V3"
                    text: root.openaiModel
                    onTextChanged: root.openaiModel = text
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    PressButton {
                        text: "测试当前 AI 连接"
                        primary: true
                        onClicked: if (root.bridge) {
                            root.llmTestText = "测试中…"
                            root.bridge.testLlm(root.llmKind, root.ollamaEndpoint,
                                                root.ollamaModel, root.openaiEndpoint,
                                                root.openaiModel, root.openaiKey)
                        }
                    }
                    Text {
                        Layout.fillWidth: true
                        text: root.llmTestText
                        color: root.llmTestText.indexOf("失败") >= 0 ? Theme.danger : Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeSmall
                        wrapMode: Text.WordWrap
                    }
                }
                AppCheckbox {
                    text: "AI 自动审批（判定为通知后自动转待办，否则需手动批准）"
                    checked: root.autoApprove
                    onToggled: {
                        root.autoApprove = checked
                        if (root.bridge) root.bridge.setAutoApprove(checked)
                    }
                }
                AppCheckbox {
                    objectName: "forceAllLlmToggle"
                    text: "强制全量 LLM 判定（分类器逃生开关：怀疑漏判时开启，所有消息跳过本地分类器直接送大模型）"
                    checked: root.forceAllLlm
                    onToggled: {
                        root.forceAllLlm = checked
                        if (root.bridge) root.bridge.setForceAllLlm(checked)
                    }
                }

                // ===== 阶段 13：媒体富化（本地推理，默认关闭）=====
                Rectangle {
                    Layout.fillWidth: true
                    Layout.topMargin: Theme.spacingMd
                    height: 1
                    color: Theme.border
                }
                Text {
                    Layout.fillWidth: true
                    text: "媒体富化（本地推理 · 默认关闭 · 失败自动降级，不影响采集）"
                    color: Theme.textMain
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeSmall
                    font.weight: Theme.fontWeightSemibold
                    wrapMode: Text.WordWrap
                }
                AppCheckbox {
                    text: "图片 OCR（识别群内图片文字；RapidOCR 本地识别，模型已内置）"
                    checked: root.mediaOcr
                    onToggled: {
                        root.mediaOcr = checked
                        if (root.bridge) root.bridge.setMediaOcr(checked)
                    }
                }
                AppCheckbox {
                    text: "微信图片识别（解密 4.x 加密图片后 OCR；按需单张、不预抓，默认关）"
                    checked: root.mediaWechat
                    onToggled: {
                        root.mediaWechat = checked
                        if (root.bridge) root.bridge.setWechatMedia(checked)
                    }
                }
                AppCheckbox {
                    text: "附件摘要（解析 PDF/Word/Excel 附件，用本地大模型提炼通知要点）"
                    checked: root.mediaAttachment
                    onToggled: {
                        root.mediaAttachment = checked
                        if (root.bridge) root.bridge.setMediaAttachment(checked)
                    }
                }
                AppCheckbox {
                    text: "语音转写（QQ/微信/钉钉语音 SILK 解码 + 本地 Whisper 模型；首次使用需下载）"
                    checked: root.mediaAsr
                    onToggled: {
                        root.mediaAsr = checked
                        if (root.bridge) root.bridge.setMediaAsr(checked)
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    Text {
                        Layout.preferredWidth: 108
                        text: "语音模型"
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeSmall
                    }
                    AppSelect {
                        objectName: "asrModelSelect"
                        Layout.fillWidth: true
                        model: [
                            { key: "tiny", label: "tiny · 最快但准确率较低（约 75MB）" },
                            { key: "base", label: "base · 均衡（约 145MB）" },
                            { key: "small", label: "small · 准确率更高，推荐（约 480MB）" },
                            { key: "medium", label: "medium · 最准确但较慢（约 1.5GB）" },
                        ]
                        currentKey: root.asrModelSize
                        onSelected: (key, label) => {
                            root.asrModelSize = key
                            if (root.bridge) root.bridge.setAsrModelSize(key)
                        }
                    }
                }
                Text {
                    Layout.fillWidth: true
                    text: "依赖状态：OCR " + (root.mediaAvailability && root.mediaAvailability.ocr ? "就绪" : "未装") +
                          "　·　语音 " + (root.mediaAvailability && root.mediaAvailability.asr ? "就绪" : "未装") +
                          "　·　附件 " + (root.mediaAvailability && root.mediaAvailability.attachment ? "就绪" : "未装")
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeAux
                    wrapMode: Text.WordWrap
                }
                RowLayout {
                    Layout.fillWidth: true
                    PressButton {
                        text: "保存 AI 配置"
                        primary: true
                        onClicked: root.saveAiSettings()
                    }
                    PressButton {
                        text: "打开 AI 调试 / 对话"
                        onClicked: root.openAiDebugRequested()   // QML 直连 Main（可靠）
                    }
                    Item { Layout.fillWidth: true }
                }
            }
                }  // aiForm
            }      // pageAi

            // ============ 页 3：推送渠道 ============
            Flickable {
                id: pagePush
                contentWidth: width
                contentHeight: pushForm.implicitHeight + Theme.spacingSm
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                ColumnLayout {
                    id: pushForm
                    width: pagePush.width
                    spacing: Theme.spacingMd

            SettingsGroup {
                title: "通知渠道"
                hint: "人不在电脑前时，把提醒转发到微信。填写任一渠道即可（WxPusher 免费、永久可用；消息经其服务器中转，仅含待办标题与时间，不含聊天原文）。三个渠道可同时填，会一起发。"
                FormField {
                    label: "WxPusher token"
                    placeholder: "AT_xxx（推荐，免费）"
                    text: root.wxpusher
                    onTextChanged: root.wxpusher = text
                }
                FormField {
                    label: "Server 酱 key"
                    text: root.serverchan
                    onTextChanged: root.serverchan = text
                }
                FormField {
                    label: "PushPlus token"
                    text: root.pushplus
                    onTextChanged: root.pushplus = text
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    PressButton {
                        text: "测试推送"
                        onClicked: if (root.bridge) root.bridge.testPush()
                    }
                    Text {
                        Layout.fillWidth: true
                        text: root.llmTestText || ""
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeSmall
                        wrapMode: Text.WordWrap
                    }
                }
            }

            SettingsGroup {
                title: "提醒规则"
                hint: "「截止提醒」按提前分钟数推一次，受免打扰约束；「变更推送」在新待办/改期/完成时立刻推，不受免打扰约束（默认关）。"
                AppCheckbox {
                    text: "截止提醒推送（到期前按下方分钟数推一次；受免打扰约束）"
                    checked: root.deadlinePush
                    onToggled: root.deadlinePush = checked
                }
                RowLayout {
                    spacing: 8
                    Text {
                        text: "提前提醒分钟数"
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeSmall
                    }
                    FormField {
                        Layout.preferredWidth: 90
                        placeholder: "60"
                        text: root.pushLeadMinutes
                        onTextChanged: root.pushLeadMinutes = text
                    }
                    Item { Layout.fillWidth: true }
                }
                RowLayout {
                    spacing: 8
                    Text {
                        text: "免打扰 开始"
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeSmall
                    }
                    FormField {
                        Layout.preferredWidth: 90
                        placeholder: "23:00"
                        text: root.quietStart
                        onTextChanged: root.quietStart = text
                    }
                    Text {
                        text: "结束"
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeSmall
                    }
                    FormField {
                        Layout.preferredWidth: 90
                        placeholder: "07:00"
                        text: root.quietEnd
                        onTextChanged: root.quietEnd = text
                    }
                    Item { Layout.fillWidth: true }
                }
                AppCheckbox {
                    text: "变更实时推送（新待办/改期/完成时立刻推；不受免打扰约束，默认关）"
                    checked: root.changePush
                    onToggled: root.changePush = checked
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    PressButton {
                        text: "保存推送设置"
                        primary: true
                        onClicked: root.savePushSettings()
                    }
                    Item { Layout.fillWidth: true }
                }
            }

            SettingsGroup {
                title: "手机日历同步"
                hint: "已移到左侧「手机日历」页——连接模式（CalDAV 账户 / URL 订阅 / 本地 ICS）、地址与凭据都在那里设置。"
                PressButton {
                    text: "前往手机日历设置"
                    onClicked: root.selectSettingsSection(5)
                }
            }
                }  // pushForm
            }      // pagePush

            // ============ 页 4：扫描与提醒 ============
            Flickable {
                id: pageSchedule
                contentWidth: width
                contentHeight: scheduleForm.implicitHeight + Theme.spacingSm
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                ColumnLayout {
                    id: scheduleForm
                    width: pageSchedule.width
                    spacing: Theme.spacingMd

            SettingsGroup {
                title: "扫描与提醒"
                hint: "扫描间隔与刷新间隔按秒计；到期提醒可提前指定分钟数。"
                FormField {
                    label: "扫描间隔（秒）"
                    text: root.scanInterval
                    onTextChanged: root.scanInterval = text
                }
                FormField {
                    label: "刷新间隔（秒）"
                    text: root.refreshInterval
                    onTextChanged: root.refreshInterval = text
                }
                AppCheckbox {
                    text: "待审批数量增加时托盘提醒"
                    checked: root.pendingToast
                    onToggled: root.pendingToast = checked
                }
                AppCheckbox {
                    text: "待办即将到期时托盘提醒"
                    checked: root.dueRemind
                    onToggled: root.dueRemind = checked
                }
                FormField {
                    label: "提前多少分钟"
                    text: root.dueMinutes
                    onTextChanged: root.dueMinutes = text
                    enabled: root.dueRemind
                }
                RowLayout {
                    Layout.fillWidth: true
                    PressButton {
                        text: "保存扫描与提醒"
                        primary: true
                        onClicked: root.saveScanSettings()
                    }
                    Item { Layout.fillWidth: true }
                }
            }

            SettingsGroup {
                title: "定时通知判重豁免"
                hint: "同一条通知每天发送（例如 Q 群管家每天发的晚自习请假）时，命中下面任意一条就每天各建一份待办；其余消息判重照旧。留空的项表示不限。"
                FormField {
                    label: "群号 / 显示名"
                    placeholder: "如 123456 或 测试"
                    text: root.dedupPeer
                    onTextChanged: root.dedupPeer = text
                }
                FormField {
                    label: "发送者"
                    placeholder: "如 Q群管家"
                    text: root.dedupSender
                    onTextChanged: root.dedupSender = text
                }
                FormField {
                    label: "正文关键词"
                    placeholder: "如 晚自习请假"
                    text: root.dedupKeyword
                    onTextChanged: root.dedupKeyword = text
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    PressButton {
                        text: "添加豁免"
                        primary: true
                        onClicked: {
                            if (!root.bridge) return
                            if (root.bridge.addDedupExempt(root.dedupPeer,
                                                           root.dedupSender,
                                                           root.dedupKeyword)) {
                                root.dedupPeer = ""
                                root.dedupSender = ""
                                root.dedupKeyword = ""
                            }
                        }
                    }
                    Text {
                        Layout.fillWidth: true
                        text: "三项全留空不会保存；添加后立即生效，无需重启。"
                        color: Theme.faint
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeAux
                        wrapMode: Text.WordWrap
                    }
                }
                Repeater {
                    model: root.dedupExemptions
                    delegate: RowLayout {
                        required property int index
                        required property var modelData
                        Layout.fillWidth: true
                        spacing: 8
                        Text {
                            Layout.fillWidth: true
                            text: (modelData.peer ? "群:" + modelData.peer : "群:任意")
                                  + "　" + (modelData.sender ? "发送者:" + modelData.sender : "发送者:任意")
                                  + "　" + (modelData.keyword ? "含:" + modelData.keyword : "关键词:任意")
                            color: Theme.muted
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.fontSizeSmall
                            wrapMode: Text.WordWrap
                        }
                        PressButton {
                            text: "删除"
                            compact: true
                            danger: true
                            onClicked: if (root.bridge)
                                           root.bridge.removeDedupExempt(index)
                        }
                    }
                }
            }
                }  // scheduleForm
            }      // pageSchedule

            // ============ 页 5：日历订阅 ============
            Flickable {
                id: pageCalendar
                contentWidth: width
                contentHeight: calendarForm.implicitHeight + Theme.spacingSm
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                ColumnLayout {
                    id: calendarForm
                    width: pageCalendar.width
                    spacing: Theme.spacingMd

            SettingsGroup {
                title: "接入方式"
                hint: "三种方式指向同一份待办，可同时用。CalDAV 账户：原生提醒、可被系统日历显示；URL 订阅：只读、手机删不掉电脑数据；本地 ICS：一次性快照，测试用。"
                AppSelect {
                    objectName: "calendarModeSelect"
                    Layout.fillWidth: true
                    model: [
                        { key: "caldav", label: "CalDAV 账户（推荐 · 小米/鸿蒙原生日历）" },
                        { key: "url", label: "URL 订阅（只读，最干净）" },
                        { key: "ics", label: "本地 ICS 文件导入（一次性快照）" },
                        { key: "off", label: "关闭（不同步到手机）" },
                    ]
                    currentKey: root.syncMode
                    onSelected: (key, label) => {
                        root.syncMode = key
                        root.syncEnabled = (key === "caldav")
                    }
                }
            }

            SettingsGroup {
                title: "CalDAV 账户设置"
                hint: "仅「CalDAV 账户」模式需要。在电脑部署 Radicale 并加入 Tailscale 后填写；手机端用系统日历的「日程导入 → CalDAV 账户导入」连同一地址。保存后重启程序生效。"
                visible: root.syncMode === "caldav"
                AppCheckbox {
                    text: "启用 CalDAV 同步（默认关）"
                    checked: root.syncEnabled
                    onToggled: root.syncEnabled = checked
                }
                FormField {
                    label: "事件集合 URL（VEVENT，手机日历看这个）"
                    placeholder: "http://100.107.240.121:5232/localdigest/localdigest-events/"
                    text: root.syncEventUrl
                    onTextChanged: root.syncEventUrl = text
                }
                FormField {
                    label: "旧任务集合 URL（兼容字段，可留空）"
                    placeholder: "http://100.107.240.121:5232/localdigest/todos3/"
                    text: root.syncUrl
                    onTextChanged: root.syncUrl = text
                }
                RowLayout {
                    spacing: 8
                    FormField {
                        Layout.preferredWidth: 160
                        label: "用户名"
                        text: root.syncUser
                        onTextChanged: root.syncUser = text
                    }
                    FormField {
                        Layout.fillWidth: true
                        label: "密码"
                        password: true
                        text: root.syncPassword
                        onTextChanged: root.syncPassword = text
                    }
                }
                AppCheckbox {
                    text: "允许电脑→手机写入（下行，默认开）"
                    checked: root.syncDownlink
                    onToggled: root.syncDownlink = checked
                }
                AppCheckbox {
                    text: "允许手机→电脑回写（上行，默认关 · 即「不要回滚」）"
                    checked: root.syncUplink
                    onToggled: root.syncUplink = checked
                }
                RowLayout {
                    spacing: 8
                    Text {
                        text: "轮询间隔（秒）"
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeSmall
                    }
                    FormField {
                        Layout.preferredWidth: 90
                        placeholder: "30"
                        text: root.syncInterval
                        onTextChanged: root.syncInterval = text
                    }
                    Item { Layout.fillWidth: true }
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    PressButton {
                        text: "测试连接"
                        onClicked: root.testCalendarConnection()
                    }
                    Text {
                        Layout.fillWidth: true
                        text: root.connectionTestResult || ""
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeSmall
                        wrapMode: Text.WordWrap
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    PressButton {
                        text: "保存同步设置"
                        primary: true
                        onClicked: root.saveSyncSettings()
                    }
                    Item { Layout.fillWidth: true }
                }
            }

            SettingsGroup {
                title: "URL 订阅"
                hint: "仅「URL 订阅」模式用。在手机日历的「日程导入 → URL 导入日程」里添加下面的地址；数据由手机主动拉取，不会从本机外发。手机打不开时，把 .env 的 LOCALDIGEST_PUBLIC_URL 改成 Tailscale IP 或局域网 IP。"
                visible: root.syncMode === "url"
                RowLayout {
                    Layout.fillWidth: true
                    Text {
                        Layout.fillWidth: true
                        text: root.subscriptionUrl
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeSmall
                        elide: Text.ElideMiddle
                    }
                    PressButton {
                        text: "复制"
                        compact: true
                        onClicked: if (root.bridge) root.bridge.copyText(root.subscriptionUrl)
                    }
                    PressButton {
                        text: "打开"
                        compact: true
                        onClicked: if (root.bridge) root.bridge.openSubscription()
                    }
                }
            }

            SettingsGroup {
                title: "本地 ICS 文件"
                hint: "仅「本地 ICS 文件导入」模式用。导出后用手机文件管理器打开导入（一次性快照，不会自动更新）。"
                visible: root.syncMode === "ics"
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    PressButton {
                        text: "导出待办日历（.ics）"
                        onClicked: if (root.bridge) root.bridge.exportCalendarIcs()
                    }
                    Text {
                        Layout.fillWidth: true
                        text: "含全部有截止时间的待办；已完成带 [已完成] 前缀。"
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeSmall
                        wrapMode: Text.WordWrap
                    }
                }
            }

            SettingsGroup {
                title: "手机端怎么用"
                hint: "完成态用标题前缀 [已完成] 显示（手机日历的 VEVENT 没有勾选框）；请在电脑 GUI 勾选完成。"
                Text {
                    Layout.fillWidth: true
                    text: "小米/红米：日历 → ··· → 设置 → 日程导入 → CalDAV 账号导入，"
                          + "填事件集合 URL + 用户名密码；鸿蒙：日历 → 添加 → 导入日程 → 添加 CalDAV 日历。\n"
                          + "同步频率建议 15 分钟。⚠ 不要在手机上删日程：上行默认关，"
                          + "下轮同步会把该条目重新推送（复活），请在电脑端删除。"
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeSmall
                    wrapMode: Text.WordWrap
                    lineHeight: 1.5
                }
            }
                }  // calendarForm
            }      // pageCalendar

            // ============ 页 6：外观主题 ============
            Flickable {
                id: pageAppearance
                contentWidth: width
                contentHeight: appearanceForm.implicitHeight + Theme.spacingSm
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                ColumnLayout {
                    id: appearanceForm
                    width: pageAppearance.width
                    spacing: Theme.spacingMd

                    SettingsGroup {
                        title: "主题颜色"
                        hint: "选择一套品牌配色，界面与 logo 会立即一起切换；设置会自动保存。"
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: Theme.spacingSm

                            Repeater {
                                model: root.themeOptions
                                delegate: Rectangle {
                                    required property var modelData
                                    Layout.fillWidth: true
                                    Layout.preferredHeight: 52
                                    radius: Theme.radiusControl
                                    color: modelData.key === root.bridge.themeName
                                           ? Theme.accentSoft : Theme.surface
                                    border.width: modelData.key === root.bridge.themeName ? 2 : 1
                                    border.color: modelData.key === root.bridge.themeName
                                                  ? Theme.accent : Theme.border

                                    RowLayout {
                                        anchors.fill: parent
                                        anchors.leftMargin: Theme.spacingMd
                                        anchors.rightMargin: Theme.spacingMd
                                        spacing: Theme.spacingMd

                                        // 主题色圆点
                                        Rectangle {
                                            Layout.preferredWidth: 22
                                            Layout.preferredHeight: 22
                                            radius: 11
                                            color: modelData.color
                                            border.width: 1
                                            border.color: Theme.borderStrong
                                        }
                                        ColumnLayout {
                                            Layout.fillWidth: true
                                            spacing: 0
                                            Text {
                                                Layout.fillWidth: true
                                                text: modelData.label
                                                color: Theme.textMain
                                                font.family: Theme.fontFamily
                                                font.pixelSize: Theme.fontSizeBody
                                                font.weight: Theme.fontWeightMedium
                                            }
                                            Text {
                                                Layout.fillWidth: true
                                                text: modelData.key
                                                color: Theme.faint
                                                font.family: Theme.fontFamilyMono
                                                font.pixelSize: Theme.fontSizeCaption
                                            }
                                        }
                                        Text {
                                            visible: modelData.key === root.bridge.themeName
                                            text: "✓ 使用中"
                                            color: Theme.accent
                                            font.family: Theme.fontFamily
                                            font.pixelSize: Theme.fontSizeSmall
                                            font.weight: Theme.fontWeightSemibold
                                        }
                                    }
                                    TapHandler {
                                        onTapped: if (root.bridge) root.bridge.applyTheme(modelData.key)
                                    }
                                }
                            }
                        }
                    }
                }  // appearanceForm
            }      // pageAppearance
        }          // StackLayout sections
    }              // Row

    // ------------------------------------------------ 重要操作确认
    AppDialog {
        id: clearCollectedDialog
        objectName: "clearCollectedDialog"
        title: "清空已监听数据？"
        message: "将删除当前账号已采集的聊天记录、分析结果与待办，此操作不可恢复。"
        confirmText: "确认清空"
        cancelText: "取消"
        danger: true
        onConfirmed: if (root.bridge) root.bridge.clearCollected()
    }

    AppDialog {
        id: dedupeDialog
        objectName: "dedupeTodosDialog"
        title: "清理重复待办？"
        message: "会按内容合并重复的待办，保留最早一条。操作前请确认当前筛选范围。"
        confirmText: "开始清理"
        cancelText: "取消"
        onConfirmed: if (root.bridge) root.bridge.dedupeTodos()
    }

    // ------------------------------------------------ 取钥前「退出重登」确认
    // QQ/微信密钥只在登录/打开数据库的瞬间进入内存，重登后再取钥成功率最高。
    // 用户点「取钥解密」→ 弹此框 → 先去客户端退出重登 → 回到这里点「已重登，开始取钥」。
    AppDialog {
        id: decryptDialog
        objectName: "decryptReloginDialog"
        title: root.pendingDecryptPlatform === "qq" ? "QQ 取钥：请先退出重登" : "微信取钥：请先重新登录"
        message: root.pendingDecryptPlatform === "qq"
                 ? "请先在 QQ 里【退出登录 → 重新登录】要解密的账号（不用重启 QQ）。\n"
                   + "密钥只在登录瞬间传入，重登后回到本窗口点「已重登，开始取钥」，成功率最高。"
                 : "请确保微信已登录，最好先打开一次要解密账号的聊天窗口。\n"
                   + "准备好后点「已登录，开始取钥」进行内存取钥。"
        confirmText: root.pendingDecryptPlatform === "qq" ? "已重登，开始取钥" : "已登录，开始取钥"
        cancelText: "取消"
        onConfirmed: root.confirmDecrypt()
        onCanceled: root.pendingDecryptPlatform = ""
    }

}
