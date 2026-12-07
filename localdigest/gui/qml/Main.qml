pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls
import QtQuick.Effects

// LocalDigest 2.0 正式窗口壳。
//
// 布局：Fixed Sidebar + Adaptive Main Content
// - 顶部标题栏 36px
// - 左侧导航 200px（窗口不足 900px 时自动收起为 64px 图标模式）
// - 主内容最大宽度 1120px，左右内边距 28px，顶部间距 12px
// - 页面只负责内容，不再各自设置外边距
//
// 无边框/透明由 Python 侧 QmlWindow 设置；QML 只负责视觉与页面切换。
Item {
    id: root

    // 由 Python 侧 setInitialProperties() 在组件初始化时注入（早于子项创建）。
    property var bridge
    property int currentPage: 0
    property bool maximized: false
    readonly property int pageCount: 6
    readonly property int navMargin: maximized ? 0 : 12

    // 窗口宽度不足时自动进入图标模式，避免主内容被挤压。
    readonly property bool sidebarCollapsed: width < 900

    // 审批待办数 → 侧边栏角标（展开显数字、收起显红点）。
    // QML 只读取 bridge.pendingCount；刷新由 Python 侧窗口定时器与各页触发。
    property int approvalCount: root.bridge ? root.bridge.pendingCount : 0

    readonly property var navItems: [
        { key: "todos", label: "待办", icon: "list" },
        { key: "calendar", label: "日历", icon: "calendar" },
        { key: "approval", label: "审批", icon: "approval",
          badge: root.approvalCount > 0 ? String(root.approvalCount) : "" },
        { key: "ai", label: "AI 调试", icon: "ai" },
        { key: "runlog", label: "运行日志", icon: "terminal" },
        { key: "settings", label: "设置", icon: "settings" }
    ]

    // EvolveUI 组件的隐式全局依赖：组件内部用非限定 `theme.xxx` / `iconFont.name`。
    EThemeBridge { id: theme }
    FontLoader {
        id: iconFont
        source: "evolveui/fonts/Font Awesome 6 Free-Solid-900.otf"
    }

    function selectPage(index) {
        if (index >= 0 && index < pageCount) currentPage = index
        if (bridge) {
            if (index === 0) bridge.refreshTodos()
            else if (index === 1) bridge.refreshCalendar()
            else if (index === 2) bridge.refreshApprovals()
            else if (index === 3) bridge.refreshAi()
            else if (index === 4) bridge.refreshRunlog()
            else if (index === 5) bridge.loadSettings()
        }
    }

    function selectPageByKey(key) {
        for (var i = 0; i < navItems.length; i++) {
            if (navItems[i].key === key) {
                selectPage(i)
                return
            }
        }
    }

    // 首帧不播放过渡动画，避免启动时闪一下幕布。
    property bool themeReady: false

    // 主题切换过渡幕布：先用「新主题底色」遮住旧界面，换色完成后再淡出。
    // 深色（墨夜）与浅色之间切换时，几十个 Theme 绑定会在同一帧重算，
    // 直接跳变会有明显卡顿感；用幕布把这一帧藏起来，观感是平滑的渐变。
    Rectangle {
        id: themeVeil
        anchors.fill: panel
        z: 120
        color: Theme.panelBg
        opacity: 0
        visible: opacity > 0.001
        enabled: false   // 纯视觉层，不拦截鼠标
    }

    SequentialAnimation {
        id: themeTransition
        NumberAnimation {
            target: themeVeil; property: "opacity"
            from: 0; to: 1; duration: 130
            easing.type: Easing.OutCubic
        }
        ScriptAction { script: root.applyThemeNow() }
        NumberAnimation {
            target: themeVeil; property: "opacity"
            from: 1; to: 0; duration: 210
            easing.type: Easing.InCubic
        }
    }

    // 真正把外观值写进 Theme 单例（属性可写，只能从 QML 侧改）
    function applyThemeNow() {
        if (!root.bridge) return
        // 主题名先写：Theme.palette 是它的依赖属性，brand/accentSoft/surface
        // 等未赋值属性会随主题自动重算。注意下面的 accent/panelBg 赋值会
        // 打断各自的绑定，所以每次 applyTheme 都必须为当前主题重算并重新赋值。
        Theme.themeName = root.bridge.themeName
        // 墨夜是深色主题：isDark 必须先写，brand/accentSoft 等绑定色板才会切到深色
        Theme.isDark = root.bridge.isDarkTheme === true
        Theme.accent = root.bridge.accentColor
        Theme.accentHover = Qt.darker(root.bridge.accentColor, 1.12)
        Theme.accentPressed = Qt.darker(root.bridge.accentColor, 1.25)
        Theme.panelBg = root.bridge.bgColor
        Theme.fontSize = root.bridge.fontSize
    }

    // 外观设置 → Theme 单例。主题切换走过渡；字号/自定义色等即时变化直接应用。
    function applyTheme() {
        if (!root.bridge) return
        if (!themeReady || Theme.themeName === root.bridge.themeName) {
            applyThemeNow()
            themeReady = true
            return
        }
        // 幕布用新主题底色，遮挡住换色那一帧。
        themeVeil.color = root.bridge.bgColor
        if (themeTransition.running) themeTransition.stop()
        themeTransition.restart()
    }

    Connections {
        target: root.bridge
        function onAppearanceChanged() { root.applyTheme() }
        function onSettingsLoaded() { root.applyTheme() }
        function onOpenAiDebugRequested() { root.selectPage(3) }
    }

    Shortcut { sequence: "Ctrl+1"; onActivated: root.selectPage(0) }
    Shortcut { sequence: "Ctrl+2"; onActivated: root.selectPage(1) }
    Shortcut { sequence: "Ctrl+3"; onActivated: root.selectPage(2) }
    Shortcut { sequence: "Ctrl+4"; onActivated: root.selectPage(3) }
    Shortcut { sequence: "Ctrl+5"; onActivated: root.selectPage(4) }
    Shortcut { sequence: "Ctrl+6"; onActivated: root.selectPage(5) }
    // 全局新建任务：先切到待办页，再打开新建弹层。
    Shortcut {
        sequence: "Ctrl+N"
        onActivated: root.requestNewTask()
    }
    // 聚焦当前页面的搜索框（页面实现 focusSearch() 时生效）。
    Shortcut {
        sequence: "Ctrl+F"
        onActivated: root.focusCurrentSearch()
    }

    // 页面改为 Loader 懒加载：itemAt 拿到的是 Loader，真正页面在 .item。
    function pageItem(index) {
        var loader = pageStack.itemAt(index)
        return loader && loader.item ? loader.item : null
    }

    function requestNewTask() {
        root.selectPage(0)
        Qt.callLater(function () {
            var page = root.pageItem(0)
            if (page && typeof page.openNewTask === "function") page.openNewTask()
        })
    }

    function focusCurrentSearch() {
        var page = root.pageItem(pageStack.currentIndex)
        if (page && typeof page.focusSearch === "function") page.focusSearch()
    }

    // ------------------------------------------------------------ 面板 + 投影
    // 简约风：纯白面板不留圆角，边界交给 1px 细线；投影只保留极淡一层，
    // 仅用于在浅色桌面上辨认无边框窗口，不再制造"浮起卡片"的复杂感。
    Rectangle {
        id: panel
        anchors.fill: parent
        anchors.margins: root.navMargin
        radius: 0
        color: Qt.rgba(Theme.panelBg.r, Theme.panelBg.g, Theme.panelBg.b,
                       root.bridge ? root.bridge.panelOpacity : 0.97)
        border.width: 1
        border.color: Theme.border
    }

    MultiEffect {
        source: panel
        anchors.fill: panel
        z: -1
        visible: !root.maximized
        shadowEnabled: true
        shadowColor: Theme.shadow
        shadowOpacity: 0.10
        shadowBlur: 0.8
        blurMax: 32
        shadowVerticalOffset: 2
        autoPaddingEnabled: true
    }

    Item {
        id: pane
        anchors.fill: panel
        anchors.margins: root.maximized ? 0 : 1

        // -------------------------------------------------------- 标题栏
        Item {
            id: titleBar
            width: parent.width
            height: Theme.titleBarHeight

            // 标题栏与下方品牌/内容区之间的 1px 分隔线。
            Rectangle {
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.bottom: parent.bottom
                height: 1
                color: Theme.border
            }

            MouseArea {
                id: dragArea
                anchors.fill: parent
                anchors.rightMargin: winControls.width + Theme.spacingXl
                acceptedButtons: Qt.LeftButton

                // 按下先不进入系统拖动：否则系统 move loop 会吞掉双击。
                property real pressX: 0
                property real pressY: 0
                property bool moving: false

                onPressed: (mouse) => {
                    pressX = mouse.x
                    pressY = mouse.y
                    moving = false
                }
                onPositionChanged: (mouse) => {
                    if (!pressed || moving) return
                    if (Math.abs(mouse.x - pressX) + Math.abs(mouse.y - pressY) > 4) {
                        moving = true
                        if (root.bridge) root.bridge.startMove()
                    }
                }
                onReleased: moving = false
                onDoubleClicked: if (root.bridge) root.bridge.toggleMaximized()
            }

            // 品牌「LocalDigest」已下沉到侧栏顶部，与内容区「待办」标题
            // 处于同一水平带（简约原稿的并排对齐关系）。标题栏只保留窗口控制。
            // 左侧补一个轻量面包屑，填补拖动区的空白，提供方位感（纯呈现层）。
            Row {
                anchors.left: parent.left
                anchors.leftMargin: Theme.spacingLg
                anchors.verticalCenter: parent.verticalCenter
                spacing: Theme.spacingSm
                Text {
                    text: "工作区"
                    color: Theme.faint
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeSmall
                    anchors.verticalCenter: parent.verticalCenter
                }
                Text {
                    text: "/"
                    color: Theme.faint
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeSmall
                    anchors.verticalCenter: parent.verticalCenter
                }
                Text {
                    text: root.navItems[root.currentPage]
                          ? root.navItems[root.currentPage].label : ""
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeSmall
                    font.weight: Theme.fontWeightMedium
                    anchors.verticalCenter: parent.verticalCenter
                }
            }

            Row {
                id: winControls
                anchors.right: parent.right
                anchors.rightMargin: Theme.spacingSm
                anchors.verticalCenter: parent.verticalCenter
                spacing: Theme.spacing2xs

                AppIconButton {
                    iconName: "pin"
                    tooltip: "置顶 / 取消置顶"
                    active: root.bridge ? root.bridge.alwaysOnTop : false
                    buttonSize: 26
                    iconSize: 14
                    onClicked: if (root.bridge)
                        root.bridge.alwaysOnTop = !root.bridge.alwaysOnTop
                }
                AppIconButton {
                    iconName: "minimize"
                    tooltip: "最小化"
                    buttonSize: 26
                    iconSize: 14
                    onClicked: if (root.bridge) root.bridge.minimize()
                }
                AppIconButton {
                    iconName: root.maximized ? "restore" : "maximize"
                    tooltip: root.maximized ? "还原" : "最大化"
                    buttonSize: 26
                    iconSize: 14
                    onClicked: if (root.bridge) root.bridge.toggleMaximized()
                }
                AppIconButton {
                    iconName: "close"
                    tooltip: "关闭到托盘（托盘菜单可退出）"
                    danger: true
                    buttonSize: 26
                    iconSize: 14
                    onClicked: if (root.bridge) root.bridge.closeToTrayRequested()
                }
            }
        }

        // -------------------------------------------------------- 侧栏 + 主内容
        RowLayout {
            anchors.top: titleBar.bottom
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.bottom: parent.bottom
            spacing: 0

            AppSidebar {
                id: sidebar
                objectName: "appSidebar"
                Layout.preferredWidth: root.sidebarCollapsed
                                       ? Theme.sidebarCollapsedWidth : Theme.sidebarWidth
                Layout.fillHeight: true
                collapsed: root.sidebarCollapsed
                showBrand: true
                currentKey: root.navItems[root.currentPage].key
                model: root.navItems
                onSelected: (key) => root.selectPageByKey(key)
            }

            Item {
                id: contentHost
                Layout.fillWidth: true
                Layout.fillHeight: true

                // 侧栏与内容区之间的 1px 竖线：简约风靠线条分区，不用底色块。
                Rectangle {
                    anchors.left: parent.left
                    anchors.top: parent.top
                    anchors.bottom: parent.bottom
                    width: 1
                    color: Theme.border
                }

                Item {
                    id: contentFrame
                    objectName: "contentFrame"
                    width: Math.max(0, Math.min(Theme.contentMaxWidth,
                                                  contentHost.width - Theme.pagePadding * 2))
                    height: Math.max(0, contentHost.height
                                        - Theme.pageTopPadding - Theme.spacingMd)
                    anchors.horizontalCenter: parent.horizontalCenter
                    anchors.top: parent.top
                    anchors.topMargin: Theme.pageTopPadding

                    StackLayout {
                        id: pageStack
                        objectName: "pageStack"
                        anchors.fill: parent
                        currentIndex: root.currentPage

                        // 页面切换过渡：StackLayout 自身无动画，切换时让整页容器
                        // 轻微上移并淡入，避免 currentIndex 直接跳变的生硬感。
                        // 只作用于渲染（transform/opacity），不动布局与 currentIndex。
                        transform: Translate { id: pageShift; y: 0 }
                        onCurrentIndexChanged: {
                            pageFadeAnim.restart()
                            pageShiftAnim.restart()
                        }
                        NumberAnimation {
                            id: pageFadeAnim
                            target: pageStack
                            property: "opacity"
                            from: 0.4; to: 1.0
                            duration: Theme.durationTask
                            easing.type: Easing.OutCubic
                        }
                        NumberAnimation {
                            id: pageShiftAnim
                            target: pageShift
                            property: "y"
                            from: 12; to: 0
                            duration: Theme.durationTask
                            easing.type: Easing.OutCubic
                        }

                        // 后台常驻降载：只实例化当前页，其余页在切到时才创建。
                        // StackLayout 仍保留 6 个 item，外部按 count/currentIndex 探测不变。
                        Loader { active: root.currentPage === 0; sourceComponent: todosComponent }
                        Loader { active: root.currentPage === 1; sourceComponent: calendarComponent }
                        Loader { active: root.currentPage === 2; sourceComponent: approvalComponent }
                        Loader { active: root.currentPage === 3; sourceComponent: aiComponent }
                        Loader { active: root.currentPage === 4; sourceComponent: runlogComponent }
                        Loader { active: root.currentPage === 5; sourceComponent: settingsComponent }
                    }

                    Component {
                        id: todosComponent
                        TodosView {
                            bridge: root.bridge
                            onOpenMonitorSettings: {
                                root.selectPage(5)
                                Qt.callLater(function () {
                                    var page = root.pageItem(5)
                                    if (page && typeof page.selectSettingsSection === "function")
                                        page.selectSettingsSection(1)
                                })
                            }
                        }
                    }
                    Component {
                        id: calendarComponent
                        CalendarView { bridge: root.bridge }
                    }
                    Component {
                        id: approvalComponent
                        ApprovalView { bridge: root.bridge }
                    }
                    Component {
                        id: aiComponent
                        AIDebugView { bridge: root.bridge }
                    }
                    Component {
                        id: runlogComponent
                        RunlogView { bridge: root.bridge }
                    }
                    Component {
                        id: settingsComponent
                        SettingsView {
                            bridge: root.bridge
                            onOpenAiDebugRequested: root.selectPage(3)
                        }
                    }
                }
            }
        }
    }

    // ------------------------------------------------------------ Toast
    Rectangle {
        id: toastBox
        objectName: "toastBox"
        z: 300
        property bool errorTone: false
        anchors.horizontalCenter: panel.horizontalCenter
        y: panel.y + Theme.titleBarHeight + Theme.spacingSm
        width: Math.min(panel.width - 120, toastText.implicitWidth + 52)
        height: Theme.controlHeight
        radius: Theme.radiusPill
        // 成功与失败不只靠文案区分；深色底 + 状态点仍保持 AA 可读。
        color: errorTone ? Qt.rgba(0.45, 0.09, 0.09, 0.95)
                         : Qt.rgba(0.05, 0.31, 0.18, 0.95)
        opacity: 0

        function show(msg, isError) {
            errorTone = isError === true
            toastText.text = msg
            toastAnim.restart()
        }

        Row {
            anchors.centerIn: parent
            spacing: Theme.spacingSm

            Rectangle {
                width: 6
                height: 6
                radius: 3
                anchors.verticalCenter: parent.verticalCenter
                color: toastBox.errorTone ? Theme.danger : Theme.successBright
            }

            Text {
                id: toastText
                color: "white"
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSizeAux
                elide: Text.ElideRight
                width: Math.min(panel.width - 160, implicitWidth)
                horizontalAlignment: Text.AlignHCenter
            }
        }

        SequentialAnimation {
            id: toastAnim
            NumberAnimation { target: toastBox; property: "opacity"; to: 1; duration: Theme.durationDialog }
            PauseAnimation { duration: 1600 }
            NumberAnimation { target: toastBox; property: "opacity"; to: 0; duration: Theme.durationSlow }
        }
    }

    Connections {
        target: root.bridge
        function onToast(msg) { toastBox.show(msg, false) }
        function onError(msg) { toastBox.show(msg, true) }
    }

    Component.onCompleted: if (root.bridge) root.applyTheme()
}
