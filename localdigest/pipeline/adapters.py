"""生产环境端口实现：把现有适配器/仓储接到纯管道上。

纯管道只认识 Protocol；这里负责路径、SQLite 连接、LLM 后端等具体对象。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Iterable

from localdigest.core.adapters.qq_repo import iter_messages
from localdigest.core.adapters.wechat_repo import iter_wechat_messages
from localdigest.core.parsers.messages import Message
from localdigest.llm import prompts
from localdigest.llm.pipeline import analyze_message
from localdigest.processing.store import ProcessingStore
from localdigest.push.scheduler import push_once


class QQWechatSource:
    """从当前账号的明文快照读消息（QQ / 微信 / 钉钉，不做过滤，过滤在管道里）。"""

    def __init__(self, qq_plain: str | Path | None,
                 wechat_dir: str | Path | None = None,
                 dingtalk_plain: str | Path | None = None):
        # 未解密的仓储传 None：下面各平台方法据此短路，绝不打开缺失的库。
        self.qq_plain = Path(qq_plain) if qq_plain else None
        self.wechat_dir = Path(wechat_dir) if wechat_dir else None
        self.dingtalk_plain = Path(dingtalk_plain) if dingtalk_plain else None

    def peers(self, only_peers: set[str] | None = None,
              min_time: int | None = None) -> Iterable[Message]:
        # QQ repo 原生群号/uid，不带前缀；only_peers 里可能混有 wx:/dt:，
        # 这里只挑纯 QQ peer（非 xxx: 形式）传下去。
        qq_only = None
        if only_peers is not None:
            qq_only = {p for p in only_peers if not str(p).startswith(("wx:", "dt:"))}
            # 只勾选了微信/钉钉会话时，完全不碰 QQ 库。
            if not qq_only:
                return iter(())
        if self.qq_plain is None or not self.qq_plain.is_file():
            return iter(())
        # min_time 下推到仓储层（P0-18 同款）：回填工具只扫近 N 天时，
        # 让范围外消息在 SQL 就过滤，避免迭代十几万条历史。
        return iter_messages(self.qq_plain, only_peers=qq_only, min_time=min_time)

    def wechat_messages(self, only_peers: set[str] | None = None,
                        min_time: int | None = None,
                        include_media: bool | None = None) -> Iterable[Message] | None:
        if self.wechat_dir is None or not self.wechat_dir.is_dir():
            return None
        if not any(self.wechat_dir.glob("msg_*.plain")):
            return None
        wx_only = None
        if only_peers is not None:
            wx_only = {p for p in only_peers if str(p).startswith("wx:")}
            # 只勾选了 QQ/钉钉会话时，完全不碰微信库。
            if not wx_only:
                return None
        # P0-17：图片/视频是否扫描，默认跟随 settings.media.wechat_media_enabled
        if include_media is None:
            try:
                from localdigest.settings import get_media_config
                include_media = bool(get_media_config().get("wechat_media_enabled", False))
            except Exception:  # noqa: BLE001 —— 配置异常时保持默认关
                include_media = False
        # P0-18：min_time 下推到仓储层（老调用方不传时为 None，行为不变）
        return iter_wechat_messages(self.wechat_dir, only_peers=wx_only,
                                    min_time=min_time, include_media=include_media)

    def dingtalk_messages(self, only_peers: set[str] | None = None) -> Iterable[Message] | None:
        """钉钉明文消息流；未解密时返回 None（可选方法，与微信同惯例）。"""
        if self.dingtalk_plain is None or not self.dingtalk_plain.is_file():
            return None
        from localdigest.core.adapters.dingtalk_repo import iter_dingtalk_messages
        dt_only = None
        if only_peers is not None:
            dt_only = {p for p in only_peers if str(p).startswith("dt:")}
            # 只勾选了 QQ/微信会话时，完全不碰钉钉库。
            if not dt_only:
                return None
        return iter_dingtalk_messages(self.dingtalk_plain, only_peers=dt_only)


class EmptySource:
    """明文库缺失时的兜底：管道返回 0 条，由 runtime 标记 msg_db_missing。"""

    def peers(self, only_peers: set[str] | None = None) -> Iterable[Message]:
        return iter(())

    def wechat_messages(self, only_peers: set[str] | None = None) -> Iterable[Message] | None:
        return None

    def dingtalk_messages(self, only_peers: set[str] | None = None) -> Iterable[Message] | None:
        return None


class ProcessingLedger:
    """台账端口：直接转发 ProcessingStore。"""

    def __init__(self, db_path: str | Path):
        self._store = ProcessingStore(str(db_path))

    def record(self, msg: Message, media_signature: str = ""):
        return self._store.record(msg, media_signature)

    def mark_analyzed(self, msg: Message) -> None:
        self._store.mark_analyzed(msg)

    def mark_failed(self, msg: Message, base_delay: float = 60.0,
                    max_delay: float = 600.0) -> None:
        """判定/写库失败时记录退避，避免下一轮立即重送 LLM。

        ``pipeline.collect`` 通过 ``getattr(ledger, "mark_failed", None)``
        探测此方法；此前端口未暴露，指数退避实际未生效。
        """
        self._store.mark_failed(msg, base_delay=base_delay, max_delay=max_delay)

    # ---- P1 影子落库：转发到 ProcessingStore 的旁路方法，失败内部已吞 ----

    def shadow_extract(self, msg: Message, status: str,
                       confidence: float | None = None) -> None:
        self._store.shadow_extract(msg, status, confidence)

    def shadow_training(self, msg: Message, group_name: str, notices: list[dict],
                        history_titles: list[str] | None = None,
                        identity: dict | None = None,
                        source: str = "llm") -> None:
        self._store.shadow_training(msg, group_name, notices,
                                    history_titles, identity, source)

    def record_scan(self, last_msg_id: int, total: int, pending: int) -> None:
        self._store.record_scan(last_msg_id, total, pending)

    def close(self) -> None:
        self._store.close()


class BackendJudge:
    """判定端口：FakeBackend / Ollama / OpenAI 都通过 ``analyze_message`` 调用。"""

    def __init__(self, backend, prompt: str | None = None):
        self.backend = backend
        self.prompt = prompt if prompt is not None else prompts.effective_prompt()

    def analyze(self, msg: Message, group_name: str,
                history_titles: list[str] | None = None,
                my_identity: dict | None = None,
                context_messages: list | None = None) -> list[dict]:
        """逐条判定。``history_titles`` 供改期消息沿用原通知标题（可选）。"""
        return analyze_message(self.backend, msg, group_name, self.prompt,
                               history_titles=history_titles,
                               my_identity=my_identity,
                               context_messages=context_messages)

    def analyze_cluster(self, messages: list, group_name: str,
                        history_titles: list[str] | None = None,
                        my_identity: dict | None = None) -> list[dict] | None:
        """批量判定：把同一事件的消息簇合成一条通知。

        可选方法——collect_once 用 getattr 探测，自定义/Fake Judge 没有此方法时
        自动回退逐条 analyze，保持向后兼容。
        """
        from localdigest.llm.cluster import judge_cluster
        return judge_cluster(self.backend, messages, group_name,
                             history_titles=history_titles,
                             my_identity=my_identity)


class SqlTodoRepo:
    """待办库端口：持有写库连接，``apply_notices`` 通过 ``connection()`` 使用。"""

    def __init__(self, db_path: str | Path):
        self._db_path = Path(db_path)
        self._conn: sqlite3.Connection | None = None

    def connection(self) -> sqlite3.Connection:
        if self._conn is None:
            self._conn = sqlite3.connect(self._db_path)
            self._conn.row_factory = sqlite3.Row
        return self._conn

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None


class PushAdapter:
    def push_once(self) -> dict:
        return push_once()


class NamesAdapter:
    def __init__(self, qq: dict[str, str] | None = None,
                 wechat: dict[str, str] | None = None,
                 dingtalk: dict[str, str] | None = None):
        self._qq = qq or {}
        self._wechat = wechat or {}
        self._dingtalk = dingtalk or {}

    def qq_names(self) -> dict[str, str]:
        return dict(self._qq)

    def wechat_names(self) -> dict[str, str]:
        return dict(self._wechat)

    def dingtalk_names(self) -> dict[str, str]:
        return dict(self._dingtalk)
