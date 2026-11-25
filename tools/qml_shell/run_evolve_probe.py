"""EvolveUI 接入自检（独立进程，防止 QML 装载异常把测试进程一起挂死）。

覆盖点：
- ``EThemeBridge`` + ``FontLoader`` 是否让组件的非限定 ``theme`` / ``iconFont`` 解析成功；
- ``ECard`` / ``EButton`` / ``EInput`` / ``ESwitchButton`` 在 Basic 风格下能否创建；
- 控制台是否有 ReferenceError / TypeError 等 Qt 消息。

退出码：0 = 无报错；1 = 装载失败或有消息。
``tests/test_design_tokens.py`` 用子进程 + 超时调用本脚本，EInput 那类
「重复声明 enabled 导致装载死循环」的回归会以超时形式暴露，而不是卡死 pytest。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from localdigest.gui.qml_window import apply_quick_style  # noqa: E402

apply_quick_style()

msgs: list[str] = []

from PySide6.QtCore import QUrl, qInstallMessageHandler  # noqa: E402


def _capture(mode, context, message):  # noqa: ANN001
    msgs.append(message)


qInstallMessageHandler(_capture)

from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtQuick import QQuickView  # noqa: E402

app = QGuiApplication([sys.argv[0]])
view = QQuickView()
view.engine().addImportPath(str(ROOT / "localdigest" / "gui"))
view.setSource(QUrl.fromLocalFile(str(Path(__file__).parent / "evolve_probe.qml")))

root = view.rootObject()
print("status =", view.status().name, flush=True)
print("root =", root is not None, flush=True)
if root is not None:
    print("children =", len(root.childItems()), flush=True)
app.processEvents()

# PySide 的 QGuiApplication 启动时会报 PySide6/lib/fonts 缺失；那是打包环境的
# 噪音，不是组件问题，过滤掉再判定。
noise = ("QFontDatabase: Cannot find font directory",
         "This plugin does not support")
real = [m for m in msgs if not m.startswith(noise)]
print("msgs =", len(real), flush=True)
for m in real:
    print("  MSG:", m.replace("\n", " ")[:220], flush=True)

if view.status() != QQuickView.Ready or root is None or real:
    sys.exit(1)
sys.exit(0)
