"""WCAG 2.1 对比度计算：给设计 token 定色用，避免凭感觉选色。

数值必须与 ``localdigest/gui/qml/DesignTokens.qml`` 一致；改色板时先改这里、
跑一遍确认全部 AA，再同步 QML。``tests/test_design_tokens.py`` 会读 QML
单例并逐对重算，防止两边漂移。

LocalDigest 2.0 说明：
- ``brand`` (#0EA5E9) 是品牌展示色，压白字只有 2.77:1，**不用于**正文/按钮文字；
- 可交互强调色走 ``accent`` (#0369A1)，白字 5.93:1；hover/pressed 更深；
- ``subtle`` (#94A3B8) 只用于 placeholder/禁用态，不参与正文对比度判定。

用法：python tools/qml_shell/contrast.py
"""
from __future__ import annotations

import sys

LIGHT = {
    "panelBg": "#F8FAFC",
    "surface": "#FFFFFF",
    "surfaceSunken": "#F1F5F9",
    "surfaceHover": "#F8FAFC",
    "textMain": "#1E293B",
    "muted": "#475569",
    "faint": "#64748B",
    "subtle": "#94A3B8",
    "brand": "#0EA5E9",
    "brandHover": "#0284C7",
    "brandSoft": "#E0F2FE",
    "accent": "#0369A1",
    "accentHover": "#075985",
    "accentPressed": "#0C4A6E",
    "accentSoft": "#E0F2FE",
    "danger": "#DC2626",
    "dangerBg": "#FEF2F2",
    "success": "#15803D",
    "successBg": "#F0FDF4",
    "successBright": "#16A34A",
    "warning": "#B45309",
    "warningBg": "#FFFBEB",
    "warningBright": "#D97706",
    "info": "#0369A1",
    "infoBg": "#EFF6FF",
    "border": "#E2E8F0",
    "borderStrong": "#CBD5E1",
    "focusRing": "#0284C7",
}

DARK = {
    "panelBg": "#0F172A",
    "surface": "#1E293B",
    "surfaceSunken": "#0B1220",
    "surfaceHover": "#243247",
    "textMain": "#F1F5F9",
    "muted": "#CBD5E1",
    "faint": "#94A3B8",
    "subtle": "#64748B",
    "brand": "#38BDF8",
    "brandHover": "#7DD3FC",
    "brandSoft": "#0C4A6E",
    "accent": "#7DD3FC",
    "accentHover": "#38BDF8",
    "accentPressed": "#0EA5E9",
    "accentSoft": "#0C4A6E",
    "danger": "#FCA5A5",
    "dangerBg": "#3F1D1D",
    "success": "#86EFAC",
    "successBg": "#163A26",
    "successBright": "#4ADE80",
    "warning": "#FCD34D",
    "warningBg": "#3D2E12",
    "warningBright": "#FBBF24",
    "info": "#7DD3FC",
    "infoBg": "#122B45",
    "border": "#334155",
    "borderStrong": "#475569",
    "focusRing": "#38BDF8",
}


def _lin(c: float) -> float:
    c = c / 255.0
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def lum(hex_color: str) -> float:
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def ratio(a: str, b: str) -> float:
    la, lb = lum(a), lum(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def verdict(r: float, large: bool = False) -> str:
    aa = 3.0 if large else 4.5
    aaa = 4.5 if large else 7.0
    if r >= aaa:
        return "AAA"
    if r >= aa:
        return "AA"
    return "FAIL"


def report(name: str, pal: dict, pairs: list[tuple[str, str]]) -> None:
    print(f"\n=== {name} ===")
    print(f"{'前景':<14}{'背景':<14}{'对比度':>8}  {'结论':<6} 建议")
    for fg, bg in pairs:
        r = ratio(pal[fg], pal[bg])
        v = verdict(r)
        hint = "" if v != "FAIL" else "→ 不可用于正文"
        print(f"{fg:<14}{bg:<14}{r:>8.2f}  {v:<6} {hint}")


if __name__ == "__main__":
    try:  # Windows 控制台默认 GBK，避免中文表头乱码
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

    pairs = [
        ("textMain", "surface"),
        ("textMain", "panelBg"),
        ("muted", "surface"),
        ("muted", "panelBg"),
        ("faint", "surface"),
        ("faint", "panelBg"),
        ("accent", "surface"),
        ("accent", "panelBg"),
        ("accent", "accentSoft"),
        ("danger", "surface"),
        ("danger", "panelBg"),
        ("success", "panelBg"),
        ("success", "successBg"),
        ("warning", "panelBg"),
        ("warning", "warningBg"),
        ("info", "panelBg"),
        ("textMain", "surfaceSunken"),
        ("muted", "surfaceSunken"),
    ]
    report("Light", LIGHT, pairs)
    report("Dark", DARK, pairs)

    print("\n=== 白字压强调色（按钮/选中态）===")
    for name, pal in (("Light", LIGHT), ("Dark", DARK)):
        for key in ("accent", "accentHover", "accentPressed"):
            r = ratio("#FFFFFF" if name == "Light" else "#0B0E15", pal[key])
            print(f"{name:<7}{key:<15}{r:>6.2f}  {verdict(r)}")

    print("\n=== 品牌展示色（不承载正文，仅参考）===")
    for name, pal in (("Light", LIGHT), ("Dark", DARK)):
        for key in ("brand", "brandHover"):
            r = ratio("#FFFFFF" if name == "Light" else "#0B0E15", pal[key])
            print(f"{name:<7}{key:<15}{r:>6.2f}  {verdict(r)}")
