"""钉钉图片快照 + OCR 文本留存（解决富文本内嵌图易失问题）。

背景：钉钉 v3 的「富文本」消息（ctype 3100/1200 等）里内嵌的图片只有
``authMediaId`` / ``@xxx`` 短 id，附件 ``blurredPath/filepath`` 全空，也不写进
``im_image_info``。图片本体落在钉钉 ``resource_cache/<2位>/<md5>.webp``，但钉钉
客户端清理很激进（实测数分钟内即被删除），导致「解密完成后再慢慢 OCR」经常
扑空。

方案：在钉钉解密刷新成功后**立刻**扫描 resource_cache，把带文字的长图（名单、
表格等）复制一份到项目自己的快照目录（永久保留），OCR 出文本，按「缓存文件名
md5 + 图片尺寸 + 写入时间 + 识别文本」记进 ``dt_media_ocr`` 表。后续解析/富化
阶段即使钉钉缓存已被删除，也能凭图片尺寸或 OCR 文本特征命中快照。

本模块只做「抓快照 + 存索引」，名单匹配逻辑见 :mod:`localdigest.media.name_list`。

所有 IO 失败都吞掉并记录日志，绝不影响解密主流程。
"""
from __future__ import annotations

import hashlib
import os
import shutil
from pathlib import Path

# 只处理「可能有文字」的图：宽 >= 200。
# 竖长图（高/宽 >= 1.8）直接留存；非竖长图（如 231x288 的名单截图）也纳入，
# 但要求 OCR 文本「像名单」才留存（见 capture_from_cache），避免无关方图入库。
_MIN_W = 200
_MIN_RATIO = 1.8
_SHORT_MIN_RATIO = 1.15  # 非竖长图最低宽高比（名单截图实测 231x288 ≈ 1.25）
# 只抓最近 N 天写入的缓存图，避免每次扫描 398 张老图全量 OCR
_DEFAULT_MAX_AGE_DAYS = 7
# 单张 OCR 文本上限（防止超大表刷屏）
_MAX_TEXT = 6000


def snapshot_dir(data_dir: str | Path | None = None) -> Path:
    """快照图片存放目录（项目数据目录内，钉钉清理不到）。"""
    from localdigest.config import current_data_dir
    root = Path(data_dir) if data_dir else current_data_dir()
    p = root / "dt_media_snapshots"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _cache_root(base_dir: str | Path) -> Path | None:
    root = Path(base_dir) / "resource_cache"
    return root if root.is_dir() else None


def _content_md5(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _image_size(path: Path) -> tuple[int, int] | None:
    try:
        from PIL import Image
        with Image.open(path) as im:
            return im.size
    except Exception:  # noqa: BLE001
        return None


def _ocr_text(path: Path) -> str:
    from localdigest.media.ocr import image_to_text
    return (image_to_text(path) or "").strip()[:_MAX_TEXT]


def _ensure_table(conn) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS dt_media_ocr ("
        "file_md5 TEXT PRIMARY KEY, "
        "snapshot_path TEXT NOT NULL, "
        "width INTEGER, height INTEGER, "
        "cache_mtime REAL, ocr_text TEXT DEFAULT '', "
        "saved_at TEXT DEFAULT (datetime('now')))")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_dt_media_size "
        "ON dt_media_ocr(width, height)")
    conn.commit()


def capture_from_cache(base_dir: str | Path, *, data_dir: str | Path | None = None,
                       max_age_days: int = _DEFAULT_MAX_AGE_DAYS,
                       on_log=None) -> dict:
    """扫描钉钉缓存里的长图，OCR + 落盘快照 + 写索引。

    返回 ``{"captured": n, "skipped": n, "errors": n}``。任何异常都不外抛。
    """
    emit = on_log or (lambda _m: None)
    out = {"captured": 0, "skipped": 0, "errors": 0}
    try:
        root = _cache_root(base_dir)
        if root is None:
            emit("钉钉图片快照：resource_cache 不存在，跳过")
            return out
        from localdigest.config import config
        db_path = Path(config.data_dir) / "digest.sqlite3"
        import sqlite3
        conn = sqlite3.connect(db_path)
        try:
            _ensure_table(conn)
            snap = snapshot_dir(data_dir)
            import time as _time
            cutoff = _time.time() - max(1, max_age_days) * 86400
            files = [f for f in root.rglob("*") if f.is_file()]
            emit(f"钉钉图片快照：扫描 {len(files)} 个缓存文件（近 {max_age_days} 天）")
            for f in files:
                try:
                    if f.stat().st_mtime < cutoff:
                        out["skipped"] += 1
                        continue
                    size = _image_size(f)
                    if not size:
                        out["skipped"] += 1
                        continue
                    w, h = size
                    ratio = h / max(1, w)
                    is_tall = ratio >= _MIN_RATIO
                    # 竖长图照旧；非竖长图需过最低宽高比门槛
                    if w < _MIN_W or ratio < _SHORT_MIN_RATIO:
                        out["skipped"] += 1
                        continue
                    md5 = f.stem  # 缓存文件名即 md5
                    if conn.execute(
                            "SELECT 1 FROM dt_media_ocr WHERE file_md5=?", (md5,)).fetchone():
                        out["skipped"] += 1
                        continue
                    text = _ocr_text(f)
                    if not text:
                        out["skipped"] += 1
                        continue
                    # 非竖长图容易被无关截图/表情误纳，要求 OCR 文本像名单才留存。
                    if not is_tall:
                        from localdigest.media.name_list import looks_like_name_list
                        if not looks_like_name_list(text):
                            out["skipped"] += 1
                            continue
                    dst_name = f"{md5}{f.suffix.lower()}"
                    dst = snap / dst_name
                    if not dst.exists():
                        shutil.copy2(f, dst)
                    conn.execute(
                        "INSERT OR REPLACE INTO dt_media_ocr"
                        "(file_md5, snapshot_path, width, height, cache_mtime, ocr_text) "
                        "VALUES (?,?,?,?,?,?)",
                        (md5, str(dst), w, h, f.stat().st_mtime, text))
                    conn.commit()
                    out["captured"] += 1
                    emit(f"钉钉图片快照：留存 {w}x{h} → {dst_name}（OCR {len(text)} 字）")
                except Exception as e:  # noqa: BLE001
                    out["errors"] += 1
                    emit(f"钉钉图片快照：单图失败 {f.name}（{type(e).__name__}: {e}）")
        finally:
            conn.close()
    except Exception as e:  # noqa: BLE001
        out["errors"] += 1
        emit(f"钉钉图片快照：整体失败（{type(e).__name__}: {e}）")
    return out


def find_by_size(width: int, height: int, *, tolerance: int = 4) -> list[dict]:
    """按图片尺寸找快照（宽高各允许 ±tolerance 像素，兼容钉钉压缩差异）。"""
    if not width or not height:
        return []
    try:
        from localdigest.config import config
        import sqlite3
        conn = sqlite3.connect(Path(config.data_dir) / "digest.sqlite3")
        conn.row_factory = sqlite3.Row
        try:
            _ensure_table(conn)
            rows = conn.execute(
                "SELECT * FROM dt_media_ocr WHERE "
                "ABS(width-?)<=? AND ABS(height-?)<=? "
                "ORDER BY saved_at DESC LIMIT 12",
                (width, tolerance, height, tolerance)).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()
    except Exception:  # noqa: BLE001
        return []


def find_in_cache_by_size(width: int, height: int, *, tolerance: int = 4) -> dict | None:
    """快照未命中时，按尺寸直接去钉钉 resource_cache 找同尺寸图即时 OCR。

    用于「消息已在缓存里、但解密后还没来得及跑快照捕获」的场景：不落盘快照，
    只返回 {"ocr_text": ...} 供富化器临时使用。任何异常返回 None。
    """
    if not width or not height:
        return None
    try:
        from localdigest import accounts
        src, _key, _dst = accounts.dingtalk_paths()
        if not src:
            return None
        root = _cache_root(Path(src).parent.parent)
        if root is None:
            return None
        for f in root.rglob("*"):
            if not f.is_file():
                continue
            size = _image_size(f)
            if size and abs(size[0] - width) <= tolerance and abs(size[1] - height) <= tolerance:
                text = _ocr_text(f)
                if text:
                    return {"ocr_text": text, "snapshot_path": str(f),
                            "width": size[0], "height": size[1]}
        return None
    except Exception:  # noqa: BLE001
        return None


def find_name_list(candidates: list[dict]) -> dict | None:
    """从候选中挑出最像「名单」的一张（OCR 文本含姓名/班级特征且行数适中）。"""
    best, best_score = None, -1
    for c in candidates or []:
        text = c.get("ocr_text") or ""
        if not text:
            continue
        score = 0
        if "姓名" in text or "名字" in text:
            score += 5
        if "班级" in text or "班" in text:
            score += 3
        # 竖长 + 多行（名单通常 10 行以上）
        if text.count("\n") >= 8:
            score += 3
        if c.get("height", 0) >= 500:
            score += 1
        if score > best_score:
            best, best_score = c, score
    return best if best_score >= 5 else None


__all__ = ["capture_from_cache", "find_by_size", "find_in_cache_by_size",
           "find_name_list", "snapshot_dir"]
