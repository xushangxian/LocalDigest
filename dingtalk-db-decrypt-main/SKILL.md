---
title: "钉钉聊天记录数据库解密 (DingTalk DB Decryption)"
summary: "解密钉钉 Windows 客户端 v2/v3 版本的本地加密数据库，提取并分析聊天记录"
read_when:
  - 用户要求解密钉钉聊天记录数据库
  - 用户想查看/分析钉钉本地缓存的消息数据
  - 用户提到 dingtalk.db、钉钉数据库、聊天记录导出
  - 用户想了解钉钉数据库加密原理
---

# 钉钉聊天记录数据库解密 Skill

## 适用场景

解密钉钉 Windows 客户端本地缓存的加密 SQLite 数据库（`dingtalk.db`），提取聊天消息、会话、联系人等信息并进行分析。

支持 **v2** 和 **v3** 两个版本目录结构。

## 技术原理

### 加密方式

钉钉本地数据库使用 **AES-128-ECB** 逐页加密，每页 4096 字节。

- ECB 模式：相同明文块加密后得到相同密文块
- 所有 SQLite 文件前 16 字节明文均为 `"SQLite format 3\x00"`，可作为**密钥验证预言机**
- 加密覆盖整个文件（包括 SQLite 头部），非 SQLCipher

### v3 密钥派生链（当前主流）

```
日志中获取数字 uid (9-10位)
        ↓
user_config 文件 base64 解码获取 salt (32位hex)
        ↓
password = (uid + salt).encode()          # ASCII 拼接
        ↓
PBKDF2-HMAC-SHA1(
    password = uid+salt,
    salt     = b"666DingT",               # "666DingTalk888" 前 8 字节
    iterations = 1000,
    dkLen    = 32
)
        ↓
key = MD5(pbkdf2_output).hexdigest()[:16].encode()   # 取 hex 字符串前16位作为 ASCII 密钥
        ↓
AES-128-ECB 解密
```

### v2 密钥派生链（旧版，参考 dingwave 项目）

```
cpuid(0) → 厂商字符串格式化 → global_key
        ↓
解密 globalStorage/storage.db → 读取数字 uid
        ↓
读取 user_config salt
        ↓
PBKDF2(uid+salt, "666DingTalk888"[:8], 1000, 32) → MD5 → AES key
```

> v3 与 v2 的用户库密钥派生方式相同，区别在于 v3 的 uid 可直接从日志获取，无需解密 storage.db。

## 操作步骤

### Step 1: 定位钉钉数据目录

```
%APPDATA%\DingTalk\<user_hash>_v3\
```

- `<user_hash>` 是一串十六进制字符（如 `a1b2c3d4e5f60718293a_v3`，每台机器不同）
- 如果有多个 `_v3` 目录，选择最近修改的那个

关键文件：
- `DBFiles/dingtalk.db` — 主聊天数据库（加密）
- `DBFiles/dingtalk.db-wal` — WAL 日志（加密，包含未 checkpoint 的最新消息）
- `user_config` — Base64 编码的 JSON，含 salt 字段
- `log/` — 日志目录，含 uid 信息

### Step 2: 获取 uid

在 `log/` 目录下搜索日志文件，正则匹配 `uid["']?\s*[:=]\s*["']?(\d{8,11})`。

通常能找到形如 `uid=123456789` 的 9 位数字（取出现频次最高的候选值）。

> 如果日志中找不到，需走 v2 完整链路：用 cpuid 派生 global_key 解密 storage.db。

### Step 3: 获取 salt

读取 `user_config` 文件内容，Base64 解码，得到 JSON：

```json
{
    "salt": "0123456789abcdef0123456789abcdef",
    "salt_md5": "fedcba9876543210fedcba9876543210"
}
```

取 `salt` 字段（32 位 hex 字符串）。

### Step 4: 派生密钥并验证

用 uid + salt 派生密钥，然后用"ECB 预言机"验证：
- 读取 `dingtalk.db` 前 16 字节（密文）
- 用候选密钥 AES-ECB 加密 `b"SQLite format 3\x00"`
- 若结果与密文前 16 字节匹配，则密钥正确

### Step 5: 解密主库 + 合并 WAL

1. 逐页（4096 字节）AES-ECB 解密 `dingtalk.db`
2. 解析 WAL 文件头（32 字节），逐帧（24 字节头 + 4096 字节页）解密
3. 按 WAL 语义合并：找到最后一个 `dbsize != 0` 的 commit 帧，将其之前的所有帧按页号覆盖写入（后写覆盖先写）
4. 写出完整 SQLite 文件，用 `PRAGMA integrity_check` 验证

### Step 6: 提取和分析消息

关键表结构：

| 表名 | 说明 |
|------|------|
| `tbmsg_*` | 消息表（按会话分片，如 tbmsg_0, tbmsg_1...） |
| `tbconversation` | 会话表（cid, type, title, memberCount） |
| `tbuser_profile_v2` | 用户表（uid, nick, realName, alias） |

消息字段：

| 字段 | 说明 |
|------|------|
| `mid` | 消息 ID |
| `cid` | 会话 ID（单聊格式为 `uid1:uid2`） |
| `senderId` | 发送者 uid |
| `contentType` | 消息类型（见下表） |
| `content` | JSON 格式消息内容 |
| `createdAt` | 毫秒时间戳 |
| `recallStatus` | 撤回状态 |
| `attachments` | 附件 JSON |
| `extension` | 扩展 JSON |

消息类型映射：

| 类型码 | 说明 |
|--------|------|
| 1 | 文本 |
| 2 | 图片 |
| 4 | 文档 |
| 102 | 分享链接 |
| 300 | 链接 |
| 500/501 | 文件 |
| 503 | 文件夹 |
| 901 | 表情 |
| 1101 | 名片 |
| 1200 | 视频 |
| 1201 | 短视频 |
| 1202 | 视频通话 |
| 1400 | 音频 |
| 1500 | 日程 |
| 2900 | 机器人 |
| 2950 | 互动卡片 |
| 3100 | 小程序 |

单聊会话标题解析：cid 格式为 `"uid1:uid2"`，取非当前用户的那一侧 uid 查用户表。

### Step 7: 输出分析报告

根据提取的消息数据，按会话、时间、类型、发送者等维度统计，生成可读报告。

## 依赖

- Python 3.10+
- `pycryptodome`（AES、PBKDF2）
- 标准库：`sqlite3`, `hashlib`, `hmac`, `struct`, `json`, `base64`

安装：
```bash
pip install pycryptodome
```

## 参考脚本

`scripts/decrypt_dingtalk.py` — 一体化解密脚本，支持自动定位目录、获取 uid/salt、派生密钥、解密+合并WAL、提取消息。

## 注意事项

1. **仅限本地数据**：只能解密当前登录用户在本机缓存的数据库
2. **WAL 很重要**：大部分最新消息在 WAL 中，必须合并才能获得完整数据
3. **数据不完整**：本地缓存只保留最近一段时间的消息，非全量历史
4. **合法使用**：仅用于个人数据备份/分析，不得用于非法用途
5. **v3 vs v2 判断**：目录名含 `_v3` 为 v3 版本，否则为 v2
6. **uid 来源**：v3 可直接从日志获取；v2 需解密 storage.db（需 cpuid 信息）

## 参考项目

- [dingwave](https://github.com/p1g3/dingwave) — Go 实现的钉钉数据库解密工具（v2）
- [看雪论坛 V3 逆向分析](https://bbs.kanxue.com/thread-287455.htm) — V3 密钥派生链逆向
