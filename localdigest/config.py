"""配置读取：.env + 默认值"""
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from dotenv import load_dotenv

# 冻结后（PyInstaller）__file__ 在 _internal 里，配置/数据应相对 exe 所在目录，
# 否则用户把 .env / data 放在 exe 旁边不会被读取。
if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys.executable).resolve().parent
else:
    BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _getint_hex(name: str, default: int) -> int:
    try:
        return int(str(os.getenv(name, "")).strip() or default, 0)
    except (TypeError, ValueError):
        return default


def _getint(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


def _getfloat(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


def _under_base(value: str) -> Path:
    """环境变量里的相对路径按 BASE_DIR 解析（避免换 CWD 日志跑偏）。"""
    path = Path(value)
    return path if path.is_absolute() else (BASE_DIR / path)


@dataclass
class Config:
    host: str = os.getenv("LOCALDIGEST_HOST", "127.0.0.1")
    port: int = _getint("LOCALDIGEST_PORT", 8766)
    token: str = os.getenv("LOCALDIGEST_TOKEN", "")
    data_dir: Path = field(default_factory=lambda: Path(
        os.getenv("LOCALDIGEST_DATA_DIR") or (BASE_DIR / "data")))
    # 相对路径按 BASE_DIR（源码根 / 打包版 exe 目录）解析，不再相对当前工作目录。
    log_dir: Path = field(default_factory=lambda: _under_base(
        os.getenv("LOCALDIGEST_LOG_DIR") or "logs"))
    llm_backend: str = os.getenv("LLM_BACKEND", "ollama")
    llm_ollama_endpoint: str = os.getenv("LLM_OLLAMA_ENDPOINT", "http://127.0.0.1:11434")
    llm_ollama_model: str = os.getenv("LLM_OLLAMA_MODEL", "qwen3.6:35b")
    llm_openai_endpoint: str = os.getenv("LLM_OPENAI_ENDPOINT", "")
    llm_openai_api_key: str = os.getenv("LLM_OPENAI_API_KEY", "")
    llm_openai_model: str = os.getenv("LLM_OPENAI_MODEL", "")

    # 消息采集（迭代 10 接进常驻进程：托盘工作线程周期扫描明文库）
    msg_db_path: str = os.getenv("LOCALDIGEST_MSG_DB", "data/nt_msg.plain")
    group_names_file: str = os.getenv("LOCALDIGEST_GROUP_NAMES", "data/group_names.json")
    scan_interval: int = _getint("LOCALDIGEST_SCAN_INTERVAL", 60)
    # 启动宽限期：GUI/QML 首屏加载期不做解密+全量扫描，避免冷启动 CPU 尖峰。
    # 0 = 关闭宽限（测试/服务脚本用）；默认 6 秒覆盖 QML 组件初始化。
    startup_delay: float = _getfloat("LOCALDIGEST_STARTUP_DELAY", 6.0)
    # 后台取钥线程启动额外延后（与采集线程错峰，进一步分散冷启动负载）。
    key_capture_delay: float = _getfloat("LOCALDIGEST_KEY_DELAY", 12.0)

    # 定时刷新（重新解密 QQ 源库刷新明文快照，纳入新消息，含 WAL）
    qq_db_source: str = os.getenv("LOCALDIGEST_QQ_DB", "")
    qq_key_dpapi: str = os.getenv("LOCALDIGEST_QQ_KEY", "data/qq_key.dpapi")
    # 可选：手动指定 wrapper.node 里取钥函数的 RVA（QQ 升级后自动定位失败时用）
    qq_hook_rva: int = field(default_factory=lambda: _getint_hex(
        "LOCALDIGEST_QQ_HOOK_RVA", 0))
    # 可选：直接提供 16 字节 ASCII 密钥（hex 编码），跳过 Frida 取钥。
    # 同一 QQ 账号的密钥跨机器固定，换机器时可从旧机器的抓钥日志里复制。
    qq_key_hex: str = os.getenv("LOCALDIGEST_QQ_KEY_HEX", "").strip()
    refresh_interval: int = _getint("LOCALDIGEST_REFRESH_INTERVAL", 30)

    # 微信（WeChat 4.x，SQLCipher + 32 字节密钥，与 QQ 参数不同）
    wechat_db_source: str = os.getenv("LOCALDIGEST_WECHAT_DB", "")
    wechat_key_hex: str = os.getenv("LOCALDIGEST_WECHAT_KEY", "")
    wechat_plain_db: str = os.getenv("LOCALDIGEST_WECHAT_PLAIN", "data/wechat_msg.plain")
    wechat_key_dpapi: str = os.getenv("LOCALDIGEST_WECHAT_KEY_DPAPI", "data/wechat_key.dpapi")
    wechat_contact_plain: str = os.getenv("LOCALDIGEST_WECHAT_CONTACT_PLAIN", "data/wechat_contact.plain")
    wechat_plain_dir: str = os.getenv("LOCALDIGEST_WECHAT_PLAIN_DIR", "data/wechat_plain")

    # 钉钉（v3，AES-128-ECB 整库加密，密钥纯离线派生，无需 Frida / 重登）
    # 手动指定钉钉用户目录（含 DBFiles/dingtalk.db）；留空自动探测 %APPDATA%\DingTalk\*_v3
    dingtalk_base: str = os.getenv("LOCALDIGEST_DINGTALK_BASE", "")
    dingtalk_uid: str = os.getenv("LOCALDIGEST_DINGTALK_UID", "")  # 日志找不到 uid 时手动指定
    dingtalk_salt: str = os.getenv("LOCALDIGEST_DINGTALK_SALT", "")  # user_config 找不到 salt 时手动指定
    dingtalk_plain_db: str = os.getenv("LOCALDIGEST_DINGTALK_PLAIN", "data/dingtalk.plain")

    # 推送渠道（迭代 9）
    push_wxpusher_token: str = os.getenv("PUSH_WXPUSHER_TOKEN", "")
    push_serverchan_key: str = os.getenv("PUSH_SERVERCHAN_KEY", "")
    push_pushplus_token: str = os.getenv("PUSH_PUSHPLUS_TOKEN", "")
    push_quiet_start: str = os.getenv("PUSH_QUIET_START", "23:00")
    push_quiet_end: str = os.getenv("PUSH_QUIET_END", "07:00")

    # 日历订阅（迭代 9）：对外可访问的基地址；留空则按 host:port 推断
    public_url: str = os.getenv("LOCALDIGEST_PUBLIC_URL", "")

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.log_dir.mkdir(parents=True, exist_ok=True)

    def subscription_base_url(self) -> str:
        """iPhone 订阅日历的可访问基地址（不含路径）。

        优先用 ``LOCALDIGEST_PUBLIC_URL``（局域网/内网穿透时填真实地址）；
        否则用 host:port，其中 0.0.0.0/:: 这类通配监听本地无法访问，回退 127.0.0.1。
        """
        if self.public_url:
            return self.public_url.rstrip("/")
        host = self.host
        if host in ("0.0.0.0", "::", ""):
            host = "127.0.0.1"
        return f"http://{host}:{self.port}"


config = Config()


# ---------------------------------------------------------------- 当前账号

# 进程级「当前账号」覆盖：GUI 按账号切换时用它把数据目录指向该账号的库，
# 避免 QQ / 微信换号后监听范围、待办、台账互相污染。
_current_account: str | None = None


def set_current_account(account: str | None) -> None:
    global _current_account
    _current_account = (account or "").strip() or None


def get_current_account() -> str | None:
    return _current_account


def current_data_dir() -> Path:
    """当前账号的数据目录；未选账号时退回全局 config.data_dir。"""
    if _current_account:
        return Path(config.data_dir) / "accounts" / _current_account
    return Path(config.data_dir)


def current_data_dir_s() -> str:
    return str(current_data_dir())


class current:
    """临时把「当前账号」切到某个账号（测试/批量处理用）。

    用法：with config.current("qq-2858578071"): ...
    """

    def __init__(self, account: str | None):
        self.account = account
        self._old: str | None = None

    def __enter__(self):
        self._old = get_current_account()
        set_current_account(self.account)
        return self

    def __exit__(self, *exc):
        set_current_account(self._old)
        return False
