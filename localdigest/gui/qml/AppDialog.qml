pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import QtQuick.Window

// LocalDigest 2.0 统一对话框壳。
//
// 不用 Controls.Dialog：无边框半透明窗口下平台默认背景不可控。
// 这里显式画遮罩 + 面板；内容通过默认属性传入。
// 状态：closed / opened / focus / disabled（按钮）。
FocusScope {
    id: dialog

    property bool opened: false
    property string title: ""
    property string message: ""
    property string confirmText: "确定"
    property string cancelText: "取消"
    property bool danger: false
    property bool dismissOnScrim: true
    // 表单型弹层可设 false：由调用方校验通过后再 close()。
    property bool closeOnConfirm: true
    property bool closeOnCancel: true
    // 长表单（例如来源原文很多时）不能把底部按钮顶出屏幕：主体区单独滚动，
    // 面板高度封顶，页脚按钮始终留在可视区。
    property int maxBodyHeight: 260
    readonly property int maxPanelHeight: Math.max(240, parent.height - Theme.spacing3xl)
    default property alias content: body.data

    signal confirmed()
    signal canceled()

    property var previousFocusItem: null

    anchors.fill: parent
    z: 1000
    visible: opacity > 0
    opacity: opened ? 1 : 0
    focus: opened
    Behavior on opacity { NumberAnimation { duration: Theme.durationDialog; easing.type: Easing.OutCubic } }

    Accessible.role: Accessible.Dialog
    Accessible.name: title

    function open() {
        var win = dialog.Window.activeWindow
        previousFocusItem = win ? win.activeFocusItem : null
        opened = true
        Qt.callLater(function () {
            if (confirmButton) confirmButton.forceActiveFocus()
        })
    }

    function close() {
        opened = false
        if (previousFocusItem && typeof previousFocusItem.forceActiveFocus === "function") {
            previousFocusItem.forceActiveFocus()
        }
        previousFocusItem = null
    }

    Keys.onEscapePressed: {
        canceled()
        if (closeOnCancel) close()
    }

    Rectangle {
        anchors.fill: parent
        color: Theme.scrim

        MouseArea {
            anchors.fill: parent
            onClicked: if (dialog.dismissOnScrim) {
                dialog.canceled()
                if (dialog.closeOnCancel) dialog.close()
            }
        }
    }

    Rectangle {
        id: panel
        width: Math.min(parent.width - Theme.spacing3xl, Theme.dialogWidth)
        height: Math.min(content.implicitHeight + Theme.cardPadding * 2,
                         dialog.maxPanelHeight)
        anchors.centerIn: parent
        radius: Theme.radiusPanel
        color: Theme.surface
        border.width: 1
        border.color: Theme.borderStrong
        scale: dialog.opened ? 1.0 : 0.98
        Behavior on scale { NumberAnimation { duration: Theme.durationDialog; easing.type: Easing.OutCubic } }

        // 吞掉面板空白处点击，避免误触遮罩关闭。
        MouseArea { anchors.fill: parent }

        ColumnLayout {
            id: content
            anchors.fill: parent
            anchors.margins: Theme.cardPadding
            spacing: Theme.formGap

            Text {
                visible: dialog.title !== ""
                Layout.fillWidth: true
                Layout.rightMargin: Theme.touchTarget
                text: dialog.title
                color: Theme.textMain
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSizeSectionTitle
                font.weight: Theme.fontWeightSemibold
                wrapMode: Text.WordWrap
            }

            Text {
                visible: dialog.message !== ""
                Layout.fillWidth: true
                text: dialog.message
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSizeBody
                lineHeight: Theme.lineHeightNormal
                wrapMode: Text.WordWrap
            }

            Flickable {
                id: bodyScroll
                Layout.fillWidth: true
                Layout.fillHeight: true
                implicitHeight: Math.min(body.implicitHeight, dialog.maxBodyHeight)
                clip: true
                contentWidth: width
                contentHeight: body.implicitHeight
                boundsBehavior: Flickable.StopAtBounds

                ColumnLayout {
                    id: body
                    width: bodyScroll.width
                    spacing: Theme.fieldGap
                }
            }

            RowLayout {
                Layout.fillWidth: true
                Layout.topMargin: Theme.spacingSm
                spacing: Theme.fieldGap

                Item { Layout.fillWidth: true }

                AppButton {
                    text: dialog.cancelText
                    variant: "secondary"
                    onClicked: {
                        dialog.canceled()
                        if (dialog.closeOnCancel) dialog.close()
                    }
                }
                AppButton {
                    id: confirmButton
                    text: dialog.confirmText
                    variant: dialog.danger ? "danger" : "primary"
                    onClicked: {
                        dialog.confirmed()
                        if (dialog.closeOnConfirm) dialog.close()
                    }
                }
            }
        }

        // 固定关闭入口：正文再长也不会把关闭按钮挤出可视区。
        Rectangle {
            anchors.top: parent.top
            anchors.right: parent.right
            anchors.margins: 6
            width: Theme.touchTarget
            height: Theme.touchTarget
            radius: Theme.radiusSmall
            color: closeArea.containsMouse ? Theme.hoverOverlay : "transparent"

            Text {
                anchors.centerIn: parent
                text: "×"
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSizeSectionTitle
            }

            MouseArea {
                id: closeArea
                anchors.fill: parent
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onClicked: {
                    dialog.canceled()
                    if (dialog.closeOnCancel) dialog.close()
                }
            }
        }
    }
}
