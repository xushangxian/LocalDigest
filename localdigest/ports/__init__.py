"""端口层：只有 Protocol，不依赖任何实现模块。

GUI / 业务层通过 :class:`localdigest.facade.AppFacade` 访问能力；
具体实现由 LocalFacade 组装 adapters + repos。
"""

from localdigest.ports.approval_repo import ApprovalRepository
from localdigest.ports.decryptor import Decryptor
from localdigest.ports.llm_judge import LLMJudge
from localdigest.ports.message_source import MessageSource
from localdigest.ports.platform_adapter import (  # noqa: F401
    PlatformAdapter, PlatformRegistry, register_builtin, registry as platform_registry,
)
from localdigest.ports.push_channel import PushChannel
from localdigest.ports.runlog_sink import RunLogSink
from localdigest.ports.settings_store import AccountContextPort, SettingsPort
from localdigest.ports.todo_repo import TodoRepository

__all__ = [
    "AccountContextPort", "ApprovalRepository", "Decryptor", "LLMJudge",
    "MessageSource", "PushChannel", "RunLogSink", "SettingsPort", "TodoRepository",
]
