pragma Singleton
import QtQuick

// 当前生效的设计 token（可写）。默认值来自 DesignTokens 单例。
//
// 为什么保留这一层：外观设置允许用户在运行时改强调色/背景色/字号，
// 单例属性只能从 QML 侧赋值（Python setProperty 对 QML 单例不生效）。
// 因此 Theme 存放“当前值”，DesignTokens 存放“默认值与尺度”，
// 页面只读 Theme，不再散落颜色/字号字面量。
//
// LocalDigest 2.0：在保留旧属性名的前提下，补齐语义色、字号阶梯、字重、
// 行高、语义间距、圆角与克制投影。旧页面不改一行也能得到新色板/新尺度。
QtObject {
    id: theme

    property bool isDark: DesignTokens.defaultDark
    // 主题名由设置页写入（QML 单例属性只能从 QML 侧赋值），默认晴湖蓝。
    // palette 是依赖属性：themeName 一变，所有读 Theme.brand/accent/... 的
    // 绑定会自动重算，无需逐页刷新。
    property string themeName: "blue"
    readonly property var palette: DesignTokens.palette(isDark, themeName)
    // 当前主题的侧边栏 logo 文件名（相对 qml 目录）
    readonly property string logoSource: DesignTokens.logoFor(themeName)

    // ---------------------------------------------------------------- 颜色
    // 品牌色：用于大面积品牌展示、图形、进度；不要在白字按钮上直接用。
    property color brand: palette.brand
    property color brandHover: palette.brandHover
    property color brandSoft: palette.brandSoft

    // 可交互强调色：文字/图标/主按钮；对比度按 WCAG AA 选值。
    property color accent: palette.accent
    property color accentHover: palette.accentHover
    property color accentPressed: palette.accentPressed
    property color accentSoft: palette.accentSoft
    // 主按钮专用填充色（浅一档），与文字强调色解耦。
    property color buttonPrimary: palette.buttonPrimary
    property color buttonPrimaryHover: palette.buttonPrimaryHover
    // 强调色上的文字（浅色主题为白，深色主题为深墨）。
    // 注意：不能用 onAccent / onBrand 命名！QML 会把 `onXxx` 当作属性 xxx 的
    // 信号处理器，导致取值恒为透明黑（曾让所有主按钮文字变黑）。
    property color accentText: isDark ? "#0B0E15" : "#FFFFFF"
    // 品牌亮色底上的文字：白字会低于 AA，今日格子使用深墨色。
    property color brandText: isDark ? "#0B1220" : "#142B27"

    property color textMain: palette.textMain
    property color muted: palette.muted
    property color faint: palette.faint
    // 仅 placeholder / 禁用态 / 装饰性文字；不用于可读正文。
    property color subtle: palette.subtle

    property color surface: palette.surface
    property color surfaceSunken: palette.surfaceSunken
    property color surfaceHover: palette.surfaceHover
    property color panelBg: palette.panelBg

    property color border: palette.border
    property color borderStrong: palette.borderStrong
    property color focusRing: palette.focusRing

    property color danger: palette.danger
    property color dangerBg: palette.dangerBg
    property color success: palette.success
    property color successBg: palette.successBg
    property color successBright: palette.successBright
    property color warning: palette.warning
    property color warningBg: palette.warningBg
    property color warningBright: palette.warningBright
    property color info: palette.info
    property color infoBg: palette.infoBg

    property color shadow: palette.shadow
    property color scrim: palette.scrim

    // 交互态叠加色：避免每个组件各写一份 Qt.rgba(...)。
    property color hoverOverlay: Qt.rgba(textMain.r, textMain.g, textMain.b,
                                         isDark ? 0.10 : 0.05)
    property color pressedOverlay: Qt.rgba(textMain.r, textMain.g, textMain.b,
                                           isDark ? 0.16 : 0.09)

    // 投影：默认不使用；悬浮/浮层才用 Low/Mid。
    property color shadowLow: Qt.rgba(shadow.r, shadow.g, shadow.b,
                                      DesignTokens.shadowOpacityLow)
    property color shadowMid: Qt.rgba(shadow.r, shadow.g, shadow.b,
                                      DesignTokens.shadowOpacityMid)
    property color shadowHigh: Qt.rgba(shadow.r, shadow.g, shadow.b,
                                       DesignTokens.shadowOpacityHigh)

    // ---------------------------------------------------------------- 圆角
    property int radiusSmall: DesignTokens.radiusSmall
    property int radiusControl: DesignTokens.radiusControl
    property int radiusCard: DesignTokens.radiusCard
    property int radiusPanel: DesignTokens.radiusPanel
    property int radiusPill: DesignTokens.radiusPill

    // ---------------------------------------------------------------- 字号
    // fontSize 是正文，可由外观设置改写；其余按设计阶梯固定。
    property int fontSize: DesignTokens.fontSizeBody
    readonly property int fontSizeBody: theme.fontSize
    readonly property int fontSizeTask: theme.fontSize
    readonly property int fontSizeCaption: DesignTokens.fontSizeCaption
    readonly property int fontSizeSmall: DesignTokens.fontSizeSmall
    readonly property int fontSizeAux: DesignTokens.fontSizeAux
    readonly property int fontSizeTitle: DesignTokens.fontSizeTitle
    readonly property int fontSizeSectionTitle: DesignTokens.fontSizeSectionTitle
    readonly property int fontSizeHeading: DesignTokens.fontSizeHeading
    readonly property int fontSizePageTitle: DesignTokens.fontSizePageTitle
    readonly property int fontSizeDisplay: DesignTokens.fontSizeDisplay

    readonly property int fontWeightRegular: DesignTokens.fontWeightRegular
    readonly property int fontWeightMedium: DesignTokens.fontWeightMedium
    readonly property int fontWeightSemibold: DesignTokens.fontWeightSemibold

    readonly property real lineHeightTight: DesignTokens.lineHeightTight
    readonly property real lineHeightNormal: DesignTokens.lineHeightNormal
    readonly property real lineHeightRelaxed: DesignTokens.lineHeightRelaxed

    // ---------------------------------------------------------------- 间距
    readonly property int spacing2xs: DesignTokens.spacing2xs
    readonly property int spacingXs: DesignTokens.spacingXs
    readonly property int spacingSm: DesignTokens.spacingSm
    readonly property int spacingMd: DesignTokens.spacingMd
    readonly property int spacingLg: DesignTokens.spacingLg
    readonly property int spacingXl: DesignTokens.spacingXl
    readonly property int spacingXxl: DesignTokens.spacingXxl
    readonly property int spacing3xl: DesignTokens.spacing3xl

    readonly property int pagePadding: DesignTokens.pagePadding
    readonly property int pageTopPadding: DesignTokens.pageTopPadding
    readonly property int sectionGap: DesignTokens.sectionGap
    readonly property int cardPadding: DesignTokens.cardPadding
    readonly property int formGap: DesignTokens.formGap
    readonly property int fieldGap: DesignTokens.fieldGap
    readonly property int inlineGap: DesignTokens.inlineGap
    readonly property int formLabelWidth: DesignTokens.formLabelWidth

    // ---------------------------------------------------------------- 尺寸
    readonly property int controlHeight: DesignTokens.controlHeight
    readonly property int controlHeightCompact: DesignTokens.controlHeightCompact
    readonly property int touchTarget: DesignTokens.touchTarget
    property int titleBarHeight: DesignTokens.titleBarHeight
    readonly property int sidebarWidth: DesignTokens.sidebarWidth
    readonly property int sidebarCollapsedWidth: DesignTokens.sidebarCollapsedWidth
    readonly property int navItemHeight: DesignTokens.navItemHeight
    readonly property int navItemGap: DesignTokens.navItemGap
    readonly property int navIconSize: DesignTokens.navIconSize
    readonly property int pageHeaderHeight: DesignTokens.pageHeaderHeight
    readonly property int taskRowHeight: DesignTokens.taskRowHeight
    readonly property int calendarDayHeight: DesignTokens.calendarDayHeight
    readonly property int dialogWidth: DesignTokens.dialogWidth
    readonly property int contentMaxWidth: DesignTokens.contentMaxWidth

    // ---------------------------------------------------------------- 投影
    readonly property real shadowBlurLow: DesignTokens.shadowBlurLow
    readonly property real shadowBlurMid: DesignTokens.shadowBlurMid
    readonly property int shadowOffsetY: DesignTokens.shadowOffsetY

    // ---------------------------------------------------------------- 动效
    readonly property int durationFast: DesignTokens.durationFast
    readonly property int durationBase: DesignTokens.durationBase
    readonly property int durationSlow: DesignTokens.durationSlow
    readonly property int durationEnter: DesignTokens.durationEnter
    readonly property int durationHover: DesignTokens.durationHover
    readonly property int durationPress: DesignTokens.durationPress
    readonly property int durationDialog: DesignTokens.durationDialog
    readonly property int durationTask: DesignTokens.durationTask

    // ---------------------------------------------------------------- 字体
    property string fontFamily: DesignTokens.fontFamily
    property string fontFamilyDisplay: DesignTokens.fontFamilyDisplay
    property string fontFamilyMono: DesignTokens.fontFamilyMono
}
