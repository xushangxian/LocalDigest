"""富化编排：在消息进入 LLM 判定前，把图片/语音/附件转成文本。

统一入口 ``enrich_message(msg, config, llm_cfg=None, on_log=None)``：
- 按 msg.media_kind 和 config 里的开关分派到 ocr/asr/attachment；
- 成功 → 返回 text 被替换/追加了富化内容的新 Message；
- 失败（缺依赖、找不到文件、模型报错）→ 优雅降级，返回**原 msg**，
  绝不抛异常、绝不中断采集主流程；
- 开关关闭 → 原样返回，且**不加载任何重依赖**。

config 形如 {"ocr_enabled": bool, "asr_enabled": bool, "attachment_enabled": bool}。
下游 LLM/待办/GUI 完全不用改——它们只看到 msg.text。

日志：``on_log`` 是可可选的 ``Callable[[str], None]``（运行日志回调）。每一条
富化消息都会打出「识别到媒体 → 定位文件 → 调用能力 → 成功/降级原因」的
完整链路，供调试阶段逐步核对；不传回调时完全静默（兼容纯单测）。
"""
from __future__ import annotations

import time
from dataclasses import replace
from typing import Callable

from localdigest.core.parsers.messages import Message
from localdigest.media import ocr as _ocr
from localdigest.media import asr as _asr
from localdigest.media import attachment as _att
from localdigest.media import media_locator as _locator
from localdigest.media import wechat_voice as _wx_voice


def availability() -> dict:
    """三项能力的依赖可用性，供设置页显示。不触发模型加载。"""
    return {
        "ocr": _ocr.available(),
        "asr": _asr.available(),
        "attachment": True,   # 解析库为轻依赖，装了 requirements 即可用
        "asr_verified": True,  # 真实 QQ（Ptt/*.amr）与微信（media_N.plain VoiceInfo）语音均已验证 SILK_V3 转写链路
    }


def _append_rich_text(msg: Message, rich: str) -> Message:
    """把富化文本并入 msg.text：有原文本则追加，否则替换占位。"""
    rich = (rich or "").strip()
    if not rich:
        return msg
    base = (msg.text or "").strip()
    if base and not base.startswith("["):
        return replace(msg, text=f"{base}\n[附件/媒体摘要] {rich}")
    return replace(msg, text=rich)


def _tag(msg: Message) -> str:
    """日志前缀：消息 id + 发送者，便于和 LLM 判定日志按 msg_id 对齐。"""
    who = msg.sender_nick or msg.sender_uid or "?"
    return f"[富化 msg#{msg.msg_id} {who}]"


def enrich_message(msg: Message, config: dict, llm_cfg: dict | None = None,
                   on_log: Callable[[str], None] | None = None,
                   status_box: dict | None = None,
                   cache_conn=None) -> Message:
    """按开关富化一条消息。任何失败都降级返回原 msg，并把原因写进日志。

    P2-D：``cache_conn``（可选 sqlite3.Connection）启用提取结果缓存——
    OCR/ASR/附件摘要按 (extractor, md5) 命中后直接返回，不再跑模型。
    不传时行为与旧版一致（兼容纯单测）。

    P0-16：``status_box``（可选 dict）回填本次富化状态，供上层写影子表的
    ``extract_status``：
      - ``none``    文本消息，无媒体；
      - ``skipped`` 开关关闭 / 视频暂不支持（预期跳过，不算失败）；
      - ``done``    成功产出富化文本；
      - ``failed``  有媒体且开关已开，但缓存未命中 / 模型异常 / 快照缺失
                    （真正的失败，上层应让消息保持 pending 以便重试）。
    不传 status_box 时行为与旧版完全一致（兼容纯单测）。
    """
    emit = on_log or (lambda _m: None)
    config = config or {}
    kind = msg.media_kind
    tag = _tag(msg)
    box = status_box if status_box is not None else {}
    box["status"] = "none"
    box["reason"] = ""

    def _ret(out: Message, status: str, reason: str = "") -> Message:
        box["status"] = status
        box["reason"] = reason
        return out

    def _cached(extractor: str, source_id: str):
        """P2-D：查提取缓存；命中直接返回 (True, 文本)，否则 (False, None)。"""
        if cache_conn is None or not source_id:
            return False, None
        from localdigest.media import extract_cache as _ec
        hit = _ec.get(cache_conn, extractor, source_id)
        if hit is not None:
            emit(f"{tag} 命中提取缓存（{extractor}, {source_id[:16]}）→ 跳过模型")
            return True, hit
        return False, None

    def _remember(extractor: str, source_id: str, text: str) -> None:
        if cache_conn is None or not source_id:
            return
        from localdigest.media import extract_cache as _ec
        _ec.put(cache_conn, extractor, source_id, text)

    # 文本消息：没有媒体可富化，静默返回（避免每条普通消息刷屏）
    if not kind:
        return msg

    emit(f"{tag} 识别到媒体类型={kind} md5={msg.media_md5 or '(无)'} name={msg.media_name or '(无)'}")

    try:
        if kind == "image":
            if not config.get("ocr_enabled"):
                emit(f"{tag} 图片 OCR 开关关闭 → 跳过，保留占位文本")
                return _ret(msg, "skipped", "ocr_disabled")
            # 钉钉图片消息自带本地缓存路径（blurredPath），优先直接用；
            # QQ/微信仍按 md5 扫缓存目录。
            from pathlib import Path
            path = None
            raw_path = getattr(msg, "media_path", "") or ""
            if raw_path and Path(raw_path).is_file():
                path = Path(raw_path)
            if path is None:
                path = _locator.find_media(msg.media_md5, "image")
            if path is None:
                if config.get("miss_fallback", True):
                    # 跨机日志：图片缓存未命中会让消息永远停在 pending（每 10 分钟
                    # 重试一次），审批页因此少掉整条通知。这里给出确定性的降级
                    # 文本，照常送 LLM 结合同会话语境判定；文案固定，不会让
                    # 判重哈希抖动。想保持严格重试可设 media.miss_fallback=false。
                    emit(f"{tag} 图片缓存未命中（md5={msg.media_md5}）"
                         "→ 降级为「图片内容未能读取」送判定")
                    return _ret(
                        replace(msg, text="[图片内容未能读取]"),
                        "done", "image_cache_miss_degraded")
                emit(f"{tag} 图片缓存未命中（md5={msg.media_md5}）→ 降级用占位文本")
                return _ret(msg, "failed", "image_cache_miss")
            src = msg.media_md5 or str(path)
            hit, cached = _cached("ocr", src)
            if hit:
                return _ret(_append_rich_text(msg, cached), "done")
            emit(f"{tag} 命中本地图片 {path}")
            t0 = time.monotonic()
            rich = _ocr.image_to_text(path)
            emit(f"{tag} 图片 OCR 完成（{time.monotonic() - t0:.2f}s，{len(rich or '')} 字）：{(rich or '')[:120]}")
            _remember("ocr", src, rich)
            return _ret(_append_rich_text(msg, rich), "done")

        if kind == "wechat_image":
            # 微信 4.x 图片是加密 .dat（V0/V1/V2），md5 从 packed_info_data 提取。
            # 内存红线：只解密当前这一张、OCR 完即释放，不预抓、不常驻第二套模型。
            if not config.get("ocr_enabled") or not config.get("wechat_media_enabled"):
                emit(f"{tag} 微信图片开关关闭 → 跳过")
                return _ret(msg, "skipped", "wechat_media_disabled")
            from localdigest.media import wechat_media as _wx
            cands = list(getattr(msg, "media_candidates", None) or ())
            src = cands[0] if cands else f"wx:{msg.peer}:{msg.msg_id}"
            hit, cached = _cached("ocr", src)
            if hit:
                return _ret(_append_rich_text(msg, cached), "done")
            explicit = ""
            try:
                from localdigest import settings_store as _ss
                explicit = str(_ss.store.section("paths").get("wechat") or "")
            except Exception:  # noqa: BLE001 —— 读不到设置就走自动探测
                pass
            dirs = _wx.wechat_account_dirs(explicit)
            codes = _wx.find_kvcomm_codes()
            raw, ver, path = _wx.locate_and_decrypt(
                cands, msg.peer, msg.msg_id, dirs, codes=codes, on_log=emit)
            if raw is None:
                if config.get("miss_fallback", True):
                    emit(f"{tag} 微信图片未能解密（{ver}）→ 降级为可读占位文本送判定")
                    return _ret(replace(msg, text="[微信图片内容未能读取]"),
                                "done", "wechat_image_decrypt_failed")
                return _ret(msg, "failed", "wechat_image_decrypt_failed")
            try:
                t0 = time.monotonic()
                rich = _wx.image_bytes_to_text(raw, on_log=emit)
                emit(f"{tag} 微信图片 OCR 完成（{ver}，{time.monotonic() - t0:.2f}s，"
                     f"{len(rich or '')} 字）：{(rich or '')[:120]}")
            except Exception as e:  # noqa: BLE001
                emit(f"{tag} 微信图片 OCR 失败：{type(e).__name__}: {e}")
                if config.get("miss_fallback", True):
                    return _ret(replace(msg, text="[微信图片内容未能读取]"),
                                "done", "wechat_image_ocr_failed")
                return _ret(msg, "failed", "wechat_image_ocr_failed")
            _remember("ocr", src, rich)
            return _ret(replace(_append_rich_text(msg, rich),
                                media_path=path, media_kind="image"), "done")

        if kind == "inline_image":
            # 钉钉富文本内嵌图（名单/表格）：本体只有 authMediaId、附件路径全空，
            # 缓存又随时被钉钉删除 → 按图片尺寸查解密时留存的 OCR 快照。
            if not config.get("ocr_enabled"):
                emit(f"{tag} 内嵌图 OCR 开关关闭 → 跳过")
                return _ret(msg, "skipped", "ocr_disabled")
            from localdigest.media import dt_media_snapshot as _snap
            cands = _snap.find_by_size(getattr(msg, "inline_w", 0),
                                       getattr(msg, "inline_h", 0))
            best = _snap.find_name_list(cands) or (cands[0] if cands else None)
            if not best or not best.get("ocr_text"):
                # 兜底：快照还没抓到时，直接按尺寸去钉钉缓存即时 OCR 一次
                best = _snap.find_in_cache_by_size(getattr(msg, "inline_w", 0),
                                                   getattr(msg, "inline_h", 0))
                if best and best.get("ocr_text"):
                    emit(f"{tag} 内嵌图命中钉钉缓存即时 OCR"
                         f"（尺寸={msg.inline_w}x{msg.inline_h}，{len(best['ocr_text'])} 字）")
                else:
                    emit(f"{tag} 内嵌图 OCR 快照与缓存均未命中"
                         f"（尺寸={msg.inline_w}x{msg.inline_h}）→ 保留占位文本")
                    return _ret(msg, "failed", "inline_snapshot_miss")
            emit(f"{tag} 命中内嵌图 OCR 快照（尺寸={msg.inline_w}x{msg.inline_h}，"
                 f"{len(best['ocr_text'])} 字）")
            rich = "[名单/图片文字识别]\n" + best["ocr_text"]
            # 把快照路径挂到 msg 上，供名单匹配与审计
            return _ret(replace(_append_rich_text(msg, rich),
                                media_path=best.get("snapshot_path") or ""), "done")

        if kind == "file":
            if not config.get("attachment_enabled"):
                emit(f"{tag} 附件摘要开关关闭 → 跳过，保留占位文本")
                return _ret(msg, "skipped", "attachment_disabled")
            path = _locator.find_media(msg.media_md5, "file")
            if path is None:
                emit(f"{tag} 附件缓存未命中（md5={msg.media_md5}）→ 降级用占位文本")
                return _ret(msg, "failed", "file_cache_miss")
            src = msg.media_md5 or str(path)
            hit, cached = _cached("attachment", src)
            if hit:
                return _ret(_append_rich_text(msg, cached), "done")
            emit(f"{tag} 命中本地附件 {path}")
            t0 = time.monotonic()
            rich = _att.file_to_summary(path, llm_cfg=llm_cfg)
            emit(f"{tag} 附件摘要完成（{time.monotonic() - t0:.2f}s，{len(rich or '')} 字）：{(rich or '')[:120]}")
            _remember("attachment", src, rich)
            return _ret(_append_rich_text(msg, rich), "done")

        if kind == "audio":
            if not config.get("asr_enabled"):
                emit(f"{tag} 语音转写开关关闭 → 跳过，保留占位文本")
                return _ret(msg, "skipped", "asr_disabled")
            path = _locator.find_media(msg.media_md5, "audio")
            if path is None:
                emit(f"{tag} 语音缓存未命中（md5={msg.media_md5}）→ 降级用占位文本")
                return _ret(msg, "failed", "audio_cache_miss")
            model_size = config.get("asr_model_size") or "small"
            src = f"{msg.media_md5 or path}:{model_size}"  # 模型变了要重跑
            hit, cached = _cached("asr", src)
            if hit:
                return _ret(_append_rich_text(msg, cached), "done")
            emit(f"{tag} 命中本地语音 {path}，模型={model_size}")
            t0 = time.monotonic()
            rich = _asr.audio_to_text(path, model_size=model_size)
            emit(f"{tag} 语音转写完成（{time.monotonic() - t0:.2f}s，{len(rich or '')} 字）：{(rich or '')[:120]}")
            _remember("asr", src, rich)
            return _ret(_append_rich_text(msg, rich), "done")

        if kind == "video":
            emit(f"{tag} 视频消息暂不做转写 → 保留占位文本")
            return _ret(msg, "skipped", "video_unsupported")

        if kind == "wechat_audio":
            # 微信语音本体在 media_N.plain 的 VoiceInfo BLOB（server_id 存在 media_md5）。
            if not config.get("asr_enabled"):
                emit(f"{tag} 微信语音转写开关关闭 → 跳过，保留占位文本")
                return _ret(msg, "skipped", "asr_disabled")
            from localdigest import accounts
            plain_dir = accounts.wechat_plain_for_reading()
            svr_id = msg.media_md5
            voice = _wx_voice.get_voice_data(svr_id, plain_dir)
            if voice is None:
                emit(f"{tag} 微信语音缓存未命中（server_id={svr_id or '(无)'}，"
                     f"该语音可能未在本机播放过）→ 降级用占位文本")
                return _ret(msg, "failed", "wechat_audio_cache_miss")
            model_size = config.get("asr_model_size") or "small"
            src = f"wx:{svr_id}:{model_size}"
            hit, cached = _cached("asr", src)
            if hit:
                return _ret(_append_rich_text(msg, cached), "done")
            emit(f"{tag} 命中微信语音 BLOB（{len(voice)} 字节，server_id={svr_id}，模型={model_size}）")
            t0 = time.monotonic()
            rich = _asr.audio_bytes_to_text(voice, ".silk", model_size=model_size)
            emit(f"{tag} 微信语音转写完成（{time.monotonic() - t0:.2f}s，{len(rich or '')} 字）：{(rich or '')[:120]}")
            _remember("asr", src, rich)
            return _ret(_append_rich_text(msg, rich), "done")

        if kind == "wechat_media":
            emit(f"{tag} 微信媒体无 md5，无法定位缓存 → 保留占位文本")
            return _ret(msg, "failed", "wechat_media_no_md5")
    except Exception as e:  # noqa: BLE001 —— 统一降级，绝不影响采集；但必须留下原因
        emit(f"{tag} 富化失败（{type(e).__name__}: {e}）→ 降级用原文")
        box["status"] = "failed"
        box["reason"] = f"{type(e).__name__}: {e}"
        return msg

    return msg
