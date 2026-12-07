"""极简 CalDAV 客户端：列表 / 读取 / 写入 / 删除单个 VTODO。

只实现双向同步需要的四个动作，不引入第三方 caldav 依赖：
- ``list_items()``：PROPFIND Depth:1，返回 href / etag / last-modified；
- ``get_item(href)``：GET 原始 ICS；
- ``put_item(uid, body)``：PUT 一个**单一 UID**的 VTODO（Radicale 要求）；
- ``delete_item(href)``：DELETE。

所有请求都带 HTTP Basic 鉴权；URL 应指向 Tailscale 内的 Radicale 集合。
"""
from __future__ import annotations

import posixpath
import urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import dataclass

import httpx


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


@dataclass
class RemoteItem:
    href: str
    etag: str = ""
    last_modified: str = ""
    body: str = ""

    @property
    def uid(self) -> str:
        name = posixpath.basename(urllib.parse.unquote(self.href.rstrip("/")))
        # href 形如 /.../<uid>.ics；UID 本身不包含资源扩展名。
        # 早期版本这里带上了 .ics，导致全量下行把刚写进去的条目当成孤儿删除。
        return name[:-4] if name.lower().endswith(".ics") else name


class CaldavClient:
    def __init__(self, url: str, user: str, password: str,
                 timeout: float = 10.0):
        self.url = url.rstrip("/") + "/"
        self.user = user
        self.password = password
        self.timeout = timeout

    def _client(self) -> httpx.Client:
        return httpx.Client(
            auth=(self.user, self.password), timeout=self.timeout,
            # Tailscale 内的自签/私有地址走系统代理会失败，显式禁用代理。
            trust_env=False,
        )

    def list_items(self) -> list[RemoteItem]:
        body = (
            '<?xml version="1.0" encoding="utf-8" ?>'
            '<D:propfind xmlns:D="DAV:"><D:prop>'
            '<D:getetag/><D:getlastmodified/>'
            '</D:prop></D:propfind>'
        )
        with self._client() as c:
            r = c.request("PROPFIND", self.url, content=body.encode("utf-8"),
                          headers={"Depth": "1",
                                   "Content-Type": "application/xml; charset=utf-8"})
            r.raise_for_status()
        root = ET.fromstring(r.content)
        out: list[RemoteItem] = []
        for resp in root.iter():
            if _local(resp.tag) != "response":
                continue
            href = ""
            etag = ""
            modified = ""
            for node in resp.iter():
                name = _local(node.tag)
                if name == "href" and not href:
                    href = (node.text or "").strip()
                elif name == "getetag" and not etag:
                    etag = (node.text or "").strip()
                elif name == "getlastmodified" and not modified:
                    modified = (node.text or "").strip()
            if href and href.rstrip("/") != urllib.parse.urlparse(self.url).path.rstrip("/"):
                if href.lower().endswith(".ics"):
                    out.append(RemoteItem(href=href, etag=etag,
                                          last_modified=modified))
        return out

    def get_item(self, href: str) -> str:
        url = urllib.parse.urljoin(self.url, href)
        with self._client() as c:
            r = c.get(url)
            r.raise_for_status()
        return r.text

    def put_item(self, uid: str, body: str) -> bool:
        safe = urllib.parse.quote(uid, safe="")
        url = self.url + safe + ".ics"
        with self._client() as c:
            r = c.put(url, content=body.encode("utf-8"),
                      headers={"Content-Type": "text/calendar; charset=utf-8"})
        return r.status_code in (200, 201, 204)

    def delete_item(self, href: str) -> bool:
        url = urllib.parse.urljoin(self.url, href)
        with self._client() as c:
            r = c.delete(url)
        return r.status_code in (200, 204)

    def probe(self) -> bool:
        """连通性自检：PROPFIND Depth:0，2xx 视为可达（含鉴权通过）。"""
        body = (
            '<?xml version="1.0" encoding="utf-8" ?>'
            '<D:propfind xmlns:D="DAV:"><D:prop><D:resourcetype/>'
            '</D:prop></D:propfind>'
        )
        with self._client() as c:
            r = c.request("PROPFIND", self.url, content=body.encode("utf-8"),
                          headers={"Depth": "0",
                                   "Content-Type": "application/xml; charset=utf-8"})
        return 200 <= r.status_code < 300
