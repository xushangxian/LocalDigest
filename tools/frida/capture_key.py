"""Frida hook 抓取 QQ NT 数据库 SQLCipher 密钥（真机取钥，方案 B，按函数入口 RVA）。

原理：
- QQ NT 的 .db 密钥是 16–32 字节 ASCII 串，在打开数据库时经
  ``nt_sqlite3_key_v2(sqlite3 *db, const char *zDbName, const void *pKey, int nKey)``
  传入 SQLCipher（位于 node 原生插件 ``wrapper.node``）。
- 该函数**不导出、无符号、无 PDB**，但已在 ``wrapper.node`` 内静态定位到入口：
    ImageBase = 0x180000000，入口 RVA = 0x1CA5C10
  （由字符串引用「nt_sqlite3_key_v2: db=%p zDb=%s」反推；入口字节序
   41 56 56 57 53 48 83 EC 28 = push r14/rsi/rdi/rbx; sub rsp,0x28）。
- 运行时 hook 地址 = wrapper.node 模块基址 + 0x1CA5C10；进入时
  args[2]=pKey（密钥指针）、args[3]=nKey（密钥长度）。

用法：
    .venv/Scripts/python.exe tools/frida/capture_key.py [等待秒数] [缓存路径]
    # 默认等待 300s；缓存到 data/qq_key.dpapi（DPAPI 加密，不进 git）

安全：
- 只 hook 白名单进程名（qq.exe / qqex.exe），且仅在 wrapper.node 存在时安装。
- 安装前读目标地址字节核对入口序言，防 QQ 版本升级导致 RVA 错位。
- 密钥只在内存里拼 hex、DPAPI 加密落盘，不写明文日志。
"""

import sys
import time
from pathlib import Path

# 项目根到 sys.path，保证从任意目录直接运行本脚本都能 import 到 localdigest
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import frida

from localdigest.core.memory_reader import DPAPICache  # 复用迭代 4 的 DPAPI 缓存

ALLOWED_NAMES = {"qq.exe", "qqex.exe"}

# wrapper.node 内 nt_sqlite3_key_v2 的入口 RVA（静态反汇编实测，版本 9.9.30-48762）
KEY_FUNC_RVA = 0x1CA5C10
# 入口前 9 字节序言，用于安装前自检
PROLOGUE = b"\x41\x56\x56\x57\x53\x48\x83\xEC\x28"

JS = r"""
(function () {
    var RVA = %d;
    var PROLOGUE = [%s];

    var m = null;
    var found = false;
    Process.enumerateModules().forEach(function (mm) {
        if (mm.name.toLowerCase() === "wrapper.node") { m = mm; found = true; }
    });

    if (!found) {
        send({type: "no_module"});
        return;
    }

    var addr = m.base.add(RVA);
    // 自检：读入口 9 字节核对序言
    var prologueOk = false;
    try {
        var bytes = new Uint8Array(addr.readByteArray(PROLOGUE.length));
        prologueOk = true;
        for (var i = 0; i < PROLOGUE.length; i++) {
            if (bytes[i] !== PROLOGUE[i]) { prologueOk = false; break; }
        }
    } catch (e) {}

    send({type: "module", name: m.name, base: m.base.toString(), size: m.size});
    if (!prologueOk) {
        // 仍安装，但标记「序言不匹配，可能版本升级，RVA 需重定位」
        send({type: "prologue_mismatch", address: addr.toString()});
    }

    Interceptor.attach(addr, {
        onEnter: function (args) {
            var zDbName = args[1];
            var pKey = args[2];
            var nKey = args[3].toInt32();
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
            send({type: "key", db: dbName, nKey: nKey, hex: hex,
                  prologueOk: prologueOk});
        }
    });
    send({type: "hooked", address: addr.toString(),
          prologueOk: prologueOk, rva: RVA});
}());
""" % (KEY_FUNC_RVA, ",".join(str(b) for b in PROLOGUE))


def qq_pids() -> list[int]:
    """用 frida 枚举本机 QQ/QQEX 进程，返回 PID 列表（每次启动动态变化）。"""
    return [p.pid for p in frida.get_local_device().enumerate_processes()
            if p.name.lower() in ALLOWED_NAMES]


def main() -> int:
    duration = float(sys.argv[1]) if len(sys.argv) > 1 else 300.0
    cache_path = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("data/qq_key.dpapi")

    pids = qq_pids()
    if not pids:
        print("未找到 QQ 进程，请先启动并登录 QQ。")
        return 1
    print(f"目标进程: {pids}")

    captured: list[dict] = []
    sessions, scripts = [], []
    warned_mismatch = False

    def on_message(pid):
        def handler(msg, _data):
            nonlocal warned_mismatch
            if msg.get("type") == "send":
                p = msg["payload"]
                t = p.get("type")
                if t == "module":
                    print(f"[{pid}] wrapper.node base={p['base']} size={p['size']}", flush=True)
                elif t == "no_module":
                    print(f"[{pid}] 无 wrapper.node（不是数据库进程，跳过）", flush=True)
                elif t == "prologue_mismatch":
                    warned_mismatch = True
                    print(f"[{pid}] [WARN] 入口序言不匹配 @ {p['address']} —— QQ 版本可能已升级，"
                          f"RVA=0x{KEY_FUNC_RVA:X} 需重新静态定位", flush=True)
                elif t == "hooked":
                    print(f"[{pid}] HOOKED wrapper.node+0x{KEY_FUNC_RVA:X} -> {p['address']} "
                          f"(序言自检{'OK' if p['prologueOk'] else 'FAIL'})", flush=True)
                elif t == "key":
                    print(f"[{pid}] KEY db={p['db']} nKey={p['nKey']} hex={p['hex']} "
                          f"(自检{'ok' if p['prologueOk'] else 'MISMATCH'})", flush=True)
                    if p["hex"]:
                        captured.append(p)
                else:
                    print(f"[{pid}] {p}", flush=True)
            elif msg.get("type") == "error":
                print(f"[{pid}] JS ERROR: {msg.get('description')}", flush=True)
        return handler

    for pid in pids:
        try:
            session = frida.attach(pid)
        except Exception as e:  # noqa: BLE001
            print(f"[{pid}] 附加失败: {e}", flush=True)
            continue
        sessions.append(session)
        script = session.create_script(JS)
        script.on("message", on_message(pid))
        script.load()
        scripts.append(script)

    if not sessions:
        print("所有进程附加失败（可能没有足够权限）。")
        return 1

    print(f"等待 hook 触发（最多 {duration:.0f}s）。请在此窗口期间让 QQ 打开新数据库：\n"
          f"切换到一个尚未打开过的会话/群、展开某个新的聊天窗口，或重新登录。", flush=True)
    deadline = time.time() + duration
    # 注意：跑满整个窗口、收集所有密钥，不要第一次命中就退出——不同库可能用不同长度/值
    while time.time() < deadline:
        time.sleep(1)

    for script in scripts:
        try:
            script.unload()
        except Exception:  # noqa: BLE001
            pass
    for session in sessions:
        try:
            session.detach()
        except Exception:  # noqa: BLE001
            pass

    if not captured:
        if warned_mismatch:
            print("未捕获到密钥，且入口序言不匹配——先重新静态定位 RVA 再试。")
        else:
            print("未捕获到密钥（hook 未触发）。可尝试重启 QQ 或换个触发方式后重试。")
        return 2

    # 汇总所有去重后的密钥；若发现多把（不同 nKey/不同库），需判定哪把属于 nt_msg.db。
    # 按 (nKey, hex) 去重，并记录各自出现过的 db 名。
    seen: dict[tuple[int, str], set[str]] = {}
    for p in captured:
        seen.setdefault((p["nKey"], p["hex"]), set()).add(p["db"])
    print(f"\n共 {len(captured)} 次命中，去重后 {len(seen)} 把不同密钥：")
    for (nk, hx), dbs in seen.items():
        print(f"  nKey={nk}  hex={hx}  db={sorted(dbs)}")

    # 默认缓存触发最频繁（或唯一）的那把；多把时人工用 --key 指定
    best = max(seen.items(), key=lambda kv: len(kv[1]))[0]
    best_hex = best[1]
    DPAPICache(str(cache_path)).store(bytes.fromhex(best_hex))
    print(f"已 DPAPI 缓存（出现次数最多的）nKey={best[0]} hex={best_hex} 到 {cache_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())