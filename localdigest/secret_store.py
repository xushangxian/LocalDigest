"""云端 API Key 的本机凭据存储（Windows DPAPI）。

保守迁移：首次读取旧 settings.json 里的明文时只写入 DPAPI，不清空原值，
这样回退到旧版本 exe 仍能用原有配置。非 Windows / crypt32 不可用一律降级，
保证功能不丢。
"""
from __future__ import annotations

from pathlib import Path

from localdigest.config import config

MASKED = "••••••••"   # QML 回填占位符；saveLlm 见到它不写盘


def _path() -> Path:
    return Path(config.data_dir) / "secrets" / "openai_api_key.dpapi"


def _cache():
    from localdigest.core.adapters.memory_reader import DPAPICache
    return DPAPICache(str(_path()))


def load_api_key() -> str:
    """读取顺序：DPAPI → 旧 settings.json 明文（首次迁移）→ .env → 空。"""
    try:
        blob = _cache().load()
        if blob:
            return blob.decode("utf-8")
    except Exception:  # noqa: BLE001 —— 非 Windows / DPAPI 不可用
        pass

    from localdigest.settings_store import load_settings
    legacy = (load_settings().get("llm") or {}).get("openai_api_key") or ""
    if legacy:
        try:
            save_api_key(legacy)   # 只写 DPAPI，保留明文供旧版回退
        except Exception:  # noqa: BLE001
            pass
        return legacy
    return config.llm_openai_api_key or ""


def save_api_key(key: str) -> None:
    if not key or key == MASKED:
        return
    try:
        _cache().store(key.encode("utf-8"))
    except Exception as e:  # noqa: BLE001
        from localdigest import runlog
        runlog.warn(f"DPAPI 不可用，API Key 暂回退明文保存：{type(e).__name__}")
        _save_legacy(key)


def clear_api_key() -> None:
    try:
        _path().unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        pass


def _save_legacy(key: str) -> None:
    from localdigest.settings_store import update_settings
    try:
        update_settings({"llm": {"openai_api_key": key}})
    except Exception:  # noqa: BLE001
        pass
