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

## P4 通知分类器权重（sklearn，默认启用）

```
models/
├── notice_classifier.joblib        # TF-IDF(char 1-3) + LogisticRegression
└── notice_classifier.meta.json     # 训练指标与阈值校准（drop_below）
```

- 训练：`tools/train_classifier.py`（读 `data/digest.sqlite3` 的真实判定样本）。
- 作用：只在富化后、LLM 前按置信度分流；低于 `drop_below`（默认 0.16）直接丢
  弃不送 LLM，其余仍走 LLM 抽取结构化字段。高置信直通用 `direct_above`，默认
  关闭（直通只能用规则兜底，会牺牲标题/时间的抽取质量）。
- 逃生：`settings.json` → `ml.classifier.enabled=false` 或 `force_all_llm=true`
  切回全量 LLM；权重缺失/损坏时自动降级全量 LLM，不会启动失败。
- 权重仅 260KB，随包携带；训练数据集留在 `data/`，**不会**进安装包。

## 注意

- 媒体模型体积大（PaddleOCR 约几十 MB，whisper base 约 150MB），随包会显著增大安装包并提高
  Windows Defender 误报概率——建议代码签名或加白名单。
- 媒体三个开关默认全关，未开启时**不会加载任何模型**，不影响启动速度。
- 分类器权重随包携带但默认依赖其存在；缺失时静默降级全量 LLM（runlog 有提示）。
