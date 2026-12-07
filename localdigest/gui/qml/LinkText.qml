pragma ComponentBehavior: Bound
import QtQuick

// 把纯文本里的 http/https URL 渲染成可点击超链接（Text.RichText）。
//
// 用途：待办「要点」里的报名链接——既要能单击打开浏览器，也要能选中复制。
// 所有非链接文本做 HTML 转义（& < > "），避免原文里的尖括号被当成标签；
// 链接文字本身转义后放进 <a href>，href 与显示文字同源，不会出现「显示 A 跳 B」。
//
// 单击链接 → linkActivated(url)；右键链接 → linkCopied(url)（复制而不是打开）。
Item {
    id: root

    required property string text
    property color color: Theme.muted
    property color linkColor: Theme.accent
    property int fontPixelSize: Theme.fontSizeSmall
    property string fontFamily: Theme.fontFamily
    property int wrapMode: Text.WordWrap
    property int elide: Text.ElideNone
    property int maximumLineCount: 0
    property bool textStrict: false

    signal linkActivated(string url)
    signal linkCopied(string url)

    // 只做 HTML 元字符转义，不动换行（Qt 富文本里 \n 仍按换行显示）
    function esc(s: string): string {
        return String(s).replace(/&/g, "&amp;")
                        .replace(/</g, "&lt;")
                        .replace(/>/g, "&gt;")
                        .replace(/"/g, "&quot;")
    }

    // URL 规则：到空白或中文标点为止；结尾的 。，、；：！？）】》"' 等剔除，
    // 但保留 URL 片段标识 #（问卷星/腾讯文档链接常以 # 结尾）。
    function rich(s: string): string {
        var raw = String(s || "")
        var re = /https?:\/\/[^\s\u4e00-\u9fff\u201c\u201d"<>（）()，,；;。]+/g
        var out = ""
        var last = 0
        var m
        while ((m = re.exec(raw)) !== null) {
            var url = m[0].replace(/[。，、；：！？）)\]】》"'”’]+$/, "")
            if (!url) continue
            out += esc(raw.slice(last, m.index))
            var safe = esc(url)
            out += '<a href="' + safe + '" style="color:' + root.linkColor + ';">' + safe + '</a>'
            last = m.index + m[0].length
        }
        out += esc(raw.slice(last))
        // 富文本里换行要显式 <br>，否则空白折叠
        return out.replace(/\n/g, "<br>")
    }

    implicitWidth: txt.implicitWidth
    implicitHeight: txt.implicitHeight

    Text {
        id: txt
        anchors.fill: parent
        text: root.rich(root.text)
        textFormat: Text.RichText
        color: root.color
        font.family: root.fontFamily
        font.pixelSize: root.fontPixelSize
        wrapMode: root.wrapMode
        elide: root.elide
        maximumLineCount: root.maximumLineCount
        onLinkActivated: (url) => root.linkActivated(url)
    }

    // 右键在链接上：复制该链接而不是打开；右键空白处交给父级（若父级有菜单）
    MouseArea {
        anchors.fill: parent
        acceptedButtons: Qt.RightButton
        propagateComposedEvents: true
        cursorShape: Qt.PointingHandCursor
        onClicked: (mouse) => {
            // QML 的 Text 不直接给出「右键点中了哪个链接」。策略：
            // 单个链接 → 复制它；多个链接 → 复制全部（换行分隔），保证「可复制」。
            var urls = root.text.match(/https?:\/\/[^\s\u4e00-\u9fff，,；;。]+/g) || []
            if (urls.length === 1) {
                root.linkCopied(urls[0].replace(/[。，、；：！？）)\]】》"'”’]+$/, ""))
            } else if (urls.length > 1) {
                var cleaned = []
                for (var i = 0; i < urls.length; i++)
                    cleaned.push(urls[i].replace(/[。，、；：！？）)\]】》"'”’]+$/, ""))
                root.linkCopied(cleaned.join("\n"))
            }
            mouse.accepted = false
        }
    }
}
