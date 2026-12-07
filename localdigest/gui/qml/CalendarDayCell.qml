pragma ComponentBehavior: Bound
import QtQuick

// LocalDigest 2.0 日历单元格。
//
// 状态优先级：选中 > 今天 > 有待办 > 普通。
// - 选中：品牌强调色实底 + 白字（Active 最明显）
// - 今天：亮品牌蓝底 + 深墨字（白字对比度不足，不能直接用白）
// - 有待办：透明底 + 底部小圆点
// - 非当前月：透明留白，不参与点击
Rectangle {
    id: cell

    property string day: ""
    property string label: ""
    property bool inMonth: false
    property bool isToday: false
    property bool hasTodos: false
    property bool selected: false

    signal daySelected(string day)

    readonly property bool clickable: inMonth && day !== ""

    implicitWidth: 64
    implicitHeight: Theme.calendarDayHeight
    radius: Theme.radiusControl
    // 与待办页一致的沉稳强调色：今天只用浅底 + 深蓝字，不用亮品牌蓝铺满。
    color: selected
           ? Theme.accent
           : (isToday
              ? Theme.accentSoft
              : (clickable && hover.hovered ? Theme.hoverOverlay : "transparent"))
    border.width: activeFocus || selected ? 1 : 0
    border.color: selected ? Theme.accent : Theme.border
    activeFocusOnTab: clickable

    Accessible.role: Accessible.Button
    Accessible.name: day
    Accessible.description: hasTodos ? "有任务" : ""
    Accessible.focusable: clickable

    Keys.onSpacePressed: if (clickable) cell.daySelected(cell.day)
    Keys.onReturnPressed: if (clickable) cell.daySelected(cell.day)
    Keys.onEnterPressed: if (clickable) cell.daySelected(cell.day)

    Behavior on color { ColorAnimation { duration: Theme.durationHover } }

    HoverHandler { id: hover }

    Text {
        anchors.centerIn: parent
        text: cell.label
        visible: cell.label !== ""
        // 选中态是强调色实底：浅色主题白字、深色主题（墨夜）深墨字，统一走 onAccent。
        color: cell.selected ? Theme.accentText
             : (cell.isToday ? Theme.accent
                             : (cell.inMonth ? Theme.textMain : Theme.subtle))
        opacity: cell.inMonth ? 1.0 : 0.75
        font.family: Theme.fontFamily
        font.pixelSize: Theme.fontSizeBody
        font.weight: cell.selected || cell.isToday || cell.hasTodos
                     ? Theme.fontWeightSemibold : Theme.fontWeightRegular
    }

    Rectangle {
        visible: cell.hasTodos
        width: 5
        height: 5
        radius: Theme.radiusPill
        color: cell.selected ? Theme.accentText : Theme.accent
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.bottom: parent.bottom
        anchors.bottomMargin: 5
    }

    MouseArea {
        anchors.fill: parent
        enabled: cell.clickable
        cursorShape: cell.clickable ? Qt.PointingHandCursor : Qt.ArrowCursor
        onClicked: if (cell.clickable) {
            cell.forceActiveFocus()
            cell.daySelected(cell.day)
        }
    }
}
