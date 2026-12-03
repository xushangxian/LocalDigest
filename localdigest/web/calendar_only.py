"""极简日历 HTTP 服务：只服务 ``/calendar.ics``（iPhone 订阅用）。

面向用户的界面已迁移到桌面 GUI（``localdigest.gui``），这里只保留日历订阅
这一个必须走 HTTP 的端点。
"""

import hmac

from fastapi import FastAPI, Query
from fastapi.responses import Response

from localdigest.config import config
from localdigest.todos import ics, store_sync

app = FastAPI(title="LocalDigest Calendar")


@app.get("/calendar.ics")
def calendar_ics(token: str | None = Query(default=None)):
    # 可选令牌：未配置时保持原有局域网行为；配置后必须带正确 token 才能订阅。
    # 用常量时间比较，避免通过响应耗时逐个猜 token。
    if config.token and not (token and hmac.compare_digest(token, config.token)):
        return Response(status_code=401, content="unauthorized")
    todos = store_sync.get_todos(view="all", limit=1000)
    body = ics.build_ics(todos)
    return Response(content=body.encode("utf-8"), media_type="text/calendar; charset=utf-8")