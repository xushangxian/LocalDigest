# 本地模型放置目录（阶段 13）

媒体富化的模型**随包携带**，放在本目录后，`LocalDigest.spec` 会自动把整个 `models/`
嵌入到 `_internal/models/`。默认不放大模型时本目录为空，打包体积不受影响。

## PaddleOCR（图片 OCR）

PaddleOCR 首次运行会自动下载模型到用户目录（`~/.paddleocr/`），离线机器需手动放置：

```
models/
└── paddleocr/
    ├── det/          # 文本检测模型（ch_PP-OCRv4_det_infer）
    ├── rec/          # 文本识别模型（ch_PP-OCRv4_rec_infer）
    └── cls/          # 方向分类模型（ch_ppocr_mobile_v2.0_cls_infer）
```

具体加载路径在 `localdigest/media/ocr.py::_get_engine()` 里用 `det_model_dir` /
`rec_model_dir` / `cls_model_dir` 指向 `models/paddleocr/...`（按需补充）。

## faster-whisper（语音 ASR，未验证）

```
models/
└── whisper/
    └── base\         # CTranslate2 格式模型（tiny/base/small）
```

`localdigest/media/asr.py` 当前从 HuggingFace 模型名加载；离线时改为传本地路径。

## 注意

- 模型体积大（PaddleOCR 约几十 MB，whisper base 约 150MB），随包会显著增大安装包并提高
  Windows Defender 误报概率——建议代码签名或加白名单。
- 默认三个开关全关，未开启时**不会加载任何模型**，不影响启动速度。
