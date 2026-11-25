"""版本与构建命名（打包脚本与运行时共用）。"""

from __future__ import annotations

import os
from datetime import date as _date

from localdigest import __version__


def app_version() -> str:
    return __version__


def release_name(version: str | None = None,
                 day: str | _date | None = None) -> str:
    """产物名：``LocalDigest_YYYYMMDD_vX.Y.Z``。

    同一天多次构建会得到同名目录（会被 PyInstaller 覆盖）；需要区分时改版本号。
    """
    v = version or app_version()
    if isinstance(day, _date):
        stamp = day.strftime("%Y%m%d")
    else:
        stamp = (day or _date.today().strftime("%Y%m%d")).replace("-", "")
    return f"LocalDigest_{stamp}_v{v}"


def build_info_text(version: str | None = None,
                    day: str | _date | None = None,
                    commit: str | None = None) -> str:
    import platform
    import sys

    name = release_name(version, day)
    lines = [
        f"name={name}",
        f"version={version or app_version()}",
        f"date={(day or _date.today()).isoformat() if not isinstance(day, str) else day}",
        f"python={sys.version.split()[0]}",
        f"platform={platform.platform()}",
    ]
    if commit:
        lines.append(f"git_commit={commit}")
    return "\n".join(lines) + "\n"
