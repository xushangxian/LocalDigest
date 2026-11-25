"""多渠道推送：WxPusher / Server 酱 / PushPlus，统一 ``send(title, body) -> bool``。

设计：
- 三个渠道都是「HTTP POST 一个 JSON/表单」的极简协议，各有一个成功码约定；
- 网络错误、非 200、JSON 解析失败一律吞掉返回 False，不外抛——推送失败不应
  打断调度循环；
- ``in_quiet_hours`` 读 .env 的 PUSH_QUIET_START/END（HH:MM，支持跨午夜）。
"""

from __future__ import annotations

import re
from datetime import datetime, time
from typing import Protocol

import httpx

from localdigest import settings
from localdigest.config import config


class Channel(Protocol):
    name: str

    def send(self, title: str, body: str) -> bool: ...


def _post(url: str, *, json: dict | None = None, data: dict | None = None) -> httpx.Response:
    """单次 HTTP POST（独立打开/关闭 Client，测试可 monkeypatch）。"""
    with httpx.Client(timeout=10) as client:
        if json is not None:
            return client.post(url, json=json)
        return client.post(url, data=data)


# ---------------------------------------------------------------- 免打扰

def _parse_hhmm(s: str, default: time) -> time:
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", (s or "").strip())
    if not m:
        return default
    try:
        return time(int(m.group(1)), int(m.group(2)))
    except ValueError:
        return default


def in_quiet_hours(now: datetime | None = None) -> bool:
    """免打扰时段判定；支持跨午夜（默认 23:00 → 07:00）。

    区间为「左闭右开」：23:00 起静默，07:00（含）恢复。
    """
    now = now or datetime.now()
    pcfg = settings.get_push_config()
    start = _parse_hhmm(pcfg["quiet_start"], time(23, 0))
    end = _parse_hhmm(pcfg["quiet_end"], time(7, 0))
    t = now.time()
    if start < end:
        return start <= t < end
    return t >= start or t < end


# ---------------------------------------------------------------- 渠道实现

class WxPusherChannel:
    name = "wxpuser"
    api = "https://wxpusher.zjiecode.com/api/send/message"

    def __init__(self, token: str):
        self.token = token

    def send(self, title: str, body: str) -> bool:
        if not self.token:
            return False
        try:
            r = _post(self.api, json={
                "appToken": self.token, "content": body,
                "summary": title, "contentType": 1,
            })
            return r.status_code == 200 and (r.json() or {}).get("code") == 1000
        except (httpx.HTTPError, ValueError):
            return False


class ServerChanChannel:
    name = "serverchan"

    def __init__(self, send_key: str):
        self.send_key = send_key

    def send(self, title: str, body: str) -> bool:
        if not self.send_key:
            return False
        try:
            r = _post(f"https://sctapi.ftqq.com/{self.send_key}.send",
                      data={"title": title, "desp": body})
            return r.status_code == 200 and (r.json() or {}).get("code") == 0
        except (httpx.HTTPError, ValueError):
            return False


class PushPlusChannel:
    name = "pushplus"
    api = "http://www.pushplus.plus/send"

    def __init__(self, token: str):
        self.token = token

    def send(self, title: str, body: str) -> bool:
        if not self.token:
            return False
        try:
            r = _post(self.api, json={
                "token": self.token, "title": title,
                "content": body, "template": "html",
            })
            return r.status_code == 200 and (r.json() or {}).get("code") == 200
        except (httpx.HTTPError, ValueError):
            return False


# ---------------------------------------------------------------- 统一入口

def configured_channels() -> list[Channel]:
    """按设置里已填的 token 返回渠道实例（token 为空则跳过）。"""
    pcfg = settings.get_push_config()
    chans: list[Channel] = []
    if pcfg["wxpusher_token"]:
        chans.append(WxPusherChannel(pcfg["wxpusher_token"]))
    if pcfg["serverchan_key"]:
        chans.append(ServerChanChannel(pcfg["serverchan_key"]))
    if pcfg["pushplus_token"]:
        chans.append(PushPlusChannel(pcfg["pushplus_token"]))
    return chans


def push(title: str, body: str) -> dict[str, bool]:
    """向所有已配置渠道发送，返回 {渠道名: 是否成功}。

    注意：此处**不做**免打扰判定（调用方决定），否则 /api/push/test 无法在静默
    时段用于自测。调度侧由 scheduler 负责判定。
    """
    chans = configured_channels()
    result: dict[str, bool] = {}
    for c in chans:
        result[c.name] = c.send(title, body)
    return result