"""从「小安鱼篓 AnBasket」品牌视觉手册的 11 套配色生成 GUI 图标（可重复执行）。

用法（项目根目录）：
    .venv/Scripts/python.exe tools/brand_icons/build.py

产出（每套主题三件）：
    localdigest/gui/qml/logo{_suffix}.png  侧边栏品牌标记（彩色完整版）
    localdigest/gui/qml/app{_suffix}.ico   窗口/任务栏（≥48 彩色，<48 单线）
    localdigest/gui/qml/tray{_suffix}.png  系统托盘（深色底反白线稿）
    tools/brand_icons/preview.png          11 主题对照预览（自查用，不打包）

配色取自品牌手册（综合.html，主题色库 v1.1）各 [data-theme] 变量块；
bamboo 为默认（文件名无后缀），其余主题用后缀区分。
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

# 每套主题：mark.svg / mark-line.svg 里的占位色 → 主题色
# wave 波纹 / fish 小鱼 / eye 鱼眼 / open 篓口内壁 / body 篓身 /
# weave 编织纹 / rim 篓口描边 / shadow 托底弧线
# tile/tile_border 圆角底；dark 托盘深色底；tray_fish 托盘小鱼色
THEMES: dict[str, dict[str, str]] = {
    "bamboo": {
        "suffix": "",           # 默认主题文件名无后缀
        "wave": "#A8D8D0", "fish": "#F08A5D", "eye": "#2F4F4A",
        "open": "#3E8578", "body": "#4C9A8A", "weave": "#F6F1E7",
        "rim": "#2F4F4A", "shadow": "#A8D8D0",
        "tile": "#FFF9EE", "tile_border": "#E7DECD",
        "dark": "#2F4F4A", "tray_fish": "#FF9F68",
        "hi": "",               # 黑白主题专有：鱼背留白高光
    },
    "pink": {
        "suffix": "_pink",
        "wave": "#F6C9D3", "fish": "#F0A96B", "eye": "#6E3247",
        "open": "#D4708C", "body": "#E98BA4", "weave": "#FFF2F0",
        "rim": "#6E3247", "shadow": "#F6C9D3",
        "tile": "#FFF4F2", "tile_border": "#F1DCDA",
        "dark": "#6E3247", "tray_fish": "#F0A96B", "hi": "",
    },
    "ink": {
        "suffix": "_ink",
        "wave": "#C9C4BD", "fish": "#1C1A17", "eye": "#F7F4EF",
        "open": "#8A8580", "body": "#3D3A35", "weave": "#F7F4EF",
        "rim": "#1C1A17", "shadow": "#C9C4BD",
        "tile": "#FFFFFF", "tile_border": "#E4DFD8",
        "dark": "#1C1A17", "tray_fish": "#F7F4EF",
        # 黑白版鱼是墨块 + 一弯留白高光，手册 mark.svg 专有的一条 path
        "hi": '<path d="M-2 -6C2 -10 9 -11 13 -8" fill="none" '
              'stroke="#F7F4EF" stroke-width="4.5" stroke-linecap="round"/>\n    ',
    },
    "blue": {
        "suffix": "_blue",
        "wave": "#BFD8EE", "fish": "#F0A96B", "eye": "#1F3B5E",
        "open": "#4A73A8", "body": "#6E9FD6", "weave": "#EAF3FB",
        "rim": "#1F3B5E", "shadow": "#BFD8EE",
        "tile": "#EDF4FC", "tile_border": "#DCE7F3",
        "dark": "#1F3B5E", "tray_fish": "#F0A96B", "hi": "",
    },
    # ---------------------------------- 综合.html 主题色库 v1.1 的 7 套新增主题
    "dusk": {
        "suffix": "_dusk",
        "wave": "#BFB9E6", "fish": "#EFA75C", "eye": "#332C52",
        "open": "#544B8B", "body": "#6B62A6", "weave": "#F1EFF7",
        "rim": "#332C52", "shadow": "#BFB9E6",
        "tile": "#FAF8FE", "tile_border": "#E2DEEF",
        "dark": "#2B2547", "tray_fish": "#EFA75C", "hi": "",
    },
    "sakura": {
        # 樱序玫粉：与桃夭粉的低饱和藕粉拉开色相，避免两个粉色主题看着重复。
        "suffix": "_sakura",
        "wave": "#F0A8C4", "fish": "#F0A96B", "eye": "#5C1E38",
        "open": "#B3255C", "body": "#D9477A", "weave": "#FFF9FB",
        "rim": "#5C1E38", "shadow": "#F0A8C4",
        "tile": "#FFF9FB", "tile_border": "#F0D3E0",
        "dark": "#2E1424", "tray_fish": "#F0A96B", "hi": "",
    },
    "camel": {
        "suffix": "_camel",
        "wave": "#E3C9A4", "fish": "#4B7FA6", "eye": "#4B3A2A",
        "open": "#8B5E38", "body": "#A9764B", "weave": "#F7EFE1",
        "rim": "#4B3A2A", "shadow": "#E3C9A4",
        "tile": "#FDF8EF", "tile_border": "#EADCC3",
        "dark": "#402F20", "tray_fish": "#4B7FA6", "hi": "",
    },
    "tide": {
        "suffix": "_tide",
        "wave": "#A6D3DC", "fish": "#FF8C5A", "eye": "#22454E",
        "open": "#22707F", "body": "#2C8AA0", "weave": "#EAF2F4",
        "rim": "#22454E", "shadow": "#A6D3DC",
        "tile": "#F6FAFB", "tile_border": "#D6E5E8",
        "dark": "#1B3B43", "tray_fish": "#FF8C5A", "hi": "",
    },
    "terra": {
        "suffix": "_terra",
        "wave": "#EFBB9F", "fish": "#3E8C7E", "eye": "#4B2E22",
        "open": "#A44C2F", "body": "#C2603F", "weave": "#F8EDE3",
        "rim": "#4B2E22", "shadow": "#EFBB9F",
        "tile": "#FDF6EF", "tile_border": "#EFD8C5",
        "dark": "#3D241A", "tray_fish": "#3E8C7E", "hi": "",
    },
    "celadon": {
        "suffix": "_celadon",
        "wave": "#A9C2CE", "fish": "#DE9150", "eye": "#2C3E47",
        "open": "#3B5A69", "body": "#4E7183", "weave": "#EDF1F3",
        "rim": "#2C3E47", "shadow": "#A9C2CE",
        "tile": "#F7FAFB", "tile_border": "#DAE3E7",
        "dark": "#24343C", "tray_fish": "#DE9150", "hi": "",
    },
    "midnight": {
        "suffix": "_midnight",
        "wave": "#3E6673", "fish": "#FFA26B", "eye": "#0F1A20",
        "open": "#3E9C8D", "body": "#4FBFAE", "weave": "#152229",
        "rim": "#0F1A20", "shadow": "#2E4A52",
        "tile": "#1D2E36", "tile_border": "#2C414A",
        "dark": "#0F1A20", "tray_fish": "#FFA26B", "hi": "",
    },
}

# mark.svg 默认色（bamboo）→ 替换为各主题色
_DEFAULT = {
    "wave": "#A8D8D0", "fish": "#F08A5D", "eye": "#2F4F4A",
    "open": "#3E8578", "body": "#4C9A8A", "weave": "#F6F1E7",
    "rim": "#2F4F4A", "shadow": "#A8D8D0",
}


def recolor(svg: str, theme: dict[str, str]) -> str:
    """把 SVG 里的默认品牌色替换为指定主题色。"""
    for key, old in _DEFAULT.items():
        svg = svg.replace(old, theme[key])
    if theme["hi"] and '<circle cx="14"' in svg:
        # 黑白主题：鱼眼之前插入留白高光
        svg = svg.replace('<circle cx="14"', theme["hi"] + '<circle cx="14"', 1)
    return svg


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


def make_icon(svg_text: str, size: int, *, bg: str | None = "#FFF9EE",
              border: str | None = "#E7DECD", mark_ratio: float = 0.88) -> Image.Image:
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


def build_theme(name: str, theme: dict[str, str], mark: str, line: str) -> None:
    """生成一套主题的 logo / ico / tray。"""
    sfx = theme["suffix"]
    full = recolor(mark, theme)
    # 单线版只有两种颜色：篓线 #2F4F4A（rim）与小鱼 #F08A5D（fish）。
    # 不能走通用 recolor——那里的 eye 也是 #2F4F4A，会先把线稿换成鱼眼色；
    # 对 ink 主题鱼眼是浅色，结果白底白线完全看不见。
    thin = line.replace(_DEFAULT["rim"], theme["rim"]) \
               .replace(_DEFAULT["fish"], theme["fish"])

    # 侧边栏 30x30 显示：彩色完整版，留白稍多保证缩小后不糊。
    make_icon(full, 256, bg=theme["tile"], border=theme["tile_border"],
              mark_ratio=0.86).save(QML / f"logo{sfx}.png")

    # 窗口图标：≥48 用彩色完整版，<48 用单线版。
    ico_sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
    images = []
    for s in ico_sizes:
        svg = full if s >= 48 else thin
        images.append((s, make_icon(svg, s, bg=theme["tile"],
                                    border=theme["tile_border"],
                                    mark_ratio=0.90 if s >= 48 else 0.94)))
    (QML / f"app{sfx}.ico").write_bytes(_ico_bytes(images))

    # 托盘：主题深色圆角底 + 反白线稿 + 主题小鱼色，深浅任务栏都清晰。
    # mark-line 里篓线用 rim 色、鱼用 fish 色、鱼眼用 eye 色：
    # 线稿换成浅底的 tile 色，鱼换成 tray_fish 色，鱼眼保持深色 eye。
    tray = thin.replace(theme["rim"], theme["tile"]) \
               .replace(theme["fish"], theme["tray_fish"])
    make_icon(tray, 64, bg=theme["dark"], border=None,
              mark_ratio=0.92).save(QML / f"tray{sfx}.png")


def build_preview(mark: str, line: str) -> None:
    """全部主题对照预览（自查用）。"""
    row_h = 58
    preview = Image.new("RGBA", (960, 20 + len(THEMES) * row_h), (246, 241, 231, 255))
    d = ImageDraw.Draw(preview)
    for row, (name, theme) in enumerate(THEMES.items()):
        full = recolor(mark, theme)
        # 单线版与 build_theme 走同一套替换，避免预览与真实图标不一致
        thin = line.replace(_DEFAULT["rim"], theme["rim"]) \
                   .replace(_DEFAULT["fish"], theme["fish"])
        x = 16
        for s, label in [(96, "96"), (64, "64"), (48, "48"), (32, "32"), (16, "16")]:
            svg = full if s >= 64 else thin
            im = make_icon(svg, s, bg=theme["tile"], border=theme["tile_border"],
                           mark_ratio=0.90 if s >= 64 else 0.94)
            preview.alpha_composite(im, (x, 12 + row * row_h + (48 - s) // 2))
            d.text((x + 60, 20 + row * row_h), f"{name} {label}",
                   fill=(47, 79, 74, 255))
            x += 120
    preview.save(HERE / "preview.png")


def main() -> None:
    # QSvgRenderer 必须在 QGuiApplication 之后构造，否则 PySide6 会段错误。
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])

    mark = MARK.read_text(encoding="utf-8")
    line = LINE.read_text(encoding="utf-8")
    for name, theme in THEMES.items():
        build_theme(name, theme, mark, line)
    build_preview(mark, line)
    print(f"生成完成：{len(THEMES)} 套主题各 logo / app.ico / tray.png + preview.png")


if __name__ == "__main__":
    main()
