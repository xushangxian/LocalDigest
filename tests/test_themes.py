"""11 套品牌主题：持久化、色板对比度、图标文件完整性。"""
from __future__ import annotations

from pathlib import Path

import pytest

from localdigest import settings
from localdigest.gui.qml_bridge import _THEMES, Backend

ROOT = Path(__file__).resolve().parents[1]
QML = ROOT / "localdigest" / "gui" / "qml"

ALL_THEMES = (
    "bamboo", "pink", "ink", "blue",
    "dusk", "sakura", "camel", "tide", "terra", "celadon", "midnight",
)


# ------------------------------------------------------------------ 对比度
def _luminance(hex_color: str) -> float:
    h = hex_color.lstrip("#")
    channels = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
           for c in channels]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def _contrast(a: str, b: str) -> float:
    l1, l2 = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (l1 + 0.05) / (l2 + 0.05)


# 与设计令牌里 accent 的取值对应；accent 承载白字按钮，必须 ≥ 4.5:1
THEME_ACCENTS = {
    "bamboo": "#2F6F63",
    "pink": "#A34C66",
    "ink": "#1C1A17",
    "blue": "#3A5D88",
    "dusk": "#544B8B",
    "sakura": "#A81F57",
    "camel": "#8B5E38",
    "tide": "#22707F",
    "terra": "#A44C2F",
    "celadon": "#3B5A69",
    # 墨夜是深色主题：accent 是浅色，按对深底 #152229 校验
    "midnight": "#4FBFAE",
}
THEME_TEXT = {
    "bamboo": "#2F4F4A",
    "pink": "#6E3247",
    "ink": "#1C1A17",
    "blue": "#1F3B5E",
    "dusk": "#332C52",
    "sakura": "#5C1E38",
    "camel": "#4B3A2A",
    "tide": "#22454E",
    "terra": "#4B2E22",
    "celadon": "#2C3E47",
    "midnight": "#E4EFEC",
}


DARK_THEMES = {"midnight"}


@pytest.mark.parametrize("theme", ALL_THEMES)
def test_theme_accent_and_text_meet_aa(theme: str) -> None:
    """强调色/正文色对本主题底色至少 4.5:1（WCAG AA）；深色主题按深底校验。"""
    bg = _THEMES[theme]["bg"] if theme in DARK_THEMES else "#FFFFFF"
    assert _contrast(THEME_ACCENTS[theme], bg) >= 4.5
    assert _contrast(THEME_TEXT[theme], bg) >= 4.5
    # bridge 里的 accent 必须与设计令牌一致，否则界面与色点不配套
    assert _THEMES[theme]["accent"].upper() == THEME_ACCENTS[theme]


# ------------------------------------------------------------------ 持久化
def test_normalize_theme_falls_back() -> None:
    assert settings.normalize_theme("pink") == "pink"
    assert settings.normalize_theme("") == "blue"
    assert settings.normalize_theme("unknown") == "blue"
    assert settings.normalize_theme(None) == "blue"


def test_get_appearance_includes_theme(monkeypatch) -> None:
    monkeypatch.setattr(settings, "load_settings",
                        lambda: {"appearance": {"theme": "ink"}})
    app = settings.get_appearance()
    assert app["theme"] == "ink"


def test_get_appearance_rejects_bad_theme(monkeypatch) -> None:
    monkeypatch.setattr(settings, "load_settings",
                        lambda: {"appearance": {"theme": "evil"}})
    assert settings.get_appearance()["theme"] == "blue"


def test_theme_list_matches_settings_whitelist() -> None:
    """设置页选择器与持久化白名单必须同步，否则选完保存会回退默认主题。"""
    keys = [item["key"] for item in _bridge().themeList()]
    assert set(keys) == set(settings.THEME_KEYS)
    assert len(keys) == len(ALL_THEMES)


# ------------------------------------------------------------------ 图标文件
@pytest.mark.parametrize("theme", ALL_THEMES)
def test_theme_icon_files_exist(theme: str) -> None:
    suffix = _THEMES[theme]["logo"].removeprefix("logo").removesuffix(".png")
    assert (QML / f"logo{suffix}.png").is_file()
    assert (QML / f"app{suffix}.ico").is_file()
    assert (QML / f"tray{suffix}.png").is_file()


def test_icon_files_are_valid_images() -> None:
    from PIL import Image
    for theme in ALL_THEMES:
        for name in ("logo", "tray"):
            file_name = _THEMES[theme][name if name == "logo" else "tray"]
            with Image.open(QML / file_name) as im:
                im.verify()
        with Image.open(QML / _THEMES[theme]["ico"]) as im:
            assert len(im.ico.sizes()) >= 9


# ------------------------------------------------------------------ bridge 切换
class _FakeFacade:
    """最小 facade：只需 appearance/update_settings/settingsSaved。"""

    def __init__(self, theme: str = "bamboo") -> None:
        self.state = {"appearance": {"theme": theme}}

    def appearance(self) -> dict:
        return dict(self.state["appearance"])

    def update_settings(self, patch: dict) -> None:
        for key, value in patch.items():
            if isinstance(value, dict) and isinstance(self.state.get(key), dict):
                self.state[key].update(value)
            else:
                self.state[key] = value


def _bridge(theme: str = "bamboo") -> Backend:
    # Backend.__init__ 只建空 Model + 属性，不查库，FakeFacade 足够
    return Backend(_FakeFacade(theme))  # type: ignore[arg-type]


def test_backend_restores_theme_on_construction() -> None:
    """回归：构造时即回填持久化主题，不再先闪蓝、点设置页才切回。

    用户实测：设成粉色后重启第一步仍是默认蓝，点开设置页才变粉。根因是
    __init__ 写死 DEFAULT_THEME，只有 loadSettings() 才读真实主题。
    """
    b = _bridge("pink")
    assert b.themeName == "pink"
    assert b.logoSource == "logo_pink.png"
    assert b.accentColor == "#A34C66"
    # 未知主题回退默认蓝
    assert _bridge("not_a_theme").themeName == "blue"


def test_backend_applies_and_persists_theme() -> None:
    b = _bridge("blue")
    assert b.themeName == "blue"
    assert b.logoSource == "logo_blue.png"
    assert b.applyTheme("pink") is True
    assert b.themeName == "pink"
    assert b.logoSource == "logo_pink.png"
    assert b.windowIconFile == "app_pink.ico"
    assert b.trayIconFile == "tray_pink.png"
    assert b.accentColor == "#A34C66"
    # 落盘到 appearance.theme，下次启动能回填
    assert b._facade.state["appearance"]["theme"] == "pink"  # type: ignore[attr-defined]


def test_backend_rejects_unknown_theme() -> None:
    b = _bridge("blue")
    b.applyTheme("evil")
    assert b.themeName == "blue"


def test_theme_cycles_back_to_default() -> None:
    """切一圈再回 bamboo，所有图标文件名回到无后缀版本。"""
    b = _bridge("blue")
    for name in ALL_THEMES:
        assert b.applyTheme(name) is True
    b.applyTheme("bamboo")
    assert b.themeName == "bamboo"
    assert b.logoSource == "logo.png"
    assert b.windowIconFile == "app.ico"
    assert b.trayIconFile == "tray.png"
    assert b.accentColor == "#2F6F63"


def test_midnight_is_dark_theme() -> None:
    """墨夜走深色色板，其余主题保持浅色。"""
    b = _bridge("blue")
    assert b.isDarkTheme is False
    b.applyTheme("midnight")
    assert b.isDarkTheme is True
    assert b.bgColor == "#152229"
    assert b.logoSource == "logo_midnight.png"
    b.applyTheme("dusk")
    assert b.isDarkTheme is False
    assert b.bgColor == "#ffffff"
