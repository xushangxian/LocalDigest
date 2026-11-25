pragma ComponentBehavior: Bound
import QtQuick

// LocalDigest 2.0 统一勾选框。
// 复用现有 Toggle 的键盘/焦点/勾选逻辑，只补齐命名与禁用态语义。
Toggle {
    id: control

    implicitHeight: Theme.controlHeightCompact
    fontSize: Theme.fontSizeBody
    fontWeight: Theme.fontWeightRegular
    opacity: enabled ? 1.0 : 0.45
}
