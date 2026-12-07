"""微信 4.x 聊天图片解密与定位（按需单张、零常驻）。

为什么需要这个模块
------------------
微信 4.x 把聊天图片以**加密 .dat** 落盘（V0/V1/V2 三代），消息库里只有 md5
线索（藏在 ``packed_info_data`` protobuf 的 32hex），没有图片字节。早期探针
（PROBE_REPORT.md §7.3）只查看了 ``message_content``，误判为「拿不到 md5」——
实际上换一列读就能拿到文件名。

内存红线（用户明确要求「尽量少占用内存」）
------------------------------------------
- 只解密当前这条消息要用的那**一张**图，绝不批量解密 / 预抓（与钉钉预抓默认关同一原则）；
- AES 对象、派生密钥、明文字节都是局部变量，函数返回即释放，无任何常驻缓存；
- 不新增常驻线程 / 单例；OCR 直接复用 :mod:`localdigest.media.ocr` 的懒加载引擎，
  不额外加载第二套模型；
- 内存峰值 = 单张图片大小（通常 < 2MB），解密算法本身只依赖轻量 ``pycryptodome``。

依据：SIWX 媒体解密技术原理（2026-09，实测微信 4.1.13.63），
V2 格式与 MMKV 密钥派生算法已在该文 40/40 + 15/15 样本验证。
本模块只做「离线派生 + 按 magic 校验」，不扫描微信进程内存。

合规：全部本地处理，图片字节不出本机、不上传。
"""
from __future__ import annotations

import hashlib
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path

# 32 位十六进制（md5 文件名）
_HEX32_RE = re.compile(r"[0-9a-fA-F]{32}")
# kvcomm 文件名里的 code：key_123456789_xxx.statistic
_CODE_RE = re.compile(r"key_(\d+)_")

# 已知图像魔数（V0 自动检测 + 解密结果校验共用）
_IMAGE_SIGS = (
    b"\xff\xd8\xff",       # JPEG
    b"\x89PNG\r\n\x1a\n",  # PNG
    b"GIF8",               # GIF
    b"RIFF",               # WebP（需再校验偏移 8 的 WEBP）
    b"wxgf",               # 微信自研动图（RapidOCR 读不了，仅用于 key 校验）
)
_V1_MAGIC = b"\x07\x08V1\x08\x07"
_V2_MAGIC = b"\x07\x08V2\x08\x07"
_V1_FIXED_KEY = b"cfcd208495d565ef"  # 来自原项目记录，V1 样本少，仅作候选


def clean_wxid(wxid: str) -> str:
    """去掉微信账号后缀：``wxid_demo_b_1234`` → ``wxid_demo``。

    密钥派生必须用清洗后的 wxid，否则算出的 key 不对。
    """
    parts = (wxid or "").strip().split("_")
    if parts and parts[0] == "wxid" and len(parts) >= 3:
        return "_".join(parts[:2])
    return wxid or ""


def _kvcomm_dirs() -> list[Path]:
    """MMKV 统计文件所在目录（code 藏在文件名里）。"""
    out: list[Path] = []
    appdata = os.environ.get("APPDATA") or ""
    if appdata:
        base = Path(appdata) / "Tencent"
        for rel in ("xwechat/net/kvcomm", "xwechat/ilink/kvcomm",
                    "WeChat/kvcomm"):
            d = base / Path(rel)
            if d.is_dir():
                out.append(d)
    return out


def find_kvcomm_codes(extra_dirs: list[Path] | None = None) -> list[int]:
    """从文件名提取所有账号 code（去重、稳定排序）。

    只列一层目录、只读文件名，开销可忽略。找不到返回空列表——此时 V2 图片
    无法解密，enrich 会降级为占位文本，不影响主链路。
    """
    codes: set[int] = set()
    for d in _kvcomm_dirs() + list(extra_dirs or []):
        try:
            for p in d.iterdir():
                if not p.is_file():
                    continue
                m = _CODE_RE.search(p.name)
                if m:
                    codes.add(int(m.group(1)))
        except OSError:
            continue
    return sorted(codes)


def derive_media_keys(code: int, wxid: str) -> tuple[bytes, int]:
    """离线派生账号级媒体密钥（MMKV code + wxid）。

    - AES key = MD5(f"{code}{wxid}").hexdigest()[:16] 的 **ASCII 字节**（16 字节，
      不是 hex 解码后的 8 字节）；
    - XOR key = code & 0xFF。

    返回 ``(aes_key16, xor_byte)``。
    """
    aes_key = hashlib.md5(f"{code}{clean_wxid(wxid)}".encode("utf-8")).hexdigest()[:16].encode("ascii")
    return aes_key, code & 0xFF


def _key_candidates(codes: list[int], wxid: str) -> list[tuple[bytes, int]]:
    """主形态 + 少量兼容变体，避免微信版本差异导致全盘失效。"""
    out: list[tuple[bytes, int]] = []
    seen: set[bytes] = set()
    clean = clean_wxid(wxid)
    for code in codes:
        for seed in (f"{code}{clean}", f"{clean}{code}",
                     f"{code}_{clean}", f"{clean}_{code}"):
            key = hashlib.md5(seed.encode("utf-8")).hexdigest()[:16].encode("ascii")
            if key not in seen:
                seen.add(key)
                out.append((key, code & 0xFF))
    if _V1_FIXED_KEY not in seen:
        out.append((_V1_FIXED_KEY, 0))
    return out


def _looks_like_image(data: bytes) -> bool:
    """解密结果是否为已知图像格式（防止错误 key 蒙混过关）。"""
    if len(data) < 8:
        return False
    if data[:3] == b"\xff\xd8\xff":
        return True
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return True
    if data[:4] == b"GIF8":
        return True
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return True
    if data[:4] == b"wxgf":
        return True
    return False


def _detect_v0_xor(data: bytes) -> int | None:
    """V0：整文件单字节 XOR，用图像魔数反推 key。"""
    if not data:
        return None
    for sig in _IMAGE_SIGS:
        key = data[0] ^ sig[0]
        if not 0 <= key <= 255:
            continue
        head = bytes(b ^ key for b in data[:len(sig)])
        if head == sig:
            # WebP 再校验偏移 8 的 WEBP 标记，降低误判
            if sig == b"RIFF" and len(data) >= 12:
                if bytes(b ^ key for b in data[8:12]) != b"WEBP":
                    continue
            return key
    return None


def _decrypt_v2(data: bytes, aes_key: bytes, xor_key: int,
                probe_only: bool = False) -> bytes | None:
    """V2：AES-128-ECB 头部 + 单字节 XOR 尾部。

    ``probe_only=True`` 时只解首 16 字节（够校验图像魔数），避免为错误 key
    反复解密整张图——多候选 key 场景下的内存/CPU 优化。
    """
    try:
        import struct
        aes_size, xor_size = struct.unpack_from("<II", data, 6)
    except Exception:  # noqa: BLE001
        return None
    # 总长校验：15 + aes_size + 16 + xor_size（实测 3/3 精确成立）
    if aes_size <= 0 or xor_size < 0:
        return None
    if len(data) != 15 + aes_size + 16 + xor_size:
        return None
    if aes_size % 16:
        return None
    try:
        from Crypto.Cipher import AES
        cipher = AES.new(aes_key, AES.MODE_ECB)
        if probe_only:
            return cipher.decrypt(data[15:31])
        head = cipher.decrypt(data[15:15 + aes_size])
    except Exception:  # noqa: BLE001
        return None
    tail = bytes(b ^ xor_key for b in data[15 + aes_size + 16:])
    return head + tail


def decrypt_dat(data: bytes, keys: list[tuple[bytes, int]]) -> tuple[bytes | None, str]:
    """解密一个 .dat，返回 ``(图片字节, 版本标签)``；失败 ``(None, 原因)``。

    - V0：无签名，用魔数反推单字节 XOR key（不需要账号密钥）；
    - V1/V2：逐个试候选 key，只先解首 16 字节做 magic 校验，命中再全解，
      避免为每个 key 解密整张图（内存/CPU 都省）。
    """
    if not data:
        return None, "empty"
    if data[:6] == _V2_MAGIC or data[:6] == _V1_MAGIC:
        ver = "v2" if data[:6] == _V2_MAGIC else "v1"
        for aes_key, xor_key in keys:
            probe = _decrypt_v2(data, aes_key, xor_key, probe_only=True)
            if not probe or not _looks_like_image(probe):
                continue
            out = _decrypt_v2(data, aes_key, xor_key)
            if out and _looks_like_image(out):
                return out, ver
        return None, f"{ver}_key_mismatch"
    key = _detect_v0_xor(data)
    if key is None:
        return None, "unknown_encryption"
    return bytes(b ^ key for b in data), "v0"


def extract_md5_candidates(rows: list[bytes | str]) -> list[str]:
    """从行字段里提取 md5 文件名候选（32hex）。

    ``packed_info_data`` protobuf 内嵌 32hex ASCII（实测与磁盘 .dat 文件名精确对应）；
    ``message_content`` 私有 BLOB 里有时也能捞到。去重、限制数量，避免噪音拖慢定位。
    """
    out: list[str] = []
    seen: set[str] = set()
    for value in rows:
        if not value:
            continue
        if isinstance(value, (bytes, bytearray)):
            text = bytes(value).decode("ascii", "ignore")
        else:
            text = str(value)
        for m in _HEX32_RE.finditer(text):
            token = m.group(0).lower()
            if token not in seen:
                seen.add(token)
                out.append(token)
            if len(out) >= 8:
                return out
    return out


def wechat_account_dirs(explicit: str = "") -> list[Path]:
    """所有微信账号目录（``xwechat_files/<wxid>``）。

    复用 accounts 的探测逻辑（含文档目录、OneDrive、盘符根目录、手动路径），
    只取目录名，不做任何图片扫描。
    """
    from localdigest import accounts
    dirs: list[Path] = []
    seen: set[str] = set()
    if explicit.strip():
        for raw in re.split(r"[;；]", explicit):
            p = Path(raw.strip())
            if not p.is_dir():
                continue
            if (p / "db_storage").is_dir():
                p = p.parent
            if p.name not in seen:
                seen.add(p.name)
                dirs.append(p)
    for root in accounts._wechat_root_dirs():
        try:
            for d in root.iterdir():
                if d.is_dir() and d.name not in ("all_users", "Backup", "Applet"):
                    if d.name not in seen:
                        seen.add(d.name)
                        dirs.append(d)
        except OSError:
            continue
    return dirs


def _chat_hash(peer: str) -> str:
    """会话目录名 = md5(会话 username)（不带 wx: 前缀）。"""
    uname = (peer or "").removeprefix("wx:")
    return hashlib.md5(uname.encode("utf-8")).hexdigest()


def locate_and_decrypt(md5s: list[str], peer: str, msg_id: int,
                       account_dirs: list[Path],
                       codes: list[int] | None = None,
                       on_log=None) -> tuple[bytes | None, str, str]:
    """按 md5 找到图片并解密，返回 ``(字节, 版本, 来源路径)``。

    查找顺序（与 SIWX §7.5 一致）：
    1. ``msg/attach/<会话hash>/<年月>/Img/<md5>[_h|_t].dat``（高清 _h 优先）
    2. ``cache/<月>/Message/<会话hash>/Bubble/<md5>*.dat``
    3. ``cache/<月>/Message/<会话hash>/Thumb/<local_id>_*.jpg``（明文，无需解密）

    全程只 glob 单个会话目录，不递归全盘；任一命中即停止。
    """
    emit = on_log or (lambda _m: None)
    if not md5s:
        return None, "", "no_md5"
    chat = _chat_hash(peer)
    for account in account_dirs:
        wxid = account.name
        keys = _key_candidates(codes if codes is not None else find_kvcomm_codes(), wxid)
        # 1) attach 直查（会话 hash 固定，只一层年月目录）
        attach = account / "msg" / "attach" / chat
        for md5 in md5s:
            for suffix in ("_h.dat", ".dat", "_t.dat"):
                try:
                    hits = sorted(attach.glob(f"*/Img/{md5}{suffix}"))
                except OSError:
                    continue
                for p in hits:
                    try:
                        raw = p.read_bytes()
                    except OSError:
                        continue
                    if raw[:4] in (b"\xff\xd8\xff\xd8", b"\x89PNG") or _looks_like_image(raw[:16]):
                        return raw, "plain", str(p)  # 少数版本直接存明文
                    out, ver = decrypt_dat(raw, keys)
                    if out:
                        emit(f"微信图片解密成功：{p.name}（{ver}，{len(out)}B）")
                        return out, ver, str(p)
        # 2) Bubble 缓存（文件名可能带 bubble/md5 前缀）
        bubble_root = account / "cache"
        try:
            months = sorted((p for p in bubble_root.iterdir() if p.is_dir()), reverse=True)
        except OSError:
            months = []
        for month in months:
            bdir = month / "Message" / chat / "Bubble"
            if not bdir.is_dir():
                continue
            for md5 in md5s:
                try:
                    hits = sorted(bdir.glob(f"{md5}*.dat"))
                except OSError:
                    continue
                for p in hits:
                    try:
                        raw = p.read_bytes()
                    except OSError:
                        continue
                    out, ver = decrypt_dat(raw, keys)
                    if out:
                        emit(f"微信图片解密成功（Bubble）：{p.name}（{ver}）")
                        return out, ver, str(p)
            # 3) Thumb：明文 JPEG，文件名 <local_id>_*.jpg
            if msg_id:
                tdir = month / "Message" / chat / "Thumb"
                try:
                    hits = sorted(tdir.glob(f"{msg_id}_*.jpg"))
                except OSError:
                    hits = []
                for p in hits:
                    try:
                        raw = p.read_bytes()
                    except OSError:
                        continue
                    if _looks_like_image(raw):
                        return raw, "plain_thumb", str(p)
    return None, "", "not_found"


def image_bytes_to_text(data: bytes, on_log=None) -> str:
    """把解密后的图片字节送已有 OCR，返回识别文本。

    临时文件用完即删（不落明文到项目目录）；OCR 引擎是懒加载单例，不重复初始化。
    """
    from localdigest.media import ocr as _ocr
    suffix = ".png" if data[:8] == b"\x89PNG\r\n\x1a\n" else ".jpg"
    path = ""
    try:
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as fh:
            fh.write(data)
            path = fh.name
        return _ocr.image_to_text(path)
    finally:
        if path:
            try:
                os.unlink(path)
            except OSError:
                pass
