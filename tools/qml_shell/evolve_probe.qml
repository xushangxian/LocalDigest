import QtQuick
import QtQuick.Layouts
import "../../localdigest/gui/qml"
import "../../localdigest/gui/qml/evolveui/components" as Components

// EvolveUI 接入自检：主题桥 + 图标字体 + 四类基础组件。
// 任何一条 ReferenceError（theme/iconFont 未解析）都会让自检失败。
Item {
    width: 600
    height: 400

    EThemeBridge { id: theme }
    FontLoader {
        id: iconFont
        source: "../../localdigest/gui/qml/evolveui/fonts/Font Awesome 6 Free-Solid-900.otf"
    }

    Column {
        anchors.fill: parent
        anchors.margins: 20
        spacing: 12

        Components.ECard {
            width: 300
            height: 70
            Components.EButton {
                Layout.alignment: Qt.AlignHCenter
                text: "提交"
                radius: Theme.radiusControl
                implicitHeight: Theme.controlHeight
            }
        }

        Components.EInput {
            width: 300
            height: Theme.controlHeight
            radius: Theme.radiusControl
            placeholderText: "搜索…"
        }

        Components.ESwitchButton {
            text: "自动审批"
            checked: true
        }
    }

    // LocalDigest 2.0 公共组件自检：任何装载错误都会出现在 Qt 消息里。
    AppButton { x: 340; y: 20; text: "主按钮" }
    AppInput { x: 340; y: 70; width: 200; placeholderText: "输入" }
    AppSearchInput { x: 340; y: 120; width: 200 }
    AppSelect {
        id: probeSelect
        x: 340; y: 170; width: 200
        model: [{ key: "a", label: "选项 A" }, { key: "b", label: "选项 B" }]
        currentIndex: 0
        Component.onCompleted: { open(); close() }
    }
    AppCheckbox { x: 340; y: 220; text: "勾选" }
    AppBadge { x: 460; y: 220; text: "置顶"; tone: "accent" }
    AppTaskCard {
        x: 20; y: 250; width: 280
        title: "任务标题"
        metaText: "今天 18:00 · 作业"
        note: "要点"
        pinned: true
    }
    AppIcon { x: 20; y: 380; name: "calendar" }
    AppIconButton { x: 44; y: 380; iconName: "settings"; tooltip: "设置" }
    AppPageHeader {
        x: 20; y: 410; width: 300
        title: "页面标题"
        description: "页面描述"
        AppButton { text: "操作" }
    }
    AppSidebar {
        x: 340; y: 250; width: 64; height: 140
        collapsed: true
        currentKey: "todos"
        model: [{ key: "todos", label: "待办", icon: "list", badge: "3" },
                { key: "settings", label: "设置", icon: "settings" }]
    }
    AppEmptyState { x: 20; y: 360; icon: "○"; title: "暂无待办" }
    AppDropdownMenu {
        id: probeMenu
        x: 340; y: 360
        model: [{ key: "edit", label: "编辑" }]
        Component.onCompleted: { open(); close() }
    }
    AppTextArea { x: 20; y: 500; width: 260; placeholderText: "多行输入" }
    CalendarDayCell {
        x: 300; y: 420; width: 80; height: 42
        day: "2026-11-18"; label: "18"; inMonth: true; isToday: true; hasTodos: true
    }
    ApprovalStatusBadge { x: 20; y: 560; status: "pending_approval" }
    TaskItem {
        x: 300; y: 470; width: 300
        index: 0
        title: "任务标题"
        note: "要点"
        sourceText: "原文"
        sourceGroup: "班群"
        sourceSender: "老师"
        categoryText: "作业"
        importanceText: "高"
        dueText: "2026-11-20 18:00"
        done: false
        pinned: true
        expanded: false
    }
    AppDialog {
        id: probeDialog
        opened: false
        title: "确认删除"
        Component.onCompleted: { open(); close() }
    }
}
