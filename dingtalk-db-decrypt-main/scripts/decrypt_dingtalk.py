#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
钉钉聊天记录数据库解密工具 (v3)
支持自动定位目录、获取 uid/salt、派生密钥、解密+合并WAL、提取消息

用法:
    python decrypt_dingtalk.py [--base PATH] [--uid UID] [--salt SALT] [--out DIR]

如果不提供 --base，自动搜索 %APPDATA%\DingTalk\*_v3
如果不提供 --uid，自动从日志搜索
如果不提供 --salt，自动从 user_config 读取
"""

import os, sys, re, json, base64, hashlib, hmac, struct, sqlite3, argparse, glob
from collections import defaultdict, Counter
from Crypto.Cipher import AES
from Crypto.Protocol.KDF import PBKDF2

PAGE = 4096

# ============================================================
# 1. 定位钉钉数据目录
# ============================================================
def find_dingtalk_dir():
    """自动查找钉钉 v3 用户目录"""
    appdata = os.environ.get("APPDATA", os.path.expanduser("~/AppData/Roaming"))
    base = os.path.join(appdata, "DingTalk")
    if not os.path.isdir(base):
        raise FileNotFoundError(f"钉钉目录不存在: {base}")
    # 优先 v3
    dirs = sorted(glob.glob(os.path.join(base, "*_v3")), key=os.path.getmtime, reverse=True)
    if dirs:
        return dirs[0]
    # 回退 v2
    dirs = sorted(glob.glob(os.path.join(base, "*_v2")), key=os.path.getmtime, reverse=True)
    if dirs:
        return dirs[0]
    # 任意子目录
    dirs = [d for d in glob.glob(os.path.join(base, "*")) if os.path.isdir(d)]
    if dirs:
        return max(dirs, key=os.path.getmtime)
    raise FileNotFoundError("未找到钉钉用户目录")

# ============================================================
# 2. 获取 uid
# ============================================================
def find_uid(base_dir):
    """从日志目录搜索数字 uid"""
    log_dir = os.path.join(os.path.dirname(base_dir), "log")
    if not os.path.isdir(log_dir):
        log_dir = os.path.join(base_dir, "log")
    pattern = re.compile(r'uid["\']?\s*[:=]\s*["\']?(\d{8,11})', re.IGNORECASE)
    candidates = Counter()
    for root, dirs, files in os.walk(log_dir):
        for fn in files:
            if not fn.endswith(".log") and not fn.endswith(".txt"):
                continue
            fp = os.path.join(root, fn)
            try:
                with open(fp, "r", encoding="utf-8", errors="ignore") as f:
                    for line in f:
                        m = pattern.search(line)
                        if m:
                            candidates[m.group(1)] += 1
            except:
                pass
    if candidates:
        return candidates.most_common(1)[0][0]
    return None

# ============================================================
# 3. 获取 salt
# ============================================================
def get_salt(base_dir):
    """从 user_config 读取 salt"""
    uc = os.path.join(base_dir, "user_config")
    if not os.path.isfile(uc):
        return None
    with open(uc, "r") as f:
        raw = f.read().strip()
    try:
        data = json.loads(base64.b64decode(raw))
        return data.get("salt")
    except:
        return None

# ============================================================
# 4. 派生密钥
# ============================================================
def derive_key(uid, salt):
    """
    v3 密钥派生:
    PBKDF2-HMAC-SHA1(uid+salt, "666DingT", 1000, 32) -> MD5 hex 前16位
    """
    uid_salt = (uid + salt).encode()
    out = PBKDF2(uid_salt, b"666DingTalk888"[:8], dkLen=32, count=1000,
                 prf=lambda p, s: hmac.new(p, s, hashlib.sha1).digest())
    return hashlib.md5(out).hexdigest()[:16].encode()

def verify_key(key, db_path):
    """用 ECB 预言机验证密钥"""
    with open(db_path, "rb") as f:
        cipher_head = f.read(16)
    c = AES.new(key, AES.MODE_ECB)
    enc = c.encrypt(b"SQLite format 3\x00")
    return enc == cipher_head

# ============================================================
# 5. 解密 + 合并 WAL
# ============================================================
def decrypt_and_merge(db_path, wal_path, key, out_path):
    """解密主库并合并 WAL，输出完整 SQLite 文件"""
    cipher = AES.new(key, AES.MODE_ECB)

    def dec_page(b):
        return cipher.decrypt(b) if len(b) == PAGE else b

    # 1) 解密主库页
    with open(db_path, "rb") as f:
        dbraw = f.read()
    npages = len(dbraw) // PAGE
    pages = {}
    for i in range(npages):
        pages[i + 1] = dec_page(dbraw[i * PAGE:(i + 1) * PAGE])

    # 2) 合并 WAL
    final_size = npages
    if wal_path and os.path.isfile(wal_path):
        with open(wal_path, "rb") as f:
            w = f.read()
        if len(w) >= 32:
            pgsz = struct.unpack(">I", w[8:12])[0]
            if pgsz == PAGE:
                wsalt1, wsalt2 = w[16:20], w[20:24]
                framesz = 24 + pgsz
                nframes = (len(w) - 32) // framesz

                last_commit = -1
                for i in range(nframes):
                    off = 32 + i * framesz
                    if w[off + 8:off + 12] != wsalt1 or w[off + 12:off + 16] != wsalt2:
                        break
                    dbsize = struct.unpack(">I", w[off + 4:off + 8])[0]
                    if dbsize != 0:
                        last_commit = i
                        final_size = dbsize

                if last_commit >= 0:
                    for i in range(last_commit + 1):
                        off = 32 + i * framesz
                        pageno = struct.unpack(">I", w[off:off + 4])[0]
                        payload = w[off + 24:off + 24 + pgsz]
                        pages[pageno] = dec_page(payload)

    # 3) 写出
    with open(out_path, "wb") as o:
        for pno in range(1, final_size + 1):
            o.write(pages.get(pno, b"\x00" * PAGE))

    # 4) 验证
    con = sqlite3.connect(out_path)
    cur = con.cursor()
    cur.execute("PRAGMA integrity_check")
    result = cur.fetchone()[0]
    con.close()
    return result == "ok"

# ============================================================
# 6. 提取消息
# ============================================================
TYPE_NAME = {
    1: "文本", 2: "图片", 4: "文档", 102: "分享链接", 202: "位置", 300: "链接",
    500: "文件(旧)", 501: "文件", 503: "文件夹", 901: "表情", 1101: "名片",
    1200: "视频", 1201: "短视频", 1202: "视频通话", 1400: "音频", 1500: "日程",
    1600: "投票", 2900: "机器人", 2950: "互动卡片", 3100: "小程序"
}

def jload(s):
    try:
        return json.loads(s) if s else {}
    except:
        return {}

def att_ext_field(content, field):
    atts = content.get("attachments")
    if isinstance(atts, list) and atts:
        ext = atts[0].get("extension")
        if isinstance(ext, str):
            e = jload(ext)
            v = e.get(field)
            if isinstance(v, str) and v:
                return v
    return None

def content_text(ctype, cjson):
    c = jload(cjson)
    if ctype == 1:
        return c.get("text", "") or ""
    if ctype == 2:
        return "[图片] " + c.get("filename", "") if c.get("filename") else "[图片]"
    if ctype == 4:
        return "[文件] " + c.get("filename", "") if c.get("filename") else "[文件]"
    if ctype in (500, 501):
        return "[文件] " + (att_ext_field(c, "f_name") or "")
    if ctype == 503:
        return "[文件夹] " + (att_ext_field(c, "f_name") or "")
    if ctype == 300:
        return "[链接] " + (att_ext_field(c, "b_tl") or "")
    if ctype == 1200:
        return "[视频] " + (att_ext_field(c, "title") or "")
    if ctype == 1201:
        return "[短视频]"
    if ctype == 1202:
        return "[视频通话] " + (att_ext_field(c, "title") or "")
    if ctype == 1400:
        return "[音频]"
    if ctype == 1500:
        return "[日程]"
    if ctype == 1600:
        return "[投票]"
    if ctype == 901:
        return "[表情]"
    if ctype == 1101:
        return "[名片]"
    if ctype == 3100:
        return "[小程序] " + (att_ext_field(c, "desc") or "")
    if ctype in (2900, 2950):
        v = att_ext_field(c, "interactiveCardLastMessage")
        if v:
            return "[卡片] " + v
        for k in ("title", "text", "content"):
            if isinstance(c.get(k), str) and c.get(k):
                return "[卡片] " + c[k]
        return "[互动卡片]"
    if isinstance(c.get("text"), str) and c["text"]:
        return c["text"]
    return "[" + TYPE_NAME.get(ctype, f"类型{ctype}") + "]"

def extract_messages(db_path, cur_uid):
    """提取所有消息，返回结构化列表"""
    import datetime
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    cur = con.cursor()

    # 用户表
    users = {}
    for r in cur.execute("SELECT uid,nick,realName,alias FROM tbuser_profile_v2"):
        name = r["realName"] or r["nick"] or r["alias"] or str(r["uid"])
        users[r["uid"]] = {"name": name, "nick": r["nick"], "real": r["realName"]}

    def uname(uid):
        u = users.get(uid)
        return u["name"] if u else str(uid)

    # 会话表
    convs = {}
    for r in cur.execute("SELECT cid,type,title,memberCount FROM tbconversation"):
        convs[r["cid"]] = {"type": r["type"], "title": r["title"] or "", "memberCount": r["memberCount"]}

    def parse_cid_single(cid):
        parts = cid.split(":")
        if len(parts) == 2:
            try:
                a, b = int(parts[0]), int(parts[1])
                return b if a == cur_uid else a
            except:
                return None
        return None

    def conv_title(cid):
        c = convs.get(cid)
        if not c:
            return cid
        if c["type"] == 1:
            other = parse_cid_single(cid)
            if other is not None:
                return uname(other)
        return c["title"] or cid

    # 遍历消息表
    cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'tbmsg%'")
    tabs = [r[0] for r in cur.fetchall()]
    rows = []
    for t in tabs:
        for m in cur.execute(f"SELECT mid,cid,senderId,contentType,content,createdAt,recallStatus FROM [{t}]"):
            ts = m["createdAt"] or 0
            if ts > 10**11:
                dt = datetime.datetime.fromtimestamp(ts / 1000)
            elif ts > 0:
                dt = datetime.datetime.fromtimestamp(ts)
            else:
                dt = None
            txt = content_text(m["contentType"], m["content"])
            rows.append({
                "mid": m["mid"], "cid": m["cid"], "conv": conv_title(m["cid"]),
                "convType": convs.get(m["cid"], {}).get("type", 0),
                "sender": uname(m["senderId"]), "is_me": m["senderId"] == cur_uid,
                "ctype": m["contentType"], "ctype_name": TYPE_NAME.get(m["contentType"], str(m["contentType"])),
                "text": txt, "recall": bool(m["recallStatus"]),
                "ts": ts, "dt": dt.strftime("%Y-%m-%d %H:%M:%S") if dt else "",
                "date": dt.strftime("%Y-%m-%d") if dt else "",
                "year": dt.year if dt else 0, "month": dt.strftime("%Y-%m") if dt else ""
            })
    con.close()
    rows.sort(key=lambda x: x["ts"])
    return rows

# ============================================================
# 主流程
# ============================================================
def main():
    parser = argparse.ArgumentParser(description="钉钉聊天记录数据库解密工具")
    parser.add_argument("--base", help="钉钉用户目录路径 (默认自动查找)")
    parser.add_argument("--uid", help="数字 uid (默认从日志搜索)")
    parser.add_argument("--salt", help="salt 值 (默认从 user_config 读取)")
    parser.add_argument("--out", help="输出目录", default="./output")
    args = parser.parse_args()

    # Step 1: 定位目录
    base = args.base or find_dingtalk_dir()
    print(f"[1] 钉钉目录: {base}")

    db_path = os.path.join(base, "DBFiles", "dingtalk.db")
    wal_path = os.path.join(base, "DBFiles", "dingtalk.db-wal")

    # Step 2: 获取 uid
    uid = args.uid or find_uid(base)
    if not uid:
        print("[ERROR] 无法获取 uid，请用 --uid 手动指定")
        sys.exit(1)
    print(f"[2] UID: {uid}")

    # Step 3: 获取 salt
    salt = args.salt or get_salt(base)
    if not salt:
        print("[ERROR] 无法获取 salt，请用 --salt 手动指定")
        sys.exit(1)
    print(f"[3] Salt: {salt}")

    # Step 4: 派生密钥
    key = derive_key(uid, salt)
    print(f"[4] AES Key: {key.decode()}")

    # 验证
    if verify_key(key, db_path):
        print("[4] 密钥验证通过!")
    else:
        print("[ERROR] 密钥验证失败!")
        sys.exit(1)

    # Step 5: 解密 + 合并 WAL
    os.makedirs(args.out, exist_ok=True)
    out_db = os.path.join(args.out, "dingtalk_decrypted.db")
    ok = decrypt_and_merge(db_path, wal_path, key, out_db)
    print(f"[5] 解密{'成功' if ok else '可能有问题'}: {out_db}")

    if not ok:
        print("[WARN] integrity_check 未通过，但数据可能仍可部分读取")

    # Step 6: 提取消息
    rows = extract_messages(out_db, int(uid))
    print(f"[6] 提取消息: {len(rows)} 条")

    # 导出
    with open(os.path.join(args.out, "messages_all.json"), "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=1)

    # 统计
    by_year = Counter(r["year"] for r in rows)
    print(f"\n=== 按年统计 ===")
    for y in sorted(by_year):
        print(f"  {y}: {by_year[y]} 条")

    print(f"\n输出目录: {args.out}")
    print(f"解密数据库: {out_db}")
    print(f"消息JSON: {os.path.join(args.out, 'messages_all.json')}")

if __name__ == "__main__":
    main()
