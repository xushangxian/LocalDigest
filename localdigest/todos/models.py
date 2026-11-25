"""Todo 数据模型"""
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional


@dataclass
class Todo:
    id: str
    title: str
    due_at: Optional[str] = None
    note: str = ""
    source_group: str = ""
    source_message_key: Optional[str] = None
    category: str = "other"          # homework | exam | activity | other
    importance: str = "mid"          # low | mid | high
    done: int = 0
    done_at: Optional[str] = None
    removed: int = 0
    pinned: int = 0
    push_status: str = "pending"
    push_channel: str = ""
    created_at: str = field(default_factory=lambda: datetime.now().isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now().isoformat())