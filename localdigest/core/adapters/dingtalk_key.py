"""钉钉 Windows 客户端取钥（纯离线派生，无需 Frida / 内存读取 / 重新登录）。

移植自 ``dingtalk-db-decrypt-main``，并入 LocalDigest 的账号 + DPAPI 缓存体系。

与 QQ（Frida hook，必须重登）和微信（内存扫描，需登录）不同，钉钉 v3 的密钥
可以从磁盘文件纯离线推导：

    日志 uid + user_config 里的 salt
        → PBKDF2-HMAC-SHA1(uid+salt, b"666DingT", 1000, 32)
        → MD5(...).hexdigest()[:16]  → 16 字节 ASCII AES key

因此钉钉取钥不依赖进程是否在内存里，也不要求用户重新登录；只要能定位到钉钉
用户目录（``%APPDATA%\\DingTalk\\<hash>_v3``）即可。派生的 key 与 QQ/微信一样
用 :class:`DPAPICache` 加密存进账号目录的 ``key.dpapi``。

对外主要入口：
    - :func:`iter_dingtalk_bases`  账号探测（列出本机所有钉钉用户目录）
    - :func:`capture_dingtalk_key` 取钥（派生 + 预言机验证，返回 16 字节 key）
    - :func:`read_meta` / :func:`write_meta`  明文库旁的 uid/salt 元数据
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
from collections import Counter
from pathlib import Path
from typing import Callable

from Crypto.Protocol.KDF import PBKDF2

PAGE = 4096
DB_REL = Path("DBFiles") / "dingtalk.db"
META_NAME = "dingtalk.meta.json"

_UID_PATTERN = re.compile(r'uid["\']?\s*[:=]\s*["\']?(\d{8,11})', re.IGNORECASE)


def _emit(progress: Callable[[str], None] | None, msg: str) -> None:
    if progress:
        progress(msg)


# ---------------------------------------------------------------- 目录定位

def _appdata_dingtalk() -> Path:
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "DingTalk"


def iter_dingtalk_bases() -> list[Path]:
    """列出本机所有钉钉用户目录（v3 优先，其次 v2），供账号探测使用。

    返回的每项都是一个可直接取钥的 ``base_dir``（其下应有 ``DBFiles/dingtalk.db``）。
    """
    base = _appdata_dingtalk()
    if not base.is_dir():
        return []
    found: list[Path] = []
    for pattern in ("*_v3", "*_v2"):
        for d in base.glob(pattern):
            if d.is_dir() and (d / DB_REL).exists():
                found.append(d)
    # v3 优先，同版本内按最近修改排序
    found.sort(key=lambda p: (0 if p.name.endswith("_v3") else 1,
                              -_mtime(p / DB_REL)))
    return found


def find_dingtalk_dir() -> Path:
    """自动挑选最近使用的一个钉钉用户目录（取钥默认 base）。"""
    bases = iter_dingtalk_bases()
    if not bases:
        raise FileNotFoundError(f"未找到钉钉用户目录（{_appdata_dingtalk()}）")
    return bases[0]


def _mtime(p: Path) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


# ---------------------------------------------------------------- uid / salt

def find_uid(base_dir: str | Path) -> str | None:
    """从钉钉日志目录搜索出现频次最高的数字 uid（8~11 位）。"""
    base = Path(base_dir)
    log_dirs = [base.parent / "log", base / "log"]
    candidates: Counter[str] = Counter()
    for log_dir in log_dirs:
        if not log_dir.is_dir():
            continue
        for fp in log_dir.rglob("*"):
            if fp.suffix.lower() not in (".log", ".txt"):
                continue
            try:
                text = fp.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for m in _UID_PATTERN.finditer(text):
                candidates[m.group(1)] += 1
    if candidates:
        return candidates.most_common(1)[0][0]
    return None


def read_user_config(base_dir: str | Path) -> dict:
    """读取并 base64 解码 ``user_config``，返回其 JSON 字典（失败返回空）。"""
    uc = Path(base_dir) / "user_config"
    if not uc.is_file():
        return {}
    try:
        raw = uc.read_text(encoding="utf-8", errors="ignore").strip()
        return json.loads(base64.b64decode(raw))
    except Exception:  # noqa: BLE001 —— 解码失败由 get_salt 处理
        return {}


def get_salt(base_dir: str | Path) -> str | None:
    """从 user_config 取 32 位 hex salt。"""
    salt = read_user_config(base_dir).get("salt")
    return str(salt) if salt else None


# ---------------------------------------------------------------- 派生 / 验证

def derive_key(uid: str, salt: str) -> bytes:
    """v3 密钥派生：PBKDF2-HMAC-SHA1 → MD5 hex 前 16 位（返回 16 字节 ASCII）。"""
    uid_salt = (str(uid) + str(salt)).encode("utf-8")
    out = PBKDF2(uid_salt, b"666DingTalk888"[:8], dkLen=32, count=1000,
                 prf=lambda p, s: hmac.new(p, s, hashlib.sha1).digest())
    return hashlib.md5(out).hexdigest()[:16].encode("ascii")


def verify_key(key: bytes, db_path: str | Path) -> bool:
    """ECB 预言机验证：用 key 加密 ``SQLite format 3\\0`` 应等于密文库头部。"""
    try:
        from Crypto.Cipher import AES

        with open(db_path, "rb") as f:
            head = f.read(16)
        if len(head) < 16:
            return False
        return AES.new(key, AES.MODE_ECB).encrypt(b"SQLite format 3\x00") == head
    except Exception:  # noqa: BLE001
        return False


# ---------------------------------------------------------------- 统一取钥入口

def capture_dingtalk_key(base_dir: str | Path | None = None,
                         uid: str | None = None,
                         salt: str | None = None,
                         progress: Callable[[str], None] | None = None) -> bytes | None:
    """取钥：定位目录 → 找 uid/salt → 派生 → 预言机验证。失败返回 None，不抛异常。

    ``base_dir`` 为空时自动选择最近使用的钉钉目录；``uid`` / ``salt`` 为空时
    分别从日志 / user_config 自动读取。
    """
    emit = lambda m: _emit(progress, m)
    try:
        base = Path(base_dir) if base_dir else find_dingtalk_dir()
    except FileNotFoundError as e:
        emit(f"钉钉取钥失败：{e}")
        return None
    db_path = base / DB_REL
    if not db_path.is_file():
        emit(f"钉钉取钥失败：找不到 {db_path}")
        return None
    emit(f"钉钉目录：{base}")

    uid = str(uid) if uid else find_uid(base)
    if not uid:
        emit("钉钉取钥失败：日志中未找到 uid，可在 meta 文件手动指定")
        return None
    emit(f"钉钉 UID：{uid}")

    salt = salt or get_salt(base)
    if not salt:
        emit("钉钉取钥失败：user_config 中未找到 salt")
        return None
    emit("已读取 salt，派生密钥…")

    key = derive_key(uid, salt)
    if not verify_key(key, db_path):
        emit("钉钉密钥验证失败（uid/salt 不匹配或数据库版本不同）")
        return None
    emit("钉钉密钥派生并验证通过")
    return key


# ---------------------------------------------------------------- 元数据 sidecar

def meta_path(plain_db: str | Path) -> Path:
    """明文库旁的元数据文件（保存 uid / salt / base_dir，供解析阶段判断收发方向）。"""
    p = Path(plain_db)
    return p.with_name(META_NAME)


def write_meta(plain_db: str | Path, *, uid: str, salt: str = "",
               base_dir: str = "") -> None:
    p = meta_path(plain_db)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"uid": str(uid), "salt": salt, "base_dir": base_dir},
                            ensure_ascii=False, indent=2), encoding="utf-8")


def read_meta(plain_db: str | Path) -> dict:
    p = meta_path(plain_db)
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


__all__ = [
    "PAGE", "DB_REL", "META_NAME", "iter_dingtalk_bases", "find_dingtalk_dir",
    "find_uid", "read_user_config", "get_salt", "derive_key", "verify_key",
    "capture_dingtalk_key", "meta_path", "write_meta", "read_meta",
]
