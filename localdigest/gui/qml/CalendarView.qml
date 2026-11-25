pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts

// 日历页：6×7 月历网格 + 所选日期的任务列表。
//
// 日期计算、选中日、今天标记、有待办标记全部来自 Bridge；
// 页面只负责视觉与交互。当天任务复用第四阶段的 TaskItem（隐藏行内操作）。
Item {
    id: root

    property var bridge

    readonly property var weekNames: ["一", "二", "三", "四", "五", "六", "日"]
    readonly property real cellWidth: Math.max(0, (calendarColumn.width
                                                   - Theme.spacingXs * 6) / 7)
    // 日期格保持固定尺寸；整页可滚动，不再靠压缩格子腾出列表空间。
    readonly property int dayHeight: Theme.calendarDayHeight

    Timer {
        interval: 8000
        running: root.visible && root.bridge
        repeat: true
        onTriggered: if (root.bridge) root.bridge.refreshCalendar()
    }

    Component.onCompleted: if (root.bridge) root.bridge.refreshCalendar()
    onVisibleChanged: if (visible && root.bridge) root.bridge.refreshCalendar()

    // 整页滚动：月历卡片、当天任务标题与任务列表一起滚，
    // 不再出现「日历钉死、只有下面列表能滑」的割裂感。
    Flickable {
        id: pageScroll
        objectName: "calendarPageScroll"
        anchors.fill: parent
        contentWidth: width
        contentHeight: pageColumn.implicitHeight + Theme.spacingMd
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        flickableDirection: Flickable.VerticalFlick

        ColumnLayout {
            id: pageColumn
            width: pageScroll.width
            spacing: Theme.spacingMd

        // ------------------------------------------------ 页头 + 翻月
        AppPageHeader {
            title: "日历"
            description: "查看每天的任务安排；点击日期查看当天待办。"

            AppIconButton {
                objectName: "prevMonthButton"
                iconName: "chevron-left"
                tooltip: "上个月"
                buttonSize: Theme.controlHeight
                onClicked: if (root.bridge) root.bridge.shiftMonth(-1)
            }
            Text {
                width: 104
                height: Theme.controlHeight
                horizontalAlignment: Text.AlignHCenter
                verticalAlignment: Text.AlignVCenter
                text: root.bridge ? root.bridge.calendarMonthTitle : ""
                color: Theme.textMain
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSizeBody
                font.weight: Theme.fontWeightSemibold
            }
            AppIconButton {
                objectName: "nextMonthButton"
                iconName: "chevron-right"
                tooltip: "下个月"
                buttonSize: Theme.controlHeight
                onClicked: if (root.bridge) root.bridge.shiftMonth(1)
            }
            AppButton {
                objectName: "todayButton"
                text: "今天"
                variant: "secondary"
                onClicked: if (root.bridge) root.bridge.goToday()
            }
        }

        // ------------------------------------------------ 月历卡片
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: calendarColumn.implicitHeight + Theme.cardPadding * 2
            radius: Theme.radiusCard
            color: Theme.surface
            border.width: 1
            border.color: Theme.border

            ColumnLayout {
                id: calendarColumn
                anchors.fill: parent
                anchors.margins: Theme.cardPadding
                spacing: Theme.spacingSm

                // 星期标题：与日期列共用 cellWidth 和间距，保证严格对齐。
                Row {
                    Layout.fillWidth: true
                    spacing: Theme.spacingXs

                    Repeater {
                        model: root.weekNames
                        delegate: Item {
                            required property string modelData
                            width: root.cellWidth
                            height: 24

                            Text {
                                anchors.centerIn: parent
                                text: modelData
                                color: Theme.faint
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.fontSizeAux
                                font.weight: Theme.fontWeightMedium
                            }
                        }
                    }
                }

                // 6 行 × 7 列；跨月格子由后端置空，不参与点击。
                Grid {
                    id: dateGrid
                    Layout.fillWidth: true
                    columns: 7
                    spacing: Theme.spacingXs

                    Repeater {
                        model: root.bridge ? root.bridge.calendarCells : []
                        delegate: CalendarDayCell {
                            required property int index
                            required property var modelData

                            width: root.cellWidth
                            height: root.dayHeight
                            day: modelData.day
                            label: modelData.label
                            inMonth: modelData.inMonth
                            isToday: modelData.isToday
                            hasTodos: modelData.hasTodos
                            selected: modelData.day !== ""
                                      && root.bridge
                                      && modelData.day === root.bridge.calendarSelectedDay
                            onDaySelected: (day) => {
                                if (root.bridge) root.bridge.selectDay(day)
                            }
                        }
                    }
                }
            }
        }

        // ------------------------------------------------ 当天任务
        RowLayout {
            Layout.fillWidth: true
            spacing: Theme.spacingSm

            Text {
                Layout.fillWidth: true
                text: root.bridge ? root.bridge.calendarDayHeader : ""
                color: Theme.textMain
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSizeBody
                font.weight: Theme.fontWeightSemibold
                elide: Text.ElideRight
            }

            Text {
                visible: dayList.count > 0
                text: dayList.count + " 项任务"
                color: Theme.faint
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSizeAux
            }
        }

        Item {
            Layout.fillWidth: true
            Layout.preferredHeight: Math.max(120, dayList.contentHeight + Theme.spacingSm)

            ListView {
                id: dayList
                anchors.fill: parent
                clip: true
                // 滚动统一交给外层 pageScroll：鼠标滚轮在任务区也能带动整页。
                interactive: false
                spacing: Theme.spacing2xs
                boundsBehavior: Flickable.StopAtBounds
                model: root.bridge ? root.bridge.calendarDayModel : null
                cacheBuffer: 300

                displaced: Transition {
                    NumberAnimation {
                        property: "y"; duration: Theme.durationTask
                        easing.type: Easing.OutCubic
                    }
                }
                remove: Transition {
                    NumberAnimation { property: "opacity"; to: 0; duration: Theme.durationTask }
                }

                delegate: Column {
                    id: dayDelegate
                    // 顶层 delegate 由 ListView 注入 model roles，需显式声明后透传给 TaskItem。
                    required property int index
                    required property string timeDivider
                    required property string title
                    required property string note
                    required property string sourceText
                    required property string sourceGroup
                    required property string sourceSender
                    required property string categoryText
                    required property string importanceText
                    required property string dueText
                    required property bool done
                    required property bool pinned
                    required property bool expanded
                    required property bool needReview
                    required property string timeExpr
                    required property string timeHint
                    width: dayList.width
                    spacing: dayDelegate.timeDivider !== "" ? Theme.spacingXs : 0

                    // 时间分割线：同一时刻的第一条任务上方出现「15:30 ——————」。
                    Item {
                        width: dayDelegate.width
                        height: dayDelegate.timeDivider !== "" ? dividerRow.implicitHeight : 0
                        visible: height > 0
                        RowLayout {
                            id: dividerRow
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.verticalCenter: parent.verticalCenter
                            spacing: Theme.spacingSm
                            Text {
                                text: dayDelegate.timeDivider
                                color: Theme.accent
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.fontSizeBody
                                font.weight: Theme.fontWeightSemibold
                            }
                            Rectangle {
                                Layout.fillWidth: true
                                height: 1
                                color: Theme.border
                            }
                        }
                    }

                    TaskItem {
                        width: dayDelegate.width
                        index: dayDelegate.index
                        title: dayDelegate.title
                        note: dayDelegate.note
                        sourceText: dayDelegate.sourceText
                        sourceGroup: dayDelegate.sourceGroup
                        sourceSender: dayDelegate.sourceSender
                        categoryText: dayDelegate.categoryText
                        importanceText: dayDelegate.importanceText
                        dueText: dayDelegate.dueText
                        done: dayDelegate.done
                        pinned: dayDelegate.pinned
                        expanded: dayDelegate.expanded
                        needReview: dayDelegate.needReview
                        timeExpr: dayDelegate.timeExpr
                        timeHint: dayDelegate.timeHint
                        // 日历只保留查看/勾选/展开，不显示置顶/编辑/更多。
                        showActions: false
                        animate: dayList.count <= 60
                        // 日历委托索引属于 calendarDayModel，走日历专用入口。
                        onDoneToggled: (row, done) => {
                            if (root.bridge) root.bridge.setCalendarDayDone(row, done)
                        }
                        onDetailToggled: (row) => {
                            if (root.bridge) root.bridge.toggleCalendarDayDetail(row)
                        }
                    }
                }
            }

            AppEmptyState {
                anchors.centerIn: parent
                width: Math.min(360, parent.width - Theme.spacing3xl)
                height: implicitHeight
                visible: dayList.count === 0
                icon: ""
                title: "当天没有任务"
                description: "选择其他日期查看，或前往待办页新建任务。"
                actionText: ""
            }
        }
        }   // pageColumn
    }       // pageScroll
}
