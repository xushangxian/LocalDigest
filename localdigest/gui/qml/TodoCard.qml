pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import "evolveui/components" as Components

// 单个待办卡片（ListView delegate）：ECard 外观，信息按优先级分组。
//
// 视觉层次：标题 > 截止/来源（metaText）> 摘要（展开后）。
// 完成态三重编码：颜色（勾选圈变强调色）+ 图标（✓）+ 文字（“已完成”）。
//
// 结构：根节点是普通 Item，ECard 只当背景/阴影铺满，内容放在一个**宽度直接绑定**
// 的 Column 里。不能用「ECard 直接包内容」的写法——那时卡片高度由内部
// ColumnLayout 算，要等一次布局 polish 才是真实值（首次只有 32px）。委托在
// 切页/刷新撞在一起创建时，ListView 会按 32px 排一次，之后不再重排，卡片互相重叠
// （用户实测「切到审批页正好有卡片进入，挡住了第一条」）。宽度一绑定，Text 的
// 换行高度在创建时就能算出来，高度从第一帧起就是对的。
Item {
    id: card

    required property int index
    // Qt 6 推荐用法：delegate 的 model role 声明为 required property，
    // 绑定更快，qmllint 也能做类型检查。
    required property string title
    required property string note
    required property string sourceText
    required property string sourceGroup
    required property string sourceSender
    required property string metaText
    required property bool done
    required property bool pinned
    required property bool expanded
    property var bridge
    // 日历页只展示 + 展开详情，不显示置顶/编辑/删除（与 Widgets 日历一致）
    property bool showActions: true
    // 列表很长时关掉逐项入场动画：每张卡都有自己的 opacity/scale 动画，
    // 一次性创建几十个委托时它们会和首个渲染帧抢时间（任务书第 4 步的降级点）。
    property bool animate: true

    signal editRequested(int row)
    // 勾选/展开由页面接管：日历页的委托索引属于 calendarDayModel，
    // 不能直接用待办页的行号调 bridge（会静默操作错行）。
    signal doneToggled(int row, bool done)
    signal detailToggled(int row)

    width: ListView.view ? ListView.view.width : 400
    // 高度完全由内容 Column 推出，同一帧内就有确定值
    implicitHeight: content.implicitHeight + Theme.spacingMd * 2
    height: implicitHeight

    transformOrigin: Item.Center

    // 入场动画由委托自己驱动（不放进 ListView.add Transition，原因见 TodosView）。
    // OutBack 提供弹簧回弹手感，且终点明确、时长可控（≤300ms）。
    opacity: animate ? 0 : 1
    scale: animate ? 0.94 : 1
    Component.onCompleted: if (animate) enterAnim.start()
    ParallelAnimation {
        id: enterAnim
        NumberAnimation {
            target: card; property: "opacity"; from: 0; to: 1
            duration: Theme.durationEnter; easing.type: Easing.OutCubic
        }
        NumberAnimation {
            target: card; property: "scale"; from: 0.94; to: 1.0
            duration: Theme.durationEnter; easing.type: Easing.OutBack
        }
    }

    HoverHandler { id: hover }

    // 背景与阴影：ECard 铺满，内容画在它上面
    Components.ECard {
        anchors.fill: parent
        padding: 0
        radius: Theme.radiusCard
        cardColor: Theme.surface
        shadowEnabled: true
        // 悬停时抬一层：0.18 → 0.30 的阴影透明度（MultiEffect 用颜色 alpha）
        shadowColor: Qt.rgba(Theme.shadow.r, Theme.shadow.g, Theme.shadow.b,
                             hover.hovered ? 0.30 : 0.18)
        Behavior on shadowColor { ColorAnimation { duration: Theme.durationFast } }
    }

    Column {
        id: content
        x: Theme.spacingMd
        y: Theme.spacingMd
        width: Math.max(0, card.width - Theme.spacingMd * 2)
        spacing: Theme.spacingSm

        // ------------------------------------------------ 头部：勾选 + 标题 + 操作
        RowLayout {
            width: parent.width
            spacing: Theme.spacingSm

            // 勾选：视觉 22px，热区 32px（触控目标下限）
            Item {
                id: checkHit
                implicitWidth: Theme.touchTarget
                implicitHeight: Theme.touchTarget
                Layout.alignment: Qt.AlignTop

                Rectangle {
                    id: circle
                    anchors.centerIn: parent
                    width: 22
                    height: 22
                    radius: 11
                    color: card.done ? Theme.accent : "transparent"
                    border.width: card.done ? 0 : 1.5
                    border.color: hover.hovered ? Theme.accent : Theme.faint
                    Behavior on color { ColorAnimation { duration: Theme.durationFast } }
                    Behavior on border.color { ColorAnimation { duration: Theme.durationFast } }

                    Text {
                        anchors.centerIn: parent
                        text: "✓"
                        color: "white"
                        font.pixelSize: 12
                        font.weight: Font.Bold
                        opacity: card.done ? 1 : 0
                        Behavior on opacity { NumberAnimation { duration: Theme.durationFast } }
                    }
                }

                SequentialAnimation {
                    id: pop
                    NumberAnimation { target: checkHit; property: "scale"; to: 0.82; duration: 70 }
                    NumberAnimation {
                        target: checkHit; property: "scale"; to: 1.0
                        duration: 160; easing.type: Easing.OutBack
                    }
                }

                MouseArea {
                    anchors.fill: parent
                    cursorShape: Qt.PointingHandCursor
                    onClicked: {
                        pop.restart()
                        card.doneToggled(card.index, !card.done)
                    }
                }
            }

            ColumnLayout {
                Layout.fillWidth: true
                // 右侧操作按钮宽度固定，窗口变窄时靠这一列让步（标题/元信息都能缩）。
                Layout.minimumWidth: 0
                Layout.alignment: Qt.AlignTop
                spacing: 2

                Text {
                    id: titleText
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    text: card.title
                    // 完成态：颜色 + 删除线（图标与文字在下方/左侧共同编码）
                    color: card.done ? Theme.faint : Theme.textMain
                    font.family: Theme.fontFamily
                    // 卡片是信息密度最高的区域：比正文小一档，层次靠字重/颜色
                    font.pixelSize: Math.max(Theme.fontSizeCaption, Theme.fontSize - 1)
                    font.weight: card.pinned ? Font.DemiBold : Font.Normal
                    font.strikeout: card.done
                    elide: Text.ElideRight
                    textFormat: Text.PlainText
                    Behavior on color { ColorAnimation { duration: Theme.durationFast } }

                    MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: card.detailToggled(card.index)
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: Theme.spacingXs

                    Text {
                        visible: card.metaText !== ""
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        text: card.metaText
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeCaption
                        elide: Text.ElideRight
                        textFormat: Text.PlainText
                    }

                    // 状态标签：颜色+图标之外，再用文字明确状态
                    Rectangle {
                        visible: card.pinned
                        implicitWidth: pinLabel.implicitWidth + 12
                        implicitHeight: 18
                        radius: Theme.radiusPill
                        color: Qt.rgba(Theme.accent.r, Theme.accent.g, Theme.accent.b, 0.12)
                        Text {
                            id: pinLabel
                            anchors.centerIn: parent
                            text: "置顶"
                            color: Theme.accent
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.fontSizeCaption
                            font.weight: Font.DemiBold
                        }
                    }
                    Rectangle {
                        visible: card.done
                        implicitWidth: doneLabel.implicitWidth + 12
                        implicitHeight: 18
                        radius: Theme.radiusPill
                        color: Qt.rgba(Theme.success.r, Theme.success.g, Theme.success.b, 0.12)
                        Text {
                            id: doneLabel
                            anchors.centerIn: parent
                            text: "已完成"
                            color: Theme.success
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.fontSizeCaption
                            font.weight: Font.DemiBold
                        }
                    }
                }
            }

            Row {
                Layout.alignment: Qt.AlignTop
                spacing: 2
                visible: card.showActions
                width: card.showActions ? implicitWidth : 0

                PressButton {
                    text: card.pinned ? "取消置顶" : "置顶"
                    compact: true
                    height: Theme.touchTarget
                    active: card.pinned
                    onClicked: if (card.bridge) card.bridge.toggleTodoPinned(card.index)
                }
                PressButton {
                    text: "编辑"
                    compact: true
                    height: Theme.touchTarget
                    onClicked: card.editRequested(card.index)
                }
                PressButton {
                    text: "删除"
                    compact: true
                    height: Theme.touchTarget
                    danger: true
                    onClicked: if (card.bridge) card.bridge.deleteTodo(card.index)
                }
            }
        }

        // ------------------------------------------------ 详情：高度 + 透明度过渡
        Item {
            width: parent.width
            height: card.expanded ? detailCol.implicitHeight : 0
            clip: true
            Behavior on height {
                NumberAnimation { duration: Theme.durationBase; easing.type: Easing.OutCubic }
            }

            Column {
                id: detailCol
                width: parent.width
                spacing: Theme.spacingXs
                opacity: card.expanded ? 1 : 0
                Behavior on opacity { NumberAnimation { duration: Theme.durationBase } }

                // 要点里的报名/详情链接渲染成可点击超链接：单击打开浏览器，
                // 右键复制，文字也可选中复制（LinkText）。
                LinkText {
                    visible: card.note !== ""
                    width: parent.width
                    text: "要点  " + card.note
                    color: Theme.muted
                    fontPixelSize: Theme.fontSizeSmall
                    onLinkActivated: (url) => { if (card.bridge) card.bridge.openUrl(url) }
                    onLinkCopied: (url) => { if (card.bridge) card.bridge.copyText(url) }
                }
                // 原文里的报名/表单链接同样渲染成可点击超链接：单击用默认
                // 浏览器打开，右键复制；不再需要手动选中粘贴。
                LinkText {
                    visible: card.sourceText !== ""
                    width: parent.width
                    text: "原文  " + card.sourceSender + "：" + card.sourceText
                    color: Theme.faint
                    fontPixelSize: Theme.fontSizeSmall
                    onLinkActivated: (url) => { if (card.bridge) card.bridge.openUrl(url) }
                    onLinkCopied: (url) => { if (card.bridge) card.bridge.copyText(url) }
                }
                Text {
                    visible: card.sourceGroup !== ""
                    width: parent.width
                    text: "来源  " + card.sourceGroup
                    color: Theme.faint
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeCaption
                    textFormat: Text.PlainText
                }
            }
        }
    }
}
