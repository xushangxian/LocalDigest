# 本地模型放置目录

媒体富化与分类器的模型**随包携带**，放在本目录后，`LocalDigest.spec` 会自动把整个
`models/` 嵌入到 `_internal/models/`。仅分类器权重随包；OCR 用 RapidOCR（ONNXRuntime，
模型内置于 Python 包）、ASR 首次使用下载到用户缓存目录。

## 图片 OCR（RapidOCR）

图片 OCR 使用 RapidOCR（PPOCR 模型的 ONNXRuntime 移植），重依赖懒加载，模型随 Python 包
携带，无需在 `models/` 手动放置。以下为早期 PaddleOCR 方案的离线占位说明，当前不依赖：

```
models/
└── paddleocr/
    ├── det/          # 文本检测模型（ch_PP-OCRv4_det_infer）
    ├── rec/          # 文本识别模型（ch_PP-OCRv4_rec_infer）
    └── cls/          # 方向分类模型（ch_ppocr_mobile_v2.0_cls_infer）
```

具体加载路径在 `localdigest/media/ocr.py::_get_engine()` 里用 `det_model_dir` /
`rec_model_dir` / `cls_model_dir` 指向 `models/paddleocr/...`（按需补充）。

## faster-whisper（语音 ASR）

```
models/
└── whisper/
    └── small\        # CTranslate2 格式模型（tiny/base/small/medium）
```

默认模型档位为 `small`（中文准确率明显优于 tiny，约 480MB，首次使用下载到用户缓存）。
`localdigest/media/asr.py` 从 HuggingFace 模型名加载；设置页可切换档位，离线时改为传本地路径。

## P4 通知分类器权重（sklearn，默认启用）

```
models/
├── notice_classifier.joblib        # TF-IDF(char 1-3) + LogisticRegression
└── notice_classifier.meta.json     # 训练指标与阈值校准（drop_below）
```

- 训练：`tools/train_classifier.py`（读 `data/digest.sqlite3` 的真实判定样本，
  三段切分 + 校准集选阈值 + 独立验证集核实召回）。
- 当前权重指标（2026-11-25 训练）：528 条样本、测试集 accuracy 0.9242；
  阈值 `drop_below=0.185`，独立验证集丢弃区召回 97.3%（目标 95%）。
- 作用：只在富化后、LLM 前按置信度分流；低于 `drop_below`（当前 0.185，由权重
  meta 校准，可在 settings 覆盖）直接丢弃不送 LLM，其余仍走 LLM 抽取结构化字段。
  高置信直通用 `direct_above`，默认关闭（直通只能用规则兜底，会牺牲标题/时间的抽取质量）。
- 逃生：设置页「AI 本地配置」有「强制全量 LLM 判定」开关（写
  `ml.classifier.force_all_llm`），也可直接编辑 `settings.json` 的
  `ml.classifier.enabled=false` / `force_all_llm=true` 切回全量 LLM；权重缺失/损坏时
  自动降级全量 LLM，不会启动失败。名单图/点名我的消息有身份豁免，永不走分类器丢弃。
- 权重约 134KB，随包携带；训练数据集留在 `data/`，**不会**进安装包。

## 注意

- 媒体模型体积大（whisper small 约 480MB，首次下载到用户缓存），启用后会提高
  Windows Defender 误报概率——建议代码签名或加白名单。
- 媒体三个开关默认全关，未开启时**不会加载任何模型**，不影响启动速度。
- 分类器权重随包携带但默认依赖其存在；缺失时静默降级全量 LLM（runlog 有提示）。
