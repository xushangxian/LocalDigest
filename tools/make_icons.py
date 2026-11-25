# -*- coding: utf-8 -*-
"""生成 LocalDigest 全套应用图标（「聚流成卡」品牌标识）。

设计语义：
- 品牌蓝圆角方底 = 应用容器（对齐界面 Theme.brand #0EA5E9）
- 白色对话气泡 = QQ / 微信 / 钉钉 聊天消息来源
- 三条汇聚横条 = 把聊天「摘要」成待办（LocalDigest 的核心功能）
- 右上绿色对勾徽记 = 审批完成 / 已处理

产物（写入 localdigest/gui/qml/，随 PyInstaller 的 qml 目录一起打包）：
- app.ico    多尺寸窗口/任务栏图标（16/20/24/32/40/48/64/128/256）
- logo.png   界面品牌位用大图（256×256，透明底）
- tray.png   系统托盘简化版（64×64，去掉小尺寸看不清的对勾徽记）

依赖：Pillow。用法：.venv/Scripts/python.exe tools/make_icons.py
"""
from pathlib import Path
from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "localdigest" / "gui" / "qml"
OUT.mkdir(parents=True, exist_ok=True)

S = 8                        # 超采样倍率
W = 64 * S                   # 512 绘制画布

BRAND_L = (14, 165, 233)     # #0EA5E9
BRAND_D = (2, 132, 199)      # #0284C7
BAR_DARK = (3, 105, 161)     # #0369A1
BAR_MID = (56, 189, 248)     # #38BDF8
BAR_LIGHT = (125, 211, 252)  # #7DD3FC
CHECK = (16, 185, 129)       # #10B981
WHITE = (255, 255, 255, 255)
TRANSPARENT = (0, 0, 0, 0)


def px(v):
    return int(round(v * S))


def rounded(draw, box, radius, fill):
    draw.rounded_rectangle([px(box[0]), px(box[1]), px(box[2]), px(box[3])],
                           radius=px(radius), fill=fill)


def draw_bubble(draw, check, mini):
    bx = (10, 12, 53, 43) if not mini else (10, 12, 54, 44)
    rounded(draw, bx, 9, WHITE)
    if mini:
        draw.polygon([(px(19), px(42)), (px(19), px(51)), (px(28), px(42))], fill=WHITE)
        bars = [(18, 21, 46, 25.6, BAR_DARK), (18, 30, 38, 34.6, BAR_MID),
                (18, 39, 30, 43.6, BAR_LIGHT)]
    else:
        draw.polygon([(px(19), px(41)), (px(19), px(50)), (px(29), px(41))], fill=WHITE)
        bars = [(18, 21, 45, 24.6, BAR_DARK), (18, 28, 38, 31.6, BAR_MID),
                (18, 35, 31, 38.6, BAR_LIGHT)]
    for x1, y1, x2, y2, color in bars:
        rounded(draw, (x1, y1, x2, y2), (y2 - y1) / 2, color + (255,))
    if check:
        draw.ellipse([px(40.5), px(4.5), px(59.5), px(23.5)],
                     fill=CHECK + (255,), outline=WHITE, width=px(2.6))
        draw.line([(px(46), px(14)), (px(49), px(17)), (px(54), px(11))],
                  fill=WHITE, width=px(2.8), joint="curve")


def render_raw(check, mini):
    """正确层序：圆角蓝底 → 底部加深带 → 气泡/横条/徽记。"""
    base = Image.new("RGBA", (W, W), TRANSPARENT)
    rounded(ImageDraw.Draw(base), (0, 0, 64, 64), 15, BRAND_L + (255,))

    band = Image.new("RGBA", (W, W), TRANSPARENT)
    ImageDraw.Draw(band).rectangle([0, px(46), W, W], fill=BRAND_D + (72,))
    mask = Image.new("L", (W, W), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, W - 1, W - 1], radius=px(15), fill=255)
    band = Image.composite(band, Image.new("RGBA", (W, W), TRANSPARENT), mask)
    base = Image.alpha_composite(base, band)   # 合成，不擦除底层

    draw_bubble(ImageDraw.Draw(base), check, mini)
    return base


def save():
    full_hi = render_raw(check=True, mini=False)   # 512 画布
    mini_hi = render_raw(check=False, mini=True)
    full_hi.resize((256, 256), Image.LANCZOS).save(OUT / "logo.png")
    mini_hi.resize((64, 64), Image.LANCZOS).save(OUT / "tray.png")
    sizes = [(s, s) for s in (16, 20, 24, 32, 40, 48, 64, 128, 256)]
    full_hi.resize((256, 256), Image.LANCZOS).save(OUT / "app.ico", format="ICO", sizes=sizes)
    for name in ("app.ico", "logo.png", "tray.png"):
        p = OUT / name
        print(f"{p}  {p.stat().st_size} bytes")


if __name__ == "__main__":
    save()
