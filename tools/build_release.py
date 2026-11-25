"""按「日期 + 版本号」打包 LocalDigest。

用法（仓库根目录）：
    python tools/build_release.py                 # 构建 dist/LocalDigest_YYYYMMDD_vX.Y.Z
    python tools/build_release.py --name-only     # 只打印本次产物名
    python tools/build_release.py --no-build      # 生成 spec 但不调用 PyInstaller
    python tools/build_release.py --version 0.2.1 # 临时指定版本号

说明：
- 以根目录 ``LocalDigest.spec`` 为模板，把 ``name='LocalDigest'`` 替换成本次产物名；
- 生成的 spec 是临时文件，构建结束即删除（``.gitignore`` 已忽略 ``*.spec``）；
- 构建完成后在产物目录写 ``BUILD_INFO.txt``（版本/日期/git commit/Python）。
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

sys.path.insert(0, str(ROOT))
from localdigest.buildinfo import build_info_text, release_name  # noqa: E402

SPEC = ROOT / "LocalDigest.spec"


def _git_commit() -> str:
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"],
                             cwd=ROOT, capture_output=True, text=True, check=False)
        return out.stdout.strip()
    except OSError:
        return ""


def make_spec(name: str) -> Path:
    """只改 COLLECT 的产物目录名，EXE 保持 ``LocalDigest.exe``。

    这样快捷方式/开机自启路径不随版本变化，而 ``dist/<日期>_v<版本>/`` 可以并存对比。
    """
    text = SPEC.read_text(encoding="utf-8")
    matches = list(re.finditer(r"name='LocalDigest'", text))
    if len(matches) != 2:
        raise SystemExit(f"LocalDigest.spec 里 name='LocalDigest' 出现 {len(matches)} 次"
                         "（应为 EXE 与 COLLECT 各一次），请检查模板")
    m = matches[-1]                     # 最后一个属于 COLLECT
    replaced = text[:m.start()] + f"name='{name}'" + text[m.end():]
    tmp = ROOT / f".build_{name}.spec"
    tmp.write_text(replaced, encoding="utf-8")
    return tmp


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="构建带日期与版本号的 LocalDigest")
    ap.add_argument("--version", default=None, help="覆盖版本号（默认读 localdigest.__version__）")
    ap.add_argument("--date", default=None, help="覆盖日期 YYYYMMDD（默认今天）")
    ap.add_argument("--name-only", action="store_true", help="只打印产物名")
    ap.add_argument("--no-build", action="store_true", help="只生成临时 spec")
    args = ap.parse_args(argv)

    name = release_name(args.version, args.date or date.today())
    if args.name_only:
        print(name)
        return 0

    spec = make_spec(name)
    print(f"产物名：{name}")
    print(f"临时 spec：{spec.name}")
    if args.no_build:
        return 0

    try:
        proc = subprocess.run(
            [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", str(spec)],
            cwd=ROOT)
        if proc.returncode != 0:
            return proc.returncode
    finally:
        spec.unlink(missing_ok=True)

    out = ROOT / "dist" / name
    if not out.is_dir():
        print(f"构建完成但未找到产物目录：{out}", file=sys.stderr)
        return 1
    (out / "BUILD_INFO.txt").write_text(
        build_info_text(args.version, args.date or date.today(), _git_commit()),
        encoding="utf-8")
    print(f"完成：{out}")
    print(f"       {out / 'LocalDigest.exe'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
