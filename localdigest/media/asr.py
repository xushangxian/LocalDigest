"""语音转写（本地 faster-whisper，懒加载单例）。

迭代 13 阶段 0 探针：真实 QQ 语音样本已拿到（15:16，elem_type=4），
磁盘缓存扩展名是 .amr，但真实编码是 **SILK_V3**（魔数 ``\\x02#!SILK_V3``，
前置了一个 0x02 字节）。faster-whisper/ffmpeg 都不直接支持 SILK，
必须先用 silk-python（pysilk）解码成 24kHz PCM，再封成 WAV 才能转写。

流程：SILK -> pysilk.decode -> 24kHz 16bit mono PCM -> wave 内存 WAV -> whisper。

- 重依赖只在使用时导入并初始化一次；
- 任何失败抛给上层 enrich 统一降级为占位文本；
- 测试可 monkeypatch ``_get_model`` / ``_silk_to_wav_bytes``。
"""
from __future__ import annotations

import io
import wave
from pathlib import Path

# faster-whisper 可直接吃的格式；SILK/AMR 需先转码
_SILK_MAGIC = b"#!SILK_V3"
_WAV_EXTS = {".wav"}
_PCM_EXTS = {".silk", ".amr"}
_SUPPLEMENTAL_EXTS = {".mp3", ".m4a", ".flac", ".ogg", ".aac", ".opus"}
_SILK_SAMPLE_RATE = 24000  # pysilk 解码输出 24kHz 16bit mono

_model = None
_init_failed = False


def _get_model(model_size: str = "small"):
    """懒加载 faster-whisper 模型单例（CPU + int8）。"""
    global _model, _init_failed
    if _model is not None:
        return _model
    if _init_failed:
        raise RuntimeError("faster-whisper 初始化此前已失败，本进程不再重试")
    try:
        from faster_whisper import WhisperModel  # noqa: PLC0415
        _model = WhisperModel(model_size, device="cpu", compute_type="int8")
    except Exception as e:  # noqa: BLE001
        _init_failed = True
        raise RuntimeError(f"faster-whisper 初始化失败：{type(e).__name__}: {e}") from e
    return _model


def _is_silk(data: bytes) -> bool:
    """探测 SILK_V3 魔数。QQ 的 .amr 文件头部可能多一个 0x02 字节。"""
    return _SILK_MAGIC in data[:16]


def _silk_payload(data: bytes) -> bytes:
    """剥掉 QQ 前置字节，返回从 ``#!SILK_V3`` 魔数开始的规范 SILK 流。

    pysilk.decode 期望流以魔数开头；QQ 缓存常在前置 1 字节（0x02）。
    """
    idx = data.find(_SILK_MAGIC)
    if idx < 0:
        raise ValueError("不是有效的 SILK_V3 流（缺魔数）")
    return data[idx:]


def _silk_to_wav_bytes(data: bytes) -> bytes:
    """SILK_V3 -> 24kHz 16bit mono WAV 字节（内存完成，不落盘）。"""
    try:
        import pysilk  # noqa: PLC0415
    except ImportError as e:  # noqa: BLE001
        raise RuntimeError("缺少 silk-python，无法解码 SILK 语音") from e
    pcm_buf = io.BytesIO()
    pysilk.decode(io.BytesIO(_silk_payload(data)), pcm_buf, _SILK_SAMPLE_RATE)
    pcm = pcm_buf.getvalue()
    if not pcm:
        raise RuntimeError("SILK 解码结果为空")
    wav_buf = io.BytesIO()
    with wave.open(wav_buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)  # 16bit
        wf.setframerate(_SILK_SAMPLE_RATE)
        wf.writeframes(pcm)
    return wav_buf.getvalue()


def _as_wav_input(path: Path) -> tuple[io.BytesIO | str, bool]:
    """把输入音频规整成 whisper 可读的 WAV 字节流或原路径。

    返回 (输入, 是否内存字节流)。内存流需要保持引用，故返回给调用方。
    """
    ext = path.suffix.lower()
    data = path.read_bytes()
    if _is_silk(data) or ext in _PCM_EXTS:
        if not _is_silk(data):
            raise ValueError(f"不支持的非 SILK 音频：{ext}")
        return io.BytesIO(_silk_to_wav_bytes(data)), True
    if ext in _WAV_EXTS:
        return io.BytesIO(data), True
    if ext in _SUPPLEMENTAL_EXTS:
        # 其他格式 faster-whisper 内部用 PyAV 解码，直接给路径
        return str(path), False
    raise ValueError(f"不支持的音频格式：{ext}")


def audio_to_text(path: str | Path, model_size: str = "small") -> str:
    """把本地音频转写成文本。失败抛异常（由 enrich 降级）。

    注意：faster-whisper 的 ``transcribe`` 接受文件路径或 file-like 对象；
    对内存 WAV 用 BytesIO，并把指针复位。
    """
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(path)
    return audio_bytes_to_text(path.read_bytes(), path.suffix, model_size)


def _to_simplified(text: str) -> str:
    """把转写结果统一转成简体中文（tiny 模型常输出繁体）。

    zhconv 是纯 Python 轻量库（几十 KB，无 C 扩展、无外部数据文件依赖），
    只在转写成功时导入一次。转换失败绝不影响转写结果，降级返回原文。
    """
    if not text:
        return text
    try:
        import zhconv  # noqa: PLC0415
        return zhconv.convert(text, "zh-cn")
    except Exception:  # noqa: BLE001 —— 转换库缺失/异常时保留 Whisper 原文
        return text


def audio_bytes_to_text(data: bytes, suffix: str = ".silk",
                        model_size: str = "small") -> str:
    """转写内存中的音频字节（微信语音 BLOB 直接用这个，无需落盘）。

    ``suffix`` 仅用于格式分派（.silk/.amr/.wav/...）。
    返回文本统一为简体中文（见 ``_to_simplified``）。
    """
    if not data:
        raise ValueError("音频字节为空")
    if _is_silk(data) or suffix.lower() in _PCM_EXTS:
        if not _is_silk(data):
            raise ValueError(f"不支持的非 SILK 音频：{suffix}")
        audio_input = io.BytesIO(_silk_to_wav_bytes(data))
    elif suffix.lower() in _WAV_EXTS:
        audio_input = io.BytesIO(data)
    else:
        # 其他格式（mp3/m4a...）PyAV 需要真实路径，调用方应改用 audio_to_text。
        raise ValueError(f"内存转写不支持的格式：{suffix}，请落盘后用 audio_to_text")
    audio_input.seek(0)
    model = _get_model(model_size)
    segments, _info = model.transcribe(audio_input, language="zh", vad_filter=True)
    return _to_simplified("".join(seg.text for seg in segments).strip())


def supported_format(path: str | Path) -> bool:
    ext = Path(path).suffix.lower()
    return ext in _WAV_EXTS or ext in _PCM_EXTS or ext in _SUPPLEMENTAL_EXTS


def available() -> bool:
    """依赖是否可用（仅探测导入，不加载模型）。"""
    try:
        import importlib.util
        return (importlib.util.find_spec("faster_whisper") is not None
                and importlib.util.find_spec("pysilk") is not None)
    except Exception:  # noqa: BLE001
        return False


def reset_for_test() -> None:
    global _model, _init_failed
    _model = None
    _init_failed = False
