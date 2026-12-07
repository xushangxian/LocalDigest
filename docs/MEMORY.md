# 项目记忆 · LocalDigest（本地聊天通知→待办桌面程序）

> 本文件从本次对话真实发生的改动中提取，只记录已落地的事实。生成日期：2026-12-06。
> 涉及两个并行目录：`LocalDigest_干净版/`（GUI 原项目，当前工作区）与 `LocalDigest_CLI/`（命令行独立副本，对话框1-4创建）。业务层改动两版同步。
> 对话框5（本次）另完成 GitHub Private 仓库首次上线。

## 当前状态
- 2026-12-07 定稿：手机日历同步（Tailscale + Radicale + **CalDAV VEVENT**）已落地、默认关闭。不装第三方 App；三方案并存（CalDAV 账户 / URL 订阅 / 本地 ICS）；完成态用 `[已完成]` 标题前缀；手机→电脑回写默认关（手机删日程会"复活"）。正式集合 `localdigest-events`。已修复长待办 ID 导致 Radicale PUT 400/空集合问题；服务端已有 5 条合法 VEVENT（`STATUS:CONFIRMED`、完成态标题前缀、已完成无提醒）；全量测试 **409 passed**。尚未提交/打包/升版本。
- 一句话现状：审批误判（名单图无本人仍进审批、同一消息拆成两条报名审批）已修复并清理历史；日历加入「HH:MM ————」时间分割线且历史待办 due_at 已按原文开始时刻修正；后台扫描把会话过滤下推到数据库层，单轮耗时 2.64s→0.4s（↓85%）；品牌图标全套换装；GitHub Private 仓库 `xushangxian/LocalDigest` 首次上线（248 文件）。
- 技术栈：Python 3.11 + SQLite + Ollama/OpenAI 兼容 LLM；GUI 原版 PySide6/QML（`LocalDigest.spec`），CLI 版纯标准库 `input()` 文本菜单（`LocalDigestCLI.spec`）；PyInstaller + Inno Setup 打包；版本库 git + GitHub API 推送（本机代理阻断 git push）。
- 最近改动模块（对话框5）：`localdigest/pipeline/collect.py`、`localdigest/llm/pipeline.py`、`localdigest/media/{dt_media_snapshot,enrich,signup}.py`、`localdigest/core/adapters/{wechat_repo,dingtalk_repo}.py`、`localdigest/pipeline/adapters.py`、`localdigest/gui/{qml_bridge,app,panel,qml_window}.py`、`localdigest/gui/qml/{CalendarView,AppSidebar}.qml`、`localdigest/gui/qml/{app.ico,logo.png,tray.png}`、`tools/{make_icons,push_via_api,fix_start_clock}.py`、`LocalDigest.spec`、`tools/installer/LocalDigest.iss`、`.gitignore`、`README.md`。
- 有无破坏性变更：无。新增函数/参数均带默认值并保留原路径；历史数据清理（主持名单、探索赛事子项改 ignored + 软删派生待办）前有 SQLite 备份 `data/digest.sqlite3.bak-审批误判清理-*`、`*.bak-开始时刻-*`。注意：对话框1-4之后工作区已由其他会话迭代至 v0.3.11（352 passed），那部分不属于对话框1-4改动。
- 下一步：按「先上线再重构」执行代码结构大规模改动，分 5 批、每批一个可回滚 commit + 编译冒烟：①删顶层重复 `pipeline/` → ②归档 `dingtalk-db-decrypt-main/` → ③`tools/` 分组 → ④补 `tests/` → ⑤模块分层归位；重构后推送仍需走 `tools/push_via_api.py`（代理阻断 git push）。另需撤销对话中明文 PAT 并重新生成、重新打包让 EXE/安装包图标生效。

## 变更日志（新的在最上面）

### 2026-12-07 · 手机日历双向同步（Tailscale + CalDAV/VTODO，未发布）
- `tools/caldav/radicale.conf` + `rights` + `data/radicale/`（凭据不入库）：私有 CalDAV 服务，仅监听 Tailscale IP `100.107.240.121:5232`，htpasswd + from_file RW；`install-task.ps1`/`uninstall-task.ps1` 同步注册/注销 `LocalDigest-CalDAV`。
- `localdigest/sync/` 新增：`caldav_client`（PROPFIND/GET/PUT/DELETE）、`service`（上行：COMPLETED→done、NEEDS-ACTION→重开、远端消失→软删，LWW）、`outbox`（下行 VTODO 单 UID + 防回环指纹）、`hooks`（业务层零依赖通知）。
- `todos/store.py` 加 `caldav_uid`/`caldav_synced_at`/`caldav_remote_modified` 三列（默认可空、MIGRATIONS 幂等、索引在迁移后建）。
- `settings.py` 新增 `get_sync_config()`；`get_push_config()` 增 `deadline_enabled`/`lead_minutes`/`on_change_enabled`；`facade.sync_config()` + `qml_bridge.saveSync()` + `savePush` 扩参；`SettingsView.qml` 推送渠道页新增开关组（QML 探针 0 消息）。
- `push/scheduler.py::push_once` 读 `deadline_enabled`/`lead_minutes`；变更推送在 `sync.service._on_todo_changed` 走现有三渠道，**不受免打扰**。
- 钩子接入：`todos/store_sync.py`（create/update/set_done/delete）、`approval.py`（建待办/改期/修改）、`llm/pipeline.py`（自动审批建待办）。
- `tools/caldav/make_test_ics.py`：按真实待办生成 `data/caldav_test_{localdigest,events,todos}.ics`；adb 推到 Redmi K40（100.106.199.117），MIUI 日历不注册 text/calendar 打开方式（预期内）；Radicale 单条目 PUT 201/GET 200 验证格式可用。
- 测试 +11：`test_sync_push_settings.py`(3)、`test_caldav_uplink.py`(4)、`test_caldav_downlink.py`(4)；全量 392→**403 passed**。
- 关键事实：Radicale 一个 PUT 只能含一个 UID；`MKCOL` 建的集合不能 PUT，必须 `MKCALENDAR`；Windows 文本写 ICS 会造 `\r\r\n` 破坏折行，必须写 bytes。
- 2026-12-07 17:30 修复：真实待办 ID 是带 `#`/`:` 的长哈希，直接作为 UID 时 Radicale PUT 400，导致「手机同步成功但集合 0 条」。现对长/特殊字符 ID 生成稳定短 UID `ld-<sha256前24位>@localdigest`；`RemoteItem.uid` 去掉 `.ics` 后缀，避免全量下行误删；测试连接显示条目数。手动全量下行 `put=5`，第二轮 `put=0/deleted=0`；全量 **409 passed**，QML 探针 0 消息。

### 2026-12-06 · 对话框5 · 审批误判修复 + 日历时间轴 + 后台降耗 + 品牌图标 + GitHub 上线
- `localdigest/pipeline/collect.py` — 名单核对后 `not_found` 强制走 ignored、覆盖 `identity_relevance=unrelated` / `relevance_reason` / `suggest_action`（徽章显示「与我无关」而非「不确定」），名单结论仍随 extra_analysis 留痕；新增 `_call_source()` 把监听范围 `only_peers` 下推到三个消息源，`TypeError` 回退兼容旧签名 Fake source → 完成。
- `localdigest/llm/pipeline.py` — 新增 `_signup_core_title()` / `_same_signup_core()` / `_merge_signup_siblings()`：去年份/引号冠名/届次/阶段词（含"截止"），用最长公共片段 + 相似度聚类同源报名子项，只保留报名那条、`event_day` 取最晚赛事日、note 合并 → 修掉「2026海上古城城市探索挑战赛」与「城市探索挑战赛报名截止」标题不同未归并的问题（两条→一条）→ 完成。
- `localdigest/media/dt_media_snapshot.py` — 快照门槛新增「非竖长图（高/宽 1.2~1.8）需 OCR 文本像名单才留存」，让 231×288 主持人大赛名单图入库；新增 `find_in_cache_by_size()` 按尺寸直查钉钉 resource_cache 即时 OCR 兜底 → 完成。
- `localdigest/media/enrich.py` — `inline_image` 分支在快照未命中时调用 `find_in_cache_by_size()` 即时 OCR → 完成（端到端验证判定 not_found）。
- `localdigest/media/signup.py` — 新增 `extract_start_clock()`（含上午/下午换算、跳过"截止"时刻）；`derive_event_todo()` 用真实开始时刻写 due_at，不再写死 23:59:59 → 完成。
- `localdigest/gui/qml_bridge.py` — `TodosModel` 新增 `TimeDividerRole`；`refreshCalendarDay()` 按 HH:MM 分组计算分割线、24 小时排序、无时刻归「全天」排末尾（`23:59`/`00:00` 视为无时刻）→ 完成。
- `localdigest/gui/qml/CalendarView.qml` — delegate 改 Column（显式透传 required roles）+ 时间分割线「15:30 ————」，同刻任务不重复分割线 → 完成（qmllint 仅旧警告）。
- `localdigest/core/adapters/wechat_repo.py` — `iter_wechat_messages(only_peers)` 按会话选 `Msg_<md5>` 表，实测 155557→9 条 → 完成。
- `localdigest/core/adapters/dingtalk_repo.py` — `iter_dingtalk_messages(only_peers)` SQL `cid IN(...)` 过滤，实测 1278→224 条；注释里真实群 cid 改通用示例脱敏 → 完成。
- `localdigest/pipeline/adapters.py` — `QQWechatSource` 的 `peers`/`wechat_messages`/`dingtalk_messages` 接受并透传 `only_peers`，`EmptySource` 兼容新签名；单轮耗时 2.64s→0.36~0.44s（↓85%），需处理消息数前后都是 8 条、无漏 → 完成。
- `data/settings.json`（本地，不入库）— `refresh_interval` 60→600（与设置页默认一致）→ 完成。
- `tools/fix_start_clock.py`（新建）— 历史活动待办 due_at 修正脚本（先备份 SQLite 再 UPDATE），表彰大会 23:59:59→15:30 → 完成（dry-run + 正式执行）。
- 历史数据清理（备份 `data/digest.sqlite3.bak-审批误判清理-*`）— 主持名单分析记录改 ignored 并标注「与我无关」、派生待办软删除；探索赛事子项改 ignored 只留报名 → 完成。
- `tools/make_icons.py`（新建）— 8× 超采样绘制「聚流成卡」标识（品牌蓝圆角底 + 白色对话气泡 + 三条汇聚横条 + 右上绿对勾），生成 `app.ico`（9 种尺寸 16–256）/ `logo.png` / `tray.png`（简化版）→ 完成。
- `localdigest/gui/qml/app.ico`、`logo.png`、`tray.png`（新建资源）— 窗口/任务栏图标、界面 LOGO、托盘简化版 → 完成。
- `localdigest/gui/qml_window.py` — `_make_icon()` 从 app.ico 加载，失败回退绘制同品牌色 → 完成。
- `localdigest/gui/app.py` — 新增 `_icon_from()` / `_tray_icon()`，托盘用 tray.png 简化版、legacy 窗口复用 app.ico → 完成。
- `localdigest/gui/panel.py` — `BrandMark` 换用 logo.png（缺资源回退文字）→ 完成。
- `localdigest/gui/qml/AppSidebar.qml` — 侧栏品牌位从「蓝底白字 L」换成 `Image { source: "logo.png" }` → 完成。
- `LocalDigest.spec` — EXE 段加 `icon='localdigest/gui/qml/app.ico'`；`tools/installer/LocalDigest.iss` 加 `SetupIconFile` → 完成。
- `tools/qml_demo/run_qml_demo.py` — `_make_icon()` 复用 app.ico，截图一致 → 完成。
- `.gitignore` — 新增 `.workbuddy/`、`.pytest_cache/`、`*.bak`、交接文档、探针截图（`tools/qml_pages/*_shot.png`）隔离，敏感数据零入库 → 完成。
- `README.md`（新建）— GitHub 项目主页：架构分层 / 本地运行 / 打包 / 隐私声明 / 杀软误报 → 完成。
- `tools/push_via_api.py`（新建）— 代理阻断 git push 时从 stdin 读 PAT（不落盘），先建初始 commit 再用 Git Data API（blob→tree→commit→ref）批量推送，`-z` 处理中文文件名 → 完成。
- 版本库 — `git init -b main`、身份 `小鱼 <2858578071@qq.com>`、4 commits、248 文件推送到 Private 仓库 `xushangxian/LocalDigest`，远端 tree 核验 248 blob、敏感文件为空 → 完成。

### 2026-11-21 · 对话框4 · 改期走审批 + 原文证据链（两版同步）
- `localdigest/todos/store.py :: SCHEMA / MIGRATIONS` — `analysis_log` 增量加 `is_correction`、`correction_target_id` 两列（SCHEMA 建表也加）→ 让审批行能记住「改的是哪条待办」→ 完成。
- `localdigest/llm/pipeline.py :: _record_analysis()` — 新增可选 `correction_target_id` 参数并写两列；用 `try/except sqlite3.OperationalError` 回退旧 17 列写法 → 支撑改期归档，同时兼容测试极简库（曾致 8 个测试 `no such column` 失败，修复后恢复基线）→ 完成。
- `localdigest/llm/pipeline.py :: _append_change_note()` — 签名加 `source_text` / `msg_time`，追加 `[MM-DD HH:MM 改期原文] 完整原文`，按全文去重 → 改期留「有理有据」证据链 → 完成。
- `localdigest/llm/pipeline.py :: upsert_notice_todo()` — 改期归并时以「待办现有 note」为累积基底、先并入 LLM 新 note 再追加本次原文 → 修掉「多次改期只留最后一次原文」的 bug，多次改期全部留痕、最新在前 → 完成。
- `localdigest/llm/pipeline.py :: apply_notices()` — 手动审批模式下对 `is_correction` 项预查目标待办 id（`_event_key` / `_find_event_todo`）并归档 → 批准时锁定目标，不依赖标题二次匹配 → 完成。
- `localdigest/approval.py :: _approve_correction()`（新增）+ `approve()` — 识别改期项后按 `correction_target_id` 定位原待办，`UPDATE` due_at + note、写 `notice_event_history`，**不新建重复待办**；目标已删则返回 `None` 降级为普通建新；读列用 `row.keys()` 保护 → 满足「改期走审批、批准后才改」需求 → 完成。
- `cli/feature_menus.py :: approval_menu()` + `_correction_target_titles()`（新增）— 审批队列改期项标注「【改期】→目标事件标题」，摘要列显示改期原文；补 `Path` import → 用户一眼看清同意后更新哪条 → 完成。
- `tools/verify_postpone_chain.py :: scenario_5_approval_chain() / scenario_6_note_evidence_chain()` — 从 4 场景扩至 6 场景 → 验证改期审批链与多次原文累积 → 完成（6/6 PASS）。
- 同步：上述 `store.py` / `pipeline.py` / `approval.py` / 验证脚本复制到 `LocalDigest_干净版/` → 两版业务层一致 → 完成。GUI QML 审批视图未改（本次仅 CLI 有 UI 改动）。
- `交接-新对话必读.md :: 第12节`、`README.md :: 8.4`、`.workbuddy/memory/2026-11-21.md` — 记录加固点与坑 → 完成。

### 2026-11-21 · 对话框3 · 多次延期链加固 + 验证脚本（两版同步）
- `localdigest/llm/pipeline.py :: recent_notice_titles()`（新增）— 改期消息的历史标题来源从 `analysis_log` 最近 5 条改为优先查 `notice_events` 表该群全部未完结事件，老库无索引时回退 → 修掉「原标题被 5 条无关通知挤出导致标题漂移→重复待办」边界 → 完成。
- `localdigest/llm/pipeline.py :: _find_event_todo()` — 归一化标题相似度阈值 0.75 改为从 settings 读（默认 0.60），加短标题保护（<3 字只精确匹配）→ 兼顾标题漂移兜底与防「会议」误并 → 完成。
- `localdigest/settings.py :: get_batch_config()` — 新增 `batch.title_similarity`（默认 0.60）→ 阈值可配置 → 完成。
- `localdigest/pipeline/adapters.py :: BackendJudge.analyze()` — 加可选 `history_titles` 参数并透传给 `analyze_message` → 让生产路径能喂历史标题 → 完成。
- `localdigest/llm/cluster.py :: judge_cluster()` — 加 `history_titles` 并注入合并提示词 → 批量路径也用原标题 → 完成。
- `localdigest/pipeline/collect.py :: _judge_and_store() / flush_pending()` — 判定前查历史标题并传入；`try/except TypeError` 保持自定义/Fake Judge 兼容 → 修掉生产路径 `collect.py` 从未传历史标题的漏洞 → 完成。
- `tools/verify_postpone_chain.py`（新建，4 场景）— 跨 19 天三次延期归并 / 标题漂移 0.6 兜底 / 改期 prompt 携带原标题 / 短标题不误并 → 把验证能力交到用户手里 → 完成（4/4 PASS）。
- 同步到 GUI 版 + 交接文档第 11 节、README 8.3 → 完成。

### 2026-11-21 · 对话框2 · 事件簇合并判定 + 自动监听（两版业务层同步）
- `localdigest/llm/cluster.py`（新建）— `group_messages()`（同会话 + ≤5 分钟窗口 + 延续词链）、`is_continuation()`、`has_correction()`、`build_cluster_context()`、`judge_cluster()`、`MERGE_PROMPT` → 让「通知→补充→更正」合成一条 → 完成。
- `localdigest/pipeline/collect.py :: collect_once()` — 新增 `batch_enabled` / `cluster_window` 参数；handler 改为收集器，扫描后 `flush_pending()` 分簇批量判定、按账号分组；`_judge_and_store()` / `_titles_for()` → 接入批量路径且保持判重台账不变 → 完成。
- `localdigest/pipeline/adapters.py :: BackendJudge.analyze_cluster()`（新增）— 用 `getattr` 探测，自定义 Judge 无此方法时回退逐条 → 向后兼容 → 完成。
- `localdigest/settings.py :: get_batch_config()`（新增）— `batch_enabled` 默认 True、`cluster_window` 默认 300 限幅 [10,3600] → 可开关、可关回逐条 → 完成。
- `localdigest/runtime/collector_loop.py :: run_round()` — 读 batch 配置并传给 `collect_once`（早退分支与主分支均改）→ 开关生效 → 完成。
- `cli/monitor.py`（新增）`MonitorController` — 后台线程定时「刷新→扫描」、`threading.Event` 优雅启停、每轮独立 `terminal_logging()`、源库无变化明确提示 → 解决「不刷新读不到新消息」→ 完成。
- `cli/flow.py :: _Tee` — 加引用计数 + 锁，支持并发/嵌套 install/restore → 自动监听与主线程完整流程共存不串状态 → 完成。
- `cli/app.py` — 主菜单加【8 自动监听】、`_shutdown_monitor()`、正常退出与 Ctrl+C 均停线程 → 完成。
- `cli/settings_menu.py :: edit_batch()`（新增）— 设置向导加「9 消息合并判定」项 → 用户可切换 → 完成。
- 同步 `cluster.py` / `collect.py` / `adapters.py` / `collector_loop.py` / `settings.py` 到 GUI 版；README、交接文档第 10 节更新 → 完成。
- 端到端重放三条研讨会消息 → 3 条聚 1 簇、1 个待办（海洋楼 B305）、0 失败；逐条回退路径保持 → 完成。

### 2026-11-21 · 对话框1 · 去 GUI 化 + 新建独立命令行项目 LocalDigest_CLI
- `C:/Users/Xuchaoyuyuyu/Desktop/LocalDigest_CLI/`（新建）— 完整独立副本：复制 `localdigest/` 源码（剔除 `gui/`）、`.venv`（1.3G）、`data/`、`tools/`、`models/`、`.env` 等配置 → 脱离原项目可独立运行 → 完成。
- `localdigest/__main__.py` — 从 import GUI 改为启动 CLI → `python -m localdigest` 走命令行 → 完成。
- `.env :: LOCALDIGEST_DATA_DIR / LOCALDIGEST_LOG_DIR` — 留空改用相对程序目录 → 避免换工作目录读错数据 → 完成。
- `cli/__init__.py`、`cli/ui.py`、`cli/flow.py`、`cli/settings_menu.py`、`cli/feature_menus.py`、`cli/app.py`（新建）— 纯标准库数字菜单（1 完整流程 / 2 单轮扫描 / 3 待办 / 4 审批 / 5 设置 / 6 账号解密 / 7 日志 / 0 退出）、五阶段流程逐步打印 → 去 GUI 化、流程透明 → 完成。
- `cli/flow.py :: terminal_logging() / _Tee / run_full_flow() / show_configuration()` — 只包装 `runlog.log` 一个函数（初版同时包装 warn/error 致递归参数错乱，已修），保留落盘 + 打终端，`detail` 不刷屏；修 openai 后端误显示 ollama 模型名 → 完成。
- `run_cli.py`（新增）— 源码启动入口 → 完成。
- `LocalDigestCLI.spec`、`tools/build_cli.py`、`tools/installer/LocalDigestCLI.iss`、`一键运行.bat`、`一键打包.bat`、`README.md`（新增）— 便携版 + 标准安装包双方案（CLI 版 `console=True`、带 UAC）→ 完成（dry-run 通过）。

## 待办
- [ ] 【对话框5·最高优先】代码结构大规模改动，按「先上线再重构」分 5 批、每批一个可回滚 commit + 编译冒烟：①删顶层重复 `pipeline/` → ②归档 `dingtalk-db-decrypt-main/` → ③`tools/` 分组（release/dev/qml_probe/maintenance）→ ④补 `tests/`（修正 pyproject 的 testpaths）→ ⑤模块分层归位（core/pipeline/runtime/facade/ports/gui）。
- [ ] 【对话框5】撤销对话中明文发出的 PAT（GitHub Settings → Developer settings → Tokens (classic) → Revoke）并重新生成；以后推送继续用 `tools/push_via_api.py`（stdin 读 token）。
- [ ] 【对话框5】重新打包（`.venv/Scripts/python.exe tools/build_release.py`）让 EXE / 安装包快捷方式图标生效（源码运行时已立即生效）。
- [ ] 【对话框5】历史库里重复的「城市探索挑战赛开展」审批此前被拒绝后残留，如需彻底清理可手动核对；新判定已走归并逻辑。
- [ ] GUI 版 QML 审批视图增加【改期】标注与目标事件显示（数据字段 `is_correction` / `correction_target_id` 已就绪，仅 UI 未改）。
- [ ] GUI 设置页增加「消息合并判定」开关与 `title_similarity` 可调项（默认值已生效，缺 UI）。
- [ ] 用生产库真实数据端到端重放三条研讨会消息（当前验证用同内容构造消息在隔离库完成）。
- [ ] 确认是否同步顶层 `pipeline/collect.py` 旧副本（接口 6 参、生产不引用；对话框3判定不同步；对话框5已把它列为结构重构第①批待删，需随重构一并确认）。
- [ ] 换机后先执行【6 账号与解密 → 解密当前账号】重抓密钥（DPAPI 绑定本机）。

## 已否决（别重复提）
- 【对话框5】审批合并「合并成一条报名+赛事」「两条都保留」→ 选「只保留报名那条」，赛事日进 event_day、名单命中后再派生活动审批。
- 【对话框5】日历时间来源「仅对新消息生效」「用现有 due_at（都为 23:59:59）」→ 选「解析原文开始时刻并重跑历史修正」。
- 【对话框5】结构调整范围「UI 界面信息架构」「仅仓库与文档结构」→ 选「对代码进行大规模改动」。
- 【对话框5】上线与重构顺序「先重构再上线」「只要计划先不执行」→ 选「先上线再重构」。
- 【对话框5】GitHub 认证「生成 SSH Key」「安装 gh CLI」→ 选 HTTPS + PAT；仓库可见性「Public」→ 选 Private。
- 【对话框5】git push 通道：schannel 后端 / OpenSSL 后端直推 github.com → 本机代理 CONNECT 502 / SSL EOF 全部失败；改用 GitHub API 推送（`tools/push_via_api.py`），不走 git 协议。
- 【对话框5】图标初版渲染层序（底部加深带 paste 成独立碗状色块）→ 弃用；改 alpha 合成正确层序（圆角底 → 加深带 → 气泡/横条/徽记）。
- 轻量 CLI 层（新项目只 import 原项目包）→ 被「完整独立副本」取代，用户要脱离原项目独立运行。
- 桌面中文名 `LocalDigest_命令行版` / 项目内子目录 → 选了桌面同级 `LocalDigest_CLI`，路径短、平级清晰。
- 配置向导+单次运行 二选一 / 常驻自动循环（B）/ 纯手动（A）→ 选「两者都要」+「C 混合可开关」，单项入口与自动监听并存。
- 合并方案「先做规则归并不动 LLM」「只修提示词+接批量」→ 选三层完整方案（事件簇 + batch + 写库归并）。
- 改动范围「只改 CLI」「只改 GUI」→ 选两版业务层同步。
- 改期触发「改期强制走审批」「加独立开关」→ 选仅 `auto_approve=false` 走审批，保持默认行为。
- 改期原文格式「只追加原文不带时间」「原文存独立字段」→ 选时间戳+原文追加到 note。
- 审批展示「只加标签」「不改展示」→ 选标签 + 显示原文 + 目标事件。
- 单独调高相似度阈值到 0.75 以上 → 误合并风险高；采用「标题来源加固 + 可配置 0.6 + 短标题保护」组合。
- 同步顶层 `pipeline/collect.py` 死副本 → 它是旧版（接口 6 参、生产不引用），改它反而制造不一致（对话框5改列为结构重构待删项）。
- 用 PowerShell `Copy-Item -Recurse` 复制中文路径目录 → 中文乱码 + 目标已存在时嵌套复制；改用 bash `cp -r`（且先 `rm` + `sleep 1`）。

## 常用命令
- 运行 CLI：`cd "$USERPROFILE/Desktop/LocalDigest_CLI" && .venv/Scripts/python.exe run_cli.py`（等价：`.venv/Scripts/python.exe -m localdigest`）。
- 运行 GUI 原版：`cd "$USERPROFILE/Desktop/LocalDigest_干净版" && .venv/Scripts/python.exe run_localdigest.py`。
- 延期/改期验证（6 场景）：`.venv/Scripts/python.exe tools/verify_postpone_chain.py`（期望 6/6 PASS）。
- 测试基线（GUI 版；tests 需从 `C:/Users/Xuchaoyuyuyu/Desktop/graduationproject - 副本 (2)/localdigest/tests` 临时复制，跑完清理）：`.venv/Scripts/python.exe -m pytest tests -q --disable-warnings --basetemp=./.pytest_tmp2 -p no:cacheprovider`。对话框4末基线为 `12 failed / 360 passed / 1 skipped`（之后会话升至 352 passed，非对话框4改动）。
- 打包 CLI 便携版：`一键打包.bat` 或 `python tools/build_cli.py --dry-run`（正式用 `LocalDigestCLI.spec`）；GUI 版用 `LocalDigest.spec` / `一键打包.bat`。
- 安装包：Inno Setup 编译 `tools/installer/LocalDigestCLI.iss`（CLI）/ `LocalDigest.iss`（GUI）。
- 语法检查：`.venv/Scripts/python.exe -m py_compile localdigest/llm/pipeline.py localdigest/approval.py localdigest/todos/store.py cli/feature_menus.py tools/verify_postpone_chain.py`。
- 【对话框5】API 推送（git push 被代理阻断时）：`echo <新PAT> | .venv/Scripts/python.exe tools/push_via_api.py`（token 从 stdin 读、不落盘；勿再把 PAT 明文发到对话里）。
- 【对话框5】历史开始时刻修正：`.venv/Scripts/python.exe tools/fix_start_clock.py --dry-run`（先试运行）→ 去掉 `--dry-run` 正式执行（自动备份 SQLite）。
- 【对话框5】图标重生成：`.venv/Scripts/python.exe tools/make_icons.py`（输出 app.ico / logo.png / tray.png 到 `localdigest/gui/qml/`）。

## 标签
#去GUI化 #CLI菜单 #事件簇合并 #批量判定 #自动监听 #延期链 #改期审批 #原文证据链 #双版同步 #验证脚本 #审批误判修复 #名单OCR #同源报名归并 #日历时间分割线 #开始时刻解析 #后台降耗 #peer过滤下推 #品牌图标 #GitHub上线 #API推送
