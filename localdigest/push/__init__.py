"""推送子包：多渠道通知（WxPusher / ServerChan / PushPlus）+ 免打扰调度。

迭代 9 交付。核心职责：
- channels.py —— 渠道适配：统一 ``send(title, body) -> bool`` 接口 + 免打扰判定
- scheduler.py —— 截止时间前提醒：查待推待办 → 推送 → 标记 push_status
"""
from localdigest.push import channels, scheduler

__all__ = ["channels", "scheduler"]