pragma Singleton
import QtQuick

// LocalDigest 设计基础（唯一权威源）
//
// 设计语言：Linear 的信息层级 + Notion 的内容组织 + macOS 的克制装饰；
// 色彩换用「小安鱼篓 AnBasket」品牌手册的暖竹青 + 珊瑚橘体系，
// 避开冷硬科技蓝，呼应「本地、温柔、把要紧事收进篓里」的产品气质。
// 规则：
// - 页面/组件不写颜色、字号、间距、圆角字面量；读 Theme（当前值）或
//   DesignTokens（尺度常量）。
// - 颜色按语义命名，不按色相命名；一个语义只保留一个值。
// - 品牌色与可交互强调色分层：
//     brand      = #4C9A8A（暖竹青），仅用于大面积品牌展示/图形/进度；
//                  压白字仅 3.34:1，不承载白字正文。
//     brandHover = #3E8578（竹青深，篓口内壁色）
//     accent     = #2F6F63（加深的竹青），用于文字、图标、主按钮；
//                  对白底 5.87:1、对暖米白底 5.22:1，满足 WCAG AA。
//   珊瑚橘 #F08A5D 只作图形焦点（小鱼/到期提醒），压白字 2.47:1，
//   不可当正文色；需要可读的暖色文字用 #A8471F 一类加深值。
// - 色板按 WCAG 2.1 选值：
//     正文（12px）对背景 ≥ 4.5:1；辅助文字（11px）同样 ≥ 4.5:1；
//     仅装饰线条/图标允许 ≥ 3:1。可用 tools/qml_shell/contrast.py 复核。
// - subtle 只用于 placeholder、禁用态、装饰性文字，不用于需要阅读的正文；
//   需要可读的辅助文字用 faint。
QtObject {
    id: tokens

    // ---------------------------------------------------------------- 调色板
    readonly property var lightPalette: ({
        // 表面：暖米白来自手册底色，保留白卡片以维持内容层级
        panelBg: "#FFFFFF",
        surface: "#FFFFFF",
        surfaceSunken: "#F6F1E7",
        surfaceHover: "#FBF8F2",
        // 文字：墨青 #2F4F4A 作正文（8.98:1），暖调辅助色同样过 AA
        textMain: "#2F4F4A",
        muted: "#4A625D",
        faint: "#5F736E",
        subtle: "#93A29E",
        // 品牌（大面积展示/图形；不承载白字正文）
        brand: "#4C9A8A",
        brandHover: "#3E8578",
        brandSoft: "#DCEDE8",
        // 可交互强调色（文字/图标/主按钮，AA 安全）
        accent: "#2F6F63",
        accentHover: "#255A50",
        accentPressed: "#1D4941",
        accentSoft: "#DCEDE8",
        // 主按钮填充：加深竹青，白字 5.87:1
        buttonPrimary: "#2F6F63",
        buttonPrimaryHover: "#255A50",
        // 状态色：语义文字用深一档，亮色只用于填充/图标
        danger: "#DC2626",
        dangerBg: "#FEF2F2",
        success: "#15803D",
        successBg: "#F0FDF4",
        successBright: "#16A34A",
        warning: "#B45309",
        warningBg: "#FFFBEB",
        warningBright: "#D97706",
        info: "#2F6F63",
        infoBg: "#EAF4F1",
        // 边框/焦点/投影：暖灰米色边线，来自手册 #E7DECD
        border: "#E7DECD",
        borderStrong: "#D4C7B2",
        focusRing: "#2F6F63",
        shadow: "#2F4F4A",
        scrim: "#2F4F4A66"
    })

    readonly property var darkPalette: ({
        // 深色：墨青底而非深蓝，与浅色同一色相家族
        panelBg: "#14211F",
        surface: "#1E302C",
        surfaceSunken: "#0D1917",
        surfaceHover: "#263B36",
        textMain: "#EAF3F0",
        muted: "#C3D5D0",
        faint: "#9DB3AD",
        subtle: "#6E847F",
        brand: "#5FB7A6",
        brandHover: "#8FD3C6",
        brandSoft: "#1B3A35",
        accent: "#8FD3C6",
        accentHover: "#B5E5DB",
        accentPressed: "#5FB7A6",
        accentSoft: "#1B3A35",
        buttonPrimary: "#8FD3C6",
        buttonPrimaryHover: "#B5E5DB",
        danger: "#FCA5A5",
        dangerBg: "#3F1D1D",
        success: "#86EFAC",
        successBg: "#163A26",
        successBright: "#4ADE80",
        warning: "#FCD34D",
        warningBg: "#3D2E12",
        warningBright: "#FBBF24",
        info: "#8FD3C6",
        infoBg: "#152E2A",
        border: "#2C423D",
        borderStrong: "#3E5751",
        focusRing: "#8FD3C6",
        shadow: "#000000",
        scrim: "#99000000"
    })

    readonly property bool defaultDark: false

    function palette(dark) {
        return dark ? tokens.darkPalette : tokens.lightPalette
    }

    // ------------------------------------------------------------ 字号阶梯
    // 简约风紧凑阶梯：页标题 15 / 品牌 13 / 正文·导航·任务 12 / 分组·辅助 11。
    // 原稿的层级对比靠字号差（15→13→12→11）与字重，不靠放大标题。
    // 11px 是辅助信息下限；正文随外观设置 fontSize 变化（默认 12）。
    readonly property int fontSizeDisplay: 22
    readonly property int fontSizePageTitle: 15
    readonly property int fontSizeHeading: 16
    readonly property int fontSizeTitle: 13
    readonly property int fontSizeSectionTitle: 12
    readonly property int fontSizeBody: 12
    readonly property int fontSizeTask: 12
    readonly property int fontSizeSmall: 12
    readonly property int fontSizeAux: 11
    readonly property int fontSizeCaption: 11

    // 字重（与 QML Font.Normal/Medium/DemiBold 对齐）
    readonly property int fontWeightRegular: 400
    readonly property int fontWeightMedium: 500
    readonly property int fontWeightSemibold: 600

    // 行高倍数；QML Text 的 lineHeight 是相对字号的比例
    readonly property real lineHeightTight: 1.25
    readonly property real lineHeightNormal: 1.5
    readonly property real lineHeightRelaxed: 1.7

    // 系统字体优先；中文由 Microsoft YaHei UI 覆盖。
    // 注意：font.family 只接受单一族名，不要写逗号列表。
    readonly property string fontFamily: "Microsoft YaHei UI"
    readonly property string fontFamilyDisplay: "Segoe UI"
    readonly property string fontFamilyMono: "Consolas"

    // -------------------------------------------------------------- 间距
    // 8pt 栅格：4 / 8 / 12 / 16 / 24 / 32 / 48。
    readonly property int spacing2xs: 2
    readonly property int spacingXs: 4
    readonly property int spacingSm: 8
    readonly property int spacingMd: 12
    readonly property int spacingLg: 16
    readonly property int spacingXl: 24
    readonly property int spacingXxl: 32
    readonly property int spacing3xl: 48

    // 语义间距：页面/卡片/表单/模块统一从这里取。
    // 主内容左右内边距 28 = 24 + 4（需求给定值，仍在 4px 栅格上）。
    readonly property int pagePadding: spacingXl + spacingXs
    // 小窗口优先：顶部留白收紧到 12，避免 LOGO/页标题被压得太靠下。
    readonly property int pageTopPadding: spacingMd
    readonly property int sectionGap: spacingXl
    readonly property int cardPadding: spacingLg
    readonly property int formGap: spacingLg
    readonly property int fieldGap: spacingSm
    readonly property int inlineGap: spacingSm
    readonly property int formLabelWidth: 108

    // -------------------------------------------------------------- 圆角
    // 6 小型控件 / 8 按钮与输入框 / 10 卡片 / 14 大型容器。
    readonly property int radiusSmall: 6
    readonly property int radiusControl: 8
    readonly property int radiusCard: 10
    readonly property int radiusPanel: 14
    readonly property int radiusPill: 999

    // -------------------------------------------------------------- 尺寸
    readonly property int controlHeight: 34
    readonly property int controlHeightCompact: 28
    // 可点击目标下限（键鼠桌面场景）：小于它一律加透明热区
    readonly property int touchTarget: 32
    readonly property int titleBarHeight: 36
    readonly property int sidebarWidth: 200
    readonly property int sidebarCollapsedWidth: 64
    readonly property int navItemHeight: 40
    readonly property int navItemGap: 4
    readonly property int navIconSize: 18
    // 页头压紧：标题15+副标题11 两行约 34px，48px 足够且省出列表空间。
    readonly property int pageHeaderHeight: 48
    // 紧凑行高：默认小窗口(940x660)一屏能多显示 1-2 条任务。
    readonly property int taskRowHeight: 56
    readonly property int calendarDayHeight: 42
    readonly property int dialogWidth: 560
    readonly property int contentMaxWidth: 1120

    // -------------------------------------------------------------- 投影
    // 克制使用：默认卡片靠边框分层，只有悬浮/浮层才加轻投影。
    readonly property real shadowOpacityLow: 0.06
    readonly property real shadowOpacityMid: 0.10
    readonly property real shadowOpacityHigh: 0.16
    readonly property real shadowBlurLow: 0.25
    readonly property real shadowBlurMid: 0.45
    readonly property int shadowOffsetY: 2

    // -------------------------------------------------------------- 动效
    // 交互反馈统一节奏：Hover 150 / 按下 100 / 弹层 180 / 任务状态 200。
    // 入场/状态切换不超过 300ms；超出的动效在长列表里会拖手感。
    readonly property int durationFast: 120
    readonly property int durationBase: 180
    readonly property int durationSlow: 240
    readonly property int durationEnter: 220
    readonly property int durationHover: 150
    readonly property int durationPress: 100
    readonly property int durationDialog: 180
    readonly property int durationTask: 200
}
