"""媒体富化子包（阶段 13）。

把 QQ/微信 的图片/语音/附件在进 LLM 判定前转成文本。全部本地推理，
默认关闭、失败降级，不改下游 LLM/待办/GUI。

模块：
    media_locator  按 md5 定位磁盘上的 QQ 媒体缓存（无重依赖）
    ocr            图片 OCR（PaddleOCR，懒加载）
    asr            语音转写（faster-whisper，懒加载，样本未验证）
    attachment     附件解析 + 本地 LLM 摘要
    enrich         富化编排 + 开关判断 + 统一降级
"""
