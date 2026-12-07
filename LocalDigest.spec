# -*- mode: python ; coding: utf-8 -*-


import os

_datas = [('localdigest/gui/qml', 'localdigest/gui/qml')]

# 阶段 13：RapidOCR 的内置 PPOCR 模型（3 个 .onnx + config.yaml，约 16MB）
# PyInstaller 不会自动收集这些非代码资源，必须显式嵌入，否则打包后 OCR 失败。
try:
    from PyInstaller.utils.hooks import collect_data_files
    _datas += collect_data_files('rapidocr_onnxruntime')
    # zhconv 繁转简的词典 zhcdict.json 必须随包携带，否则打包后转换静默失效
    _datas += collect_data_files('zhconv')
except Exception:
    pass  # 未安装 RapidOCR 时跳过，不阻断打包

# whisper 模型：用户预置到 models/ 后自动嵌入（完全离线场景）
if os.path.isdir('models'):
    _datas.append(('models', 'models'))

a = Analysis(
    ['run_localdigest.py'],
    pathex=[],
    binaries=[],
    datas=_datas,
    hiddenimports=['sqlcipher3', 'Crypto.Cipher', 'Crypto.Protocol.KDF', 'Crypto.Hash', 'qrcode', 'uvicorn', 'fastapi', 'uvicorn.logging', 'uvicorn.loops.auto', 'uvicorn.loops.asyncio', 'uvicorn.protocols.http.auto', 'uvicorn.protocols.http.h11_impl', 'uvicorn.protocols.http.httptools_impl', 'uvicorn.protocols.websockets.auto', 'zstandard', 'frida', 'localdigest.facade', 'localdigest.ports', 'localdigest.decrypt_service', 'localdigest.peers_service', 'localdigest.settings_store', 'localdigest.account_context', 'localdigest.shadow', 'localdigest.pipeline.collect', 'localdigest.pipeline.adapters', 'localdigest.runtime.collector_loop', 'localdigest.runtime.snapshots', 'localdigest.core.adapters.qq_key_locator', 'localdigest.core.adapters.qq_repo', 'localdigest.core.adapters.wechat_repo', 'localdigest.core.adapters.dingtalk_key', 'localdigest.core.adapters.dingtalk_decrypt', 'localdigest.core.adapters.dingtalk_repo', 'localdigest.core.parsers.dingtalk_messages', 'localdigest.core.qq_key', 'localdigest.core.dingtalk_key', 'localdigest.core.dingtalk_decrypt', 'localdigest.core.wechat_key', 'localdigest.core.wechat_decrypt', 'localdigest.core.wechat_messages', 'localdigest.core.discovery', 'localdigest.llm.fallback', 'localdigest.llm.rules', 'localdigest.media', 'localdigest.media.enrich', 'localdigest.media.extract_cache', 'localdigest.media.ocr', 'localdigest.media.asr', 'localdigest.media.attachment', 'localdigest.media.media_locator', 'localdigest.media.wechat_media', 'localdigest.ports.platform_adapter', 'localdigest.ml', 'localdigest.ml.classifier', 'localdigest.ml.pure_model', 'joblib', 'zhconv'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='LocalDigest',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    icon='localdigest/gui/qml/app_blue.ico',
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    uac_admin=True,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='LocalDigest',
)
