"""微信 DLL 探测与取钥诊断、路径保存交互信号的回归测试。

本机可能没有微信安装，因此只验证「显式指定」与「失败可见」两条可确定性
验证的路径；真实 .dat/内存取钥仍需在有微信的机器上实测。
"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from localdigest.core.adapters import discovery


def _touch(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"MZ\x90\x00")
    return path


def test_explicit_dll_file_wins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """环境变量直接指向 dll 文件时必须被找到（自定义安装位置的逃生口）。"""
    dll = _touch(tmp_path / "custom" / "Weixin.dll")
    monkeypatch.setenv("LOCALDIGEST_WEIXIN_DLL", str(dll))
    with patch.object(discovery, "find_process_image_paths", return_value=[]):
        found = discovery.discover_weixin_dll()
    assert dll in found


def test_explicit_dll_dir_finds_version_subdir(tmp_path: Path,
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    """环境变量指向安装目录时要能找到版本子目录里的 dll。"""
    dll = _touch(tmp_path / "installed" / "4.2.0.13" / "Weixin.dll")
    monkeypatch.setenv("LOCALDIGEST_WEIXIN_DLL", str(tmp_path / "installed"))
    with patch.object(discovery, "find_process_image_paths", return_value=[]):
        found = discovery.discover_weixin_dll()
    assert dll in found


def test_missing_dll_and_process_are_logged() -> None:
    """取钥失败必须留下可诊断的原因，不能只有一句 wechat_key_missing。"""
    from localdigest.runtime import snapshots

    messages: list[str] = []
    with patch("localdigest.core.discovery.discover_weixin_dll", return_value=[]), \
            patch("localdigest.core.discovery.find_wechat_pids", return_value=[]), \
            patch.object(snapshots.runlog, "log",
                         side_effect=lambda m, **k: messages.append(m)), \
            patch.object(snapshots.runlog, "warn",
                         side_effect=lambda m, **k: messages.append(m)):
        result = snapshots._auto_capture_wechat_key([])
    assert result is None
    assert any("Weixin.dll" in m for m in messages)
    assert any("微信进程" in m for m in messages)


def test_source_path_feedback_signals_exist() -> None:
    """保存路径的 started/finished 信号必须存在，QML 才能显示进行中状态。"""
    from localdigest.gui.qml_bridge import Backend

    assert hasattr(Backend, "sourcePathsStarted")
    assert hasattr(Backend, "sourcePathsFinished")


def test_settings_view_connects_feedback_signals() -> None:
    """QML 必须监听这两个信号，否则后端发了信号界面仍无反馈。"""
    qml = Path(__file__).resolve().parents[1] / "localdigest" / "gui" / "qml" / "SettingsView.qml"
    text = qml.read_text(encoding="utf-8")
    assert "function onSourcePathsStarted" in text
    assert "function onSourcePathsFinished" in text
    assert "sourcePathsBusy" in text
