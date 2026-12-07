pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls

// LocalDigest 2.0 侧边导航（200px / 收起 64px）。
//
// 线性图标 18px、文字 14px、导航项 40px、间距 4px。
// 选中态：浅蓝底 + 品牌蓝文字 + 左侧 3px 指示条；不再使用高饱和蓝色铺满。
// model: [{ key, label, icon?, badge?, enabled? }]
Item {
    id: sidebar

    property var model: []
    property string currentKey: ""
    property string title: "LocalDigest"
    // 品牌语言（手册 Voice / Privacy）：点出「小安鱼篓」与本机私密。
    property string subtitle: "小安鱼篓 · 消息不出本机"
    property bool backgroundVisible: false
    property bool collapsed: false
    property bool showBrand: true

    signal selected(string key)

    implicitWidth: collapsed ? Theme.sidebarCollapsedWidth : Theme.sidebarWidth
    implicitHeight: 480

    Accessible.role: Accessible.Pane
    Accessible.name: title

    Rectangle {
        anchors.fill: parent
        visible: sidebar.backgroundVisible
        color: Theme.panelBg
    }

    function _key(item) {
        if (item === null || item === undefined) return ""
        return typeof item === "string" ? item : String(item.key || "")
    }
    function _label(item) {
        if (item === null || item === undefined) return ""
        return typeof item === "string" ? item : String(item.label || "")
    }
    function _icon(item) {
        return (typeof item === "object" && item !== null) ? String(item.icon || "") : ""
    }
    function _badge(item) {
        return (typeof item === "object" && item !== null) ? String(item.badge || "") : ""
    }
    function _enabled(item) {
        return !(typeof item === "object" && item !== null && item.enabled === false)
    }

    function focusItem(i) {
        if (i < 0 || i >= navRepeater.count) return
        var item = navRepeater.itemAt(i)
        if (item) item.forceActiveFocus()
    }

    function selectAt(i) {
        if (i < 0 || i >= model.length) return
        var item = model[i]
        if (!_enabled(item)) return
        currentKey = _key(item)
        selected(currentKey)
    }

    Column {
        anchors.fill: parent
        // 与内容区 contentFrame 使用同一 topMargin，使品牌名与页标题顶部对齐。
        anchors.topMargin: Theme.pageTopPadding
        anchors.bottomMargin: Theme.spacingLg
        spacing: Theme.spacingXl

        // 品牌区：展开时显示完整名称，收起时只留品牌标记。
        Item {
            visible: sidebar.showBrand
            width: parent.width
            // 与 AppPageHeader 同高，使品牌名与「待办」标题落在同一水平带。
            height: sidebar.collapsed ? Theme.navItemHeight : Theme.pageHeaderHeight

            Item {
                id: brandMark
                width: 30
                height: 30
                anchors.verticalCenter: parent.verticalCenter
                x: sidebar.collapsed ? (parent.width - width) / 2 : Theme.spacingMd
                Image {
                    anchors.fill: parent
                    // 随主题切换 logo（bamboo/pink/ink/blue 各一套配色）
                    source: Theme.logoSource
                    fillMode: Image.PreserveAspectFit
                    mipmap: true
                    smooth: true
                    asynchronous: true
                }
            }

            Column {
                visible: !sidebar.collapsed
                anchors.left: brandMark.right
                anchors.leftMargin: Theme.spacingSm
                anchors.verticalCenter: parent.verticalCenter
                spacing: 0

                Text {
                    text: sidebar.title
                    color: Theme.textMain
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeBody
                    font.weight: Theme.fontWeightSemibold
                    elide: Text.ElideRight
                    width: sidebar.width - brandMark.width - Theme.spacingMd * 2 - Theme.spacingSm
                }
                Text {
                    visible: sidebar.subtitle !== ""
                    text: sidebar.subtitle
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeAux
                    elide: Text.ElideRight
                    width: sidebar.width - brandMark.width - Theme.spacingMd * 2 - Theme.spacingSm
                }
            }
        }

        Column {
            width: parent.width
            spacing: Theme.navItemGap

            Repeater {
                id: navRepeater
                model: sidebar.model
                delegate: Item {
                    id: navItem
                    required property int index
                    required property var modelData

                    readonly property bool selected: sidebar.currentKey === sidebar._key(navItem.modelData)
                    readonly property bool itemEnabled: sidebar._enabled(navItem.modelData)
                    readonly property string itemLabel: sidebar._label(navItem.modelData)
                    readonly property string itemBadge: sidebar._badge(navItem.modelData)

                    width: sidebar.width
                    height: Theme.navItemHeight
                    opacity: itemEnabled ? 1.0 : 0.45
                    activeFocusOnTab: itemEnabled

                    Accessible.role: Accessible.Button
                    Accessible.name: navItem.itemLabel
                    Accessible.focusable: true

                    Keys.onUpPressed: sidebar.focusItem(navItem.index - 1)
                    Keys.onDownPressed: sidebar.focusItem(navItem.index + 1)
                    Keys.onSpacePressed: sidebar.selectAt(navItem.index)
                    Keys.onReturnPressed: sidebar.selectAt(navItem.index)

                    Rectangle {
                        anchors.fill: parent
                        anchors.leftMargin: sidebar.collapsed ? Theme.spacingXs : Theme.spacingSm
                        anchors.rightMargin: sidebar.collapsed ? Theme.spacingXs : Theme.spacingSm
                        radius: Theme.radiusControl
                        color: navItem.selected
                               ? Theme.accentSoft
                               : (navHover.hovered ? Theme.hoverOverlay : "transparent")
                        border.width: navItem.activeFocus ? 1 : 0
                        border.color: Theme.accent
                        Behavior on color { ColorAnimation { duration: Theme.durationHover } }
                    }

                    Rectangle {
                        visible: navItem.selected
                        width: 3
                        height: 16
                        radius: Theme.radiusPill
                        color: Theme.accent
                        anchors.left: parent.left
                        anchors.leftMargin: 2
                        anchors.verticalCenter: parent.verticalCenter
                    }

                    HoverHandler { id: navHover }

                    AppIcon {
                        id: navIcon
                        name: sidebar._icon(navItem.modelData)
                        width: Theme.navIconSize
                        height: Theme.navIconSize
                        color: navItem.selected ? Theme.accent
                             : (navHover.hovered ? Theme.textMain : Theme.muted)
                        anchors.verticalCenter: parent.verticalCenter
                        x: sidebar.collapsed ? (parent.width - width) / 2
                                             : Theme.spacingMd + Theme.spacingXs
                    }

                    Text {
                        visible: !sidebar.collapsed && navItem.itemLabel !== ""
                        anchors.left: navIcon.right
                        anchors.leftMargin: Theme.spacingSm
                        anchors.right: parent.right
                        anchors.rightMargin: Theme.spacingMd
                        anchors.verticalCenter: parent.verticalCenter
                        text: navItem.itemLabel
                        color: navItem.selected ? Theme.accent
                             : (navHover.hovered ? Theme.textMain : Theme.muted)
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeBody
                        font.weight: navItem.selected ? Theme.fontWeightSemibold
                                                       : Theme.fontWeightMedium
                        elide: Text.ElideRight
                    }

                    AppBadge {
                        visible: !sidebar.collapsed && navItem.itemBadge !== ""
                        anchors.right: parent.right
                        anchors.rightMargin: Theme.spacingMd
                        anchors.verticalCenter: parent.verticalCenter
                        text: navItem.itemBadge
                        tone: navItem.selected ? "accent" : "danger"
                    }

                    // 收起态：角标退化为小圆点，避免挤压图标。
                    Rectangle {
                        visible: sidebar.collapsed && navItem.itemBadge !== ""
                        width: 6
                        height: 6
                        radius: Theme.radiusPill
                        color: Theme.danger
                        anchors.top: parent.top
                        anchors.topMargin: 7
                        anchors.right: parent.right
                        anchors.rightMargin: 10
                    }

                    MouseArea {
                        anchors.fill: parent
                        enabled: navItem.itemEnabled
                        cursorShape: navItem.itemEnabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                        onClicked: sidebar.selectAt(navItem.index)
                    }

                    // 收起态 tooltip：保证图标模式仍然可辨识。
                    Popup {
                        visible: sidebar.collapsed && navHover.hovered && navItem.itemLabel !== ""
                        x: navItem.width + Theme.spacingSm
                        y: (navItem.height - height) / 2
                        padding: 6
                        closePolicy: Popup.NoAutoClose
                        background: Rectangle {
                            color: Theme.surface
                            radius: Theme.radiusSmall
                            border.width: 1
                            border.color: Theme.border
                        }
                        contentItem: Text {
                            text: navItem.itemLabel
                            color: Theme.textMain
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.fontSizeAux
                        }
                    }
                }
            }
        }
    }
}
