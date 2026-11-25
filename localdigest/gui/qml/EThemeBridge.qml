import QtQuick

// EvolveUI 主题适配层。
//
// 为什么需要它：EvolveUI 组件（evolveui/components/*.qml）里的
// `theme.xxx` 与 `iconFont.name` 是**非限定访问**，Qt 会沿实例化作用域向上找。
// 在窗口根节点声明 `EThemeBridge { id: theme }` 与一个 `FontLoader { id: iconFont }`
// 后，所有页面里的 EvolveUI 组件都能解析到（实测 0 条 Qt 消息）。
//
// 属性名照抄 ETheme.qml 的公开接口，值映射到我们的 DesignTokens/Theme，
// 这样组件库不用改一行，视觉仍由设计系统统一控制。
QtObject {
    id: bridge

    // ---------------------------------------------------------------- 颜色
    property bool isDark: Theme.isDark
    property color primaryColor: Theme.accent
    property color secondaryColor: Theme.surfaceSunken
    property color textColor: Theme.textMain
    property color borderColor: Theme.border
    property color shadowColor: Qt.rgba(Theme.shadow.r, Theme.shadow.g,
                                        Theme.shadow.b, 0.26)
    property color blurOverlayColor: Theme.isDark ? "#4E000000" : "#4EFFFFFF"
    property color focusColor: Theme.accent
    property color defaultFocusColor: Theme.accent

    // ---------------------------------------------------------------- 阴影
    // MultiEffect.shadowBlur 的取值区间是 0..1（不是像素），偏移单位是像素。
    property real shadowBlur: 0.55
    property int shadowXOffset: 0
    property int shadowYOffset: 2

    // 音乐/动画窗口才用到的字段，保留以免组件报警；本应用不启播。
    property real musicVolume: 0.2
    property int openAnimatedWindowCount: 0

    function getBorderColor(focused) {
        return focused ? focusColor : borderColor
    }
}
