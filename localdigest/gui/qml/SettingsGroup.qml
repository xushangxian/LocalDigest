pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts

// 设置分组卡片：标题 + 说明 + 内容槽（default property）
Rectangle {
    id: group

    property string title: ""
    property string hint: ""
    default property alias content: body.data

    Layout.fillWidth: true
    implicitHeight: col.implicitHeight + Theme.cardPadding * 2
    radius: Theme.radiusCard
    color: Theme.surface
    border.width: 1
    border.color: Theme.border

    ColumnLayout {
        id: col
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: Theme.cardPadding
        spacing: Theme.fieldGap

        Text {
            visible: group.title !== ""
            text: group.title
            color: Theme.textMain
            font.family: Theme.fontFamily
            font.pixelSize: Theme.fontSizeSectionTitle
            font.weight: Theme.fontWeightSemibold
        }

        Text {
            visible: group.hint !== ""
            Layout.fillWidth: true
            text: group.hint
            color: Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.fontSizeAux
            lineHeight: Theme.lineHeightNormal
            wrapMode: Text.WordWrap
        }

        ColumnLayout {
            id: body
            Layout.fillWidth: true
            spacing: Theme.fieldGap
        }
    }
}
