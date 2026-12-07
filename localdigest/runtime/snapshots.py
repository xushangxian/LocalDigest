"""明文快照刷新与密钥获取（基础设施生命周期）。

从 ``worker.py`` 抽出：这些是「准备数据源」的副作用，不属于业务判定管道。
"""

from __future__ import annotations

import os
import time
from pathlib import Path

from localdigest import runlog, settings
from localdigest.config import config

# Windows 上 os.replace 偶发 WinError 5/32（杀软扫描、别的句柄短暂打开目标），
# 短退避重试即可恢复；不要因为一次瞬时占用就报「QQ 解密失败」。
_REPLACE_MAX_ATTEMPTS = 4
_REPLACE_BACKOFF = (0.0, 0.3, 0.8, 1.5)


def _atomic_replace(src: Path, dst: Path) -> bool:
    """尽力把 src 原子替换到 dst。返回是否成功（失败时 src 仍在，由调用方清理）。"""
    for attempt in range(_REPLACE_MAX_ATTEMPTS):
        delay = _REPLACE_BACKOFF[min(attempt, len(_REPLACE_BACKOFF) - 1)]
        if delay:
            time.sleep(delay)
        try:
            os.replace(src, dst)
            return True
        except PermissionError as e:
            # 只有「目标/源被占用」这类可恢复错误才重试；别的权限问题直接放弃
            winerror = getattr(e, "winerror", None)
            if winerror is not None and winerror not in (5, 32):
                runlog.warn(f"快照替换遇到不可恢复的权限错误 WinError {winerror}")
                return False
            if attempt < _REPLACE_MAX_ATTEMPTS - 1:
                runlog.warn(
                    f"快照替换被占用（第 {attempt + 1} 次），"
                    f"{delay or 0.3:.1f}s 后重试：{src.name} → {dst.name}")
                continue
            runlog.warn(f"快照替换连续 {_REPLACE_MAX_ATTEMPTS} 次被占用，放弃本轮")
            return False
    return False


def _safe_unlink(path: Path) -> None:
    """清理临时文件；被占用时静默跳过（下次刷新会覆盖同名 tmp）。"""
    try:
        path.unlink(missing_ok=True)
    except OSError:  # noqa: BLE001 —— 清理失败不能影响主流程
        pass


_last_src_sig: tuple | None = None
_wechat_last_sig: tuple | None = None


def invalidate_source_signatures() -> None:
    """清空三平台「源库没变化就跳过解密」的签名缓存。

    用户在设置页修改聊天记录路径后必须调用：否则新路径的库会被旧签名
    「unchanged」挡掉，点「保存并重新识别」看起来毫无反应。密钥 DPAPI 缓存
    由解密模块自行按 key_path 管理，这里只负责快照签名。
    """
    global _last_src_sig, _wechat_last_sig, _dingtalk_last_sig
    _last_src_sig = None
    _wechat_last_sig = None
    # 钉钉签名变量在本文件后面定义；模块导入完成后调用，必定已存在。
    try:
        _dingtalk_last_sig = None  # noqa: F821
    except NameError:  # pragma: no cover —— 导入过程中的保护，正常不会走到
        pass


def _source_signature(src: Path) -> tuple:
    """源库（路径 + .db/-wal 的 mtime/大小）签名，用于「没变化就跳过解密」。"""
    sig: list = [str(src)]
    for suffix in ("", "-wal"):
        try:
            st = Path(str(src) + suffix).stat()
            sig.append((st.st_mtime_ns, st.st_size))
        except OSError:
            sig.append((0, 0))
    return tuple(sig)


def refresh_snapshot() -> dict:
    """重新解密 QQ 源库（含 WAL）刷新明文快照。错误不抛出，返回状态 dict。"""
    global _last_src_sig
    from localdigest import accounts
    from localdigest.core.memory_reader import DPAPICache
    from localdigest.core.ntqq_decrypt import decrypt_ntqq

    out: dict = {"refreshed": False}
    src, key_path, dst = accounts.qq_source_and_paths()
    runlog.log(f"刷新 QQ 快照：{src}")
    if not src or not src.exists():
        from localdigest.core.discovery import discover_qq_db
        qq_dbs = discover_qq_db()
        src = qq_dbs[0] if qq_dbs else None
        dst = Path(config.msg_db_path)
    if not src or not src.exists():
        runlog.warn("QQ 源库不存在（该账号可能未登录）")
        out["error"] = "source_db_missing"
        return out

    sig = _source_signature(src)
    if sig == _last_src_sig and Path(dst).exists():
        runlog.log("QQ 源库无变化，跳过解密")
        return {"refreshed": False, "unchanged": True}

    try:
        key = DPAPICache(str(key_path)).load()
    except Exception as e:  # noqa: BLE001
        out["error"] = f"key_load_failed: {e}"
        return out
    if not key and config.qq_key_hex:
        try:
            key = bytes.fromhex(config.qq_key_hex)
            Path(key_path).parent.mkdir(parents=True, exist_ok=True)
            DPAPICache(str(key_path)).store(key)
            runlog.log("使用 LOCALDIGEST_QQ_KEY_HEX 提供的密钥并写入缓存")
        except ValueError:
            out["error"] = "qq_key_hex_invalid"
            return out
    if not key:
        runlog.log_limited("QQ 密钥缺失：请先登录该账号并点「解密当前账号」",
                           "ERROR", key="qq-key-missing")
        out["error"] = "key_missing"
        return out

    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".refresh.tmp")
    try:
        decrypt_ntqq(src, key, tmp, hmac_algorithm="HMAC_SHA1")
    except Exception as e:  # noqa: BLE001
        runlog.error(f"QQ 解密失败：{type(e).__name__}: {e}")
        out["error"] = f"decrypt_failed: {e}"
        _safe_unlink(tmp)
        return out

    # 解密本身已成功；替换失败只说明目标快照被别的句柄短暂占用（杀软扫描 /
    # 另一实例读库），旧明文库仍然可用，本轮沿用、下轮自动重试，不必报错吓人。
    if not _atomic_replace(tmp, dst):
        out["error"] = "snapshot_replace_locked"
        runlog.warn(f"QQ 快照替换失败（{dst.name} 被占用）：本轮沿用旧明文库，下次刷新重试")
        _safe_unlink(tmp)
        return out

    out["refreshed"] = True
    _last_src_sig = sig
    runlog.log_recovered("qq-key-missing", "QQ 密钥已就绪，恢复扫描")
    runlog.log(f"QQ 解密完成 → {dst}")
    return out


def _wechat_sig(msg_dbs: list[Path], contacts: list[Path]) -> tuple:
    sigs = []
    for p in list(msg_dbs) + list(contacts):
        try:
            st = Path(p).stat()
            sigs.append((str(p), st.st_mtime_ns, st.st_size))
        except OSError:
            sigs.append((str(p), 0, 0))
    return tuple(sigs)


def _auto_capture_wechat_key(
        db_owners: list[tuple[Path, str]]) -> tuple[bytes, str] | None:
    """密钥缺失时自动取钥：找微信进程 + Weixin.dll → 内存扫描 → 归属识别。

    ``db_owners`` 是 **所有账号** 的 ``(消息库, 账号 key)``，而非只有当前选中账号。
    ``extract_wechat_key`` 用传入的库首页校验候选密钥，只有「密钥真正属于的那个
    账号」的库才会通过校验——因此校验成功的那一刻，我们就同时知道密钥属于谁。

    返回 ``(key, owner_key)``；缓存写到归属账号自己的密钥路径，避免把 A 的钥匙
    存进 B 的缓存。没有任何账号被校验通过则返回 None。
    """
    from localdigest import runlog
    from localdigest.core.discovery import discover_weixin_dll, find_wechat_pids
    from localdigest.core.memory_reader import DPAPICache
    from localdigest.core.wechat_key import extract_wechat_key

    def note(msg: str, level: str = "log") -> None:
        # 单独写 wechatkey.log：主日志只留最终结果，排障细节不刷屏
        getattr(runlog, level)(f"[微信取钥] {msg}", topic="wechatkey")

    dlls = discover_weixin_dll()
    pids = find_wechat_pids()
    note(f"探测到 {len(dlls)} 个 Weixin.dll、{len(pids)} 个微信进程")
    for dll in dlls:
        note(f"DLL 候选：{dll}")
    if not dlls:
        note("未找到 Weixin.dll：若微信装在非标准位置，请设置环境变量 "
             "LOCALDIGEST_WEIXIN_DLL 指向该 dll 文件", "warn")
    if not pids:
        note("未发现运行中的微信进程：密钥只在微信运行时存在于内存，"
             "请先启动微信并登录", "warn")
    if not dlls or not pids:
        return None

    dll = dlls[0]
    note(f"使用 DLL：{dll}")
    for pid in pids:
        for db, owner_key in db_owners:
            def progress(text: str, _pid=pid, _db=db) -> None:
                note(f"PID {_pid} / {Path(_db).name}：{text}")

            try:
                hexkey = extract_wechat_key(dll, db, pid, progress=progress)
                if hexkey:
                    key = bytes.fromhex(hexkey)
                    # 归属账号：把钥匙存到它自己的缓存，供后续刷新直接用
                    from localdigest import accounts
                    owner_kp = accounts.account_key_path(owner_key)
                    owner_kp.parent.mkdir(parents=True, exist_ok=True)
                    DPAPICache(str(owner_kp)).store(key)
                    note(f"取钥成功，归属账号 {owner_key}")
                    return key, owner_key
            except Exception as e:  # noqa: BLE001 —— 非本账号 / 进程退出，试下一个
                note(f"PID {pid} / {Path(db).name} 异常：{type(e).__name__}: {e}", "warn")
                continue
    note("所有「进程 × 账号库」组合均未取到有效密钥", "warn")
    return None


def refresh_wechat_snapshot() -> dict:
    """解密微信 message/contact 库到 ``wechat_plain_dir``（多账号/多分片）。

    多账号自动归属：拿到一把密钥后，用它在 **所有账号** 的库上校验，谁被解开
    就归属谁，并把 active 自动切到那个账号。这样即使用户在设置里选错了账号
    （或根本没选），只要当前登录的微信被取到密钥，就能正确解密、昵称也能解析。

    返回结构保持兼容：``refreshed / unchanged / error / shards``（另加 ``owner``）。
    """
    global _wechat_last_sig
    from localdigest import accounts
    from localdigest.core.memory_reader import DPAPICache
    from localdigest.core.wechat_decrypt import decrypt_wechat, key_matches_wechat

    out: dict = {"refreshed": False}
    accts = [a for a in accounts.detect_wechat_accounts() if a.get("message_dbs")]

    # 未识别到标准账号目录（自定义路径/老数据）：走原来的单账号路径，不改行为
    if not accts:
        msgs, contacts, key_path, outdir = accounts.wechat_paths()
        msgs = [Path(p) for p in msgs if Path(p).is_file()]
        runlog.log(f"刷新微信快照（单路径）：{len(msgs)} 个消息库")
        if not msgs:
            out["error"] = "wechat_db_missing"
            return out
        sig = _wechat_sig(msgs, contacts)
        if sig == _wechat_last_sig:
            return {"refreshed": False, "unchanged": True}
        key = DPAPICache(str(key_path)).load()
        if not key:
            legacy = DPAPICache(config.wechat_key_dpapi).load()
            if legacy and any(key_matches_wechat(db, legacy) for db in msgs):
                key = legacy
                Path(key_path).parent.mkdir(parents=True, exist_ok=True)
                DPAPICache(str(key_path)).store(key)
        if not key:
            captured = _auto_capture_wechat_key(
                [(db, accounts.active_key("wechat") or "wechat:legacy") for db in msgs])
            if captured:
                key = captured[0]
        if not key:
            runlog.warn("微信密钥缺失（详见 logs/wechatkey.log：DLL/进程/候选密钥逐项诊断）")
            out["error"] = "wechat_key_missing"
            return out
        return _write_wechat_plain(key, msgs, contacts, Path(outdir), out,
                                   accounts.active_key("wechat") or "", sig)

    # 所有账号的 (库, 账号) —— 归属校验与取钥都基于全体账号
    db_owners: list[tuple[Path, dict]] = []
    for a in accts:
        for p in a["message_dbs"]:
            if Path(p).is_file():
                db_owners.append((Path(p), a))
    if not db_owners:
        out["error"] = "wechat_db_missing"
        return out
    runlog.log(f"刷新微信快照：{len(accts)} 个账号 / {len(db_owners)} 个消息库（自动归属）")

    active_key = accounts.active_key("wechat")

    def owner_of(candidate: bytes) -> dict | None:
        """这把钥匙属于哪个账号：逐库做首屏 HMAC 校验。"""
        for db, acct in db_owners:
            try:
                if key_matches_wechat(db, candidate):
                    return acct
            except Exception:  # noqa: BLE001
                continue
        return None

    found: tuple[bytes, dict] | None = None

    # 1) 优先当前选中账号的缓存（尊重用户选择；已就绪则不擅自切换）
    if active_key:
        cached = DPAPICache(str(accounts.account_key_path(active_key))).load()
        if cached:
            owner = owner_of(cached)
            if owner:
                found = (cached, owner)

    # 2) 其余账号的缓存 + 全局旧缓存
    if not found:
        candidates: list[bytes] = []
        for a in accts:
            if a["key"] == active_key:
                continue
            k = DPAPICache(str(accounts.account_key_path(a["key"]))).load()
            if k and k not in candidates:
                candidates.append(k)
        legacy = DPAPICache(config.wechat_key_dpapi).load()
        if legacy and legacy not in candidates:
            candidates.append(legacy)
        for k in candidates:
            owner = owner_of(k)
            if owner:
                found = (k, owner)
                break

    # 3) 缓存都不可用 → 内存取钥 + 归属识别
    if not found:
        captured = _auto_capture_wechat_key(
            [(db, a["key"]) for db, a in db_owners])
        if captured:
            key, owner_key = captured
            owner = next((a for a in accts if a["key"] == owner_key), None)
            if owner:
                found = (key, owner)

    if not found:
        runlog.warn("微信密钥缺失/无账号可解（详见 logs/wechatkey.log 逐项诊断）")
        out["error"] = "wechat_key_missing"
        return out

    key, owner = found
    owner_key = owner["key"]

    # 自动把 active 切到密钥归属账号，settings/读取路径随之更新
    if active_key != owner_key:
        accounts.set_active("wechat", owner_key)
        runlog.log(f"微信账号自动切到归属账号：{accounts.account_label(owner_key)}")

    msgs = [Path(p) for p in owner.get("message_dbs", []) if Path(p).is_file()]
    contacts = ([Path(owner["contact_db"])]
                if owner.get("contact_db") and Path(owner["contact_db"]).is_file() else [])
    sig = _wechat_sig(msgs, contacts)
    if sig == _wechat_last_sig:
        return {"refreshed": False, "unchanged": True}

    kp = accounts.account_key_path(owner_key)
    if not DPAPICache(str(kp)).load():
        kp.parent.mkdir(parents=True, exist_ok=True)
        DPAPICache(str(kp)).store(key)

    return _write_wechat_plain(key, msgs, contacts,
                               Path(accounts.wechat_plain_dir(owner_key)),
                               out, owner_key, sig)


def _write_wechat_plain(key: bytes, msgs: list[Path], contacts: list[Path],
                        outdir: Path, out: dict, owner_key: str,
                        sig: tuple) -> dict:
    """把解密结果写入明文目录（从 refresh 抽出的公共落地逻辑）。"""
    global _wechat_last_sig
    from localdigest import accounts
    from localdigest.core.wechat_decrypt import decrypt_wechat

    outdir.mkdir(parents=True, exist_ok=True)
    n = 0
    for db in msgs:
        tmp = outdir / f"msg_{n}.tmp"
        try:
            decrypt_wechat(db, key, tmp)
            os.replace(tmp, outdir / f"msg_{n}.plain")
            n += 1
        except Exception:  # noqa: BLE001 —— 非本账号 / 无法解，跳过
            tmp.unlink(missing_ok=True)
    if n == 0:
        out["error"] = "wechat_none_decrypted"
        return out
    for cdb in contacts:
        ctmp = outdir / "contact.tmp"
        try:
            decrypt_wechat(cdb, key, ctmp)
            os.replace(ctmp, outdir / "contact.plain")
            break
        except Exception:  # noqa: BLE001
            ctmp.unlink(missing_ok=True)

    # 语音本体库：message 库同目录下的 media_N.db → media_N.plain。
    # 解密失败不影响消息/联系人（语音富化会降级），故吞掉异常只记日志。
    n_media = 0
    if msgs:
        media_srcs = sorted(msgs[0].parent.glob("media_*.db"))
        for i, mdb in enumerate(media_srcs):
            mtmp = outdir / f"media_{i}.tmp"
            try:
                decrypt_wechat(mdb, key, mtmp)
                os.replace(mtmp, outdir / f"media_{i}.plain")
                n_media += 1
            except Exception as e:  # noqa: BLE001
                mtmp.unlink(missing_ok=True)
                runlog.warn(f"微信语音库解密跳过（{mdb.name}）：{type(e).__name__}: {e}")
        if n_media:
            # 语音索引必须重建，否则富化仍读旧 BLOB
            from localdigest.media import wechat_voice as _wv
            _wv.invalidate_cache(outdir)

    out["refreshed"] = True
    out["shards"] = n
    out["owner"] = owner_key
    label = accounts.account_label(owner_key) if owner_key else "微信"
    runlog.log(f"微信解密完成：{label}（{n} 个分片 → {outdir}）")
    _wechat_last_sig = sig
    return out


def auto_capture_qq_key() -> None:
    """启动时后台自动抓 QQ 密钥（缺失才抓），供 GUI/服务端共用。"""
    from localdigest import accounts
    from localdigest.core.memory_reader import DPAPICache

    key = accounts.active_key("qq")
    cache_path = (accounts.account_key_path(key)
                  if key else Path(config.qq_key_dpapi))
    if config.qq_key_hex:
        runlog.log("已配置 LOCALDIGEST_QQ_KEY_HEX，跳过自动取钥")
        return
    if DPAPICache(str(cache_path)).load():
        runlog.log("QQ 密钥缓存已存在，跳过自动取钥")
        return
    runlog.log("QQ 密钥缺失，后台自动取钥（可在 QQ 退出重登时触发）", topic="qqkey")
    try:
        from localdigest.core.qq_key import capture_qq_key
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        got = capture_qq_key(str(cache_path), timeout=600.0,
                             progress=runlog.progress("qqkey", limit_window=60))
        if not got:
            runlog.warn("自动取钥未成功：请登录 QQ 后点「解密当前账号」", topic="qqkey")
    except Exception as e:  # noqa: BLE001
        runlog.error(f"自动取钥异常：{type(e).__name__}: {e}", topic="qqkey")


# ---------------------------------------------------------------- 钉钉（v3，离线派生密钥）

_dingtalk_last_sig: tuple | None = None


def _dingtalk_source_signature(src: Path) -> tuple:
    """钉钉源库签名：路径 + 主库/-wal 的 mtime/大小（无变化则跳过解密）。"""
    sig: list = [str(src)]
    for suffix in ("", "-wal"):
        try:
            st = Path(str(src) + suffix).stat()
            sig.append((st.st_mtime_ns, st.st_size))
        except OSError:
            sig.append((0, 0))
    return tuple(sig)


def refresh_dingtalk_snapshot(*, allow_key_capture: bool = True) -> dict:
    """重新取钥 + 解密钉钉库，刷新明文快照。错误不抛出，返回状态 dict。

    与 QQ/微信不同，钉钉密钥是纯离线派生的（不依赖登录/内存），所以这里在缓存
    缺失时可以直接取钥，不需要用户重新登录；``allow_key_capture=False`` 供
    「只解密不取钥」的场景使用。
    """
    global _dingtalk_last_sig
    from localdigest import accounts
    from localdigest.core.adapters import dingtalk_key as dtkey
    from localdigest.core.adapters.dingtalk_decrypt import decrypt_and_merge
    from localdigest.core.memory_reader import DPAPICache

    out: dict = {"refreshed": False}
    src, key_path, dst = accounts.dingtalk_paths()
    runlog.log(f"刷新钉钉快照：{src or '未找到源库'}")
    if not src or not src.exists():
        out["error"] = "source_db_missing"
        return out

    sig = _dingtalk_source_signature(src)
    if sig == _dingtalk_last_sig and Path(dst).exists():
        runlog.log("钉钉源库无变化，跳过解密")
        return {"refreshed": False, "unchanged": True}

    # 取钥：优先 DPAPI 缓存；缺失则离线派生（uid/salt 可用 config 手动指定）
    key = None
    try:
        key = DPAPICache(str(key_path)).load()
    except Exception as e:  # noqa: BLE001
        out["error"] = f"key_load_failed: {e}"
        return out

    if not key and allow_key_capture:
        base = src.parent.parent  # <base>/DBFiles/dingtalk.db → <base>
        key = dtkey.capture_dingtalk_key(
            base_dir=base,
            uid=config.dingtalk_uid or None,
            salt=config.dingtalk_salt or None,
            progress=runlog.progress("decrypt"),
        )
        if key:
            key_path.parent.mkdir(parents=True, exist_ok=True)
            DPAPICache(str(key_path)).store(key)
            # 把 uid/salt 写入明文库旁 meta，供解析阶段判断收发方向
            uid = config.dingtalk_uid or dtkey.find_uid(base) or ""
            salt = config.dingtalk_salt or dtkey.get_salt(base) or ""
            dtkey.write_meta(dst, uid=uid, salt=salt, base_dir=str(base))
            runlog.log("钉钉密钥离线派生完成并写入缓存")
    if not key:
        runlog.warn("钉钉密钥缺失：无法从日志/user_config 派生（可配置 "
                    "LOCALDIGEST_DINGTALK_UID / _SALT）")
        out["error"] = "dingtalk_key_missing"
        return out

    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    # meta 可能被上一次解密覆盖路径，确保 uid 信息存在
    if not dtkey.read_meta(dst).get("uid"):
        base = src.parent.parent
        dtkey.write_meta(dst, uid=config.dingtalk_uid or dtkey.find_uid(base) or "",
                         salt=config.dingtalk_salt or dtkey.get_salt(base) or "",
                         base_dir=str(base))
    wal = Path(str(src) + "-wal")
    tmp = dst.with_name(dst.name + ".refresh.tmp")
    try:
        ok = decrypt_and_merge(src, wal if wal.exists() else None, key, tmp)
    except Exception as e:  # noqa: BLE001
        runlog.error(f"钉钉解密失败：{type(e).__name__}: {e}")
        out["error"] = f"dingtalk_decrypt_failed: {e}"
        _safe_unlink(tmp)
        return out
    if not _atomic_replace(tmp, dst):
        out["error"] = "dingtalk_snapshot_replace_locked"
        _safe_unlink(tmp)
        return out

    out["refreshed"] = True
    out["integrity_ok"] = ok
    _dingtalk_last_sig = sig
    if not ok:
        runlog.warn("钉钉解密 integrity_check 未通过，数据可能部分可读")
    else:
        runlog.log(f"钉钉解密完成 → {dst}")
        # 名单/表格类富文本内嵌图不在 im_image_info、且钉钉缓存清理激进。
        # 预抓（解密后立刻 OCR 全部缓存）默认关闭：它会在后台加载 RapidOCR/
        # ONNXRuntime 线程池，实测让首轮多烧约 190 秒 CPU、多占 100MB。
        # 真正有内嵌图消息需要富化时，enrich 会按需查快照/即时 OCR。
        if settings.get_media_config().get("dt_snapshot_on_refresh"):
            try:
                from localdigest.media.dt_media_snapshot import capture_from_cache
                meta = dtkey.read_meta(dst)
                snap_base = meta.get("base_dir") or (src.parent.parent if src else "")
                if snap_base:
                    cap = capture_from_cache(snap_base, on_log=runlog.log)
                    out["media_snapshot"] = cap
                    if cap.get("captured"):
                        runlog.log(f"钉钉图片快照：新增 {cap['captured']} 张（含名单/表格）")
            except Exception as e:  # noqa: BLE001 —— 快照失败不影响解密主流程
                runlog.warn(f"钉钉图片快照跳过：{type(e).__name__}: {e}")
        else:
            out["media_snapshot"] = {"skipped": True, "reason": "on_demand"}
    return out
