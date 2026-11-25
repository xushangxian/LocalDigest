# LocalDigest

本地 IM 通知摘要与日程管理桌面程序。把 QQ / 微信 / 钉钉的群消息聚合成**摘要、待办与审批提醒**，并对活动报名、名单图片、语音消息做本地识别。

> 这是一个**本地运行**的工具：聊天记录、密钥、识别结果只保存在你自己的电脑上，仓库不包含任何真实数据。

## 功能

- 三平台消息聚合：QQ / 微信 / 钉钉，按会话分组监听
- 消息摘要与待办抽取，支持人工审批后写入待办
- OCR 名单识别（RapidOCR）：判断活动名单中是否有你
- ASR 语音转文字（faster-whisper，本地模型）
- 活动报名两阶段：报名提醒 + 名单命中后的活动日待办
- 日历视图：按时间分割线展示当天日程
- 系统托盘常驻、低 CPU 后台扫描

## 技术栈

| 层 | 技术 |
|---|---|
| 界面 | PySide6 + QML（Qt Quick） |
| 业务 | Python 3.11+ |
| 本地识别 | RapidOCR / faster-whisper |
| 大模型 | 云端 API（可配置）或本地模型 |
| 打包 | PyInstaller + Inno Setup |

## 目录结构

```
localdigest/
  core/        解密、密钥派生、消息读取适配器
  pipeline/    采集流水线（消息过滤、名单核对、报名判定）
  llm/         大模型判定、prompt、时间解析
  media/       OCR、ASR、媒体快照、名单匹配
  processing/  去重、调度、存储
  push/        推送通道
  runtime/     后台扫描循环、快照刷新
  todos/       待办模型与存储
  gui/         QML 界面、托盘、桥接层
  qml/         界面文件与图标资源
tools/         打包脚本、取钥工具、开发探针
data/          【不入库】本地数据库、配置、快照
```

## 本地运行

```bash
# 1. 安装依赖
python -m venv .venv
.venv/Scripts/pip.exe install -r requirements.txt

# 2. 配置
cp .env.example .env      # 然后按注释填写你自己的密钥与路径

# 3. 启动
.venv/Scripts/python.exe run_localdigest.py
```

## 打包

```bash
.venv/Scripts/python.exe tools/build_release.py
```

生成物在 `dist/`，安装包脚本见 `tools/installer/LocalDigest.iss`。

## 隐私说明

- `.env`、`data/`、`logs/`、`交接-新对话必读.md` 已在 `.gitignore` 中排除，**不会进入版本库**
- 取钥工具只在本机读取内存/数据库，不会上传任何数据
- 仓库仅含源码与配置模板，请在自己的机器上填写真实凭据

## 杀软误报

PyInstaller 生成的 exe 可能被 Windows Defender 等误报。建议：对 exe 做代码签名，或将安装目录加入白名单；若被误删，从隔离区恢复并加排除项。
