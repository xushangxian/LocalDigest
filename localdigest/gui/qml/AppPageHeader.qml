pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts

// LocalDigest 2.0 统一页头：标题 15/600 + 描述 11 + 右侧操作区，固定 48px 高。
// 所有页面使用同一个左侧起点和同一条基线，页面切换时不产生跳动。
RowLayout {
    id: header

    property string title: ""
    property string description: ""
    default property alias actions: actionRow.data

    Layout.fillWidth: true
    // 固定页头高度：描述 1 行或 2 行都不改变下方工具栏/列表的起点。
    Layout.preferredHeight: Theme.pageHeaderHeight
    spacing: Theme.spacingLg

    ColumnLayout {
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        spacing: Theme.spacingXs

        Text {
            Layout.fillWidth: true
            text: header.title
            color: Theme.textMain
            font.family: Theme.fontFamily
            font.pixelSize: Theme.fontSizePageTitle
            font.weight: Theme.fontWeightSemibold
            elide: Text.ElideRight
        }

        Text {
            visible: header.description !== ""
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            text: header.description
            color: Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.fontSizeAux
            lineHeight: Theme.lineHeightNormal
            wrapMode: Text.WordWrap
            maximumLineCount: 2
            elide: Text.ElideRight
        }
    }

    Row {
        id: actionRow
        Layout.alignment: Qt.AlignVCenter
        spacing: Theme.spacingSm
    }
}
