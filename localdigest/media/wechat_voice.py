"""微信 4.x 语音本体读取（media_N.plain 的 VoiceInfo BLOB）。

实测（2026-11-21，本机真实数据）：
- 语音消息正文（message 库 local_type=34）只是 zstd 压缩的 XML 元数据，
  音频本体**不落在 msg/ 目录**，而在 ``db_storage/message/media_N.db`` 的
  ``VoiceInfo.voice_data`` BLOB 里（SQLCipher 加密库，需先解密为 .plain）。
- ``voice_data = 0x02 + "#!SILK_V3" + SILK 帧`` —— 与 QQ 语音同样的 SILK_V3，
  只是多了微信私有前置字节。项目现有 :mod:`localdigest.media.asr` 已能吃。
- 关联：消息表 ``server_id`` → ``VoiceInfo.svr_id``。

本模块只做「按 svr_id 取 SILK 字节」这一件事，纯 IO、按需加载、进程内缓存；
不导入 ASR/OCR 等重依赖。找不到返回 None，由富化层降级。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

# svr_id -> SILK 字节。按明文目录分别缓存（切账号/刷新后可能变）。
_index_cache: dict[str, dict[int, bytes]] = {}


def _plain_files(plain_dir: str | Path) -> list[Path]:
    p = Path(plain_dir)
    if p.is_dir():
        return sorted(p.glob("media_*.plain"))
    return [p] if p.is_file() and p.name.startswith("media_") else []


def build_voice_index(plain_dir: str | Path) -> dict[int, bytes]:
    """从所有 media_N.plain 建 svr_id -> voice_data 索引（幂等，带缓存）。"""
    key = str(Path(plain_dir))
    cached = _index_cache.get(key)
    if cached is not None:
        return cached
    index: dict[int, bytes] = {}
    for f in _plain_files(plain_dir):
        try:
            conn = sqlite3.connect(str(f))
        except sqlite3.Error:
            continue
        try:
            for svr_id, data in conn.execute(
                    "SELECT svr_id, voice_data FROM VoiceInfo "
                    "WHERE svr_id IS NOT NULL AND voice_data IS NOT NULL"):
                if data:
                    index[int(svr_id)] = bytes(data)
        except sqlite3.Error:
            pass
        finally:
            conn.close()
    _index_cache[key] = index
    return index


def get_voice_data(svr_id: int | str, plain_dir: str | Path) -> bytes | None:
    """按消息 server_id 取语音 SILK 字节；找不到返回 None。"""
    if not svr_id:
        return None
    try:
        sid = int(svr_id)
    except (TypeError, ValueError):
        return None
    return build_voice_index(plain_dir).get(sid)


def invalidate_cache(plain_dir: str | Path | None = None) -> None:
    """快照刷新后清索引，下次读取重建（避免用到旧语音）。"""
    if plain_dir is None:
        _index_cache.clear()
    else:
        _index_cache.pop(str(Path(plain_dir)), None)


def voice_count(plain_dir: str | Path) -> int:
    """可用语音条数，供设置页/日志显示依赖状态。"""
    return len(build_voice_index(plain_dir))
