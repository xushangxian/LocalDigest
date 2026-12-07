pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts

// 审批详情面板：右侧固定工作区，展示核对所需的完整字段与原文。
// 数据来自 Backend.approvalRecord(row)，不自行推断审批规则。
Rectangle {
    id: panel

    property var record: ({})
    property var bridge   // 通知原文里的链接交给 bridge.openUrl / copyText
    property int row: -1
    property bool hasSelection: row >= 0 && record && record.messageKey !== undefined
    property bool hasIdentityInfo: (record.identityText || "") !== ""
                                   || (record.relatedText || "") !== ""
                                   || (record.unrelatedText || "") !== ""
                                   || (record.reasonText || "") !== ""
                                   || (record.hitSourceText || "") !== ""
                                   || (record.hitEvidenceText || "") !== ""
                                   || (record.identitySnapshot || "") !== ""
    property bool hasNameListInfo: (record.nameListText || "") !== ""
                                   || (record.nameListSummary || "") !== ""

    signal approveRequested(int row, string title)
    signal rejectRequested(int row)

    implicitWidth: 360
    radius: Theme.radiusCard
    color: Theme.surface
    border.width: 1
    border.color: Theme.border
    clip: true

    Accessible.role: Accessible.Pane
    Accessible.name: "审批详情"

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: Theme.cardPadding
        spacing: Theme.spacingSm

        RowLayout {
            Layout.fillWidth: true
            spacing: Theme.spacingSm

            ApprovalStatusBadge {
                status: panel.record.status || "pending_approval"
                Layout.alignment: Qt.AlignVCenter
            }
            AppBadge {
                text: "AI 建议"
                tone: "neutral"
                Layout.alignment: Qt.AlignVCenter
            }
            AppBadge {
                visible: (panel.record.categoryText || "") !== ""
                text: panel.record.categoryText || ""
                tone: "neutral"
                Layout.alignment: Qt.AlignVCenter
            }
            AppBadge {
                visible: panel.record.importanceText === "高"
                text: "高优先级"
                tone: "warning"
                Layout.alignment: Qt.AlignVCenter
            }
            Item { Layout.fillWidth: true }
        }

        Text {
            Layout.fillWidth: true
            text: panel.record.suggestTitle || "（无标题）"
            color: Theme.textMain
            font.family: Theme.fontFamily
            font.pixelSize: Theme.fontSizeSectionTitle
            font.weight: Theme.fontWeightSemibold
            wrapMode: Text.WordWrap
            maximumLineCount: 3
            elide: Text.ElideRight
            textFormat: Text.PlainText
        }

        Rectangle {
            Layout.fillWidth: true
            height: 1
            color: Theme.border
        }

        Flickable {
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            contentWidth: width
            contentHeight: detailColumn.implicitHeight
            boundsBehavior: Flickable.StopAtBounds

            ColumnLayout {
                id: detailColumn
                width: parent.width
                spacing: Theme.spacingSm

                // 先给判断依据（来源/发送者/时间/截止），原文与要点可继续滚动。
                GridLayout {
                    Layout.fillWidth: true
                    columns: 2
                    columnSpacing: Theme.spacingMd
                    rowSpacing: Theme.spacingXs + 2

                    Text {
                        text: "来源群"
                        color: Theme.faint
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeAux
                    }
                    Text {
                        Layout.fillWidth: true
                        text: panel.record.group || "未知群"
                        color: Theme.textMain
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeAux
                        wrapMode: Text.WrapAtWordBoundaryOrAnywhere
                    }

                    Text {
                        text: "发送者"
                        color: Theme.faint
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeAux
                    }
                    Text {
                        Layout.fillWidth: true
                        text: panel.record.sender || "未知"
                        color: Theme.textMain
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeAux
                        wrapMode: Text.WrapAtWordBoundaryOrAnywhere
                    }

                    Text {
                        text: "分析时间"
                        color: Theme.faint
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeAux
                    }
                    Text {
                        Layout.fillWidth: true
                        text: (panel.record.when || "").substring(0, 16)
                        color: Theme.textMain
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeAux
                    }

                    Text {
                        text: "截止"
                        color: Theme.faint
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeAux
                    }
                    Text {
                        Layout.fillWidth: true
                        text: panel.record.dueText || "无"
                        color: Theme.textMain
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeAux
                    }
                }

                Rectangle {
                    Layout.fillWidth: true
                    height: 1
                    color: Theme.border
                }

                Text {
                    Layout.fillWidth: true
                    text: "通知原文"
                    color: Theme.faint
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeCaption
                    font.weight: Theme.fontWeightMedium
                }
                LinkText {
                    Layout.fillWidth: true
                    text: panel.record.content || ""
                    color: Theme.textMain
                    fontPixelSize: Theme.fontSizeBody
                    onLinkActivated: (url) => { if (panel.bridge) panel.bridge.openUrl(url) }
                    onLinkCopied: (url) => { if (panel.bridge) panel.bridge.copyText(url) }
                }

                Text {
                    visible: (panel.record.note || "") !== ""
                    Layout.fillWidth: true
                    text: "AI 要点"
                    color: Theme.faint
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeCaption
                    font.weight: Theme.fontWeightMedium
                }
                Text {
                    visible: (panel.record.note || "") !== ""
                    Layout.fillWidth: true
                    text: panel.record.note || ""
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeAux
                    lineHeight: Theme.lineHeightNormal
                    wrapMode: Text.WordWrap
                    textFormat: Text.PlainText
                }

                Rectangle {
                    visible: panel.hasIdentityInfo
                    Layout.fillWidth: true
                    height: 1
                    color: Theme.border
                }

                Text {
                    visible: panel.hasIdentityInfo
                    Layout.fillWidth: true
                    text: "身份关联判断"
                    color: Theme.faint
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeCaption
                    font.weight: Theme.fontWeightMedium
                }

                AppBadge {
                    visible: (panel.record.identityText || "") !== ""
                    text: (panel.record.identityText || "") +
                          ((panel.record.suggestText || "") !== "" ? " · " + panel.record.suggestText : "")
                    tone: panel.record.identityTone || "neutral"
                }

                // 命中来源与原有关联结论正交：OCR 命中时仍显示原来的「与我有关」，
                // 这里只补充证据来自正文、图片名单还是两者兼有。
                AppBadge {
                    visible: (panel.record.hitSourceText || "") !== ""
                    text: "命中来源 · " + (panel.record.hitSourceText || "")
                    tone: panel.record.hitSourceTone || "neutral"
                }

                Text {
                    visible: (panel.record.hitEvidenceText || "") !== ""
                    Layout.fillWidth: true
                    text: "命中证据：" + (panel.record.hitEvidenceText || "")
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeAux
                    lineHeight: Theme.lineHeightNormal
                    wrapMode: Text.WordWrap
                    textFormat: Text.PlainText
                }

                Text {
                    visible: (panel.record.relatedText || "") !== ""
                    Layout.fillWidth: true
                    text: "可能与我有关\n" + (panel.record.relatedText || "")
                    color: Theme.success
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeAux
                    lineHeight: Theme.lineHeightNormal
                    wrapMode: Text.WordWrap
                    textFormat: Text.PlainText
                }

                Text {
                    visible: (panel.record.unrelatedText || "") !== ""
                    Layout.fillWidth: true
                    text: "可能与我无关\n" + (panel.record.unrelatedText || "")
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeAux
                    lineHeight: Theme.lineHeightNormal
                    wrapMode: Text.WordWrap
                    textFormat: Text.PlainText
                }

                Text {
                    visible: (panel.record.reasonText || "") !== ""
                    Layout.fillWidth: true
                    text: "判断理由：" + (panel.record.reasonText || "")
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeAux
                    lineHeight: Theme.lineHeightNormal
                    wrapMode: Text.WordWrap
                    textFormat: Text.PlainText
                }

                Text {
                    visible: (panel.record.identitySnapshot || "") !== ""
                    Layout.fillWidth: true
                    text: "按此身份判断：" + (panel.record.identitySnapshot || "")
                    color: Theme.faint
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeCaption
                    lineHeight: Theme.lineHeightNormal
                    wrapMode: Text.WordWrap
                    textFormat: Text.PlainText
                }

                // 名单核对：OCR 名单与我的身份程序化比对结果
                Rectangle {
                    visible: panel.hasNameListInfo
                    Layout.fillWidth: true
                    height: 1
                    color: Theme.border
                }

                Text {
                    visible: panel.hasNameListInfo
                    Layout.fillWidth: true
                    text: "名单核对（OCR）"
                    color: Theme.faint
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeCaption
                    font.weight: Theme.fontWeightMedium
                }

                AppBadge {
                    visible: (panel.record.nameListText || "") !== ""
                    text: panel.record.nameListText || ""
                    tone: panel.record.nameListTone || "neutral"
                }

                // 未设置本群身份：醒目提醒条，引导用户去设置后再核对名单
                Rectangle {
                    visible: (panel.record.nameListSummary || "").indexOf("未设置") >= 0
                    Layout.fillWidth: true
                    implicitHeight: idHintText.implicitHeight + Theme.spacingSm * 2
                    radius: Theme.radiusSmall
                    color: Theme.warningBg

                    Text {
                        id: idHintText
                        anchors.fill: parent
                        anchors.margins: Theme.spacingSm
                        text: "⚠ 未设置本群身份：名单图无法与您比对。"
                              + "请到「设置 → 我的身份」为该群配置称呼后，"
                              + "名单类通知才会正确判断您是否在名单中。"
                        color: "#8A5A00"
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeAux
                        lineHeight: Theme.lineHeightNormal
                        wrapMode: Text.WordWrap
                        textFormat: Text.PlainText
                    }
                }

                Text {
                    visible: (panel.record.nameListSummary || "") !== ""
                    Layout.fillWidth: true
                    text: panel.record.nameListSummary || ""
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeAux
                    lineHeight: Theme.lineHeightNormal
                    wrapMode: Text.WordWrap
                    textFormat: Text.PlainText
                }

                Text {
                    visible: (panel.record.nameListMatches || "") !== ""
                    Layout.fillWidth: true
                    text: "名单原文：\n" + (panel.record.nameListMatches || "")
                    color: Theme.faint
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeCaption
                    lineHeight: Theme.lineHeightNormal
                    wrapMode: Text.WordWrap
                    textFormat: Text.PlainText
                }
            }
        }

        Rectangle {
            Layout.fillWidth: true
            height: 1
            color: Theme.border
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: Theme.spacingSm

            Text {
                Layout.fillWidth: true
                text: "批准后将创建待办"
                color: Theme.faint
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSizeAux
                elide: Text.ElideRight
            }
            AppButton {
                objectName: "detailRejectButton"
                enabled: !panel.record || panel.record.status !== "rule_dropped"
                text: "拒绝"
                variant: "danger"
                onClicked: panel.rejectRequested(panel.row)
            }
            AppButton {
                objectName: "detailApproveButton"
                enabled: !panel.record || panel.record.status !== "rule_dropped"
                text: "批准"
                variant: "primary"
                onClicked: panel.approveRequested(panel.row, panel.record.suggestTitle || "")
            }
        }
    }
}
