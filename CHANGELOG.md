# LocalDigest 变更说明

## 未发布 · 手机日历同步（Tailscale + CalDAV VEVENT / URL 订阅）

> 2026-12-07 起分批落地；默认全部关闭，不开启时行为与 v0.3.13 完全一致。
> 最终形态按用户决策定为「电脑 SQLite 为唯一权威源、手机只读看板、不要手机回写回滚」。

### 新增
1. **私有 CalDAV 服务**：`tools/caldav/{radicale.conf,rights}` + `data/radicale/`（凭据不入库），仅监听 Tailscale 虚拟网卡 IP；`install-task.ps1` 同步注册 `LocalDigest-CalDAV` 开机自启。正式事件集合 `localdigest-events`（测试集合已清理）。
2. **三种接入方式**（设置→推送渠道→手机日历，连接模式下拉）：
   - **CalDAV 账户（推荐）**：手机系统日历原生连 `localdigest-events` 事件集合；电脑→手机写 **VEVENT（含 VALARM 提前 15 分钟）**，小米/鸿蒙原生日历直接显示；
   - **URL 订阅**：复用 `/calendar.ics?token=...`，只读、手机删不掉电脑数据；
   - **本地 ICS 文件**：一键导出到下载目录，一次性快照。
3. **完成态用标题前缀 `[已完成]` 表达**（VEVENT 在手机日历没有勾选框）；UID 不变，手机刷新是更新同一条而非新增。请在电脑 GUI 勾选完成。
4. **手机→电脑回写（uplink）默认关**（"不要回滚"）：手机删日程不软删电脑待办，下轮下行会把该条目重新推送（复活）。上行逻辑保留但需显式开启才生效。
5. **待办表加三列**：`caldav_uid` / `caldav_synced_at` / `caldav_remote_modified`，均带默认值、迁移幂等，老库零中断。
6. **推送设置**：`deadline_enabled`（默认开）、`lead_minutes`（默认 60，限幅 1~1440）、`on_change_enabled`（变更实时推送，默认关、不受免打扰约束）；WxPusher/Server酱/PushPlus 三渠道保留，仅标题+时间过第三方服务器。
7. **变更钩子**：`todos/store_sync.py`、`approval.py`、`llm/pipeline.py` 的建/改/删路径统一经 `sync.hooks.notify`，同步层未注册时零副作用。
8. **设置页重排**：推送渠道页拆为「通知渠道 / 提醒规则」两块；原「日历订阅」页改名「手机日历」，加连接模式下拉、动态表单、测试连接、一键复制与手机端操作提示。

### 修复
- 真实待办 ID 是带 `#`/`:` 的长哈希，直接作为 CalDAV 资源名会被 Radicale 以 HTTP 400 拒绝，导致「集合可访问但手机日历没有事项」。现在对长/特殊字符 ID 生成稳定的短 SHA-256 UID（`ld-...@localdigest`），短 ID 仍保持原格式。
- 修复 `RemoteItem.uid` 误把资源路径的 `.ics` 后缀算进 UID、导致下一轮全量下行把刚写入条目当孤儿删除的问题。
- 「测试连接」现在同时显示集合内日程条数；集合为空时会直接提示检查下行开关并重启程序。
- VEVENT 的 `STATUS` 修正为 RFC 5545 合法的 `CONFIRMED`（`COMPLETED` 只属于 VTODO），完成态仅用 `[已完成]` 前缀表达；已完成条目不附带 VALARM，避免过滤或误提醒。

### 兼容与提醒
- 安卓（Redmi K40）MIUI 日历原生支持 CalDAV 账户导入（V12.0.6.9+）与 URL 订阅；VEVENT 才能被系统日历显示，VTODO 不行——本版下行已全面改为 VEVENT。
- 无截止时间的待办不进日历；电脑需开机才能同步，关机时手机显示上次快照。
- Radicale 只监听 Tailscale 地址，公网不可达；实测 http + Tailscale 已可用，如需 HTTPS 域名可在 tailnet 后台开启 Tailscale Serve 后改回 `127.0.0.1`。
- 全量测试与 QML 探针见当次验证结果。

## v0.3.13 — 待办「未完成」筛选、微信缩略图 OCR 守卫与监听实时中止（2026-12-06）

> 在 v0.3.12 基础上增量发布。

### 修复与新增

1. **待办筛选新增「未完成」**：`TodosView` 筛选栏新增 `active`（未完成）按钮——数据层 `get_todos` 早已原生支持、bridge 白名单已放行、空状态文案已备，此前只是未在筛选栏暴露（「全部」会混入已完成项）。顺序：今天/本周/逾期/未完成/全部/已完成。
2. **微信缩略图 OCR 守卫**：微信图片原图只在用户点开后才落盘（`Img/<md5>.dat/_h.dat`），此前只拿到缩略图 `_t.dat`/Thumb 时 OCR 出乱码也算「成功」送判定 → 误判 ignored 且永不重试。现在仅缩略图时按富化失败处理（`wechat_image_thumb_only`），消息保持 pending 指数退避，原图落盘后下一轮自动重出高清 OCR。真实案例：名单图 57 字乱码（缩略图）→ 重试后 247 字完整名单并出审批。
3. **监听范围实时中止**：`collect_once` 新增 `scope_provider`（后台循环传入实时读取）——扫描中途用户清空/取消监听范围时，本轮立即中止，剩余消息不判定、不调 LLM（省 token、不再产生新审批）；单会话被移出则只跳过该会话；批量判定模式中止后不再送簇。修复「清空数据 + 取消监听后进行中的轮次仍把全部历史消息送 API」的问题。
4. **QML 弃用警告修复**：`ApprovalCard` 长文本折叠的 `onClicked` 改为显式 `function(mouse)` 声明（Qt6 弃用信号参数注入），消除运行时警告。

### 兼容与提醒

- 无数据库 schema 变更；缩略图守卫依赖已有的 mark_failed 指数退避机制（60s 起步、封顶 600s）。
- 微信图片如需完整 OCR，发送后在微信客户端点开一次大图即可，无需其他配置。

## v0.3.12 — QQ/微信附件读取、身份提醒标签与重判保护（2026-12-06）

> 在 v0.3.11 基础上增量发布。v0.3.11 的编辑弹窗限高、命中来源标签与标题质量闸门全部保留。

### 现象与根因（用户实测反馈）

1. QQ 发送附件和图片后均未被读取。
   - 发消息的群不在监听范围，消息根本不进处理链路（配置问题，非代码 bug）；
   - QQ 接收的附件**必须点「下载」才落盘**，`nt_data/File/` 只有缩略图，md5 定位必然 miss；
   - 名单 PNG 以「文件」形式发送走附件链路而非 OCR（发送方式问题）。
2. 微信附件功能未实现：采集 SQL 白名单只有 `local_type IN (1,34,3,43)`，文件消息（低 32 位 = 49 的 appmsg 位标志复合类型）不采集。
3. 群聊未设置身份时，名单图判定为 unavailable，审批界面只显示灰色「名单无法判断」，用户不知道要去设置身份。
4. 同一消息重新判定时（如附件下载后富化成功重试），`_record_analysis` 的 ON CONFLICT 无条件整行覆盖——pending 审批项可能被重判结果覆盖而「凭空消失」。

### 修复与新增

1. **附件按文件名兜底定位**：`media_locator.find_file_by_name()` 新增——md5 定位 miss 时按原始文件名在 QQ `FileRecv/`（各账号 nt_qq 两级布局）与微信 `xwechat_files/<wxid>/msg/file/<年-月>/`（URL 编码文件名）定位；`enrich` 的 file 分支接入兜底，日志提示「需先下载」。
2. **微信文件消息采集与读取**：`wechat_repo` 白名单 SQL 纳入 appmsg 复合类型（`(local_type & 4294967295) = 49`，文件默认采集、不随 include_media 开关）；`wechat_messages` 解析 appmsg XML，`<type>6</type>` 识别文件消息取 `<title>` 文件名（卡片/小程序等其他子类型仍按占位处理）；文件本体为明文，按名定位后走附件摘要。期间修复 SQL 中 OR/AND 优先级导致 min_time 失效的 bug（现有测试抓住）。
3. **占位消息规则层直丢**：`rules.py` 新增 placeholder 规则，`[文件]/[卡片]/[小程序]` 等占位文本不进 LLM。
4. **未设置身份提醒标签**：`qml_bridge` 命中来源派生新增「未设置群身份」橙色警告徽标；`ApprovalDetailPanel` 新增橙色提醒条，引导用户到设置→我的身份配置（依赖 `name_list_summary` 含「未设置」字样判定）。
5. **重判保护**：`pipeline._record_analysis` 落库时终态行（已批准/已屏蔽）绝不被覆盖，pending 项不允许被降级（同状态内的标题/时间更新仍允许）。

### 兼容与提醒

- 无数据库 schema 变更；判定、审批、判重逻辑不变，仅落库覆盖策略加保护。
- 微信文件消息默认采集（不需开微信图片识别开关）；附件定位依赖文件已落盘：QQ 需点「下载」、微信需客户端点开过文件。
- `.pptx/.msi` 等白名单外格式仍不支持摘要。
- 版本号统一为 0.3.12：`localdigest/__init__.py`、`pyproject.toml`、`tools/installer/LocalDigest.iss`。

### 验证

- 新增 `tests/test_wechat_file_attachment.py`（8）、`tests/test_locator_by_name.py`（6）、`tests/test_name_list_identity_hint.py`（4）、`tests/test_reanalysis_preserves_pending.py`（5）共 23 项。
- 全量 **384 passed**（v0.3.11 基线 352）；QML 探针通过。
- 真实微信库端到端验证：解析出 912 条文件消息，PDF 按名命中并抽出 6000 字。

## v0.3.11 — 编辑弹窗限高、命中来源标签与标题质量闸门（2026-12-06）

> 在 v0.3.10 基础上增量发布。v0.3.10 的平台隔离与日志加固、v0.3.9 的定时改期审批与钉钉内嵌图 OCR、v0.3.8 的判重豁免与原文链接交互全部保留。

### 现象与根因

1. 待办原文过长时，编辑弹窗被描述框与来源消息撑到屏幕外，保存/取消按钮够不到，只有最大化窗口才能关闭。
   - `AppDialog.qml` 面板高度直接取 `content.implicitHeight`，没有上限；表单主体与按钮同在一个不可滚动的 ColumnLayout。
2. 审批页已有「与我有关/无关/不确定」和「名单已选中/未选中」，但两者是独立信息，看不出「为什么有关」；正文点名的来源也没有单独标记。
   - 跨机测试（0.3.10）中 OCR 命中名单并显示「与我有关」，但界面没有说明命中来自图片还是正文。
3. 志愿者招募通知的标题被抽成「报名：现招募」，丢掉真正的活动名称。
   - 默认提示词把「报名」归到 `exam`，且只要求「简短中文标题、≤20 字」，未要求以活动/事项名称为主体；模型给出的 `title` 被直接采用，确定性规则能抽到的活动名没被用上。

### 修复

1. **编辑弹窗限高**：`AppDialog` 面板高度封顶（不超过窗口高度减边距），主体改为可滚动区，保存/取消固定在底部，右上角新增固定关闭入口（Esc 仍可关闭）；`AppTextArea` 增加 `maxHeight`；`EditSheet` 描述框限高 120px、来源消息区限高 132px，每条原文仍最多 2 行、超过 5 条显示「另有 N 条」。
2. **命中来源标签**：审批卡片与详情面板新增与「与我有关」正交的来源标签：`正文点名` / `图片名单命中` / `双重命中` / `群体包含` / `未命中` / `命中待核`，详情里附一行命中证据（如「正文点名：刘雨柔」「名单命中：刘雨柔」）。
   - 复用现有 `identity_relevance / related_points / name_list_result / name_list_matches / name_list_summary` 与身份别名在展示层派生；OCR 命中时**保留**原有「与我有关」，只额外加标签，不覆盖结论。
   - 不改库表、不改判定/审批/判重/过滤逻辑。
3. **标题质量闸门**：默认提示词修正——只有「报名考试/资格审核」才归 `exam`，志愿者招募与活动报名归 `activity`；标题必须以原文里的活动名/事项名为主体，禁止「报名/招募/通知/关于/请+动词」这类泛化开头；`pipeline._repair_generic_title()` 在模型给出泛化标题时用确定性规则从原文补回活动主体，改期消息优先沿用历史标题。示例消息标题现为：**浙江省高校校园足球联赛啦啦队志愿者招募**。

### 兼容与提醒

- 无数据库 schema 变更；判定链、审批流、判重与平台隔离行为保持原样；历史已生成的标题不会自动改，除非重新分析或手动编辑。
- 命中来源标签是展示层派生，只影响审批页显示；老记录按现有字段即时计算，无需迁移。
- 版本号统一为 0.3.11：`localdigest/__init__.py`、`pyproject.toml`、`tools/installer/LocalDigest.iss`（构建目录同步为 `dist/LocalDigest_20261206_v0.3.11`）。

### 验证

- 新增 `tests/test_edit_dialog_layout.py`、`tests/test_approval_hit_source.py`、`tests/test_title_quality.py`，覆盖弹窗限高结构、标签派生与正交性、招募标题改写。
- 全量 **352 passed**（v0.3.10 基线 335）；修改的 6 个 QML 文件静态检查无新增错误；`git diff --check` 通过。
- 打包验证版：`dist/LocalDigest_20261206_v0.3.11/`，验收报告 `ACCEPTANCE.txt` 各项 PASS。

## v0.3.10 — 平台隔离与日志可观测性升级（2026-12-06）

> 在 v0.3.9 基础上增量发布。v0.3.9 的定时改期审批与钉钉内嵌图 OCR 修复、v0.3.8 的判重豁免与原文链接交互全部保留。

### 现象与根因

1. 只勾选钉钉会话时仍会尝试打开 QQ/微信库；QQ 密钥缺失、明文库不存在后，每轮扫描报 `OperationalError: unable to open database file`，钉钉也跟着扫不了。
   - `core/adapters/qq_repo.py` 四处 `sqlite3.connect` 前没有 `is_file()` 守卫（微信/钉钉仓储都有），库缺失就抛异常。
   - `pipeline/adapters.py` 的 `QQWechatSource.peers()` 无条件先连 QQ 库，`only_peers` 只用于消息级过滤，没有做平台级短路。
   - 日志里的「每群独立时间段：已配置 1 个会话」只是时间段配置，不等于勾选了监听会话；两者混淆导致「配置 1 个会话却提示监听范围为空」。
2. 日志可读性差：内存行只有 `HH:MM:SS`、落盘行带完整日期；GUI「来源」靠正文前 32 字猜测；ERROR 无堆栈；同一错误每 60 秒刷屏；`analysis.log` 等大块明细不进 GUI。
3. 存储无按天归档、无过期清理、无总容量上限，7 个 topic 文件最坏约 420 MB；轮转在锁外执行，多线程有竞态；`LOCALDIGEST_LOG_DIR` 相对值按当前工作目录解析，换 CWD 启动日志会跑偏。
4. 导出日志对话框启动时报 `FileDialog: Cannot set as a selected file because it doesn't exist`：`currentFile` 指向了不存在的相对文件名，且 Qt 6.3+ 已废弃该属性。

### 修复

1. **按勾选平台隔离库访问**：勾选哪个平台就只打开哪个平台的库（只勾钉钉 → 完全不打开 QQ/微信；只勾 QQ → 不打开微信/钉钉；只勾微信 → 不打开 QQ/钉钉）。`qq_repo.py` 四处加缺失守卫；三个 source 方法按 `only_peers` 平台前缀短路；`collect.py` 按平台决定是否调用对应数据源；手动扫描失败改为明确的「手动扫描失败」日志并返回错误结果，不再冒泡成笼统的「后台线程异常」。
2. **日志显示加固**：内存与落盘统一为 `YYYY-MM-DD HH:MM:SS [LEVEL] 内容`；新增 `exception()` 在 5 处异常处理器附完整 Traceback；同内容日志窗口内限速（首次 + 「重复 N 次」摘要 + 恢复提示），处理 QQ 密钥缺失、明文库不存在、截获密钥计数三处刷屏源。
3. **日志存储加固**：保留 `10MB × 5` 与 `.1..5` 文件名契约；新增跨天归档到 `logs/archive/<topic>/`、14 天过期清理、200 MB 总预算（只淘汰备份/归档，不删活动文件）；写入纳入锁内消除轮转竞态；内存缓冲 3000 与 GUI 对齐；相对日志目录按程序目录解析。
4. **日志层级标签**：新增「采集 / 富化 / 判重 / 判定 / AI / 审批 / 写库 / 推送 / 解密 / 账号 / 配置 / 界面 / 影子库」层级，按调用模块自动绑定，`[富化`、`[判重`、`[审批` 等强特征前缀优先；GUI 日志页新增层级下拉筛选、行内层级徽标与层级统计。层级只进内存结构化数据，**不写入落盘文本**，既有 grep 习惯不变。
5. **GUI 日志页**：来源徽标改用真实 topic；新增暂停/继续（游标照常推进，恢复不补旧行）、导出当前筛选为 UTF-8 文件、打开日志目录；长行可展开。删除废弃的 `currentFile` 属性，FileDialog 警告消失。

### 兼容与提醒

- 无数据库 schema 变更；判定链与已解密 QQ 库扫描行为不变；topic 双写保持原样，`[TRACE msg#…]` / `[LLM-CALL]` 文本形态完全不变。
- 脱敏默认关；需要时在 `data/settings.json` 加 `"diagnostics": { "log_redact": true }`，开启后手机号、`sk-` 密钥、32 位以上 hex 掩码；关闭时日志与旧版字节级一致。
- 层级标签只在 GUI 内存视图里，老日志按文本特征推断显示；按你的决定不引入 JSON 存储，仍保持纯 txt。
- 平台隔离按「已勾选会话」生效，配置只对之后的扫描生效；日志「监听范围为空」提示已改为「会话时间段已配置但尚未勾选监听」。
- 版本号统一为 0.3.10：`localdigest/__init__.py`、`pyproject.toml`、`tools/installer/LocalDigest.iss`（构建目录同步为 `dist/LocalDigest_20261206_v0.3.10`）。

### 验证

- 新增 `tests/test_platform_isolation.py`（8 项）与 `tests/test_logging_improvements.py`（13 项），覆盖三平台单勾/混合、仓储缺失、source 短路、循环自恢复、日志格式/堆栈/限速/脱敏/轮转/归档/路径、层级解析与筛选。
- 全量 **335 passed**（v0.3.9 基线 315）。QML 四页离线自检：待办 3/3、审批 7/7、设置 13/13、日志 5/5。
- 打包验证版：`dist/LocalDigest_20261206_v0.3.10/`，验收报告 `ACCEPTANCE.txt` 各项 PASS。

## v0.3.9 — 定时改期必须审批与钉钉内嵌图 OCR 修复（2026-12-06）

> 在 v0.3.8 基础上增量发布。v0.3.8 的判重白名单、原文链接交互，v0.3.7 的写库与跨天判重修复全部保留。

### 现象与根因

1. 「晚自习请假」跨天同文消息没有每天各建一条，而是用最新消息的截止时间覆盖了旧待办，且没有进审批。
   - v0.3.8 的白名单标记只作用在扫描判重层，没有传到写库层；消息一旦被标为改期，`upsert_notice_todo()` 直接 `UPDATE todos SET due_at`，审批日志记为 `updated`（不属于待审批状态），因此既不新建也不进审批。
   - `event_key` 不含日期，`_find_event_todo()` 按 0.60 相似标题找旧待办，跨天同标题必然命中；待办清理逻辑还会按「同群 + 同截止 + 相似标题」把不同消息合并。
2. 钉钉志愿者群里的图片消息没有命中图片中的名字。
   - 富化阶段用富文本 `style.width/height`（气泡显示尺寸）去找 OCR 快照，而缓存图片的真实像素与之不同，日志反复出现 `inline_snapshot_miss`（718×1081、662×632、239×1691），消息在富化阶段就退避，根本没送进分类器，所以 `身份豁免 0 条` 只是结果不是原因。

### 修复

1. 白名单标记 `is_repeat_exempt` 从判重层一路传到判定 op：命中白名单的消息跳过改期归并与相似标题合并，每天各建一份待办；普通消息的判重与合并行为不变。
2. 所有生产链路上的截止时间修改先落 `pending_approval` 并记录 `correction_target_id`，**批准后才更新 `due_at`**；即使开启自动审批也照样进审批。直接调用 `upsert_notice_todo()` 的工具/脚本保留原有即时更新行为。
3. `_merge_pending_analysis()` 与「清理重复待办」增加来源隔离，只合并同一 `source_message_key` 的措辞变体，不再跨消息覆盖。
4. 钉钉内嵌图改从明文库 `im_image_info.mid → local_path` 取真实缓存图路径，注入 `Message.media_candidates`；富化时优先 OCR 消息关联图片（名单类图片优先），失败才回退原尺寸快照/缓存路径。

### 兼容与提醒

- 无数据库 schema 变更；未命中白名单的消息、QQ/微信媒体链路与判定链其余分支保持原样。
- 白名单配置仍为 `data/settings.json` → `dedup.exemptions`。日志显示「晚自习请假」的实际发送者并非 Q群管家，建议**发送者留空、只填群名 + 关键词**，避免条件过严不命中；配置只对之后的新扫描生效，历史被吞消息不会自动补建。
- 版本号统一为 0.3.9：`localdigest/__init__.py`、`pyproject.toml`、`tools/installer/LocalDigest.iss`（构建目录同步为 `dist/LocalDigest_20261206_v0.3.9`）。

### 验证

- 新增 `tests/test_repeat_correction_approval.py`、`tests/test_dingtalk_inline_image.py`，共 10 项：白名单消息每天各建、改期生成待审批且批准后才改时间、自动审批也走审批、来源隔离、钉钉关联图命中 OCR、快照失败回退等。
- 全量 **315 passed**（v0.3.8 基线 305）。QML 三页离线自检：待办 3/3、审批 7/7、设置 13/13。
- 打包验证版：`dist/LocalDigest_20261206_v0.3.9/`，验收报告 `ACCEPTANCE.txt` 各项 PASS。

## v0.3.8 — 定时通知判重豁免与原文链接交互（2026-12-06）

> 在 v0.3.7 基础上增量发布，v0.3.7 的写库失败修复与跨天判重修复全部保留。

### 新增能力

1. **定时通知判重白名单**。设置 → 扫描与提醒 → 定时通知判重豁免，可按「群号/会话显示名 + 发送者昵称或 UID + 正文关键词」配置，三项至少填一项，留空维度视为通配，最多 50 条。
   - 例：群 `测试`、发送者 `Q群管家`、关键词 `晚自习请假`。命中后该条消息跳过「同账号、同正文、12 小时内」这一层判重，每天定时发来的同一条通知各建一份待办；日志写 `[判重豁免 msg#...]` 便于核对。
   - 只豁免这一层：同一条消息的 `message_key` 幂等、正文变更重判、失败退避、待办层按来源消息合并等均保持原样；其他消息判重完全不受影响。
   - 配置落在 `data/settings.json` 的 `dedup.exemptions`；读取异常时按「未豁免」处理。只对配置之后的新扫描生效，历史上已被吞掉的消息不会自动补建。
2. **待办/审批原文里的链接可点击、可复制**。待办卡片「原文」、审批详情「消息原文」、编辑待办来源原文统一改用 `LinkText`：http/https 自动渲染为超链接，单击调用 `bridge.openUrl()` 用默认浏览器打开，右键复制该链接（原文含多个链接时全部换行复制）；非链接文本做 HTML 转义，避免尖括号被当成标签。不改动消息正文与数据库内容，只改变显示与交互。

### 兼容与回退

- 无数据库 schema 变更；旧 `settings.json` 没有 `dedup` 分组时行为与 v0.3.7 一致（白名单默认为空）。
- v0.3.5～v0.3.7 的密钥兼容、订阅 token 可选、DPAPI 存储、日志轮转、规则审计等均未改动；判定链其余分支保持不变。
- 版本号统一为 0.3.8：`localdigest/__init__.py`、`pyproject.toml`、`tools/installer/LocalDigest.iss`（安装包构建目录同步为 `dist/LocalDigest_20261206_v0.3.8`）。

### 验证

- 新增 `tests/test_dedup_exemption.py`、`tests/test_todo_source_links.py`；另修 `tools/qml_demo/demo_backend.py` 审批接口签名，恢复审批页离线自检。
- 全量 **305 passed**（v0.3.7 基线 293，新增判重豁免与链接交互用例）。
- 打包验证版：`dist/LocalDigest_20261206_v0.3.8/`，验收报告 `ACCEPTANCE.txt` 各项 PASS。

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
