"""图片 OCR（本地 RapidOCR，懒加载单例）。

阶段 0 探针确认：媒体字节不在 protobuf，而在磁盘 ``Pic/*/Ori/<md5>.<ext>``，
由 media_locator 定位后把**文件路径**传进来（不是字节）。

选型说明（迭代 13 用户决策）：
- 原计划 PaddleOCR 因 paddlepaddle 单 wheel ~100MB、打包 +300MB 被否；
- 改用 RapidOCR（PPOCR 模型的 ONNXRuntime 移植），精度基本持平，
  打包仅 +45MB、常驻内存 100~200MB，符合"本地优先 + 轻量"诉求。

- 重依赖 rapidocr_onnxruntime 只在使用时导入并初始化一次；
- 初始化/识别失败一律抛给上层 enrich 统一降级，这里不吞异常；
- 可被测试 monkeypatch ``_get_engine`` 注入 fake。
"""
from __future__ import annotations

from pathlib import Path

_engine = None
_init_failed = False


def _get_engine():
    """懒加载 RapidOCR 单例。首次调用才 import + 初始化，避免拖慢启动。"""
    global _engine, _init_failed
    if _engine is not None:
        return _engine
    if _init_failed:
        raise RuntimeError("RapidOCR 初始化此前已失败，本进程不再重试")
    try:
        from rapidocr_onnxruntime import RapidOCR  # noqa: PLC0415
        _engine = RapidOCR()
    except Exception as e:  # noqa: BLE001
        _init_failed = True
        raise RuntimeError(f"RapidOCR 初始化失败：{type(e).__name__}: {e}") from e
    return _engine


def image_to_text(path: str | Path) -> str:
    """把本地图片识别成文本。失败抛异常（由 enrich 降级）。

    RapidOCR 返回 ``(result, elapse)``，result 为 ``[[box, text, score], ...]``
    或 None。兼容旧接口返回纯 list 的情形。
    """
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(path)
    engine = _get_engine()
    raw = engine(str(path))
    # RapidOCR 返回二元组 (result, elapse)
    result = raw[0] if isinstance(raw, tuple) else raw
    if not result:
        return ""
    lines: list[str] = []
    for item in result:
        try:
            text = item[1]
        except (IndexError, TypeError):
            continue
        if text:
            lines.append(str(text))
    return "\n".join(lines).strip()


def available() -> bool:
    """依赖是否可用（不触发实际识别，仅尝试导入）。供设置页显示状态。"""
    try:
        import importlib.util
        return importlib.util.find_spec("rapidocr_onnxruntime") is not None
    except Exception:  # noqa: BLE001
        return False


def reset_for_test() -> None:
    """仅测试用：清空单例缓存。"""
    global _engine, _init_failed
    _engine = None
    _init_failed = False
