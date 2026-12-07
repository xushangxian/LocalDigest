pragma ComponentBehavior: Bound
import QtQuick
import "evolveui/components" as Components

// LocalDigest 2.0 统一按钮。
//
// 复用 EvolveUI EButton 的点击/键盘/焦点能力，在其上收敛：
// - 变体：primary / secondary / ghost / danger
// - 选中态：selected（筛选、导航、分段控件）
// - 状态：default / hover / pressed / disabled / focus
// - 尺寸：compact（28px）/ 标准（34px）
//
// 页面不要直接写 EButton 的 7–9 个样式属性，改用本组件。
Components.EButton {
    id: control

    property string variant: "primary"   // primary | secondary | ghost | danger
    property bool selected: false
    property bool compact: false

    iconCharacter: ""
    implicitHeight: compact ? Theme.controlHeightCompact : Theme.controlHeight
    radius: compact ? Theme.radiusSmall : Theme.radiusControl
    fontSize: Theme.fontSizeBody
    fontWeight: Theme.fontWeightMedium
    fontFamily: Theme.fontFamily
    shadowEnabled: false
    pressedScale: 0.98
    hoverDuration: Theme.durationHover
    pressDuration: Theme.durationPress
    opacity: enabled ? 1.0 : 0.45

    backgroundVisible: variant !== "ghost" || selected
    borderWidth: (selected || variant === "secondary" || variant === "ghost") ? 1 : 0
    borderColor: selected ? Theme.accent
               : (variant === "secondary" || variant === "ghost" ? Theme.border
                                                                  : "transparent")

    buttonColor: {
        // 选中态统一为实心强调色：深蓝底 + 白字，避免浅蓝底上深色字发灰看不清。
        if (selected) return Theme.accent
        switch (variant) {
        case "secondary": return Theme.surface
        case "ghost": return "transparent"
        case "danger": return Theme.dangerBg
        default: return Theme.buttonPrimary
        }
    }

    hoverColor: {
        if (selected) return Theme.accentHover
        switch (variant) {
        case "secondary": return Theme.surfaceSunken
        case "ghost": return Theme.hoverOverlay
        case "danger": return Qt.darker(Theme.dangerBg, 1.04)
        default: return Theme.buttonPrimaryHover
        }
    }

    textColor: {
        // 深色主题（墨夜）的 accent/buttonPrimary 是浅色底，文字必须走 onAccent；
        // 浅色主题 onAccent 仍是白色，旧视觉不变。
        if (selected) return Theme.accentText
        switch (variant) {
        case "secondary": return Theme.textMain
        case "ghost": return Theme.muted
        case "danger": return Theme.danger
        default: return Theme.accentText
        }
    }

    Accessible.description: control.selected ? "已选中" : ""
}
