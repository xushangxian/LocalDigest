pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// 日期时间输入框：可以手敲，也可以点右侧日历按钮选日期 + 时分。
//
// 为什么要有它：截止时间 / 起始监听时间 / 发送时间都要填 "YYYY-MM-DD HH:mm"，
// 纯手敲既慢又容易格式错（之前设置页因为回填成时间戳，再保存直接解析失败）。
// 打开选择器时如果输入框是空的，默认落在「现在」。
Rectangle {
    id: field

    property alias text: input.text
    property string placeholderText: "YYYY-MM-DD HH:mm"
    // 允许留空（例如截止时间「留空 = 无」）
    property bool allowEmpty: true
    // 输出带「周X」后缀（AI 调试页的发送时间用这个格式）
    property bool showWeekday: false
    // 兼容旧调用：选择器现在固定居中于应用窗口，不再依赖字段在弹层中的深度。
    // 保留该属性，避免既有页面赋值时报「不存在的属性」。
    property bool popupAbove: false

    signal edited()
    signal accepted()

    implicitHeight: Theme.controlHeight
    radius: Theme.radiusControl
    color: Theme.surface
    border.width: 1
    border.color: input.activeFocus || popup.opened
                  ? Theme.accent
                  : (hoverHandler.hovered ? Theme.borderStrong : Theme.border)
    opacity: enabled ? 1.0 : 0.45
    Behavior on border.color { ColorAnimation { duration: Theme.durationHover } }

    HoverHandler { id: hoverHandler }

    TextInput {
        id: input
        anchors.left: parent.left
        anchors.right: pickButton.left
        anchors.top: parent.top
        anchors.bottom: parent.bottom
        anchors.leftMargin: 10
        anchors.rightMargin: 6
        verticalAlignment: TextInput.AlignVCenter
        color: Theme.textMain
        font.family: Theme.fontFamily
        font.pixelSize: Theme.fontSize
        font.weight: Theme.fontWeightRegular
        selectByMouse: true
        clip: true
        onTextChanged: field.edited()
        onAccepted: field.accepted()

        Accessible.role: Accessible.EditableText
        Accessible.name: field.placeholderText
    }

    Text {
        anchors.left: parent.left
        anchors.leftMargin: 10
        anchors.right: pickButton.left
        anchors.verticalCenter: parent.verticalCenter
        visible: input.text.length === 0
        text: field.placeholderText
        color: Theme.subtle
        font.family: Theme.fontFamily
        font.pixelSize: Theme.fontSize
        elide: Text.ElideRight
    }

    // 日历图标按钮（自绘，避免 Controls 图标在半透明窗口上的样式问题）
    Rectangle {
        id: pickButton
        width: 28
        height: Theme.controlHeight - 4
        anchors.right: parent.right
        anchors.rightMargin: 2
        anchors.verticalCenter: parent.verticalCenter
        radius: Theme.radiusControl - 2
        color: pickArea.containsMouse ? Theme.surfaceSunken : "transparent"
        Behavior on color { ColorAnimation { duration: Theme.durationHover } }

        // 简单的日历图形：外框 + 两根挂钉 + 一条横线
        Rectangle {
            anchors.centerIn: parent
            width: 14
            height: 13
            radius: 2
            color: "transparent"
            border.width: 1.2
            border.color: pickArea.containsMouse ? Theme.accent : Theme.muted
            Rectangle {
                width: parent.width
                height: 1.2
                y: 3
                color: pickArea.containsMouse ? Theme.accent : Theme.muted
            }
            Rectangle {
                width: 1.2
                height: 2.5
                x: 3
                y: -1.5
                color: pickArea.containsMouse ? Theme.accent : Theme.muted
            }
            Rectangle {
                width: 1.2
                height: 2.5
                x: parent.width - 4.2
                y: -1.5
                color: pickArea.containsMouse ? Theme.accent : Theme.muted
            }
        }

        MouseArea {
            id: pickArea
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: popup.opened ? popup.close() : field.openPicker()
        }
    }

    // ------------------------------------------------------------ 选择器
    property int viewYear: new Date().getFullYear()
    property int viewMonth: new Date().getMonth()      // 0-11
    property date selectedDate: new Date()
    readonly property var weekNames: ["一", "二", "三", "四", "五", "六", "日"]

    function pad2(n) { return n < 10 ? "0" + n : "" + n }

    function formatDate(d) {
        var out = d.getFullYear() + "-" + pad2(d.getMonth() + 1) + "-" + pad2(d.getDate())
                + " " + pad2(d.getHours()) + ":" + pad2(d.getMinutes())
        if (showWeekday) {
            var w = d.getDay() === 0 ? "日" : "一二三四五六"[d.getDay() - 1]
            out += " 周" + w
        }
        return out
    }

    function parseText(s) {
        s = (s || "").trim()
        // 容忍手敲时带上的「周X」后缀
        var m = /^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2}))?(?:\s*周[一二三四五六日])?$/.exec(s)
        if (!m) return null
        var d = new Date(parseInt(m[1]), parseInt(m[2]) - 1, parseInt(m[3]),
                         m[4] ? parseInt(m[4]) : 0, m[5] ? parseInt(m[5]) : 0)
        return isNaN(d.getTime()) ? null : d
    }

    // 打开选择器：空 → 落在「现在」（用户要的默认值），有值 → 定位到该时间
    function openPicker() {
        var d = parseText(input.text)
        if (d === null) {
            d = new Date()
            // 空输入框直接填上「现在」，省一次确认
            if (input.text.trim() === "") input.text = formatDate(d)
        }
        selectedDate = d
        viewYear = d.getFullYear()
        viewMonth = d.getMonth()
        syncTimeInputs()
        popup.open()
    }

    function commit() {
        // 用户可能改了时分输入框后直接点「确定」（未触发 editingFinished），先应用一次
        applyTimeInputs()
        input.text = formatDate(selectedDate)
        popup.close()
        field.accepted()
    }

    // ---- 具体时刻的可编辑输入 -------------------------------------------
    // 旧的时分行：4 个固定宽按钮 + 一段只读文字，在监听页两个日期框并排时
    // 弹层被压到 260px，按钮必然顶破边界且分钟只能 ±5 点选，无法直接输入。
    // 现在：时/分各自一个可编辑输入框（validator 限制范围），下方 4 个微调
    // 按钮改为平均分配整行宽度（Layout.fillWidth），窄弹层也不会越界。
    function clampHour(txt) {
        var h = parseInt(txt, 10)
        if (isNaN(h)) h = selectedDate.getHours()
        return Math.max(0, Math.min(23, h))
    }
    function clampMinute(txt) {
        var m = parseInt(txt, 10)
        if (isNaN(m)) m = selectedDate.getMinutes()
        return Math.max(0, Math.min(59, m))
    }
    // 输入框编辑完成后把时分写回 selectedDate（保留年月日），保持弹层与字段同步
    function applyTimeInputs() {
        var h = clampHour(hourInput.text)
        var m = clampMinute(minuteInput.text)
        var old = selectedDate
        selectedDate = new Date(old.getFullYear(), old.getMonth(), old.getDate(), h, m)
        hourInput.text = pad2(h)
        minuteInput.text = pad2(m)
    }
    // selectedDate 变化（点日历 / ±按钮 / 现在）后，把时分回填到输入框
    function syncTimeInputs() {
        hourInput.text = pad2(selectedDate.getHours())
        minuteInput.text = pad2(selectedDate.getMinutes())
    }

    // 当月网格：周一开头，6 行 × 7 列
    property var cells: {
        var out = []
        var first = new Date(viewYear, viewMonth, 1)
        // getDay(): 0=周日；换算成周一开头
        var lead = (first.getDay() + 6) % 7
        var start = new Date(viewYear, viewMonth, 1 - lead)
        for (var i = 0; i < 42; i++) {
            var d = new Date(start.getFullYear(), start.getMonth(), start.getDate() + i)
            out.push({
                date: d,
                day: d.getDate(),
                inMonth: d.getMonth() === viewMonth,
                isToday: d.toDateString() === new Date().toDateString(),
                isSelected: d.toDateString() === selectedDate.toDateString()
            })
        }
        return out
    }

    Popup {
        id: popup
        // 宽度取 300px 上限：小窗口下不会横向挤压，也不会比字段还宽。
        width: Math.min(300, Math.max(260, field.width))
        // 关键改动：日历是「日期选择器」而不是字段旁的气泡。
        // 之前用相对字段的 y 偏移，字段嵌在新建弹层深处时会把日历顶出面板/窗口顶部；
        // 现在直接以窗口覆盖层为参照居中，任何页面、任何窗口尺寸都完整可见。
        anchors.centerIn: Overlay.overlay
        padding: 8
        modal: true
        dim: false
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
        focus: true
        onClosed: input.forceActiveFocus()
        enter: Transition {
            NumberAnimation { property: "opacity"; from: 0; to: 1; duration: Theme.durationDialog }
        }
        exit: Transition {
            NumberAnimation { property: "opacity"; to: 0; duration: Theme.durationDialog }
        }
        background: Rectangle {
            color: Theme.surface
            radius: Theme.radiusCard
            border.width: 1
            border.color: Theme.borderStrong
        }
        contentItem: ColumnLayout {
            spacing: 4

            // 月份切换
            RowLayout {
                Layout.fillWidth: true
                spacing: 4
                PressButton {
                    text: "‹"
                    compact: true
                    onClicked: {
                        if (field.viewMonth === 0) { field.viewMonth = 11; field.viewYear -= 1 }
                        else field.viewMonth -= 1
                    }
                }
                Text {
                    Layout.fillWidth: true
                    horizontalAlignment: Text.AlignHCenter
                    text: field.viewYear + " 年 " + (field.viewMonth + 1) + " 月"
                    color: Theme.textMain
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeSmall
                    font.weight: Font.DemiBold
                }
                PressButton {
                    text: "›"
                    compact: true
                    onClicked: {
                        if (field.viewMonth === 11) { field.viewMonth = 0; field.viewYear += 1 }
                        else field.viewMonth += 1
                    }
                }
            }

            // 星期表头
            Grid {
                Layout.fillWidth: true
                columns: 7
                Repeater {
                    model: field.weekNames
                    delegate: Item {
                        id: weekCell
                        required property string modelData
                        width: (popup.width - popup.padding * 2) / 7
                        height: 16
                        Text {
                            anchors.centerIn: parent
                            text: weekCell.modelData
                            color: Theme.faint
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.fontSizeCaption
                        }
                    }
                }
            }

            // 日期格
            Grid {
                Layout.fillWidth: true
                columns: 7
                Repeater {
                    model: field.cells
                    delegate: Rectangle {
                        id: dayCell
                        required property var modelData
                        width: (popup.width - popup.padding * 2) / 7
                        height: 24
                        radius: Theme.radiusControl
                        color: modelData.isSelected ? Theme.accent
                             : (dayHover.hovered ? Theme.surfaceSunken : "transparent")
                        Behavior on color { ColorAnimation { duration: Theme.durationHover } }

                        HoverHandler { id: dayHover }

                        Text {
                            anchors.centerIn: parent
                            text: dayCell.modelData.day
                            color: dayCell.modelData.isSelected ? "white"
                                 : (dayCell.modelData.inMonth
                                    ? (dayCell.modelData.isToday ? Theme.accent : Theme.textMain)
                                    : Theme.faint)
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.fontSizeSmall
                            font.weight: dayCell.modelData.isToday ? Font.DemiBold : Font.Normal
                        }

                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                var old = field.selectedDate
                                field.selectedDate = new Date(
                                    dayCell.modelData.date.getFullYear(),
                                    dayCell.modelData.date.getMonth(),
                                    dayCell.modelData.date.getDate(),
                                    old.getHours(), old.getMinutes())
                                if (!dayCell.modelData.inMonth) {
                                    field.viewYear = dayCell.modelData.date.getFullYear()
                                    field.viewMonth = dayCell.modelData.date.getMonth()
                                }
                                field.syncTimeInputs()
                            }
                        }
                    }
                }
            }

            // 具体时刻：时/分可直接输入，也可点下方按钮微调。
            // 输入框与按钮全部用 Layout.fillWidth 平分整行，弹层再窄也不会越界。
            RowLayout {
                Layout.fillWidth: true
                spacing: 6
                Rectangle {
                    Layout.fillWidth: true
                    Layout.preferredHeight: Theme.controlHeight
                    radius: Theme.radiusControl
                    color: Theme.surfaceSunken
                    border.width: 1
                    border.color: hourInput.activeFocus ? Theme.accent : Theme.border
                    Behavior on border.color { ColorAnimation { duration: Theme.durationHover } }
                    TextInput {
                        id: hourInput
                        objectName: "timeHourInput"
                        anchors.fill: parent
                        anchors.leftMargin: 4
                        anchors.rightMargin: 4
                        verticalAlignment: TextInput.AlignVCenter
                        horizontalAlignment: TextInput.AlignHCenter
                        font.family: Theme.fontFamilyMono
                        font.pixelSize: Theme.fontSize
                        color: Theme.textMain
                        maximumLength: 2
                        validator: IntValidator { bottom: 0; top: 23 }
                        selectByMouse: true
                        onEditingFinished: field.applyTimeInputs()
                        onAccepted: field.applyTimeInputs()
                        Accessible.name: "小时"
                    }
                }
                Text {
                    text: ":"
                    color: Theme.textMain
                    font.family: Theme.fontFamilyMono
                    font.pixelSize: Theme.fontSize
                }
                Rectangle {
                    Layout.fillWidth: true
                    Layout.preferredHeight: Theme.controlHeight
                    radius: Theme.radiusControl
                    color: Theme.surfaceSunken
                    border.width: 1
                    border.color: minuteInput.activeFocus ? Theme.accent : Theme.border
                    Behavior on border.color { ColorAnimation { duration: Theme.durationHover } }
                    TextInput {
                        id: minuteInput
                        objectName: "timeMinuteInput"
                        anchors.fill: parent
                        anchors.leftMargin: 4
                        anchors.rightMargin: 4
                        verticalAlignment: TextInput.AlignVCenter
                        horizontalAlignment: TextInput.AlignHCenter
                        font.family: Theme.fontFamilyMono
                        font.pixelSize: Theme.fontSize
                        color: Theme.textMain
                        maximumLength: 2
                        validator: IntValidator { bottom: 0; top: 59 }
                        selectByMouse: true
                        onEditingFinished: field.applyTimeInputs()
                        onAccepted: field.applyTimeInputs()
                        Accessible.name: "分钟"
                    }
                }
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: 4
                PressButton {
                    Layout.fillWidth: true
                    text: "-1h"
                    compact: true
                    tooltip: "早一小时"
                    onClicked: {
                        var d = new Date(field.selectedDate.getTime() - 3600000)
                        field.selectedDate = d
                        field.syncTimeInputs()
                    }
                }
                PressButton {
                    Layout.fillWidth: true
                    text: "+1h"
                    compact: true
                    tooltip: "晚一小时"
                    onClicked: {
                        var d = new Date(field.selectedDate.getTime() + 3600000)
                        field.selectedDate = d
                        field.syncTimeInputs()
                    }
                }
                PressButton {
                    Layout.fillWidth: true
                    text: "-5m"
                    compact: true
                    tooltip: "早五分钟"
                    onClicked: {
                        var d = new Date(field.selectedDate.getTime() - 300000)
                        field.selectedDate = d
                        field.syncTimeInputs()
                    }
                }
                PressButton {
                    Layout.fillWidth: true
                    text: "+5m"
                    compact: true
                    tooltip: "晚五分钟"
                    onClicked: {
                        var d = new Date(field.selectedDate.getTime() + 300000)
                        field.selectedDate = d
                        field.syncTimeInputs()
                    }
                }
            }

            // 底部操作
            RowLayout {
                Layout.fillWidth: true
                spacing: 6
                PressButton {
                    text: "现在"
                    compact: true
                    onClicked: {
                        var now = new Date()
                        field.selectedDate = now
                        field.viewYear = now.getFullYear()
                        field.viewMonth = now.getMonth()
                        field.syncTimeInputs()
                    }
                }
                PressButton {
                    visible: field.allowEmpty
                    text: "清空"
                    compact: true
                    danger: true
                    onClicked: {
                        field.text = ""
                        popup.close()
                    }
                }
                Item { Layout.fillWidth: true }
                PressButton {
                    text: "取消"
                    compact: true
                    onClicked: popup.close()
                }
                PressButton {
                    text: "确定"
                    compact: true
                    primary: true
                    onClicked: field.commit()
                }
            }
        }
    }
}
