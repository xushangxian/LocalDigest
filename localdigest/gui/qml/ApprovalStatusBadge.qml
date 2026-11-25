pragma ComponentBehavior: Bound
import QtQuick

// 审批状态徽标：只做实际 result 值的视觉映射，不改变任何状态值。
//
// 实际写入 analysis_log.result 的值：
//   pending_approval / approved / rejected / blocked / ignored
// 当前审批队列只会出现 pending_approval；其余映射供详情/未来历史视图复用。
// withdrawn 目前没有写入方，仅保留灰色映射，不伪造数据。
AppBadge {
    id: badge

    property string status: "pending_approval"

    readonly property var _map: ({
        pending_approval: { label: "待审批", tone: "accent" },
        approved: { label: "已通过", tone: "success" },
        rejected: { label: "已拒绝", tone: "danger" },
        blocked: { label: "已屏蔽", tone: "neutral" },
        ignored: { label: "已忽略", tone: "neutral" },
        withdrawn: { label: "已撤回", tone: "neutral" }
    })

    readonly property var _entry: _map[status] || { label: status || "未知", tone: "neutral" }
    text: _entry.label
    tone: _entry.tone
}
