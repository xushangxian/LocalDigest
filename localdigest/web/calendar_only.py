"""极简日历 HTTP 服务：只服务 ``/calendar.ics``（iPhone 订阅用）。

面向用户的界面已迁移到桌面 GUI（``localdigest.gui``），这里只保留日历订阅
这一个必须走 HTTP 的端点。
"""

from fastapi import FastAPI
from fastapi.responses import Response

from localdigest.todos import ics, store_sync

app = FastAPI(title="LocalDigest Calendar")


@app.get("/calendar.ics")
def calendar_ics():
    todos = store_sync.get_todos(view="all", limit=1000)
    body = ics.build_ics(todos)
    return Response(content=body.encode("utf-8"), media_type="text/calendar; charset=utf-8")