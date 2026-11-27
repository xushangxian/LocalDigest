"""从「小安鱼篓」品牌视觉手册的 SVG 生成 GUI 图标（可重复执行）。

用法（项目根目录）：
    .venv/Scripts/python.exe tools/brand_icons/build.py

产出：
    localdigest/gui/qml/logo.png   侧边栏品牌标记（彩色完整版）
    localdigest/gui/qml/app.ico    窗口/任务栏（≥48 彩色版，<48 单线版）
    localdigest/gui/qml/tray.png   系统托盘（深色单线版，深浅任务栏都清晰）
    tools/brand_icons/preview.png  尺寸阶梯预览（自查用，不打包）
"""

from __future__ import annotations

import io
import struct
from pathlib import Path

from PIL import Image, ImageDraw
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
QML = ROOT / "localdigest" / "gui" / "qml"

MARK = HERE / "mark.svg"
LINE = HERE / "mark-line.svg"

CREAM = "#FFF9EE"
CREAM_BORDER = "#E7DECD"
INK = "#2F4F4A"
CORAL = "#F08A5D"
CORAL_LIGHT = "#FF9F68"


def _qimage_to_pil(img: QImage) -> Image.Image:
    # 注意：不能写 QBuffer(QByteArray()) —— 临时 QByteArray 会被提前回收，
    # PySide6 下访问 buf.data() 直接 access violation（无参构造才安全）。
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    buf.close()
    return Image.open(io.BytesIO(bytes(buf.data()))).convert("RGBA")


def render_svg(svg_text: str, size: int) -> Image.Image:
    """把 SVG 渲染成透明背景 RGBA 图（4 倍超采样后 Lanczos 缩小）。"""
    ss = 4
    renderer = QSvgRenderer(QByteArray(svg_text.encode("utf-8")))
    if not renderer.isValid():
        raise ValueError("SVG 渲染器初始化失败")
    img = QImage(size * ss, size * ss, QImage.Format_ARGB32)
    img.fill(0x00000000)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    renderer.render(p, QRectF(0, 0, size * ss, size * ss))
    p.end()
    return _qimage_to_pil(img).resize((size, size), Image.LANCZOS)


def _rounded_tile(size: int, bg: str, border: str | None) -> Image.Image:
    tile = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(tile)
    r = round(size * 0.22)
    pad = max(1, round(size * 0.012))
    d.rounded_rectangle([pad, pad, size - pad - 1, size - pad - 1],
                        radius=r, fill=bg, outline=border, width=max(1, round(size * 0.008)))
    return tile


def make_icon(svg_text: str, size: int, *, bg: str | None = CREAM,
              border: str | None = CREAM_BORDER, mark_ratio: float = 0.88) -> Image.Image:
    """圆角底 + 居中的篓/鱼图形。"""
    scale = 4
    big = size * scale
    tile = _rounded_tile(big, bg, border) if bg else Image.new("RGBA", (big, big), (0, 0, 0, 0))
    ms = round(big * mark_ratio)
    mark = render_svg(svg_text, ms)
    off = (big - ms) // 2
    tile.alpha_composite(mark, (off, off))
    return tile.resize((size, size), Image.LANCZOS)


def _ico_bytes(images: list[tuple[int, Image.Image]]) -> bytes:
    """写 ICO（PNG 压缩条目），允许每个尺寸用不同源图（大彩色 / 小单线）。"""
    count = len(images)
    out = io.BytesIO()
    out.write(struct.pack("<HHH", 0, 1, count))
    offset = 6 + 16 * count
    entries = []
    for size, img in images:
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        data = buf.getvalue()
        entries.append((size, len(data), offset, data))
        offset += len(data)
    for size, nbytes, off, _ in entries:
        b = 0 if size == 256 else size
        out.write(struct.pack("<BBBBHHII", b, b, 0, 0, 1, 32, nbytes, off))
    for _, _, _, data in entries:
        out.write(data)
    return out.getvalue()


def _tray_svg() -> str:
    """深色托盘：线稿反白，鱼保持暖色（深浅任务栏都清晰）。"""
    svg = LINE.read_text(encoding="utf-8")
    svg = svg.replace(f'stroke="{INK}"', f'stroke="{CREAM}"')
    svg = svg.replace(f'fill="{CORAL}"', f'fill="{CORAL_LIGHT}"')
    return svg


def main() -> None:
    # QSvgRenderer 必须在 QGuiApplication 之后构造，否则 PySide6 会段错误。
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])

    full = MARK.read_text(encoding="utf-8")
    line = LINE.read_text(encoding="utf-8")
    tray = _tray_svg()

    # 侧边栏 30x30 显示：彩色完整版，留白稍多保证缩小后不糊。
    make_icon(full, 256, mark_ratio=0.86).save(QML / "logo.png")

    # 窗口图标：≥48 用彩色完整版，<48 用单线版（手册「尺寸阶梯」建议）。
    ico_sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
    images = []
    for s in ico_sizes:
        svg = full if s >= 48 else line
        images.append((s, make_icon(svg, s, mark_ratio=0.90 if s >= 48 else 0.94)))
    (QML / "app.ico").write_bytes(_ico_bytes(images))

    # 托盘：深墨青圆角底 + 反白线稿 + 珊瑚鱼，透明外围。
    make_icon(tray, 64, bg=INK, border=None, mark_ratio=0.92).save(QML / "tray.png")

    # 预览阶梯（自查用）
    preview = Image.new("RGBA", (760, 150), (246, 241, 231, 255))
    d = ImageDraw.Draw(preview)
    x = 18
    for s, label in [(128, "128"), (96, "96"), (64, "64"), (48, "48"), (32, "32"), (16, "16")]:
        svg = full if s >= 64 else line
        im = make_icon(svg, s, mark_ratio=0.90 if s >= 64 else 0.94)
        preview.alpha_composite(im, (x, 18 + (96 - s) // 2))
        d.text((x + s // 2 - 10, 124), label, fill=(47, 79, 74, 255))
        x += s + 26
    preview.save(HERE / "preview.png")
    print("生成完成：logo.png / app.ico / tray.png / preview.png")


if __name__ == "__main__":
    main()
