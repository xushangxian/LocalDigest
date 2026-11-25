// EInput.qml
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Effects

Item {
    id: root
    width: 240
    height: 40

    // === 接口属性 & 信号 ===
    property alias text: textField.text
    property alias placeholderText: textField.placeholderText
    property bool readOnly: false
    property bool passwordField: false
    property bool passwordVisible: false
    signal accepted()  // 输入回车触发

    // === 样式属性 ===
    // 上游默认 16px，在本应用 14px 正文密度里偏大；宿主可按 token 覆盖。
    property int fontSize: 14
    property int fontWeight: Font.Normal
    property string fontFamily: ""
    property real radius: 10
    property string showPasswordSymbol: "👁"
    property string hidePasswordSymbol: "🙈"
    // 上游把 placeholder 也用 textColor，占位符和真实输入无法区分；
    // 单独暴露出来，宿主应传主题里更浅的一档颜色。
    property color placeholderColor: theme.textColor
    // LocalDigest 2.0：把背景/边框/文字/焦点色暴露出来，避免页面各写一套。
    property color textColor: theme.textColor
    property color backgroundColor: theme.secondaryColor
    property color borderColor: theme.borderColor
    property color hoverBorderColor: theme.focusColor
    property color focusBorderColor: theme.focusColor
    property bool shadowEnabled: true
    // 右侧留白：搜索框放清空按钮时由宿主增加。
    property int contentRightInset: 0
    readonly property bool hovered: hoverHandler.hovered
    property int hoverDuration: 150

    HoverHandler { id: hoverHandler }

    // === 状态属性 ===
    // 注意：这里**不能**再声明 `property bool enabled`。Item 本身已有 enabled，
    // 重复声明会让 TextField 的 `enabled: root.enabled` 绑定成自引用，Qt 6
    // 装载时进入无限重算（进程挂死不报错）。直接用 Item.enabled 即可。
    property bool backgroundVisible: true  // 背景显示控制

    Accessible.role: Accessible.EditableText
    Accessible.name: root.placeholderText

    // 宿主（AppInput 包装层）需要把焦点转给内部 TextField。
    function focusInput() { textField.forceActiveFocus() }

    // === 背景与阴影 ===
    MultiEffect {
        source: background
        anchors.fill: background
        visible: root.shadowEnabled
        shadowEnabled: root.shadowEnabled
        shadowColor: theme.shadowColor
        shadowBlur: theme.shadowBlur
        shadowHorizontalOffset: theme.shadowXOffset
        shadowVerticalOffset: theme.shadowYOffset
    }

    Rectangle {
        id: background
        anchors.fill: parent
        radius: root.radius
        border.width: root.backgroundVisible ? 1 : 0
        border.color: textField.activeFocus
                      ? root.focusBorderColor
                      : (root.hovered ? root.hoverBorderColor : root.borderColor)
        color: root.backgroundVisible ? root.backgroundColor : "transparent"
        opacity: root.enabled ? 1.0 : 0.6
        Behavior on border.color { ColorAnimation { duration: root.hoverDuration } }
    }

    // === 内容布局 ===
    RowLayout {
        id: layout
        anchors.fill: parent
        // 只留左右留白：上下留白交给 TextField 自己的垂直居中。
        // 上游四面都留 8px，在 34px 高的控件里内容区只剩 18px，再叠加
        // TextField 默认的内边距后文字被裁掉上半截（宿主设 fontSize 越小越明显）。
        anchors.leftMargin: 10
        anchors.rightMargin: 10 + root.contentRightInset
        anchors.topMargin: 0
        anchors.bottomMargin: 0
        spacing: 6

        // === 输入框主体 ===
        TextField {
            id: textField
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.alignment: Qt.AlignVCenter

            font.family: root.fontFamily
            font.pixelSize: root.fontSize
            font.weight: root.fontWeight
            color: root.textColor
            placeholderTextColor: root.placeholderColor
            readOnly: root.readOnly
            enabled: root.enabled
            // 行高由布局决定：Basic 样式默认的 6px 上下内边距会把 34px 控件里的
            // 文字挤出可视区（上半截被裁），这里清零后用 verticalAlignment 居中。
            leftPadding: 0
            rightPadding: 0
            topPadding: 0
            bottomPadding: 0
            verticalAlignment: Text.AlignVCenter
            echoMode: root.passwordField
                      ? (root.passwordVisible ? TextInput.Normal : TextInput.Password)
                      : TextInput.Normal
            background: null
            onAccepted: root.accepted()
        }

        // === 密码显示切换按钮 ===
        Text {
            id: eyeToggle
            visible: root.passwordField
            text: root.passwordVisible ? root.hidePasswordSymbol : root.showPasswordSymbol
            color: "#666"
            font.pixelSize: 16
            verticalAlignment: Text.AlignVCenter
            horizontalAlignment: Text.AlignHCenter

            MouseArea {
                anchors.fill: parent
                enabled: root.enabled
                cursorShape: Qt.PointingHandCursor
                onClicked: root.passwordVisible = !root.passwordVisible
            }
        }
    }
}
