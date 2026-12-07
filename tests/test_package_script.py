"""通用打包脚本 tools/package.py 的关键逻辑单测（不真正构建）。"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_spec = importlib.util.spec_from_file_location("package_tool", ROOT / "tools" / "package.py")
pkg = importlib.util.module_from_spec(_spec)
assert _spec.loader
_spec.loader.exec_module(pkg)


def test_version_format_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pkg, "INIT", tmp_path / "__init__.py")
    monkeypatch.setattr(pkg, "ISS", tmp_path / "x.iss")
    with pytest.raises(SystemExit):
        pkg.write_version("v1.2")


def test_write_version_rewrites_all_three_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ini = tmp_path / "__init__.py"
    ini.write_text('"""doc"""\n__version__ = "0.3.4"\n', encoding="utf-8")
    iss = tmp_path / "x.iss"
    iss.write_text('#define MyAppVersion "0.3.4"\n#define MyBuildDir "..\\dist\\LocalDigest_20261129_v0.3.4"\n',
                   encoding="utf-8")
    proj = tmp_path / "pyproject.toml"
    proj.write_text('[project]\nversion = "0.3.4"\n', encoding="utf-8")
    monkeypatch.setattr(pkg, "INIT", ini)
    monkeypatch.setattr(pkg, "ISS", iss)
    monkeypatch.setattr(pkg, "PYPROJECT", proj)

    pkg.write_version("0.3.5")

    assert '__version__ = "0.3.5"' in ini.read_text(encoding="utf-8")
    iss_text = iss.read_text(encoding="utf-8")
    assert '#define MyAppVersion "0.3.5"' in iss_text
    assert "LocalDigest_20261129_v0.3.5" in iss_text
    assert "0.3.4" not in iss_text
    assert 'version = "0.3.5"' in proj.read_text(encoding="utf-8")


def test_accept_reports_missing_artifact(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pkg, "ROOT", tmp_path)
    monkeypatch.setattr(pkg, "_pyz_names", lambda name: set())
    ok = pkg.accept("LocalDigest_20990101_v9.9.9", "9.9.9")
    assert ok is False
    report = (tmp_path / "dist" / "LocalDigest_20990101_v9.9.9" / "ACCEPTANCE.txt").read_text(encoding="utf-8")
    assert "[FAIL] 主程序存在" in report
    assert "[FAIL] BUILD_INFO.txt" in report


def test_accept_passes_when_all_present(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    name = "LocalDigest_20990101_v9.9.9"
    out = tmp_path / "dist" / name
    (out / "_internal" / "localdigest" / "gui" / "qml").mkdir(parents=True)
    (out / "_internal" / "models").mkdir(parents=True)
    (out / "LocalDigest.exe").write_bytes(b"x" * (6 * 1024 * 1024))
    (out / "BUILD_INFO.txt").write_text("version=9.9.9\n", encoding="utf-8")
    (out / "_internal" / "localdigest" / "gui" / "qml" / "Main.qml").write_text("", encoding="utf-8")
    (out / "_internal" / "models" / "notice_classifier.pure.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(pkg, "ROOT", tmp_path)
    monkeypatch.setattr(pkg, "_pyz_names", lambda n: set(pkg.PYZ_MUST_HAVE))

    ok = pkg.accept(name, "9.9.9")
    assert ok is True


def test_accept_blocks_heavy_deps(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    name = "LocalDigest_20990101_v9.9.9"
    out = tmp_path / "dist" / name
    (out / "_internal" / "sklearn").mkdir(parents=True)
    monkeypatch.setattr(pkg, "ROOT", tmp_path)
    monkeypatch.setattr(pkg, "_pyz_names", lambda n: set(pkg.PYZ_MUST_HAVE))
    ok = pkg.accept(name, "9.9.9")
    assert ok is False
    report = (out / "ACCEPTANCE.txt").read_text(encoding="utf-8")
    assert "[FAIL] 未混入 sk/scipy 重依赖" in report


def test_accept_numpy_is_info_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """numpy 是 OCR 硬依赖、按需加载，只记 INFO 不拦截。"""
    name = "LocalDigest_20990101_v9.9.9"
    out = tmp_path / "dist" / name
    (out / "_internal" / "localdigest" / "gui" / "qml").mkdir(parents=True)
    (out / "_internal" / "models").mkdir(parents=True)
    (out / "LocalDigest.exe").write_bytes(b"x" * (6 * 1024 * 1024))
    (out / "BUILD_INFO.txt").write_text("version=9.9.9\n", encoding="utf-8")
    (out / "_internal" / "localdigest" / "gui" / "qml" / "Main.qml").write_text("", encoding="utf-8")
    (out / "_internal" / "models" / "notice_classifier.pure.json").write_text("{}", encoding="utf-8")
    (out / "_internal" / "numpy").mkdir(parents=True)
    monkeypatch.setattr(pkg, "ROOT", tmp_path)
    monkeypatch.setattr(pkg, "_pyz_names", lambda n: set(pkg.PYZ_MUST_HAVE))
    ok = pkg.accept(name, "9.9.9")
    assert ok is True
    report = (out / "ACCEPTANCE.txt").read_text(encoding="utf-8")
    assert "[INFO] 按需依赖（OCR 用，不常驻）：numpy" in report


def test_pyz_must_have_covers_wechat_media() -> None:
    assert "localdigest.media.wechat_media" in pkg.PYZ_MUST_HAVE
    assert "Crypto.Cipher" in pkg.PYZ_MUST_HAVE
