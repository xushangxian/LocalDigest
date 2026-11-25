"""定位新版 QQ 的 nt_sqlite3_key_v2 入口 RVA（自动定位失败时用）。

用法：
    python tools/frida/find_key_rva.py

做法：attach 所有 QQ 主进程，在 wrapper.node 的代码段里扫描已知函数序言
（41 56 56 57 53 48 83 EC 28），打印所有命中地址与相对 RVA。
命中唯一时，把它填进 .env：
    LOCALDIGEST_QQ_HOOK_RVA=0x<打印出来的 RVA>
"""
from __future__ import annotations

import sys
import time

import frida

PROLOGUE = bytes([0x41, 0x56, 0x56, 0x57, 0x53, 0x48, 0x83, 0xEC, 0x28])
PATTERN = " ".join(f"{b:02x}" for b in PROLOGUE)

JS = r"""
(function () {
    var PAT = "%s";
    var out = [];
    Process.enumerateModules().forEach(function (m) {
        if (m.name.toLowerCase() !== "wrapper.node") return;
        out.push({module: m.name, base: m.base.toString(), size: m.size});
        Process.enumerateRanges("r-x").forEach(function (r) {
            if (r.base.compare(m.base) < 0 || r.base.compare(m.base.add(m.size)) >= 0) return;
            try {
                var hits = Memory.scanSync(r.base, r.size, PAT);
                hits.forEach(function (h) {
                    out.push({address: h.address.toString(),
                              rva: h.address.sub(m.base).toString()});
                });
            } catch (e) {}
        });
    });
    send(out);
}());
""" % PATTERN


def main() -> int:
    dev = frida.get_local_device()
    pids = [p.pid for p in dev.enumerate_processes()
            if p.name.lower() in ("qq.exe", "qqex.exe")]
    if not pids:
        print("没有运行中的 QQ.exe，请先打开 QQ 并登录", flush=True)
        return 1
    found_any = False
    for pid in pids:
        try:
            sess = frida.attach(pid)
        except Exception as e:
            print(f"[{pid}] 挂载失败：{type(e).__name__}", flush=True)
            continue
        try:
            script = sess.create_script(JS)
            msgs: list = []
            script.on("message", lambda m, d: msgs.append(m))
            script.load()
            time.sleep(1.0)
            if not msgs:
                print(f"[{pid}] 无结果（可能不是主进程）", flush=True)
                continue
            for item in msgs[0].get("payload", []):
                if "rva" in item:
                    found_any = True
                    print(f"[{pid}] 命中 RVA={item['rva']} ({item['address']})", flush=True)
        finally:
            try:
                sess.detach()
            except Exception:
                pass
    if not found_any:
        print("未找到匹配的序言。QQ 版本改动较大，需重新静态定位（参考 QQDecrypt 文档）",
              flush=True)
    else:
        print("把唯一的 RVA 写入 .env：LOCALDIGEST_QQ_HOOK_RVA=0x<RVA>", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
