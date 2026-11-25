"""PyInstaller 打包入口：启动桌面 GUI。"""
from localdigest.gui.app import main

if __name__ == "__main__":
    raise SystemExit(main())