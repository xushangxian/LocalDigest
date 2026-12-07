# LocalDigest 手机日历同步改进计划

> 状态：计划稿，尚未实施  
> 基线分支：`feat/calendar-sync-improvements`（从 `fix/experience-hardening` 创建）  
> 记录日期：2026-12-07  
> 适用版本：v0.3.13 未发布改动

---

## 1. 背景与当前状态

当前已经完成“电脑 → 手机”的日历同步：

- 电脑端 SQLite 是唯一权威数据源；
- Radicale 运行在 Tailscale 地址 `http://100.107.240.121:5232/`；
- 正式事件集合为 `localdigest-events`；
- 下行写入的是 **VEVENT**，因此小米/鸿蒙原生日历可直接显示；
- 手机端没有安装第三方 App；
- 手机→电脑回写（本文称“回滚/上行”）默认关闭；
- 已完成待办目前也会推送到手机，标题前缀为 `[已完成]`。

当前用户实测结果：

- GUI「测试连接」显示集合可访问；
- 手机端 CalDAV 账户同步成功；
- 浏览器访问集合地址可访问；
- 修复长 UID / `.ics` UID / `STATUS:COMPLETED` 后，服务端已有 5 条合法 VEVENT；
- 手机端“能看到事项”的问题已经解决。

当前实现的关键文件：

| 文件 | 作用 |
|---|---|
| `localdigest/settings.py` | `get_sync_config()`，连接模式、上下行开关 |
| `localdigest/facade.py` | 后台线程启动、设置暴露 |
| `localdigest/todos/ics.py` | ICS / VEVENT 生成 |
| `localdigest/sync/outbox.py` | 电脑→手机下行 |
| `localdigest/sync/service.py` | 手机→电脑上行（目前只识别 VTODO，不适用于 VEVENT） |
| `localdigest/sync/caldav_client.py` | CalDAV PROPFIND/GET/PUT/DELETE |
| `localdigest/gui/qml_bridge.py` | GUI 设置槽、连接测试、连接信息 |
| `localdigest/gui/qml/SettingsView.qml` | 「推送渠道」「手机日历」设置页 |
| `tools/caldav/radicale.conf` | Radicale 服务配置 |

---

## 2. 本轮要解决的用户问题

### 问题 A：手机上的“已完成事项”越来越多

用户反馈：

- 手机日历中已经完成的事项只能手动删除；
- 没有批量删除入口；
- 已完成事项太多会把日历塞满；
- `[已完成]` 标题前缀不好看。

结论：

- 手机日历更适合展示“未来要做的事”，不适合承担历史归档；
- 默认应**不向手机推送已完成事项**；
- 电脑端标记完成后，应从手机日历中移除对应 VEVENT；
- 电脑数据库仍保留完成记录，不丢失历史。

### 问题 B：如果开启“回滚/手机→电脑回写”，能否支持批量删除？

术语统一：

| 术语 | 含义 |
|---|---|
| 下行 | 电脑 → 手机 |
| 上行 / 回滚 | 手机 → 电脑写回 |
| 复活 | 手机删除了日程，但电脑再次下行把它推回手机 |
| 软删 | 电脑 SQLite 中 `removed=1`，记录仍在 |

结论：

- 技术上可以实现“手机删除 → 电脑软删”；
- 但目前**不能直接打开现有 `uplink` 开关**；
- 现有 `service.py` 的上行逻辑只识别 VTODO，而我们手机日历里是 VEVENT；
- 如果在当前代码上直接打开上行，可能把已同步待办误判为“手机端已删除”，造成批量误删；
- 因此上行必须重写，并加入误删保护。

### 问题 C：“是否应该单独建一个日历”是什么意思？

CalDAV 账户下可以有多个“日历集合”。类比：

- CalDAV 账户 = 一个抽屉；
- 日历集合 = 抽屉里的不同本子；
- 每个本子可以有自己的颜色、显示开关、同步开关。

当前只有一个本子：

```text
localdigest-events
```

“单独建一个日历”指再建一个本子，例如：

```text
localdigest-events    ← 未完成待办，默认显示
localdigest-done      ← 已完成待办，可选显示
```

手机日历里就可能看到两个日历：

- 平时只看 `LocalDigest`；
- 需要查历史时打开 `LocalDigest-已完成`；
- 不想看完成项就隐藏它；
- 不必在标题里写 `[已完成]`。

但风险是：小米日历是否稳定展示同一 CalDAV 账户下的多个日历，需要真机验证。若不支持，应退化为“不同步已完成”，不要硬做双日历。

---

## 3. 设计原则

1. **电脑 SQLite 仍是唯一权威源**  
   手机端主要是只读看板。任何手机写回都必须是显式、受保护、可回滚的。

2. **默认简单、高级可选**  
   默认行为应是：只同步未完成的、有截止时间的待办。  
   已完成同步、双日历、手机删除回写都作为可选项。

3. **不污染标题**  
   默认移除 `[已完成]` 前缀。  
   如果必须展示完成态，优先用单独日历/颜色，而不是改标题。

4. **误删保护优先于同步效率**  
   手机端删除可能有三种含义：用户真删、同步异常、账户临时不可用。  
   必须确认多轮后才写回电脑。

5. **不扩大云暴露面**  
   继续走 Tailscale + Radicale，不上第三方日历云。

---

## 4. 目标功能

### 4.1 已完成事项处理策略

新增设置：

```text
sync.completed_policy
```

| 值 | 含义 | 推荐默认 |
|---|---|---|
| `hide` | 不同步已完成；电脑上勾完成后，删除手机端 VEVENT | ✅ 推荐 |
| `recent` | 只同步最近 N 天完成的待办 | 可选 |
| `all` | 同步全部已完成 | 不推荐 |
| `separate` | 已完成写入单独日历集合 | 二期可选 |

配套设置：

```text
sync.recent_done_days = 30
sync.done_calendar_url = ""
```

默认值：

- `completed_policy = hide`
- `recent_done_days = 30`
- `done_calendar_url = ""`

### 4.2 手机删除回写策略

新增设置：

```text
sync.phone_delete_policy
```

| 值 | 含义 | 推荐默认 |
|---|---|---|
| `ignore` | 手机删除后，下轮下行复活 | ✅ 推荐 |
| `soft_delete` | 手机删除后，电脑端 `removed=1` | 可选 |

配套安全设置：

```text
sync.uplink_confirm_rounds = 2
sync.uplink_max_deletes_per_round = 10
```

建议规则：

- 连续 2 轮 PROPFIND 都检测不到该 UID，才视为“手机删除”；
- 单轮软删超过 10 条时暂停，写 runlog，等待用户确认；
- 远端列表为空时不能直接判定“全部删除”，必须先确认集合本身可访问且不是临时网络异常；
- 手机端 VEVENT 没有完成状态，所以上行只能支持“删除→软删”，不支持“勾选完成→电脑完成”。

### 4.3 单独已完成日历（可选）

新增集合：

```text
localdigest-done
```

启用条件：

- `completed_policy = separate`
- `done_calendar_url` 指向该集合
- 小米/鸿蒙日历真机验证可显示多个 CalDAV 日历

写入规则：

| 待办状态 | 主日历 `localdigest-events` | 已完成日历 `localdigest-done` |
|---|---|---|
| 未完成 | 写入/更新 | 删除 |
| 已完成 | 删除 | 写入/更新 |
| 重新打开 | 写回主日历 | 删除 |

注意：

- 不再使用 `[已完成]` 标题前缀；
- 日历本身承担分类；
- 若手机不显示第二个日历，回退到 `hide` 策略。

---

## 5. 设置页设计

### 5.1 「手机日历」页新增内容

在原连接模式（CalDAV 账户 / URL 订阅 / 本地 ICS / 关闭）下新增：

```text
已完成事项处理：
  [不同步（推荐） ▾]
  不同步 / 最近N天 / 全部同步 / 单独日历

最近天数：
  [30] 天

手机删除日程：
  [忽略并复活（推荐） ▾]
  忽略并复活 / 电脑软删

回写安全：
  连续检测 [2] 轮后生效
  单轮最多软删 [10] 条
```

当选择「单独日历」时显示：

```text
已完成日历 URL：
  http://100.107.240.121:5232/localdigest/localdigest-done/
  [测试连接] [一键复制]
```

### 5.2 提示文案

建议显示：

```text
默认只同步未完成的、有截止时间的待办。
电脑上勾选完成后，手机日历中的对应日程会自动消失。
VEVENT 没有“完成”状态，手机日历不能勾选完成。
若开启“手机删除→电脑软删”，请谨慎：连续多轮检测不到才会生效。
```

### 5.3 移除的文案

移除或淡化：

```text
[已完成] 标题前缀
```

理由：默认不同步已完成，不再需要前缀。

---

## 6. 数据结构变化

### 6.1 配置字段

`settings.get_sync_config()` 新增：

```python
{
    "completed_policy": "hide",        # hide/recent/all/separate
    "recent_done_days": 30,
    "phone_delete_policy": "ignore",   # ignore/soft_delete
    "uplink_confirm_rounds": 2,
    "uplink_max_deletes_per_round": 10,
    "done_calendar_url": "",
}
```

旧配置兼容：

- 缺字段时全部使用上述默认值；
- 老配置里的 `uplink=true` 不再直接作为“立即允许回写”；
- 必须迁移到 `phone_delete_policy=soft_delete` 才生效，避免误删。

### 6.2 待办表字段

建议新增两列（带默认值，迁移幂等）：

```sql
caldav_missing_rounds INTEGER DEFAULT 0
caldav_last_remote_seen_at TEXT
```

用途：

- `caldav_missing_rounds`：连续多少轮在远端检测不到；
- `caldav_last_remote_seen_at`：最后一次确认远端存在的时间。

用途是防止一次性网络抖动导致误删。

---

## 7. 同步算法

### 7.1 下行：电脑 → 手机

输入：

- 本地待办列表；
- `completed_policy`；
- `recent_done_days`；
- `done_calendar_url`。

步骤：

1. 计算“期望同步集合”：
   - `hide`：未完成 + 有 due_at；
   - `recent`：未完成 + 最近 N 天已完成 + 有 due_at；
   - `all`：全部 + 有 due_at；
   - `separate`：未完成写主集合，已完成写 done 集合。
2. 对每条期望同步的待办：
   - 生成 VEVENT（不再加 `[已完成]` 前缀）；
   - 若远端不存在或本地更新晚于指纹，则 PUT；
   - 更新 `caldav_uid`、`caldav_synced_at`。
3. 对远端存在但不在期望集合中的 UID：
   - DELETE；
   - 这包括“电脑上刚标完成，需从手机移除”的条目。
4. 不上云的聊天原文仍然不写进 DESCRIPTION；
   - 当前只写标题、截止时间和备注，保持现状。

### 7.2 上行：手机 → 电脑

只有满足全部条件才执行：

```text
mode == caldav
caldav_enabled == true
phone_delete_policy == soft_delete
远端集合可访问
```

步骤：

1. 用 `event_url` 获取远端 VEVENT UID 集合（修复当前 `caldav_url` 与 `event_url` 不一致的问题）。
2. 解析 VEVENT UID，不再尝试解析 VTODO 完成状态。
3. 对每个本地已同步 UID：
   - 若远端存在：`caldav_missing_rounds = 0`，更新 `caldav_last_remote_seen_at`；
   - 若远端不存在：`caldav_missing_rounds += 1`。
4. 当 `caldav_missing_rounds >= uplink_confirm_rounds` 时：
   - 软删本地待办：`removed=1`、`removed_at=now`；
   - 写 runlog。
5. 若本轮候选删除数超过 `uplink_max_deletes_per_round`：
   - 整轮暂停；
   - 记录 runlog；
   - 不修改任何本地数据。
6. 若远端返回 0 条：
   - 只有在 `caldav_last_remote_seen_at` 不为空，且连续多轮仍为 0 时才允许批量删除；
   - 首次遇到 0 条只记录警告。

### 7.3 防回环

继续沿用：

- `caldav_uid`
- `caldav_synced_at`
- `caldav_remote_modified`

新增：

- `caldav_missing_rounds`
- `caldav_last_remote_seen_at`

防回环规则：

- 下行写入后更新 `caldav_synced_at`；
- 上行读到远端存在时清空 missing rounds；
- 不把 VEVENT 的 `STATUS:CONFIRMED` 当作完成状态；
- 不使用手机日历标题前缀判断完成。

---

## 8. 实施批次

| 批次 | 内容 | 主要文件 | 验收 |
|---|---|---|---|
| 0 | 新建分支、写本改进文档、提交并 push 当前进度 | git、`docs/IMPROVEMENTS-calendar-sync.md` | 分支存在、文档入库 |
| 1 | 配置层新增字段，旧配置兼容 | `settings.py`、`facade.py` | 单测通过，老配置行为不变 |
| 2 | 下行支持 `completed_policy`；默认隐藏已完成 | `todos/ics.py`、`sync/outbox.py` | 已完成待办不再出现在主集合 |
| 3 | 修改完成钩子：标完成后删除远端 VEVENT | `sync/hooks.py`、`sync/outbox.py` | GUI 勾完成 → 手机事项消失 |
| 4 | 上行重写为 VEVENT-safe，支持手机删除软删 | `sync/service.py`、`sync/caldav_client.py` | 删除回写正确，无误删 |
| 5 | 加入连续轮次与批量删除阈值保护 | `sync/service.py`、`todos/store.py` | 阈值触发时暂停 |
| 6 | GUI 设置项上线 | `SettingsView.qml`、`qml_bridge.py` | QML 探针 0 消息 |
| 7 | 可选：单独已完成日历 | Radicale、`outbox.py`、GUI | 真机验证多日历显示 |
| 8 | 文档与回归 | `CHANGELOG.md`、记忆文件、测试 | 全量 pytest 通过 |

---

## 9. 测试计划

### 9.1 单元测试

新增/扩展：

1. `completed_policy=hide` 时，已完成待办不生成 VEVENT；
2. 未完成待办标完成后，下行DELETE对应远端 UID；
3. 已完成待办重新打开后，下行重新 PUT；
4. `completed_policy=recent` 时，只保留 N 天内完成项；
5. `phone_delete_policy=ignore` 时，手机删除不软删电脑；
6. `phone_delete_policy=soft_delete` 时，连续 N 轮缺失才软删；
7. 单轮删除超过阈值时整轮暂停；
8. `caldav_url` 为空但 `event_url` 有值时，上行仍能工作；
9. VEVENT UID 不含 `.ics`；
10. 已完成 VEVENT 不再包含 `[已完成]` 前缀。

### 9.2 集成验证

- Radicale 集合：
  - `localdigest-events` 中未完成事项可见；
  - 标完成后该 UID 被删除；
  - 重新打开后 UID 重新出现。
- 手机：
  - 小米日历同步后只看到未完成事项；
  - 开启“手机删除→电脑软删”后，删除一条，等待 2 轮，电脑端软删；
  - 批量删除超过阈值时电脑端不动。

### 9.3 回归命令

```bash
.venv/Scripts/python.exe -m pytest tests -q --disable-warnings -p no:cacheprovider
.venv/Scripts/python.exe tools/qml_shell/probe_errors.py
.venv/Scripts/python.exe -m py_compile localdigest/settings.py localdigest/facade.py localdigest/sync/*.py localdigest/todos/ics.py localdigest/gui/qml_bridge.py
```

---

## 10. 验收标准

### 必达

- 默认不再向手机推送已完成事项；
- 电脑端勾完成后，手机日历中的对应事项自动消失；
- 手机日历不显示 `[已完成]` 前缀；
- 手机删除默认只导致“复活”，不会误删电脑；
- 开启软删后，必须连续多轮确认才生效；
- 批量删除有阈值保护；
- 全量测试通过，QML 探针 0 消息。

### 可选

- 小米日历能稳定显示单独已完成日历；
- 用户可通过设置切换 `hide / recent / all / separate`；
- 手机上可隐藏已完成日历，而不改标题。

---

## 11. 风险与回退

### 风险 1：上行误删

风险最高。  
回退方式：

- `phone_delete_policy=ignore`；
- 保留软删记录，用户可在 GUI 恢复；
- runlog 记录每轮候选删除。

### 风险 2：小米日历不显示多个 CalDAV 日历

回退方式：

- 不使用 `separate`；
- 使用 `hide` 默认策略；
- 已完成事项只在电脑端保留。

### 风险 3：VEVENT 语义不足

VEVENT 没有完成字段。  
因此：

- 不能做手机勾选完成回写；
- 只能做手机删除回写；
- 完成态只在电脑 SQLite 和 GUI 中表达。

### 风险 4：电脑关机

- 电脑关机时手机显示上次同步快照；
- 手机删除不会即时回写；
- 电脑启动后按连续轮次规则处理。

---

## 12. 当前分支推进说明

本分支创建后，第一阶段只做：

1. 把当前已完成的手机日历同步改动提交；
2. 新增本改进文档；
3. 尝试 push 到远端。

后续功能实现均在本分支进行，避免污染 `fix/experience-hardening`。

---

## 13. 待用户确认的开放问题

1. `completed_policy` 默认值是否确定为 `hide`？  
   推荐：是。

2. `recent_done_days` 默认 30 天是否合适？  
   推荐：是，仅在用户选择 `recent` 时生效。

3. 手机删除回写默认是否保持 `ignore`？  
   推荐：是，避免误删。

4. 是否还需要实现“单独已完成日历”？  
   推荐：先做代码支持，但默认不启用；等小米日历真机验证后再决定。
