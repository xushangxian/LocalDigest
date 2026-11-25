"""Frida 聚焦侦察：dump 指定模块的导出表 + COFF 符号表，找 sqlite/key 相关符号。

用法：tools/frida/dump_module.py <pid> <模块名> [--all]
用于真机定位 nt_sqlite3_key_v2（若无导出，看能否从符号表查到）。
"""

import sys
import time

import frida

JS = r"""
(function () {
    var name = %s;
    var wantAll = %s;
    var m = Process.getModuleByName(name);
    send({type: "module", name: m.name, base: m.base.toString(), size: m.size});
    if (m == null) { send({type: "done"}); return; }

    var exps = m.enumerateExports();
    send({type: "export_count", n: exps.length});
    exps.forEach(function (e) {
        if (wantAll || /sqlite|key|nt_|db|open|cipher/i.test(e.name)) {
            send({type: "export", name: e.name, address: e.address.toString()});
        }
    });

    var syms = m.enumerateSymbols();
    send({type: "symbol_count", n: syms.length});
    syms.forEach(function (s) {
        if (/sqlite|key|nt_sqlite3|cipher/i.test(s.name)) {
            send({type: "symbol", name: s.name, address: s.address.toString(), type: s.type});
        }
    });
    send({type: "done"});
}());
""" % (repr(sys.argv[2]), "true" if "--all" in sys.argv else "false")


def main() -> int:
    pid = int(sys.argv[1])
    session = frida.attach(pid)
    msgs = []

    def on_message(msg, data):
        if msg.get("type") == "send":
            msgs.append(msg["payload"])
        elif msg.get("type") == "error":
            print("JS ERROR:", msg.get("description"))

    script = session.create_script(JS)
    script.on("message", on_message)
    script.load()
    time.sleep(2)
    script.unload()
    session.detach()

    for p in msgs:
        t = p.get("type")
        if t == "module":
            print(f"MODULE {p['name']} base={p['base']} size={p['size']}")
        elif t == "export_count":
            print(f"  导出总数 = {p['n']}")
        elif t == "symbol_count":
            print(f"  符号总数 = {p['n']}")
        elif t == "export":
            print(f"  EXPORT  {p['name']} @ {p['address']}")
        elif t == "symbol":
            print(f"  SYMBOL  {p['name']} @ {p['address']} (type={p['type']})")
        elif t == "done":
            print("  [done]")
    return 0


if __name__ == "__main__":
    sys.exit(main())