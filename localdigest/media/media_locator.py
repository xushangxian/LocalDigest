"""按 md5 定位 QQ 磁盘媒体缓存（阶段 0 探针确认的读取方式）。

探针结论（见 PROBE_REPORT.md）：
  消息 raw 不含媒体字节，只有 16 字节 md5（Message.media_md5）。真实文件在
  ``Documents/Tencent Files/<QQ号>/nt_qq/nt_data/Pic/<年月>/Ori/<小写md5>.<ext>``
  和 ``.../File/`` 下。用样例 5 个图片 md5 交叉比对，命中率 5/5。

本模块只读磁盘、不联网、不依赖 OCR/whisper 等重依赖。找不到返回 None，
由上层决定降级。支持多账号（逐个账号目录查找）。

迭代 13 补充：QQ 语音缓存在 ``nt_data/Ptt/<年月>/Ori/<小写md5>.amr``
（扩展名是 amr，内容实为 SILK_V3），已由真实样本 15:16 那条验证。
"""
from __future__ import annotations

import os
from pathlib import Path

# 图片原图优先，其次缩略图；附件在 File 缓存下
_PIC_SUBDIRS = ("Ori", "Thumb", "OriTemp", "ThumbTemp")
_IMG_EXTS = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".avif")
_AUDIO_EXTS = (".amr", ".silk", ".wav", ".mp3", ".m4a")


def qq_data_roots() -> list[Path]:
    """列出所有 QQ 账号的 nt_data 目录（探测 Documents/Tencent Files）。"""
    base = Path(os.path.expanduser("~")) / "Documents" / "Tencent Files"
    if not base.is_dir():
        return []
    out: list[Path] = []
    try:
        for account in base.iterdir():
            nt_data = account / "nt_qq" / "nt_data"
            if nt_data.is_dir():
                out.append(nt_data)
    except OSError:
        pass
    return out


def _find_by_md5(md5: str, roots: list[Path], base: str,
                 subdirs: tuple[str, ...],
                 exts: tuple[str, ...] | None = None) -> Path | None:
    """在 roots/<base>/ 下按 md5（小写 hex）查文件；命中即返回第一个。

    磁盘布局：``nt_data/Pic/<年月>/<子目录>/<md5>.<ext>``，
    即 base="Pic"，其下有一层年月目录，再往下才是 Ori/Thumb 等。
    """
    md5 = (md5 or "").strip().lower()
    if not md5:
        return None
    for root in roots:
        cache = root / base
        if not cache.is_dir():
            continue
        for sub in subdirs:
            # 缓存按 <年月>/<子目录>/<md5>.<ext> 布局；也兼容直接 <子目录>/<md5>
            patterns = [f"*/{sub}/{md5}.*", f"{sub}/{md5}.*"]
            if sub in ("OriTemp", "ThumbTemp"):
                patterns += [f"*/{sub}/{md5}", f"{sub}/{md5}"]
            for pattern in patterns:
                try:
                    for p in cache.glob(pattern):
                        if not p.is_file():
                            continue
                        if exts and p.suffix.lower() not in exts:
                            continue
                        # 排除 .tmp 半成品
                        if p.name.endswith(".tmp"):
                            continue
                        return p
                except OSError:
                    continue
    return None


def locate_image(md5: str, roots: list[Path] | None = None) -> Path | None:
    """按 md5 找图片原图（Pic 优先，再查 Emoji 接收表情包）。

    QQ 4.x 把「接收的表情包」存在 ``nt_data/Emoji/emoji-recv/<年月>/Ori/``，
    与 Pic 目录同级。实测这批图片占消息图片的约 15%，且常含文字，OCR 有价值。
    """
    roots = roots if roots is not None else qq_data_roots()
    hit = _find_by_md5(md5, roots, "Pic",
                       ("Ori", "Thumb", "OriTemp", "ThumbTemp"), _IMG_EXTS)
    if hit:
        return hit
    # 表情包：emoji-recv / emoji-export 下的 Ori 原图
    for emoji_base in ("Emoji",):
        for sub_root in ("emoji-recv", "emoji-export", ""):
            base = emoji_base if not sub_root else f"{emoji_base}/{sub_root}"
            hit = _find_by_md5(md5, roots, base,
                               ("Ori", "OriTemp", "Thumb"), _IMG_EXTS)
            if hit:
                return hit
    return None


def locate_file(md5: str, roots: list[Path] | None = None) -> Path | None:
    """按 md5 找附件文件（File 缓存）。也兜底查 Pic 下以 md5 命名的文件。"""
    roots = roots if roots is not None else qq_data_roots()
    hit = _find_by_md5(md5, roots, "File", ("File",))
    if hit:
        return hit
    # File 缓存可能平铺在 nt_data/File/<md5> 或 <年月>/<md5>
    for root in roots:
        fdir = root / "File"
        if not fdir.is_dir():
            continue
        for pattern in (md5, f"{md5}.*", f"*/{md5}", f"*/{md5}.*"):
            try:
                for p in fdir.glob(pattern):
                    if p.is_file() and not p.name.endswith(".tmp"):
                        return p
            except OSError:
                continue
    # 最后兜底：Pic/Ori 下按 md5 找（有些「文件」其实是图片）
    return locate_image(md5, roots)


def locate_audio(md5: str, roots: list[Path] | None = None) -> Path | None:
    """按 md5 找语音缓存（Ptt 目录，扩展名多为 .amr，实为 SILK_V3）。"""
    roots = roots if roots is not None else qq_data_roots()
    hit = _find_by_md5(md5, roots, "Ptt", ("Ori", "OriTemp"), _AUDIO_EXTS)
    if hit:
        return hit
    # 兜底：部分版本语音直接平铺在 Ptt/<年月>/<md5>.amr
    for root in roots:
        ptt = root / "Ptt"
        if not ptt.is_dir():
            continue
        for pattern in (f"{md5}.*", f"*/{md5}.*", f"*/Ori/{md5}.*"):
            try:
                for p in ptt.glob(pattern):
                    if p.is_file() and p.suffix.lower() in _AUDIO_EXTS:
                        return p
            except OSError:
                continue
    return None


def find_media(md5: str, kind: str = "image") -> Path | None:
    """统一入口：按媒体类型定位磁盘文件。"""
    if not md5:
        return None
    if kind == "image":
        return locate_image(md5)
    if kind in ("file", "video"):
        return locate_file(md5)
    if kind == "audio":
        return locate_audio(md5)
    return None


def _file_name_roots() -> list[Path]:
    """QQ FileRecv 下载目录 + 微信 msg/file 缓存目录（按文件名兜底用）。"""
    roots: list[Path] = []
    tf = Path.home() / "Documents" / "Tencent Files"
    if tf.is_dir():
        try:
            for account in tf.iterdir():
                roots.append(account / "nt_qq" / "FileRecv")
                roots.append(account / "FileRecv")
        except OSError:
            pass
    wx = Path.home() / "Documents" / "xwechat_files"
    if wx.is_dir():
        try:
            for account in wx.iterdir():
                roots.append(account / "msg" / "file")
        except OSError:
            pass
    return roots


def find_file_by_name(name: str, roots: list[Path] | None = None) -> Path | None:
    """按原始文件名定位附件（md5 定位失败时的兜底）。

    覆盖两类真实落盘点：
    - QQ 接收的文件：只有点「下载」后才落盘，默认在
      ``Tencent Files/<QQ号>/nt_qq/FileRecv/``（或旧版 ``<QQ号>/FileRecv/``），
      按原始文件名存储，与 nt_data/File 的 md5 布局无关。
    - 微信 4.x 文件：明文存在
      ``xwechat_files/<wxid>/msg/file/<年-月>/<URL编码文件名>``，
      消息（appmsg type=6）里没有可用 md5，只能按名定位。

    同名文件可能命中旧文件（启发式兜底），调用方应把风险写进日志。
    ``roots`` 供测试注入目录。
    """
    name = (name or "").strip()
    if not name:
        return None
    from urllib.parse import quote

    candidates = [name, quote(name)]
    if roots is None:
        roots = _file_name_roots()
    best: tuple[float, Path] | None = None
    for root in roots:
        if not root.is_dir():
            continue
        for cand in candidates:
            # 目录一层年月分片；同名旧文件可能散落多个月份目录 → 取 mtime 最新
            patterns = [f"*/{cand}", cand]
            for pattern in patterns:
                try:
                    for p in root.glob(pattern):
                        if not p.is_file() or p.name.endswith(".tmp"):
                            continue
                        try:
                            mtime = p.stat().st_mtime
                        except OSError:
                            continue
                        if best is None or mtime > best[0]:
                            best = (mtime, p)
                except OSError:
                    continue
    return best[1] if best else None
