# 阶段 0 探针报告 —— 媒体字节来源核查

> 日期：2026-11-20
> 探针脚本：`tools/probe_media_bytes.py`
> 原始数据：`data/nt_msg.plain`（QQ 解密明文库）、`data/messages_sample.txt`、`data/wechat_plain/`
> 结论：**图片 OCR 可行、附件摘要可行、语音 ASR 无法用现有样本验证**

---

## 1. 核心结论（先读这个）

交接文档 5.1 节称「图片/语音的原始字节在 Message.raw」——**该说法不成立**。
`raw` 只是 40800 列的 protobuf 元数据 BLOB，媒体字节在**磁盘缓存**，靠 md5 关联。

| 能力 | 可行性 | 依据 |
|---|---|---|
| 图片 OCR | ✅ 可行 | 消息含图片 md5，磁盘 `Pic/<年月>/Ori/<小写md5>.<ext>` 有原图，样例 **5/5 命中** |
| 附件摘要 | ✅ 可行 | etype=3 文件消息含文件名+md5+`/uuid`，缓存在 `File/` 目录 |
| 语音 ASR | ⚠️ 无法验证 | 样本库**没有真实语音消息**；交接文档「etype=10 是语音」是错的 |

**闸门判定**：OCR 与附件摘要通过，可以继续；ASR 因缺乏样本暂缓，按「保留代码但默认关闭、无样本时不生效」处理，不阻塞整体。

---

## 2. 元素类型（elem_type / F45002）真实映射

实测 `data/nt_msg.plain` 全库统计（群表 1409 条 + 私聊表 139 条）：

| etype | 数量(群/私) | 真实含义 | 证据 |
|---|---|---|---|
| 1 | 840 / 36 | 文本 | F45101 文本内容 |
| 2 | 133 / 31 | **图片** | F45402 文件名(md5.png) + F45406 16字节md5 + F45816 `multimedia.nt.qq.com.cn` |
| 3 | 10 / 25 | **文件** | F45402 文件名(.pdf/.doc，中文名) + F45503 `/uuid` |
| 5 | 2 / 2 | 视频 | F45402 .mp4 + F45411/12 宽高 |
| 6 | 17 / 15 | ark 卡片 | F47601/47602 |
| 7 | 86 / 0 | 回复 | F47402/47403/47404 |
| 8 | 197 / 26 | 表情/商城表情 | F47702… / F48501… |
| 10 | 46 / 4 | **JSON 分享卡片（不是语音！）** | F47901 = `{"app":"com.tencent.tuwen.lua",...}` / `com.tencent.mannounce` |
| 14 | 0 / 2 | 未确认 | 样本少 |
| 16 | 40 / 0 | XML 卡片 | F48602 = `<?xml ... serviceID="35"` |

> ⚠️ 交接文档与 `messages.py` 顶部注释写的「10=语音」是**错误的**，10 实为 JSON 卡片。
> 真实 QQ 语音消息通常是 silk 编码、etype 另有所属，本样本库中未出现。

---

## 3. 图片 OCR 可行性（关键）

### 3.1 消息里有什么、没有什么

一条 etype=2 消息的 protobuf 关键字段：

```
F45402  wire2  len=36  ascii=07858B9B98216088A6FB449C0B65996F.png   ← 文件名 = 大写md5.扩展名
F45406  wire2  len=16  hex=07858b9b98216088a6fb449c0b65996f          ← 16字节小写md5（与文件名对应）
F45405  varint = 79473                                               ← 文件大小（字节）
F45802/3/4  "/download?appid=1407&fileid=EhTb4f..."                   ← 云端下载 URL（不用它）
F45816  "multimedia.nt.qq.com.cn"                                    ← 腾讯图片服务器域名
```

**没有图片二进制**。真实图片在磁盘。

### 3.2 磁盘缓存布局

```
C:/Users/Xuchaoyuyu/Documents/Tencent Files/<QQ号>/nt_qq/nt_data/Pic/
├── 2026-03/Ori/<小写md5>.jpg        ← 原图（OCR 用这个）
├── 2026-03/Thumb/<小写md5>_0.jpg    ← 缩略图
├── 2026-11/Ori/<小写md5>.png
└── ...
```

### 3.3 命中率验证（决定性证据）

从 `messages_sample.txt` 提取 5 个图片 md5，与两个账号 `Pic/**/*` 下 85 个文件交叉比对：

```
命中数: 5 / 5   (100%)
```

命中示例：`4C343A5DB6C2B924A3D3169A8E36695A` → 磁盘存在同名小写文件。

**结论**：按 `F45406`（16 字节 md5）转小写 hex，在 `Pic/**/Ori/<md5>.*` 下查找即可拿到原图，纯本地、不联网、不违反「原文不出本机」。

---

## 4. 附件摘要可行性

etype=3（文件消息）字段：

```
F45402  len=121  ascii=<中文文件名>(2).pdf     ← 文件名（原始文件名）
F45406  len=16                                 ← 16字节 md5
F45405  varint = 138511                        ← 文件大小
F45503  len=37  ascii=/2e6cc1b7-cec2-...       ← /uuid 路径
F45501  varint = 102                           ← 文件子类型标记
```

文件缓存根目录：`nt_qq/nt_data/File/`。按 md5 或 uuid 定位原文件后，用 pypdf/python-docx/openpyxl 解析 + 本地 LLM 摘要。

---

## 5. 语音 ASR：已用真实样本验证（迭代 13 更新）

### 5.1 旧结论（已被推翻）
阶段 0 初版因样本库无语音、且交接文档「etype=10=语音」错误（实测 10 是 JSON 卡片），
判定 ASR「无法验证、暂缓」。

### 5.2 真实语音样本（2026-11-20 15:16，用户提供）
用户重新解密 `nt_msg.db`（群消息 1409→1581）后提供了一条真实语音，dump 字段确认：
- **`elem_type=4`（不是 10）** 才是语音；
- `F45402` = `7f72b1b60c20e3dc9f94cbcf9965c7b3.amr`（注意是**小写** hex，与图片的大写不同）；
- `F45406` = 16 字节 md5；`F45405` = 字节数 5390；
- 磁盘缓存：`nt_data/Ptt/2026-11/Ori/<小写md5>.amr`。

### 5.3 编码真相与转码链路（关键）
文件扩展名是 `.amr`，但**真实编码是 SILK_V3**：魔数 `\x02#!SILK_V3`
（前置一个 QQ 私有 `0x02` 字节）。faster-whisper / ffmpeg 都不直接支持 SILK。

已实现并验证的链路（`localdigest/media/asr.py`）：
```
Ptt/*.amr (SILK_V3, 含0x02前缀)
  → 探测魔数 + 剥前缀 → pysilk.decode(24kHz)
  → 24kHz/16bit/mono PCM → wave 封装成内存 WAV
  → faster-whisper tiny (int8, CPU) → 中文文本
```
**实测结果**：5390 字节 SILK → 142124 字节 WAV，24kHz/16bit/单声道，
时长 2.96 秒，解码无报错（`asr._silk_to_wav_bytes` 通过）。

### 5.4 选型与状态
- 用户决策：ASR 用 **tiny**（~75MB，CPU 最快）；OCR 换 **RapidOCR**（见第 8 节）。
- `availability()["asr_verified"]` 已改为 `True`。
- **端到端实测通过**：`asr.audio_to_text(真实语音, model_size="tiny")` 首次耗时 34s
  （含模型下载），转写结果 **`明天下午四點開會`**——是真实的会议待办，验证了整条链路的业务价值。
  模型已缓存，后续转写无需重复下载。
- 说明：whisper 模型首次运行需从 HuggingFace 下载（`HF_ENDPOINT=https://hf-mirror.com` 可用）；
  严格遵守"原文不出本机"——下载的是**公开模型权重**，用户语音数据全程本地处理、不上传。
  完全离线场景需预先把模型放进 `models/` 并配置本地路径。

---

## 6. 对实施计划的影响

1. 阶段 0 **闸门通过**（OCR + 附件），ASR 降级为「代码保留、默认关、未验证」。
2. 新增 `media/media_locator.py` 的实现改为：**按 md5 查磁盘缓存**，而非从 protobuf 取字节。
   - QQ 图片：`Pic/**/Ori/<md5小写>.*`
   - QQ 文件：`File/**/<md5或uuid>`
   - 需支持多账号目录（实测有 2858578071 / 3227606581 两个）。
3. `messages.py` 注释里的 etype 映射需订正（10 不是语音）。
4. ASR 开关保留，但 UI 上应显示「未验证」状态，避免误导用户。

---

## 7. 实施中的补充发现（2026-11-20 阶段 1~3）

### 7.1 全库图片命中率 9% 是缓存时效性，不是 bug
用 11 月 10 日的旧明文库快照跑全库图片定位，命中 12/133（9%）。原因：该快照里的图片多为更早消息，
磁盘缓存已被 QQ 清理。用 11 月 3 日刚导出时抓的 `messages_sample.txt` 测是 5/5（当时缓存还在）。
**真实运行时采集的是新消息，缓存命中率会高得多**。定位器逻辑本身已用真实存在的文件验证通过。

### 7.2 两份 collect.py 的真相：顶层副本是死代码
交接文档坑#1 称「两份 collect.py 必须同步改」。实际核查：
- `localdigest/pipeline/collect.py` 是**生产版**，被 `runtime/collector_loop.py`、`worker.py`、所有测试引用；
- 顶层 `pipeline/collect.py` 是**旧版副本**，签名更旧（`apply_notices` 多传 ledger），**没有任何代码 import 它**。
- 决策：只改生产版。强行同步反而会破坏死代码副本的旧签名，无意义。

### 7.3 微信媒体也无法富化
微信 `local_type=3`（7560 条）的 `message_content` 是私有序列化 BLOB（开头 `28 2f 2e 60`，非标准 zstd
也非明文 XML），拿不到 md5。阶段 1 的保守处理：保留为非文本消息（带 `[微信媒体消息]` 占位，
刻意不像通知以免被 LLM 误判），但**不做真正富化**。微信 OCR/ASR 需后续样本与格式分析。

## 8. OCR 引擎选型变更（迭代 13 用户决策）

用户担心「装 OCR 依赖会让软件体积过大、运行内存占用高」——担心成立：
- 原计划 PaddleOCR：`paddlepaddle` 单 wheel 99.9MB，装完解压 300MB+，打包增量约 **300MB**，
  常驻内存 300~500MB，且是 Defender 误报高发组合。
- **决策：改用 RapidOCR**（PPOCR 模型的 ONNXRuntime 移植），同一套中文模型、精度基本持平，
  打包增量约 **45MB**、常驻内存 100~200MB；ASR 用 tiny（~75MB）。

实测 PyPI wheel 体积（2026-11-20）：

| 包 | wheel | 说明 |
|---|---|---|
| paddlepaddle | 99.9 MB | 已弃用 |
| rapidocr-onnxruntime | 14.2 MB | 内置 PPOCR 模型 |
| onnxruntime | 15.9 MB | RapidOCR 推理引擎 |
| opencv-python | 48.0 MB | RapidOCR 间接依赖（安装时实测） |
| ctranslate2 | 19.5 MB | faster-whisper 推理引擎 |
| av (PyAV) | 27.6 MB | faster-whisper 音频解码（安装时实测） |
| silk-python | 0.3 MB | SILK→PCM 解码 |

所有重依赖均为**懒加载单例**：开关关闭时完全不加载、不占内存。

端到端实测（`2026-11-20`）：
- **OCR**：真实聊天图片识别出完整中文（如淘宝页面「我的淘宝/购物车/我的订单…」），耗时 ~4s（含首次模型加载）。
- **ASR 转码**：5390B SILK → 2.96s/24kHz WAV 成功；whisper 转写因 HuggingFace 限流（429）未能完成模型下载，属网络问题。

## 9. 探针产出物

- `tools/probe_media_bytes.py` —— 可重跑的探针脚本（只读）。
- `data/probe_media_report.txt` —— 完整字段 dump（26KB，含 6 图片 + 6 语音(实为卡片)样本）。
- `data/accounts/qq_2858578071/nt_msg_latest.plain` —— 15:16 重新解密的最新明文库（含真实语音）。
- 本报告 —— `localdigest/media/PROBE_REPORT.md`。
