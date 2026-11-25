# dingtalk-db-decrypt

> 钉钉 Windows 客户端本地聊天记录数据库解密工具 & AI Agent Skill

解密钉钉 Windows 客户端本地缓存的加密 SQLite 数据库（`dingtalk.db`），提取聊天消息、会话、联系人等数据并进行分析。

支持 **v2 / v3** 两个版本的目录结构，重点实现了目前主流的 **v3** 密钥派生链。

---

## ✨ 特性

- 🔑 **完整 v3 密钥派生链** —— 无需内存读取、无需调试器附加，纯离线推导
- 🔍 **全自动** —— 自动定位钉钉目录、自动搜索 uid、自动读取 salt、自动派生并验证密钥
- 🗄️ **WAL 合并** —— 正确处理 WAL 日志，合并未 checkpoint 的最新消息
- 📊 **消息提取** —— 解析 20+ 种消息类型，映射发送者昵称与会话标题
- 🤖 **AI Skill** —— 既是独立工具，也可作为 WorkBuddy / Claude Code 等 Agent 的 Skill 使用

## 🔐 加密原理

钉钉本地数据库使用 **AES-128-ECB** 逐页加密（每页 4096 字节），加密覆盖整个文件（包括 SQLite 头部），**不是** SQLCipher。

ECB 模式下，所有 SQLite 文件前 16 字节明文均为 `"SQLite format 3\x00"`，可作为**密钥验证预言机**。

### v3 密钥派生链（当前主流）

```
日志中获取数字 uid (9-10位)
        ↓
user_config 文件 base64 解码获取 salt (32位hex)
        ↓
password = (uid + salt).encode()          # ASCII 拼接
        ↓
PBKDF2-HMAC-SHA1(
    password   = uid + salt,
    salt       = b"666DingT",             # "666DingTalk888" 前 8 字节
    iterations = 1000,
    dkLen      = 32
)
        ↓
key = MD5(pbkdf2_output).hexdigest()[:16].encode()
        ↓
AES-128-ECB 解密
```

### v2 密钥派生链（旧版）

```
cpuid(0) → 厂商字符串格式化 → global_key
        ↓
解密 globalStorage/storage.db → 读取数字 uid
        ↓
（后续与 v3 相同）
```

> v3 与 v2 的用户库密钥派生方式相同，区别在于 v3 的 uid 可直接从日志获取，无需解密 storage.db。

## 🚀 快速开始

### 依赖

- Python 3.10+
- `pycryptodome`

```bash
pip install pycryptodome
```

### 使用

```bash
# 全自动（推荐）
python scripts/decrypt_dingtalk.py

# 指定参数
python scripts/decrypt_dingtalk.py \
    --base "%APPDATA%\DingTalk\<user_hash>_v3" \
    --uid 123456789 \
    --salt 0123456789abcdef0123456789abcdef \
    --out ./output
```

运行后将在 `--out` 目录生成：
- `dingtalk_decrypted.db` —— 解密后的完整 SQLite 数据库
- `messages_all.json` —— 结构化消息列表

## 📁 仓库结构

```
.
├── SKILL.md                      # AI Agent Skill 描述文件
├── scripts/
│   └── decrypt_dingtalk.py       # 一体化解密脚本
├── README.md
├── LICENSE
└── .gitignore
```

## 📖 作为 AI Skill 使用

`SKILL.md` 遵循 WorkBuddy / Claude Code 等 Agent 框架的 Skill 规范，包含触发条件、技术原理、操作步骤、表结构定义等完整上下文。

将其放入 Agent 的 skills 目录即可启用：

```
~/.workbuddy/skills/dingtalk-db-decrypt/
├── SKILL.md
└── scripts/
    └── decrypt_dingtalk.py
```

## 🗃️ 数据库表结构

| 表名 | 说明 |
|------|------|
| `tbmsg_*` | 消息表（按会话分片，如 tbmsg_0, tbmsg_1...） |
| `tbconversation` | 会话表（cid, type, title, memberCount） |
| `tbuser_profile_v2` | 用户表（uid, nick, realName, alias） |

单聊会话 cid 格式为 `"uid1:uid2"`，取非当前用户的那一侧 uid 查用户表即可得到对方昵称。

消息时间戳 `createdAt` 为毫秒级。完整消息类型映射见 `SKILL.md`。

## ⚠️ 注意事项

1. **仅限本地数据** —— 只能解密当前登录用户在本机缓存的数据库
2. **WAL 很重要** —— 大部分最新消息在 WAL 中，必须合并才能获得完整数据
3. **数据不完整** —— 本地缓存只保留最近一段时间的消息，非全量历史
4. **v3 vs v2 判断** —— 目录名含 `_v3` 为 v3 版本，否则为 v2

## 📚 参考资料

- [dingwave](https://github.com/p1g3/dingwave) —— Go 实现的钉钉数据库解密工具（v2）
- [看雪论坛 V3 逆向分析](https://bbs.kanxue.com/thread-287455.htm) —— V3 密钥派生链逆向

## ⚖️ 免责声明

本项目仅供**个人数据备份与分析、安全研究、学习交流**使用。

- 请确保仅对**自己拥有访问权限**的本地数据进行操作
- 不得用于任何违反法律法规或侵犯他人隐私的场景
- 使用者需自行承担一切后果，作者不承担任何责任

## 📄 License

MIT
