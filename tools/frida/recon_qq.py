"""Frida 侦察脚本：枚举 QQ 进程加载的模块 + 与 sqlite/key 相关的导出符号。

用途：真机打通前确认 nt_sqlite3_key_v2 / sqlite3_key_v2 所在模块与是否导出。
只读探测（枚举模块表/导出表），不拦截任何调用、不读取密钥。
"""

import sys
import time

import frida


def qq_pids() -> list[int]:
    """用 frida 枚举本机 QQ/QQEX 进程，返回 PID 列表（每次启动动态变化）。"""
    return [p.pid for p in frida.get_local_device().enumerate_processes()
            if p.name.lower() in ("qq.exe", "qqex.exe")]

# 目标符号：优先找 QQ NT 的封装函数，其次 SQLCipher 原生 API
WANTED_SYMBOLS = ["nt_sqlite3_key_v2", "sqlite3_key_v2", "sqlite3_key", "sqlite3_rekey"]

JS = r"""
(function () {
    var mods = Process.enumerateModules();
    var wanted = %s;
    var hits = {};

    mods.forEach(function (m) {
        var interest = /wrapper|sqlite|nt_db|nt_kernel|\.node|kernelutil/i.test(m.name);
        if (interest) {
            send({type: "module", name: m.name, base: m.base.toString(), size: m.size});
        }
        // 在每个模块里解析目标符号 + 过滤相关导出
        var exps = m.enumerateExports();
        exps.forEach(function (e) {
            if (/sqlite|nt_sqlite3.*key|sqlite3.*key|^key/i.test(e.name)) {
                send({type: "export", module: m.name, name: e.name, address: e.address.toString()});
            }
            wanted.forEach(function (w) {
                if (e.name === w && !hits[w]) {
                    hits[w] = {module: m.name, address: e.address.toString()};
                }
            });
        });
    });

    Object.keys(hits).forEach(function (w) {
        send({type: "symbol", symbol: w, module: hits[w].module, address: hits[w].address});
    });

    // 兜底：跨模块导出解析一遍
    send({type: "done", moduleCount: mods.length});
}());
""" % repr([s for s in WANTED_SYMBOLS])


def main():
    for pid in qq_pids():
        try:
            session = frida.attach(pid)
        except Exception as e:  # noqa: BLE001
            print(f"[{pid}] ATTACH FAILED: {e}")
            continue

        print(f"\n===== PID {pid} =====")
        messages = []

        def on_message(msg, data):
            if msg.get("type") == "send":
                messages.append(msg["payload"])
            elif msg.get("type") == "error":
                print(f"[{pid}] JS ERROR: {msg.get('description')}")

        script = session.create_script(JS)
        script.on("message", on_message)
        script.load()
        time.sleep(1.5)  # 等 agent 把消息回传
        try:
            script.unload()
        except Exception:  # noqa: BLE001
            pass
        session.detach()

        for p in messages:
            t = p.get("type")
            if t == "module":
                print(f"  MODULE  {p['name']:<20} base={p['base']} size={p['size']}")
            elif t == "export":
                print(f"  EXPORT  {p['module']:<20} {p['name']} @ {p['address']}")
            elif t == "symbol":
                print(f"  SYMBOL  {p['symbol']} -> {p['module']} @ {p['address']}")
            elif t == "done":
                print(f"  (共 {p['moduleCount']} 个模块扫描完毕)")


if __name__ == "__main__":
    sys.exit(main())