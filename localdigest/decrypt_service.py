"""「解密 / 取钥」业务动作：QQ + 微信 + 钉钉逐平台独立触发。

原先这段逻辑直接写在 GUI 设置页里（gui 直连 core 解密，违反不变量 4）；
现在收进业务层，GUI 只通过 AppFacade 触发，并用 progress 回调展示进度。

对外入口：
    - :func:`refresh_platform(platform, progress)`  单平台取钥 + 解密（三按钮用）
    - :func:`refresh_current_account`  兼容旧「解密当前账号」（三平台全刷）
    - :func:`clear_label_cache`

三平台取钥差异（重要）：
    QQ    —— Frida hook，密钥只在登录瞬间传入，**必须退出重登**才能抓到。
             重登时机由 GUI 的确认弹窗协调：用户点「确认已重登」后才开始抓钥。
    微信  —— 只读内存扫描，需微信已登录 + 管理员权限，通常无需重登。
             同样走确认弹窗（用户可能需要先打开聊天让密钥进内存），提高成功率。
    钉钉  —— 密钥纯离线派生（uid + salt），**无需登录、无需重登、无需管理员**。
             直接取钥即可，GUI 不弹确认框。
"""

from __future__ import annotations

from typing import Callable


def _missing_key_message(errors: list[str]) -> str:
    return "；".join(errors)


def _make_step(errors: list[str], ui, log) -> Callable[[str, Exception], None]:
    """统一的单步错误记录（写业务日志 + 进度条）。"""
    from localdigest import runlog

    def step_err(tag: str, e) -> None:
        msg = f"{tag}：{type(e).__name__}: {e}"
        errors.append(msg)
        runlog.error(msg, topic="decrypt")
        ui(msg)
    return step_err


def refresh_qq(progress: Callable[[str], None] | None = None,
               errors: list[str] | None = None) -> dict:
    """QQ：确认弹窗已协调好重登后调用。取钥（必要时）+ 解密快照。"""
    from localdigest import accounts, runlog
    from localdigest.core.adapters.memory_reader import DPAPICache
    from localdigest.worker import refresh_snapshot

    ui = progress or (lambda _msg: None)
    errs = errors if errors is not None else []
    step_err = _make_step(errs, ui, None)
    log = runlog.progress("decrypt", ui)

    try:
        key = accounts.active_key("qq")
        log(f"当前 QQ 账号：{accounts.account_label(key)}（{key or '未识别'}）")
        srcq, _kp, _plain = accounts.qq_source_and_paths()
        log(f"QQ 源库：{srcq or '未找到'}")
        kpath = accounts.account_key_path(key) if key else None
        captured_now = False
        if kpath is not None:
            has_key = bool(DPAPICache(str(kpath)).load())
            log("QQ 密钥缓存：" + ("已存在" if has_key else "无，开始运行时抓取"))
            if not has_key:
                from localdigest.core.adapters.qq_key import capture_qq_key
                kpath.parent.mkdir(parents=True, exist_ok=True)
                log("抓钥窗口已开启：请在 QQ 里【退出登录 → 重新登录】"
                    "该账号（本程序会自动重新挂载）")
                captured_now = bool(capture_qq_key(
                    str(kpath), timeout=90.0,
                    progress=runlog.progress("qqkey", ui, limit_window=60)))
        log("开始解密 QQ 库…")
        r = refresh_snapshot()
        if r.get("error"):
            if captured_now and kpath is not None and kpath.exists():
                kpath.unlink(missing_ok=True)
                errs.append("QQ：抓到的密钥不属于当前账号 —— "
                            "请先登录该 QQ 号再点「取钥解密」")
            else:
                errs.append("QQ：" + str(r["error"]))
        elif r.get("unchanged"):
            log("QQ 源库无变化，跳过重新解密")
        else:
            log("QQ 解密完成")
    except Exception as e:  # noqa: BLE001 —— 单平台失败继续
        step_err("QQ", e)
    return {"errors": errs, "error": _missing_key_message(errs)}


def refresh_wechat(progress: Callable[[str], None] | None = None,
                   errors: list[str] | None = None) -> dict:
    """微信：确认弹窗已协调好后调用。多账号按密钥匹配归属。"""
    from localdigest import accounts, runlog
    from localdigest.worker import refresh_wechat_snapshot

    ui = progress or (lambda _msg: None)
    errs = errors if errors is not None else []
    step_err = _make_step(errs, ui, None)
    log = runlog.progress("decrypt", ui)

    try:
        wxkey = accounts.active_key("wechat")
        log(f"当前微信账号：{accounts.account_label(wxkey)}（{wxkey or '未识别'}）")
        # 多账号时把探测到的账号一次性列出来（含库数与最近活跃时间），
        # 用户不必逐个切换「当前账号」试哪个才是自己登录的那个。
        try:
            found = [a for a in accounts.detect_wechat_accounts()
                     if a.get("message_dbs")]
            log(f"本次探测到 {len(found)} 个含消息库的微信账号（解密时会自动按密钥匹配归属）：")
            for a in found:
                dbs = a.get("message_dbs") or []
                log(f"  - {accounts.account_label(a.get('key'))}｜{a.get('key')}｜"
                    f"{len(dbs)} 个库｜{a.get('dir') or ''}")
        except Exception:  # noqa: BLE001 —— 列举失败不影响解密
            pass
        log("开始解密微信库（多账号时按密钥匹配）…")
        r = refresh_wechat_snapshot()
        if r.get("error"):
            err = str(r["error"])
            errs.append("微信：" + err)
            hints = {
                "wechat_db_missing":
                    "未找到 message_*.db；路径请填到 xwechat_files 根目录（不是账号目录/message 目录）",
                "wechat_key_missing":
                    "未取到密钥；请保持微信已登录运行，并查看 logs/wechatkey.log 定位失败点"
                    "（微信装在非标准位置时，可设环境变量 LOCALDIGEST_WEIXIN_DLL 指向 Weixin.dll）",
                "wechat_none_decrypted":
                    "密钥与探测到的消息库不匹配；请确认当前登录的微信账号就是数据所属账号",
            }
            msg = f"微信解密失败：{err}。{hints.get(err, '请查看 logs/localdigest.log')}"
            runlog.warn(msg, topic="decrypt")  # 主日志 + decrypt.log 双写
            ui(msg)
        elif r.get("unchanged"):
            log("微信源库无变化，跳过")
        else:
            log(f"微信解密完成（{r.get('shards', 0)} 个分片）")
    except Exception as e:  # noqa: BLE001
        step_err("微信", e)
    return {"errors": errs, "error": _missing_key_message(errs)}


def refresh_dingtalk(progress: Callable[[str], None] | None = None,
                     errors: list[str] | None = None) -> dict:
    """钉钉：纯离线取钥 + 解密，无需重登/管理员，GUI 不弹确认框。"""
    from localdigest import accounts, runlog
    from localdigest.worker import refresh_dingtalk_snapshot

    ui = progress or (lambda _msg: None)
    errs = errors if errors is not None else []
    step_err = _make_step(errs, ui, None)
    log = runlog.progress("decrypt", ui)

    try:
        key = accounts.active_key("dingtalk")
        log(f"当前钉钉账号：{accounts.account_label(key)}（{key or '未识别'}）")
        log("开始钉钉取钥（离线派生，无需重新登录）…")
        r = refresh_dingtalk_snapshot()
        if r.get("error"):
            errs.append("钉钉：" + str(r["error"]))
        elif r.get("unchanged"):
            log("钉钉源库无变化，跳过")
        else:
            log(f"钉钉解密完成（完整性={'ok' if r.get('integrity_ok') else '警告'}）")
    except Exception as e:  # noqa: BLE001
        step_err("钉钉", e)
    return {"errors": errs, "error": _missing_key_message(errs)}


def refresh_platform(platform: str,
                     progress: Callable[[str], None] | None = None) -> dict:
    """单平台取钥 + 解密（设置页三按钮的统一入口）。"""
    if platform == "qq":
        return refresh_qq(progress)
    if platform == "wechat":
        return refresh_wechat(progress)
    if platform == "dingtalk":
        return refresh_dingtalk(progress)
    return {"errors": [f"未知平台：{platform}"], "error": f"未知平台：{platform}"}


def refresh_current_account(
        progress: Callable[[str], None] | None = None) -> dict:
    """兼容旧「解密当前账号」：三平台依次刷新，单平台失败不影响其它。"""
    from localdigest import runlog

    ui = progress or (lambda _msg: None)
    log = runlog.progress("decrypt", ui)
    log("开始刷新当前账号明文快照（QQ + 微信 + 钉钉）")
    errs: list[str] = []
    refresh_qq(ui, errs)
    refresh_wechat(ui, errs)
    refresh_dingtalk(ui, errs)
    return {"errors": errs, "error": _missing_key_message(errs)}


def clear_label_cache() -> None:
    """账号显示名缓存随新解密数据失效。"""
    from localdigest import accounts

    accounts._label_cache.clear()
    # 会话列表也随解密结果变化，必须让监听页下次枚举重新读库
    try:
        from localdigest.peers_service import invalidate_peers_cache

        invalidate_peers_cache()
    except Exception:  # noqa: BLE001 —— 缓存模块不可用时不影响解密主流程
        pass
