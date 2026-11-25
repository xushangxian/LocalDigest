pragma ComponentBehavior: Bound
import QtQuick

// LocalDigest 2.0 线性图标集（18px 设计尺寸）。
//
// 不混用 Font Awesome 的实心/常规两套字形，也不引入图标依赖。
// 统一 1.5px 描边、圆头圆角，颜色由 Theme 控制。
Item {
    id: icon

    property string name: ""
    property color color: Theme.muted
    property real strokeWidth: 1.5

    implicitWidth: Theme.navIconSize
    implicitHeight: Theme.navIconSize

    onNameChanged: canvas.requestPaint()
    onColorChanged: canvas.requestPaint()
    onStrokeWidthChanged: canvas.requestPaint()
    onWidthChanged: canvas.requestPaint()
    onHeightChanged: canvas.requestPaint()

    Canvas {
        id: canvas
        anchors.fill: parent

        function rr(ctx, x, y, w, h, r) {
            ctx.beginPath()
            ctx.moveTo(x + r, y)
            ctx.lineTo(x + w - r, y)
            ctx.quadraticCurveTo(x + w, y, x + w, y + r)
            ctx.lineTo(x + w, y + h - r)
            ctx.quadraticCurveTo(x + w, y + h, x + w - r, y + h)
            ctx.lineTo(x + r, y + h)
            ctx.quadraticCurveTo(x, y + h, x, y + h - r)
            ctx.lineTo(x, y + r)
            ctx.quadraticCurveTo(x, y, x + r, y)
            ctx.closePath()
            ctx.stroke()
        }

        onPaint: {
            var ctx = getContext("2d")
            ctx.clearRect(0, 0, width, height)
            var k = Math.min(width, height) / 18
            ctx.save()
            ctx.scale(k, k)
            ctx.strokeStyle = icon.color.toString()
            ctx.lineWidth = icon.strokeWidth
            ctx.lineCap = "round"
            ctx.lineJoin = "round"

            switch (icon.name) {
            case "list":
                for (var i = 0; i < 3; i++) {
                    var y = 4.5 + i * 4.5
                    ctx.beginPath()
                    ctx.arc(3, y, 0.9, 0, Math.PI * 2)
                    ctx.stroke()
                    ctx.beginPath()
                    ctx.moveTo(6, y)
                    ctx.lineTo(15.5, y)
                    ctx.stroke()
                }
                break
            case "calendar":
                rr(ctx, 2.5, 4, 13, 11.5, 2)
                ctx.beginPath()
                ctx.moveTo(2.5, 7.5); ctx.lineTo(15.5, 7.5)
                ctx.moveTo(6, 2); ctx.lineTo(6, 5)
                ctx.moveTo(12, 2); ctx.lineTo(12, 5)
                ctx.stroke()
                ctx.beginPath()
                ctx.arc(5.8, 10.5, 0.8, 0, Math.PI * 2)
                ctx.moveTo(9, 10.5)
                ctx.arc(9, 10.5, 0.8, 0, Math.PI * 2)
                ctx.moveTo(12.2, 10.5)
                ctx.arc(12.2, 10.5, 0.8, 0, Math.PI * 2)
                ctx.stroke()
                break
            case "approval":
                ctx.beginPath()
                ctx.arc(9, 9, 6, 0, Math.PI * 2)
                ctx.stroke()
                ctx.beginPath()
                ctx.moveTo(6.3, 9.2)
                ctx.lineTo(8.2, 11)
                ctx.lineTo(11.8, 6.8)
                ctx.stroke()
                break
            case "ai":
                ctx.beginPath()
                ctx.moveTo(9, 2)
                ctx.quadraticCurveTo(10, 7, 15, 9)
                ctx.quadraticCurveTo(10, 11, 9, 16)
                ctx.quadraticCurveTo(8, 11, 3, 9)
                ctx.quadraticCurveTo(8, 7, 9, 2)
                ctx.closePath()
                ctx.stroke()
                break
            case "terminal":
                rr(ctx, 2, 4, 14, 10, 2)
                ctx.beginPath()
                ctx.moveTo(5, 7); ctx.lineTo(8, 9); ctx.lineTo(5, 11)
                ctx.moveTo(9.5, 11); ctx.lineTo(13, 11)
                ctx.stroke()
                break
            case "settings":
                var xs = [7, 11, 6]
                for (var j = 0; j < 3; j++) {
                    var ly = 5 + j * 4
                    ctx.beginPath()
                    ctx.moveTo(2.5, ly)
                    ctx.lineTo(15.5, ly)
                    ctx.stroke()
                    ctx.beginPath()
                    ctx.arc(xs[j], ly, 1.8, 0, Math.PI * 2)
                    ctx.stroke()
                }
                break
            case "chevron-left":
                ctx.beginPath()
                ctx.moveTo(10.5, 4); ctx.lineTo(6, 9); ctx.lineTo(10.5, 14)
                ctx.stroke()
                break
            case "chevron-right":
                ctx.beginPath()
                ctx.moveTo(7.5, 4); ctx.lineTo(12, 9); ctx.lineTo(7.5, 14)
                ctx.stroke()
                break
            case "chevron-down":
                ctx.beginPath()
                ctx.moveTo(4, 7); ctx.lineTo(9, 12); ctx.lineTo(14, 7)
                ctx.stroke()
                break
            case "pin":
                ctx.beginPath()
                ctx.moveTo(9, 2); ctx.lineTo(9, 6)
                ctx.moveTo(6, 6); ctx.lineTo(12, 6)
                ctx.lineTo(10.5, 10.5); ctx.lineTo(7.5, 10.5)
                ctx.closePath()
                ctx.moveTo(9, 10.5); ctx.lineTo(9, 16)
                ctx.stroke()
                break
            case "minimize":
                ctx.beginPath()
                ctx.moveTo(5, 13); ctx.lineTo(13, 13)
                ctx.stroke()
                break
            case "maximize":
                ctx.beginPath()
                ctx.rect(4.5, 4.5, 9, 9)
                ctx.stroke()
                break
            case "restore":
                ctx.beginPath()
                ctx.rect(4.5, 7, 7, 7)
                ctx.rect(7, 4.5, 7, 7)
                ctx.stroke()
                break
            case "close":
                ctx.beginPath()
                ctx.moveTo(5, 5); ctx.lineTo(13, 13)
                ctx.moveTo(13, 5); ctx.lineTo(5, 13)
                ctx.stroke()
                break
            case "edit":
                ctx.beginPath()
                ctx.moveTo(3.5, 12.5); ctx.lineTo(3.5, 15); ctx.lineTo(6, 15)
                ctx.lineTo(14.5, 6.5); ctx.lineTo(11.5, 3.5); ctx.closePath()
                ctx.moveTo(10, 5); ctx.lineTo(13, 8)
                ctx.stroke()
                break
            case "more":
                ctx.beginPath()
                ctx.arc(4, 9, 0.9, 0, Math.PI * 2)
                ctx.moveTo(9, 9)
                ctx.arc(9, 9, 0.9, 0, Math.PI * 2)
                ctx.moveTo(14, 9)
                ctx.arc(14, 9, 0.9, 0, Math.PI * 2)
                ctx.stroke()
                break
            case "copy":
                rr(ctx, 3, 5, 9, 9, 1.5)
                rr(ctx, 6, 8, 9, 9, 1.5)
                break
            case "trash":
                ctx.beginPath()
                ctx.moveTo(3.5, 5.5); ctx.lineTo(14.5, 5.5)
                ctx.moveTo(7, 3.5); ctx.lineTo(11, 3.5)
                ctx.moveTo(4.5, 5.5); ctx.lineTo(5.5, 15.5)
                ctx.lineTo(12.5, 15.5); ctx.lineTo(13.5, 5.5)
                ctx.moveTo(7.5, 8.5); ctx.lineTo(7.5, 12.5)
                ctx.moveTo(10.5, 8.5); ctx.lineTo(10.5, 12.5)
                ctx.stroke()
                break
            case "clock":
                ctx.beginPath()
                ctx.arc(9, 9, 6, 0, Math.PI * 2)
                ctx.moveTo(9, 9); ctx.lineTo(9, 5.5)
                ctx.moveTo(9, 9); ctx.lineTo(11.8, 10.5)
                ctx.stroke()
                break
            case "check":
                ctx.beginPath()
                ctx.moveTo(4, 9.5); ctx.lineTo(7.5, 13); ctx.lineTo(14, 5.5)
                ctx.stroke()
                break
            }
            ctx.restore()
        }
    }
}
