"""LocalDigest 通用一键打包器。

一条命令串起：环境自检 → 全量测试 → 便携版构建 → 产物验收 →（可选）安装包/归档。
默认产物：dist/LocalDigest_<日期>_v<版本>/（onedir 便携版，不压缩、不生成 setup）。

用法（仓库根目录，双击「一键打包.bat」或命令行）：
    python tools/package.py                        # 一键打包当前版本（默认跑全量测试）
    python tools/package.py --version 0.3.5        # 只让本次产物用指定版本（不改源码）
    python tools/package.py --set-version 0.3.5    # 先把版本回写到源码(__init__.py+iss)再打包
    python tools/package.py --date 20261201        # 指定产物日期戳
    python tools/package.py --no-test              # 跳过测试（不推荐）
    python tools/package.py --setup                # 额外编译 Inno Setup 安装包
    python tools/package.py --archive              # 额外把便携目录压成 zip
    python tools/package.py --open                 # 完成后打开产物目录
    python tools/package.py --plan                 # 只打印打包计划，不执行
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import zipfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Windows 控制台中文输出：配合「一键打包.bat」的 chcp 65001；直接命令行也保证不崩。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass

from localdigest import __version__  # noqa: E402
from localdigest.buildinfo import build_info_text, release_name  # noqa: E402

PY = sys.executable
ISS = ROOT / "tools" / "installer" / "LocalDigest.iss"
INIT = ROOT / "localdigest" / "__init__.py"
PYPROJECT = ROOT / "pyproject.toml"
BUILD_SCRIPT = ROOT / "tools" / "build_release.py"

# 验收时必须在 PYZ 内的关键模块（本轮改动 + 低内存链路 + 解密依赖）
PYZ_MUST_HAVE = (
    "localdigest.media.wechat_media",
    "localdigest.media.enrich",
    "localdigest.ml.pure_model",
    "localdigest.core.adapters.discovery",
    "localdigest.core.adapters.wechat_key",
    "Crypto.Cipher",
)
# 这些是「可通过纯权重消除」的重依赖，一旦被打进产物，常驻内存会回到 400MB+，验收必须拦截。
# 注意 numpy 不在其中：它是 rapidocr/opencv/shapely 的硬依赖，必须随包携带，
# 但项目代码零处直接 import，只在 OCR 触发时按需加载，不占常驻内存（仅约 6MB 磁盘）。
FORBIDDEN_TOPLEVEL = ("sklearn", "scipy")
INFO_TOPLEVEL = ("numpy",)


def _hr(title: str = "") -> None:
    print("\n" + "=" * 60)
    if title:
        print("  " + title)
        print("=" * 60)


def read_version() -> str:
    return __version__


def write_version(version: str) -> None:
    """把版本号回写到源码与安装包脚本（幂等）。"""
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise SystemExit(f"版本号格式应为 X.Y.Z，收到：{version}")

    init_text = INIT.read_text(encoding="utf-8")
    # 旧值必须从磁盘文件读：升级后模块常量可能已是新版本，
    # 用它去替换 .iss 注释/路径里的旧串会漏改（测试与安装包都会受影响）。
    old_match = re.search(r'^__version__\s*=\s*["\']([^"\']+)["\']', init_text, flags=re.M)
    old = old_match.group(1) if old_match else read_version()
    init_text = re.sub(r'^__version__\s*=\s*["\'][^"\']+["\']',
                       f'__version__ = "{version}"', init_text, count=1, flags=re.M)
    INIT.write_text(init_text, encoding="utf-8")

    iss_text = ISS.read_text(encoding="utf-8")
    iss_text = re.sub(r'(#define MyAppVersion ")[^"]+(")', rf'\g<1>{version}\g<2>', iss_text, count=1)
    # 同步注释里的示例版本号与 MyBuildDir 里的版本串（日期保持不动，仅版本）
    if old and old != version:
        iss_text = iss_text.replace(old, version)
    ISS.write_text(iss_text, encoding="utf-8")

    py_text = PYPROJECT.read_text(encoding="utf-8")
    py_text = re.sub(r'(?m)^version\s*=\s*"[^"]+"',
                     f'version = "{version}"', py_text, count=1)
    PYPROJECT.write_text(py_text, encoding="utf-8")
    print(f"  版本已回写：{old} → {version}（{INIT.name} / {ISS.name} / {PYPROJECT.name}）")


def check_env() -> None:
    """打包前自检：Python、PyInstaller、关键运行时依赖、模型资源。"""
    print("  [1/5] 环境自检")
    ok = True

    def probe(module: str, label: str) -> None:
        nonlocal ok
        r = subprocess.run([PY, "-c", f"import {module}"], capture_output=True)
        flag = "OK" if r.returncode == 0 else "缺失"
        print(f"    - {label:<18} {flag}")
        if r.returncode != 0:
            ok = False

    probe("PyInstaller", "PyInstaller")
    probe("Crypto.Cipher", "加密依赖(Crypto)")
    probe("PySide6.QtQml", "Qt(QML)")
    probe("sqlcipher3", "数据库(sqlcipher3)")

    models = ROOT / "models"
    if models.is_dir():
        print(f"    - 模型目录(models)   OK（{len(list(models.iterdir()))} 个文件）")
    else:
        print("    - 模型目录(models)   缺失（分类器将回退规则层，可继续）")

    if not ok:
        raise SystemExit("环境自检未通过：请先安装缺失依赖（见 README / 项目文档）后再打包。")


def run_tests() -> None:
    print("  [2/5] 全量测试")
    r = subprocess.run([PY, "-m", "pytest", "tests", "-q"], cwd=ROOT)
    if r.returncode != 0:
        raise SystemExit("测试未通过，已中止打包。")


def build(name: str, version: str, day: str) -> None:
    print("  [3/5] 构建便携版（onedir，通常 3-10 分钟）")
    out = ROOT / "dist" / name
    if out.is_dir():
        # 同名覆盖时 PyInstaller 会删几千个文件，易被安全钩子拦截；改用改名让位。
        # 改名是原子重命名、不触发批量删除；旧产物保留为 .old_<时间戳>，可自行清理。
        stamp = date.today().strftime("%Y%m%d_%H%M%S")
        stale = out.with_name(f"{name}.old_{stamp}")
        try:
            out.rename(stale)
            print(f"    旧产物已让位：{stale.name}（可手动删除）")
        except OSError as e:
            raise SystemExit(f"无法让位旧产物目录 {out}：{e}；请手动移走后重试。")
    cmd = [PY, str(BUILD_SCRIPT), "--version", version, "--date", day]
    r = subprocess.run(cmd, cwd=ROOT)
    if r.returncode != 0:
        raise SystemExit(f"PyInstaller 构建失败，退出码 {r.returncode}。")


def _pyz_names(name: str) -> set[str]:
    pyz = ROOT / "build" / f".build_{name}" / "PYZ-00.pyz"
    if not pyz.is_file():
        return set()
    try:
        from PyInstaller.archive.readers import ZlibArchiveReader
        return set(ZlibArchiveReader(str(pyz)).toc)
    except Exception:  # noqa: BLE001
        return set()


def accept(name: str, version: str) -> bool:
    """产物验收：结构完整、关键模块在包、未混入重依赖。返回是否全过。"""
    print("  [4/5] 产物验收")
    out = ROOT / "dist" / name
    internal = out / "_internal"
    lines: list[str] = []
    all_ok = True

    def check(label: str, passed: bool, detail: str = "") -> None:
        nonlocal all_ok
        flag = "PASS" if passed else "FAIL"
        lines.append(f"[{flag}] {label}" + (f" — {detail}" if detail else ""))
        if not passed:
            all_ok = False

    exe = out / "LocalDigest.exe"
    check("主程序存在", exe.is_file() and exe.stat().st_size > 5 * 1024 * 1024,
          f"{exe.stat().st_size // 1024 // 1024}MB" if exe.is_file() else "未找到")
    check("BUILD_INFO.txt", (out / "BUILD_INFO.txt").is_file())
    check("QML 资源", (internal / "localdigest" / "gui" / "qml" / "Main.qml").is_file())
    check("轻量分类器权重", (internal / "models" / "notice_classifier.pure.json").is_file())
    check("版本信息一致", (out / "BUILD_INFO.txt").is_file()
          and f"version={version}" in (out / "BUILD_INFO.txt").read_text(encoding="utf-8"))

    names = _pyz_names(name)
    if names:
        missing = [m for m in PYZ_MUST_HAVE if m not in names]
        check("关键模块已打包", not missing, "缺失：" + ", ".join(missing) if missing else f"{len(names)} 个模块")
    else:
        lines.append("[SKIP] 关键模块检查 — 未定位到 PYZ，跳过")

    bundled = [d for d in FORBIDDEN_TOPLEVEL if (internal / d).is_dir()]
    check("未混入 sk/scipy 重依赖", not bundled, "混入：" + ", ".join(bundled) if bundled else "内存优化保持")
    info_deps = [d for d in INFO_TOPLEVEL if (internal / d).is_dir()]
    if info_deps:
        lines.append("[INFO] 按需依赖（OCR 用，不常驻）：" + ", ".join(info_deps))

    report = "\n".join(lines) + "\n"
    out.mkdir(parents=True, exist_ok=True)
    (out / "ACCEPTANCE.txt").write_text(report, encoding="utf-8")
    for line in lines:
        print("    " + line)
    return all_ok


def make_setup(name: str, version: str) -> bool:
    """用动态生成的 iss 编译安装包（自动带入本次版本与产物目录，不改源文件）。"""
    iscc = None
    for base in (os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)"),
                 os.environ.get("ProgramFiles", "C:/Program Files")):
        p = Path(base) / "Inno Setup 6" / "ISCC.exe"
        if p.is_file():
            iscc = p
            break
    if iscc is None:
        print("    [跳过] 未找到 Inno Setup 6（ISCC.exe），便携版不受影响")
        return False

    text = ISS.read_text(encoding="utf-8")
    text = re.sub(r'(#define MyAppVersion ")[^"]+(")', rf'\g<1>{version}\g<2>', text, count=1)
    text = re.sub(r'(#define MyBuildDir ")[^"]+(")',
                  rf'\g<1>..\\..\\dist\\{name}\g<2>', text, count=1)
    tmp_iss = ROOT / "tools" / "installer" / f".build_{name}.iss"
    tmp_iss.write_text(text, encoding="utf-8")
    try:
        r = subprocess.run([str(iscc), str(tmp_iss)], cwd=tmp_iss.parent)
        print("    " + ("安装包已生成：dist/installer/" if r.returncode == 0 else "安装包编译失败"))
        return r.returncode == 0
    finally:
        tmp_iss.unlink(missing_ok=True)


def make_archive(name: str) -> None:
    out = ROOT / "dist" / name
    zpath = out.with_suffix(".zip")
    print(f"    正在压缩：{zpath.name}")
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p in out.rglob("*"):
            if p.is_file():
                z.write(p, p.relative_to(out.parent))
    print(f"    完成：{zpath}")


def open_dir(path: Path) -> None:
    try:
        if sys.platform == "win32":
            os.startfile(str(path))  # noqa: S606
        else:
            subprocess.run(["open" if sys.platform == "darwin" else "xdg-open", str(path)])
    except Exception:  # noqa: BLE001
        pass


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="LocalDigest 通用一键打包器")
    ap.add_argument("--version", default=None, help="本次产物版本（不改源码）")
    ap.add_argument("--set-version", default=None, help="回写源码版本后再打包")
    ap.add_argument("--date", default=None, help="产物日期戳 YYYYMMDD（默认今天）")
    ap.add_argument("--no-test", action="store_true", help="跳过全量测试")
    ap.add_argument("--setup", action="store_true", help="额外编译 Inno Setup 安装包")
    ap.add_argument("--archive", action="store_true", help="额外压缩为 zip")
    ap.add_argument("--open", action="store_true", help="完成后打开产物目录")
    ap.add_argument("--plan", action="store_true", help="只打印打包计划，不执行")
    args = ap.parse_args(argv)

    version = args.set_version or args.version or read_version()
    day = args.date or date.today().strftime("%Y%m%d")
    name = release_name(version, day)
    out = ROOT / "dist" / name

    _hr("LocalDigest 通用打包计划")
    print(f"  版本：{version}" + ("（将回写源码）" if args.set_version else ""))
    print(f"  日期：{day}")
    print(f"  产物：dist/{name}/")
    print(f"  测试：{'跳过' if args.no_test else '全量 pytest'}")
    extras = " ".join(x for x in ("setup" if args.setup else "", "zip" if args.archive else "") if x)
    print(f"  附加：{extras}" if extras else "  附加：无（便携版，不压缩）")
    if args.plan:
        print("\n  --plan 模式：未执行任何操作。")
        return 0

    try:
        if args.set_version:
            write_version(args.set_version)
        check_env()
        if not args.no_test:
            run_tests()
        build(name, version, day)
        ok = accept(name, version)
        if args.setup:
            make_setup(name, version)
        if args.archive:
            make_archive(name)
    except SystemExit as e:
        print(f"\n  打包中止：{e}", file=sys.stderr)
        return 1

    _hr("打包完成" if ok else "打包完成（验收有 FAIL，请检查 ACCEPTANCE.txt）")
    print(f"  产物目录：{out}")
    print(f"  可执行程序：{out / 'LocalDigest.exe'}")
    print(f"  验收报告：{out / 'ACCEPTANCE.txt'}")
    if args.open:
        open_dir(out)
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
