"""QQ NT 数据库密钥自动捕获（Frida hook nt_sqlite3_key_v2）。

供桌面应用/设置页调用：attach QQ → hook wrapper.node 里的取钥函数 →
等 QQ 打开数据库时截密钥 → DPAPI 缓存。密钥离线算不出，账号固定。

关键事实：**密钥只在 QQ 登录 / 打开数据库时传进 SQLCipher**。如果 QQ 已经
登录并打开了所有库，hook 装上去也不会再被调用——所以抓钥窗口内必须让 QQ
重新登录一次（或退出重开）。本模块会在等待期间持续扫描进程，QQ 重启后自动
重新 attach 新的主进程。

RVA 绑定版本（当前 9.9.30-48762 的 wrapper.node+0x1CA5C10），QQ 升版可能失效，
失效时入口序言自检会不匹配；日志里会明确提示。
"""

from __future__ import annotations

import time
from typing import Callable

from localdigest.config import config as _config

_ALLOWED = {"qq.exe", "qqex.exe"}
# 已知版本（9.9.30-48762）的入口 RVA，仅作兜底；
# 可用 LOCALDIGEST_QQ_HOOK_RVA=0x... 手动覆盖（QQ 升级后自动定位失败时）。
_KEY_RVA = int(_config.qq_hook_rva or 0x1CA5C10)
_PREFERRED_RVA = int(_config.qq_hook_rva or 0)
_PROLOGUE = b"\x41\x56\x56\x57\x53\x48\x83\xEC\x28"

# 最近一次探针结果（静态定位兜底用：取 wrapper.node 落盘路径）
_last_probe_info: dict | None = None

_JS = r"""
(function () {
    var STATIC = %d;      // 字符串交叉引用静态定位得到的 RVA（0 = 不可用）
    var RVA = %d;
    var PREFERRED = %d;
    var PROLOGUE = [%s];
    var m = null, found = false;
    Process.enumerateModules().forEach(function (mm) {
        if (mm.name.toLowerCase() === "wrapper.node") { m = mm; found = true; }
    });
    if (!found) { send({type: "no_module"}); return; }

    // 定位顺序：手动 RVA → 字符串交叉引用静态定位 → 导出名 → 已知 RVA(序言校验)
    //           → 全模块扫描唯一序言
    var addr = null, how = "none", matches = 0;

    if (STATIC > 0) {
        // 静态定位按当前 wrapper.node 计算，不依赖序言；仍做一次轻量可读性校验
        try {
            var saddr = m.base.add(STATIC);
            var sb = new Uint8Array(saddr.readByteArray(4));
            if (sb.length === 4) { addr = saddr; how = "static-xref"; }
        } catch (e) {}
    }

    if (addr === null && PREFERRED > 0) {
        try {
            var paddr = m.base.add(PREFERRED);
            var pb = new Uint8Array(paddr.readByteArray(PROLOGUE.length));
            var pok = true;
            for (var i = 0; i < PROLOGUE.length; i++) {
                if (pb[i] !== PROLOGUE[i]) { pok = false; break; }
            }
            if (pok) { addr = paddr; how = "config-rva"; }
        } catch (e) {}
    }

    if (addr === null) {
        try {
            var exp = Module.findExportByName(m.name, "nt_sqlite3_key_v2");
            if (exp) { addr = exp; how = "export"; }
        } catch (e) {}
    }
    if (addr === null) {
        try {
            Module.enumerateExports(m.name).forEach(function (e) {
                if (addr === null && /sqlite3_key/i.test(e.name)) {
                    addr = e.address; how = "export-fuzzy";
                }
            });
        } catch (e) {}
    }

    if (addr === null) {
        try {
            var bytes = new Uint8Array(m.base.add(RVA).readByteArray(PROLOGUE.length));
            var ok = true;
            for (var i = 0; i < PROLOGUE.length; i++) {
                if (bytes[i] !== PROLOGUE[i]) { ok = false; break; }
            }
            if (ok) { addr = m.base.add(RVA); how = "rva"; }
        } catch (e) {}
    }

    var modStart = m.base;
    var modEnd = m.base.add(m.size);

    if (addr === null) {
        // 版本升级后 RVA 失效：扫描 wrapper.node 代码段里的序言。
        // 先只统计命中数；只有「全模块恰好 1 处」才采用，避免误挂到别的函数。
        try {
            var ranges = Process.enumerateRanges("r-x");
            var found = [];
            for (var r = 0; r < ranges.length; r++) {
                var range = ranges[r];
                if (range.base.compare(modStart) < 0 ||
                    range.base.compare(modEnd) >= 0) continue;
                var size = modEnd.compare(range.base.add(range.size)) < 0
                    ? modStart.add(m.size).sub(range.base).toInt32() : range.size;
                var hits = Memory.scanSync(range.base, size,
                    PROLOGUE.map(function (b) {
                        return ("0" + b.toString(16)).slice(-2);
                    }).join(" "));
                for (var h = 0; h < hits.length; h++) found.push(hits[h].address);
            }
            matches = found.length;
            if (found.length === 1) { addr = found[0]; how = "scan"; }
        } catch (e) {}
    } else {
        matches = 1;
    }

    if (addr === null) {
        send({type: "not_found", matches: matches});
        return;
    }
    var prologueOk = false;
    try {
        var bytes = new Uint8Array(addr.readByteArray(PROLOGUE.length));
        prologueOk = true;
        for (var i = 0; i < PROLOGUE.length; i++) {
            if (bytes[i] !== PROLOGUE[i]) { prologueOk = false; break; }
        }
    } catch (e) {}
    Interceptor.attach(addr, {
        onEnter: function (args) {
            var zDbName = args[1], pKey = args[2], nKey = args[3].toInt32();
            var dbName = "?";
            try { dbName = zDbName.readUtf8String(); } catch (e) {}
            var hex = "";
            if (nKey > 0 && nKey <= 256 && !pKey.isNull()) {
                try {
                    var kb = new Uint8Array(pKey.readByteArray(nKey));
                    for (var i = 0; i < kb.length; i++) {
                        hex += ("0" + kb[i].toString(16)).slice(-2);
                    }
                } catch (e) {}
            }
            send({type: "key", db: dbName, nKey: nKey, hex: hex, prologueOk: prologueOk});
        }
    });
    send({type: "hooked", prologueOk: prologueOk, how: how, matches: matches});
}());
"""


def _build_js(static_rva: int = 0) -> str:
    """把静态定位结果注入 hook 脚本（0 = 不用该路径）。"""
    return _JS % (int(static_rva or 0), _KEY_RVA, _PREFERRED_RVA,
                  ",".join(str(b) for b in _PROLOGUE))


_PROBE_JS = r"""
(function () {
    var PAT = "%s";
    var out = {module: null, base: null, exports: [], scans: [], path: null};
    Process.enumerateModules().forEach(function (m) {
        if (m.name.toLowerCase() !== "wrapper.node") return;
        out.module = m.name;
        out.base = m.base.toString();
        // 静态定位用：模块落盘路径（Python 侧读文件做 PE 解析）
        try { out.path = m.path; } catch (e) {}
        try {
            Module.enumerateExports(m.name).forEach(function (e) {
                if (/sqlite3_key/i.test(e.name)) {
                    out.exports.push({name: e.name, rva: e.address.sub(m.base).toString()});
                }
            });
        } catch (e) {}
        try {
            Process.enumerateRanges("r-x").forEach(function (r) {
                if (r.base.compare(m.base) < 0 || r.base.compare(m.base.add(m.size)) >= 0) return;
                var hits = Memory.scanSync(r.base, r.size, PAT);
                hits.forEach(function (h) {
                    out.scans.push(h.address.sub(m.base).toString());
                });
            });
        } catch (e) {}
    });
    send(out);
}());
""" % ",".join(f"{b:02x}" for b in _PROLOGUE)


def _static_locate(emit: Callable[[str], None],
                   info: dict | None = None) -> tuple[int | None, str]:
    """静态定位取钥函数。返回 (RVA 或 None, 来源说明)。

    ``info``：探针结果（含 wrapper.node 落盘路径），缺省用最近一次探针。
    """
    from localdigest.core.adapters.qq_key_locator import (
        find_wrapper_node, locate_key_function,
    )

    path = find_wrapper_node()
    if path is not None:
        emit(f"静态定位：从安装目录找到 {path}")
        loc = locate_key_function(path, emit)
        if loc is not None:
            emit(f"静态定位成功：函数 RVA=0x{loc.function_rva:X}"
                 f"（LEA 0x{loc.lea_rva:X}，字符串 0x{loc.string_rva:X}，"
                 f"共 {len(loc.candidates)} 处引用）")
            return loc.function_rva, "static-file"
        emit("静态定位：安装目录里的 wrapper.node 未定位成功，尝试进程内模块")
    else:
        emit("静态定位：未从安装目录找到 wrapper.node（注册表/versions 均未命中）")

    info = info if info is not None else (_last_probe_info or {})
    mod_path = info.get("path")
    if mod_path:
        loc = locate_key_function(mod_path, emit)
        if loc is not None:
            emit(f"静态定位成功：函数 RVA=0x{loc.function_rva:X}（进程内模块路径）")
            return loc.function_rva, "static-process"
    else:
        emit("静态定位：进程内也没拿到 wrapper.node 的落盘路径")
    return None, ""


def _report_candidates(msgs: list, emit: Callable[[str], None]) -> dict | None:
    """把定位诊断结果写进日志。返回探针结果 dict（含 wrapper.node 路径）。"""
    global _last_probe_info
    if not msgs:
        return None
    info = msgs[0].get("payload") or {}
    _last_probe_info = info
    if not info.get("module"):
        emit("定位诊断：进程里没有 wrapper.node 模块")
        return None
    emit(f"定位诊断：wrapper.node 基址 {info.get('base')}，路径 {info.get('path') or '未知'}")
    exports = info.get("exports") or []
    scans = info.get("scans") or []
    if exports:
        detail = "、".join(f"{e['name']}@0x{e['rva']}" for e in exports[:5])
        emit(f"定位诊断：wrapper.node 导出名候选 {detail}")
    else:
        emit("定位诊断：wrapper.node 没有 sqlite3_key 相关导出（QQ 版本改过导出名）")
    if scans:
        detail = "、".join(f"0x{r}" for r in scans[:8])
        more = f" 等 {len(scans)} 处" if len(scans) > 8 else ""
        emit(f"定位诊断：序言扫描命中 {detail}{more}")
        if len(scans) == 1:
            emit(f"定位诊断：唯一命中，可写 .env：LOCALDIGEST_QQ_HOOK_RVA=0x{scans[0]}")
    else:
        emit("定位诊断：序言扫描无命中——QQ 改版，序言也变了")
    return info


def capture_qq_key(cache_path: str = "data/qq_key.dpapi",
                   timeout: float = 120.0,
                   progress: Callable[[str], None] | None = None) -> bytes | None:
    """运行时取钥。返回密钥 bytes；失败/超时返回 None。不抛异常。

    ``progress``：进度回调（线程安全由调用方保证，通常是往 queue 里放字符串）。
    每一步成败都会经由 ``progress`` 写入日志（GUI 运行日志页与 logs/*.log）。
    """
    emit = progress or (lambda _s: None)
    emit(f"取钥开始：目标缓存 {cache_path}，超时 {timeout:.0f}s")

    try:
        import frida  # 懒加载；未装 frida 时安全失败
    except Exception as e:  # noqa: BLE001
        emit(f"未安装/无法加载 frida：{e}")
        return None
    from localdigest.core.adapters.memory_reader import DPAPICache

    cache = DPAPICache(cache_path)
    existing = cache.load()
    if existing:
        emit("该账号已有密钥缓存，跳过抓取")
        return existing

    captured: dict[tuple[int, str], set[str]] = {}
    sessions: dict[int, object] = {}
    scripts: list = []
    failed: set[int] = set()
    diagnosed_pids: set[int] = set()
    static_rva: int | None = None
    static_source = ""

    deadline = time.time() + timeout
    first_hit: float | None = None
    announced_wait = False
    qq_procs_seen = False
    last_note = 0.0

    # 轮询退避：没有 QQ 进程时全量枚举系统进程没有必要每秒两次；
    # 挂载失败后的 pid 也已进 failed 集合，同样不需要高频重试。
    # 拿到密钥后的 3 秒去重窗口保持 0.5s，避免拖慢正常取钥。
    idle_poll = 2.0
    while time.time() < deadline:
        try:
            procs = frida.get_local_device().enumerate_processes()
        except Exception as e:  # noqa: BLE001
            emit(f"枚举进程失败：{type(e).__name__}: {e}")
            procs = []

        qq_procs = [p for p in procs if p.name.lower() in _ALLOWED]
        if qq_procs:
            qq_procs_seen = True
            if time.time() - last_note >= 20:
                last_note = time.time()
                emit("等待窗口内 QQ 进程：" + "、".join(
                    f"{p.name}#{p.pid}" for p in qq_procs))
        if not qq_procs and not announced_wait:
            emit("没有找到运行中的 QQ.exe —— 请先打开 QQ 并登录该账号")
            announced_wait = True

        for p in qq_procs:
            if p.pid in sessions or p.pid in failed:
                continue
            try:
                session = frida.attach(p.pid)
                # 先只做定位诊断（不 hook）：把 wrapper.node 里所有候选地址打出来，
                # 找不到函数时日志里就有 RVA 可直接填 .env；同时尝试静态定位。
                if p.pid not in diagnosed_pids:
                    diagnosed_pids.add(p.pid)
                    try:
                        probe = session.create_script(_PROBE_JS)
                        results: list = []
                        probe.on("message",
                                 lambda msg, data: results.append(msg))
                        probe.load()
                        time.sleep(0.8)
                        info = _report_candidates(results, emit)
                        probe.unload()
                        if static_rva is None:
                            static_rva, static_source = _static_locate(
                                emit, info if isinstance(info, dict) else None)
                            if static_rva:
                                emit(f"取钥定位：静态 RVA=0x{static_rva:X}"
                                     f"（来源 {static_source}）")
                    except Exception as e:  # noqa: BLE001
                        emit(f"定位诊断失败：{type(e).__name__}: {e}")

                script = session.create_script(_build_js(static_rva or 0))
                script.on("message",
                          lambda msg, data: _on_msg(msg, captured, emit))
                script.load()
                sessions[p.pid] = session
                scripts.append(script)
                emit(f"已挂载 QQ 进程 {p.pid}，等待取钥调用…")
            except Exception as e:  # noqa: BLE001
                failed.add(p.pid)
                emit(f"挂载进程 {p.pid} 失败（{type(e).__name__}: {e}）")

        if captured and first_hit is None:
            first_hit = time.time()
            emit("收到密钥，再收集 3 秒去重…")
        if first_hit is not None and time.time() - first_hit >= 3.0:
            break
        # 未捕获时低频轮询；已捕获进入去重窗口时恢复 0.5s。
        time.sleep(0.5 if first_hit is not None else idle_poll)

    for s in scripts:
        try:
            s.unload()
        except Exception:  # noqa: BLE001
            pass
    for s in sessions.values():
        try:
            s.detach()
        except Exception:  # noqa: BLE001
            pass

    if not captured:
        if sessions:
            emit("hook 已安装但没等到取钥调用：密钥只在登录/打开库时传入。"
                 "请在抓钥期间退出 QQ 并重新登录（或重启 QQ 客户端）")
        elif not qq_procs_seen:
            emit("没有找到运行中的 QQ.exe —— 请先打开 QQ 并登录该账号")
        else:
            emit("没有成功挂载任何 QQ 进程：请确认 QQ 已登录，并以管理员身份运行本程序")
        emit("取钥失败：未捕获任何密钥")
        return None

    # 优先 16 字节可打印 ASCII（nt_msg.db 的口令形态）；
    # 20 字节等其它形态（如 login.db）只在没有 16 字节候选时兜底。
    def _rank(item):
        # item 是 ((n_key, hex), 覆盖的库集合)
        (n_key, hexs), dbs = item
        printable = bool(hexs) and all(
            32 <= int(hexs[i:i + 2], 16) <= 126 for i in range(0, len(hexs), 2))
        return (n_key == 16 and printable, len(dbs))

    (n_key, best_hex), dbs = max(captured.items(), key=_rank)
    key = bytes.fromhex(best_hex)
    kinds = "、".join(f"{n}B×{sum(1 for k in captured if k[0] == n)}"
                     for n in sorted({k[0] for k in captured}))
    emit(f"候选密钥形态：{kinds}；选定 {n_key} 字节（覆盖 {len(dbs)} 个库），已写入缓存")
    cache.store(key)
    emit("取钥成功")
    return key


def _on_msg(msg, captured: dict, emit: Callable[[str], None]) -> None:
    """Frida send 消息回调：记录密钥并把 hook 状态/错误反馈到日志。"""
    if msg.get("type") == "error":
        emit(f"Frida 脚本错误：{msg.get('description') or msg}")
        return
    if msg.get("type") != "send":
        return
    p = msg["payload"]
    t = p.get("type")
    if t == "no_module":
        return
    if t == "not_found":
        emit("未能在 wrapper.node 里定位取钥函数"
             f"（序言扫描命中 {p.get('matches', 0)} 处，需要恰好 1 处；"
             "静态定位也没给出可用 RVA）。详见上方「静态定位」「定位诊断」日志。"
             "兜底：用 tools/frida/recon_qq.py 重新定位，"
             "或设置 LOCALDIGEST_QQ_HOOK_RVA=0x新RVA")
        return
    if t == "hooked":
        how = p.get("how")
        desc = {"static-xref": "按字符串交叉引用静态定位",
                "config-rva": "按配置指定的 RVA 定位",
                "export": "按导出名定位", "export-fuzzy": "按导出名（模糊匹配）定位",
                "rva": "按已知 RVA 定位（序言校验通过）",
                "scan": "按函数序言扫描定位"}.get(how, "已定位")
        emit(f"hook 安装成功（{desc}）")
        return
    if t != "key" or not p.get("hex"):
        return
    db = p.get("db") or "?"
    captured.setdefault((p.get("nKey"), p["hex"]), set()).add(db)
    emit(f"截获密钥（nKey={p.get('nKey')}，db={db}）")
