"""入口：启动桌面 GUI（PySide6）+ 系统托盘 + 后台 worker + 极简日历 HTTP。

``python -m localdigest`` → 桌面窗口常驻（可缩到托盘），后台「扫描 + LLM + 审批 + 推送」
循环在 daemon 线程跑，另起一个 daemon 线程只服务 ``/calendar.ics`` 供 iPhone 订阅。
"""

from __future__ import annotations

from localdigest.gui.app import main

if __name__ == "__main__":
    raise SystemExit(main())