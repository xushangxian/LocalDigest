pragma Singleton
import QtQuick

// LocalDigest 2.0 设计基础（唯一权威源）
//
// 设计语言：Linear 的信息层级 + Notion 的内容组织 + macOS 的克制装饰。
// 规则：
// - 页面/组件不写颜色、字号、间距、圆角字面量；读 Theme（当前值）或
//   DesignTokens（尺度常量）。
// - 颜色按语义命名，不按色相命名；一个语义只保留一个值。
// - 品牌色与可交互强调色分层：
//     brand      = #0EA5E9，仅用于大面积品牌展示/图形/进度，不承载白字正文
//     brandHover = #0284C7
//     accent     = #0369A1，用于文字、图标、主按钮等需要 ≥4.5:1 的场景
//   原因：#0EA5E9 压白字仅 2.77:1，#0284C7 压白字 4.10:1，都不满足
//   WCAG 2.1 AA 正文要求；直接拿来当按钮底色会不可读。
// - 色板按 WCAG 2.1 选值：
//     正文（14px）对背景 ≥ 4.5:1；辅助文字（12px）同样 ≥ 4.5:1；
//     仅装饰线条/图标允许 ≥ 3:1。可用 tools/qml_shell/contrast.py 复核。
// - textTertiary(#94A3B8) 只用于 placeholder、禁用态、装饰性文字，
//   不用于需要阅读的正文；需要可读的辅助文字用 faint。
QtObject {
    id: tokens

    // ---------------------------------------------------------------- 调色板
    readonly property var lightPalette: ({
        // 表面
        panelBg: "#FFFFFF",
        surface: "#FFFFFF",
        surfaceSunken: "#F1F5F9",
        surfaceHover: "#F8FAFC",
        // 文字
        textMain: "#1E293B",
        muted: "#475569",
        faint: "#64748B",
        subtle: "#94A3B8",
        // 品牌（大面积展示/图形；不承载白字正文）
        brand: "#0EA5E9",
        brandHover: "#0284C7",
        brandSoft: "#E0F2FE",
        // 可交互强调色（文字/图标/主按钮，AA 安全）
        accent: "#0369A1",
        accentHover: "#075985",
        accentPressed: "#0C4A6E",
        accentSoft: "#E0F2FE",
        // 主按钮填充：比强调色浅一档，避免大面积深蓝显沉；白字仍可读。
        buttonPrimary: "#0284C7",
        buttonPrimaryHover: "#0369A1",
        // 状态色：语义文字用深一档，亮色只用于填充/图标
        danger: "#DC2626",
        dangerBg: "#FEF2F2",
        success: "#15803D",
        successBg: "#F0FDF4",
        successBright: "#16A34A",
        warning: "#B45309",
        warningBg: "#FFFBEB",
        warningBright: "#D97706",
        info: "#0369A1",
        infoBg: "#EFF6FF",
        // 边框/焦点/投影
        border: "#E2E8F0",
        borderStrong: "#CBD5E1",
        focusRing: "#0284C7",
        shadow: "#0F172A",
        scrim: "#0F172A66"
    })

    readonly property var darkPalette: ({
        panelBg: "#0F172A",
        surface: "#1E293B",
        surfaceSunken: "#0B1220",
        surfaceHover: "#243247",
        textMain: "#F1F5F9",
        muted: "#CBD5E1",
        faint: "#94A3B8",
        subtle: "#64748B",
        brand: "#38BDF8",
        brandHover: "#7DD3FC",
        brandSoft: "#0C4A6E",
        accent: "#7DD3FC",
        accentHover: "#38BDF8",
        accentPressed: "#0EA5E9",
        accentSoft: "#0C4A6E",
        buttonPrimary: "#7DD3FC",
        buttonPrimaryHover: "#38BDF8",
        danger: "#FCA5A5",
        dangerBg: "#3F1D1D",
        success: "#86EFAC",
        successBg: "#163A26",
        successBright: "#4ADE80",
        warning: "#FCD34D",
        warningBg: "#3D2E12",
        warningBright: "#FBBF24",
        info: "#7DD3FC",
        infoBg: "#122B45",
        border: "#334155",
        borderStrong: "#475569",
        focusRing: "#38BDF8",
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
