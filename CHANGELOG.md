# LocalDigest 变更说明

## v0.3.7 — 修复写库失败与每日重复通知判重（2026-12-06）

> **v0.3.6 产物也请勿使用**：AI 判定成功后写库必崩（`NameError: name 'rh' is not defined`）。v0.3.7 为本修复版。

### 现象与根因

- 日志里两类「判定/写库失败」：
  1. `ConnectError: [WinError 10061] 目标计算机积极拒绝` —— **不是数据库问题**，是当时网络 AI 后端端点没启动，LLM 请求被拒。后端恢复后这类错误消失。
  2. `NameError: name 'rh' is not defined` —— 真 bug。P0-7 重构把 `upsert_notice_todo()` 开头的
     `rh = op.get("request_hash")` 删掉换成 `is_blocked_op()`，但函数后半段仍在用 `rh`
     做 request_hash 去重，导致每条判定成功的待办都在写库时抛异常。
- 用户疑问「每天定时发的一样的通知会不会被判重」：会。有两道判重都吞跨天重复：
  - `processing/store.py` 的 `content_key = SHA256(账号|归一化正文)` 不含消息时间，
    同账号下任意一条同正文消息已分析后，后续每天的同文通知都返回 `unchanged`；
  - `llm/pipeline.py` 的待办层按「同群 + 同截止 + 相似标题」合并，且 `request_hash`
    去重不区分来源消息，即使放行到写库阶段也会并成一条。

### 修复

1. 恢复 `rh = op.get("request_hash")`，消除写库 NameError。
2. `processed_messages` 新增 `msg_time` 列（带老库 ALTER 迁移）；同正文判重增加
   12 小时窗口：仅同一天内的重复转发仍判重，跨天定时通知放行；老行 `msg_time=0`
   信息不足时保守放行、不误杀。
3. 待办层近似重复与 request_hash 去重都按 `source_message_key` 区分来源：
   只合并同一条源消息的措辞变体，不同消息的相同通知各建一份待办。

### 验证

- 新增 `tests/test_daily_repeat_dedup.py` 5 项：跨天同文放行、同日重复仍吞、
  老库兼容、写库不再 NameError、同标题同截止不同来源各建一份。
- 全量 **293 passed**（基线 285）。判定链其余行为、删待办即屏蔽、改期归并未改。
- 产物：`dist/LocalDigest_20261206_v0.3.7/`。

## v0.3.6 — 修复打包版启动崩溃（2026-12-06）

> **v0.3.5 产物请勿使用**：启动即报 `ValueError: Unable to configure formatter 'default'`。v0.3.6 为本修复版。

- 现象：`run_localdigest.py` → `gui/app.py:157` 构造 `uvicorn.Config` 时崩溃，
  `uvicorn.logging.DefaultFormatter.__init__` 调用 `sys.stdout.isatty()` 抛
  `AttributeError: 'NoneType' object has no attribute 'isatty'`。
- 根因：PyInstaller `console=False` 的窗口模式下 `sys.stdout`/`sys.stderr` 为 `None`；
  v0.3.4 把 Config 构造放在 daemon 线程里，异常被线程吞掉（表现为「日志假启动、端口无监听」）；
  v0.3.5 将构造移到主线程后，这个长期潜伏的问题终于冒泡，导致 GUI 完全起不来。
- 修复（双保险）：
  1. `gui/app.py:_ensure_std_streams()` 在 `main()` 最开头把空的标准流指向 `os.devnull`；
  2. 抽出 `_make_calendar_server()`，构造 Config 时显式 `use_colors=False`，
     从源头跳过 uvicorn 的 `isatty()` 探测，且不改变订阅服务地址/端口/探测逻辑。
- 验证：新增 `tests/test_calendar_windowed_boot.py` 3 项（模拟 stdout/stderr=None、
  Config 构造、颜色参数生效）；全量 **288 passed**。
- 真实窗口模式验证：用 `.venv/Scripts/pythonw.exe`（无控制台，`sys.stdout/stderr=None`）
  启动入口，并把 `LOCALDIGEST_DATA_DIR`/`LOCALDIGEST_LOG_DIR` 指向临时目录，
  不触碰真实数据：进程正常进入 QML 界面，日志出现「日历订阅服务已启动」
  （由端口探测成功后写出，token 已掩码），无 traceback；
  `curl` 实测无 token=401、错 token=401、正确 token=200（265 字节）。
  唯一 ERROR 是隔离数据目录没有 QQ 密钥，与本修复无关。
  验证实例已退出，8766 端口已释放。
- 兼容：只影响启动阶段的标准流兜底与 uvicorn 日志颜色；判定链、数据库、订阅鉴权均未改动。
- 产物：`dist/LocalDigest_20261206_v0.3.6/`（重新打包，验收报告见目录内 `ACCEPTANCE.txt`）。端口/鉴权复核步骤同下节，把路径换成 v0.3.6 产物目录即可。

## v0.3.5 — 体验加固与可靠性修复（2026-12-03）

- 分支：`fix/experience-hardening`
- 基线：`v0.3.4`（`83927af`）
- 依据：`多角色体验评估与改进建议.md`（实际运行观察 + 三种角色隔离模拟）
- 原则：保守兼容——不清空旧密钥明文、不迁移已有快照目录、不改判定链语义

### 一、本次解决的问题与改动

| # | 问题（实测/模拟） | 改动 | 主要文件 |
|---|---|---|---|
| 1 | GUI 切账号后，采集线程 `finally` 把上下文还原成旧账号，可能跨账号串号 | GUI 切号时同步 `account_context`；采集收尾从设置存储重读当前激活账号，不再盲目还原进入时的值 | `account_context.py`、`facade.py`、`pipeline/collect.py`、`llm/pipeline.py` |
| 2 | 日志报「日历订阅已启动」，但 8766 端口实际无监听；后台线程异常被静默吞掉；打包版缺 uvicorn 动态导入 | 补齐 PyInstaller hiddenimports；`_spawn` 异常写 runlog；用 `uvicorn.Server` 显式启动并做端口探测，成功后才报「已启动」；日志 URL 掩码 token | `LocalDigest.spec`、`gui/app.py` |
| 3 | `/calendar.ics` 完全无鉴权，`config.token` 定义了却从未使用 | 支持可选 query token（`hmac.compare_digest` 常量时间比较）；默认空 token 保持原行为；`facade.subscription_url()` 统一拼 token；错误码 401 | `web/calendar_only.py`、`facade.py` |
| 4 | 监听范围为空时扫描 0 条，界面无任何引导 | 新增 `monitorScopeEmpty` 属性（在会话刷新、保存、切号后更新）；待办页空状态给出引导并可一键跳转监听设置 | `gui/qml_bridge.py`、`gui/qml/Main.qml`、`gui/qml/TodosView.qml` |
| 5 | 规则层丢弃的消息（如「收到」、纯链接）不写 `analysis_log`，无法追溯；训练回填 SQL 不按 `result` 过滤 | 台账新增 `record_rule_drop()`，规则拦截时以 `result='rule_dropped'` 写审计行；训练样本查询排除该结果，避免门禁分母与负样本重复计数 | `processing/store.py`、`pipeline/collect.py`、`training_data.py` |
| 6 | 被规则过滤的消息没有查看入口 | 审批页新增「已过滤」切换按钮，复用审批模型展示审计记录；此类记录只读，禁用批准/拒绝；与「低相关」开关互斥 | `approval.py`、`facade.py`、`gui/qml_bridge.py`、`gui/qml/ApprovalView.qml`、`gui/qml/ApprovalDetailPanel.qml` |
| 7 | `data/settings.json` 存云端 API Key 明文 | 新增 `secret_store.py`，用既有 DPAPI 缓存保存 `openai_api_key`；读取优先级 DPAPI → 旧明文 → 环境变量；首次读取成功后**保留明文供旧版回退**；QML 回填掩码占位符；非 Windows / crypt32 不可用自动降级 | `secret_store.py`（新增）、`settings.py`、`gui/qml_bridge.py`、`gui/qml/SettingsView.qml` |
| 8 | `analysis.log` 达 6.8 MB 且无轮转，正文明文落盘；测试异常写入生产日志 | 日志按大小轮转（单文件 10 MB，保留 5 份），保持 `log/warn/error/detail/since/tail` 签名与内存环形缓冲不变；测试全局夹具将 `log_dir` 隔离到临时目录 | `runlog.py`、`tests/conftest.py`（新增） |
| 9 | 影子表补列每轮刷 `duplicate column` WARN | `ensure_schema()` 先 `PRAGMA table_info` 探测再 `ALTER`，迁移幂等 | `shadow.py` |
| 10 | 版本号三处不一致（0.3.2 / 0.3.4 / 0.3.4）；打包脚本只回写两处 | 本次统一为 0.3.5；`tools/package.py` 的 `write_version()` 同时回写 `__init__.py`、安装包脚本、`pyproject.toml`，且旧值从磁盘读取，避免跨版本升级漏替换 | `localdigest/__init__.py`、`pyproject.toml`、`tools/installer/LocalDigest.iss`、`tools/package.py`、`tests/test_package_script.py` |

### 二、用户可见变化

- 首次启动且未勾选会话时，待办页显示「还没有监听会话」提示与「去勾选」按钮，点击直达监听设置。
- 审批页出现「已过滤」按钮，可查看被规则层拦截的消息及其规则名/原因；这些记录不可审批。
- 订阅 URL 在设置密钥后可带 `?token=...`；填写 token 后，不带或带错 token 的请求返回 401。未设置 token 时行为与旧版一致。
- API Key 输入框显示掩码占位符；保存时该占位符不会被写成真实密钥。
- 日志文件达到 10 MB 后自动轮转为 `.1`～`.5`；GUI 运行日志视图不受影响。
- 版本显示为 0.3.5。

### 三、兼容性与回退

- **密钥**：`data/settings.json` 中的旧明文密钥被保留，旧版 exe 可继续读取；新版优先读 DPAPI 中的值。如需彻底删除明文，须在确认新版可用后手动处理。
- **数据库**：规则审计复用 `analysis_log` 现有列（`result` / `note`），不新增列、不改 MIGRATIONS；老库缺列时写入降级为静默跳过。影子表迁移改为幂等，老库升级无副作用。
- **订阅**：默认无 token 的旧订阅链接继续可用；开启 token 后需重新配置 iOS/手机端订阅地址。
- **账号**：未改变实际落盘目录与哈希算法，不改变钉钉快照位置；仅修正上下文同步时机。
- **回退**：从旧分支重新构建即可；本次改动不涉及 schema 破坏性迁移，数据文件可直接复用。

### 四、验证记录

- 全量测试：每完成一个功能提交后运行 `pytest tests -q`，最终 **285 passed**（基线 251）。
- 真实 HTTP 验证（独立端口，不干扰正在运行的实例）：
  - 无 token → `401`
  - 错误 token → `401`
  - 正确 token → `200`（12,757 字节日历数据）
- 打包验证：`dist/LocalDigest_20261203_v0.3.5/`，`python tools/package.py` 一次完成全量测试、PyInstaller 构建与产物验收；`ACCEPTANCE.txt` 全部 PASS（主程序 18 MB、BUILD_INFO 版本一致、QML 与轻量权重齐全、2692 个模块入包、未混入 sklearn/scipy，numpy 仅作 OCR 按需依赖）。
- 本次会话权限非管理员，exe 的 `requireAdministrator` manifest 使自动启动验证返回 WinError 740；**端口假启动修复需在管理员会话中启动 exe 后复核**（步骤见下）。源码侧的 HTTP 鉴权已用独立端口真实验证。
- 运行中的旧实例未被修改；源码改动需要重新打包才会在 exe 中生效。

#### 打包版运行复核步骤（管理员终端）

```bat
cd /d "C:\Users\Xuchaoyuyuyu\Desktop\LocalDigest_干净版\dist\LocalDigest_20261203_v0.3.5"
set LOCALDIGEST_TOKEN=verify123
LocalDigest.exe
```

另开终端检查（预期 401 / 401 / 200）：

```bash
curl -s -o /dev/null -w "%{http_code}\n" "http://127.0.0.1:8766/calendar.ics"
curl -s -o /dev/null -w "%{http_code}\n" "http://127.0.0.1:8766/calendar.ics?token=wrong"
curl -s -o /dev/null -w "%{http_code}\n" "http://127.0.0.1:8766/calendar.ics?token=verify123"
```

同时查看产物目录 `logs/localdigest.log`：只有端口真正监听后才会出现「日历订阅服务已启动」；若启动失败应看到明确的错误行而非静默成功。

### 五、明确未做

- 未强制订阅 token（保持局域网旧用法兼容）。
- 未迁移账号目录、未删除旧明文密钥、未清理旧快照。
- 未实现独立分类器（P3）与向量检索（P4）。
- 未提交 3 个历史未跟踪文档（`LocalDigest跨机测试文档.md`、`多角色体验评估与改进建议.md`、`项目代码全解析与模块化完成度评估.md`）。
