# -*- coding: utf-8 -*-
"""通过 GitHub REST API 推送本地仓库（git 协议被代理阻断时的兜底）。

从 stdin 读取 PAT（不落盘、不写配置），把当前 git HEAD 的完整 tree 推送到
指定仓库的分支。用 Git Data API：blob -> tree -> commit -> ref。
目标分支不存在时自动从 main 创建；已存在时追加一个新 commit。

用法：
    echo <PAT> | python tools/push_via_api.py
    echo <PAT> | python tools/push_via_api.py --branch feat/calendar-sync-improvements
"""
import base64
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request

OWNER = "xushangxian"
REPO = "LocalDigest"
API = "https://api.github.com"
TOKEN = sys.stdin.readline().strip()

args = sys.argv[1:]
BRANCH = "main"
if "--branch" in args:
    idx = args.index("--branch")
    if idx + 1 >= len(args):
        raise SystemExit("--branch 后需要填写分支名")
    BRANCH = args[idx + 1].strip()
    if not BRANCH:
        raise SystemExit("分支名不能为空")


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], text=True).strip()


def api(path: str, data=None, method: str | None = None):
    body = json.dumps(data).encode("utf-8") if data is not None else None
    req = urllib.request.Request(
        API + path, data=body, method=method,
        headers={
            "Authorization": f"Bearer {TOKEN}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "User-Agent": "LocalDigest-API-push",
        },
    )
    # 代理偶发 SSL EOF；对网络抖动做有限重试，401/403/404 等立即抛出。
    last_exc = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return json.load(resp)
        except urllib.error.HTTPError:
            raise
        except (urllib.error.URLError, TimeoutError) as exc:
            last_exc = exc
            if attempt < 2:
                time.sleep(1 + attempt)
    raise last_exc


def main() -> None:
    # 目标分支不存在时，以 main 为父提交创建；存在时直接追加。
    try:
        ref = api(f"/repos/{OWNER}/{REPO}/git/ref/heads/{BRANCH}")
        parent = ref["object"]["sha"]
        exists = True
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise
        main_ref = api(f"/repos/{OWNER}/{REPO}/git/ref/heads/main")
        parent = main_ref["object"]["sha"]
        exists = False
    print(f"branch: {BRANCH}")
    print(f"parent commit: {parent[:12]}")

    # 取本地 HEAD 的全部文件（blob）
    # -z 用 NUL 分隔并关闭引号转义，避免中文文件名被 git 转义成 "\344\270..."
    raw = subprocess.check_output(
        ["git", "ls-tree", "-r", "-z", "--name-only", "HEAD"])
    files = [p.decode("utf-8") for p in raw.split(b"\0") if p]
    print(f"本地文件数: {len(files)}")

    # 上传 blob（已存在则 GitHub 会去重，返回相同 sha）
    entries = []
    for i, path in enumerate(files, 1):
        content = open(path, "rb").read()
        blob = api(
            f"/repos/{OWNER}/{REPO}/git/blobs",
            {"content": base64.b64encode(content).decode("ascii"),
             "encoding": "base64"},
        )
        entries.append({
            "path": path,
            "mode": "100644",
            "type": "blob",
            "sha": blob["sha"],
        })
        if i % 40 == 0 or i == len(files):
            print(f"  blobs {i}/{len(files)}")

    # 创建 tree（base_tree = 当前 commit 的 tree，保留 README）
    base_tree = api(f"/repos/{OWNER}/{REPO}/git/commits/{parent}")["tree"]["sha"]
    tree = api(
        f"/repos/{OWNER}/{REPO}/git/trees",
        {"base_tree": base_tree, "tree": entries},
    )
    print(f"tree sha: {tree['sha'][:12]}")

    # 创建 commit（沿用本地 commit 的 message）
    msg = git("log", "-1", "--format=%B")
    commit = api(
        f"/repos/{OWNER}/{REPO}/git/commits",
        {"message": msg, "tree": tree["sha"], "parents": [parent]},
    )
    print(f"new commit: {commit['sha'][:12]}")

    # 更新/创建 ref
    if exists:
        api(
            f"/repos/{OWNER}/{REPO}/git/refs/heads/{BRANCH}",
            {"sha": commit["sha"], "force": False},
            method="PATCH",
        )
    else:
        api(
            f"/repos/{OWNER}/{REPO}/git/refs",
            {"ref": f"refs/heads/{BRANCH}", "sha": commit["sha"]},
            method="POST",
        )
    print("推送完成")


if __name__ == "__main__":
    main()
