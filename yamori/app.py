import asyncio
import logging
import os
from contextlib import asynccontextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Annotated
from zoneinfo import ZoneInfo

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field, StringConstraints

from .store import Store

log = logging.getLogger("yamori")
TZ = ZoneInfo(os.getenv("YAMORI_TZ", "Asia/Tokyo"))
INDEX = Path(__file__).parent / "static" / "index.html"

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class Item(BaseModel):
    name: Name


class Done(BaseModel):
    done: bool


class Chore(Item):
    interval_days: int = Field(ge=1, le=3650)
    last_done: date | None = None


class Garbage(Item):
    weekdays: list[Annotated[int, Field(ge=0, le=6)]] = Field(min_length=1)
    weeks: list[Annotated[int, Field(ge=1, le=5)]] = []


def today():
    return datetime.now(TZ).date()


async def notify_loop(store, url, hour):
    """毎日 hour 時以降に1回、Discord の Webhook に送る。失敗したら次の分に再試行。"""
    while True:
        try:
            now = datetime.now(TZ)
            day = now.date()
            if now.hour >= hour and (text := store.message(day)):
                if store.claim_notification(day):
                    try:
                        async with httpx.AsyncClient(timeout=10) as client:
                            (await client.post(url, json={"content": text})).raise_for_status()
                    except Exception:
                        store.release_notification(day)
                        raise
        except Exception as e:
            # 例外の本文には Webhook の URL が入ることがあるので、種類だけ記録する
            log.warning("通知に失敗しました: %s", type(e).__name__)
        await asyncio.sleep(60)


def create_app(db_path=None):
    store = Store(db_path or os.getenv("YAMORI_DB", "yamori.db"))

    @asynccontextmanager
    async def lifespan(app):
        task = None
        if url := os.getenv("YAMORI_DISCORD_WEBHOOK"):
            hour = int(os.getenv("YAMORI_NOTIFY_HOUR", "20"))
            task = asyncio.create_task(notify_loop(store, url, hour))
        yield
        if task:
            task.cancel()

    app = FastAPI(title="yamori", lifespan=lifespan)

    @app.middleware("http")
    async def require_header(request: Request, call_next):
        # 他のサイトを開いたブラウザから勝手に操作されないようにする
        if request.method not in ("GET", "HEAD") and request.headers.get("x-yamori") != "1":
            return JSONResponse({"detail": "forbidden"}, status_code=403)
        return await call_next(request)

    def found(count):
        if not count:
            raise HTTPException(404, "見つかりません")

    @app.get("/")
    def index():
        return FileResponse(INDEX)

    @app.get("/api/state")
    def state():
        day = today()
        return {"today": day.isoformat(), "message": store.message(day),
                "shopping": store.shopping(), "chores": store.chores(day),
                "garbage": store.garbage()}

    @app.post("/api/shopping", status_code=201)
    def add_shopping(item: Item):
        store.add_shopping(item.name)

    @app.patch("/api/shopping/{item_id}", status_code=204)
    def check_shopping(item_id: int, body: Done):
        found(store.set_shopping_done(item_id, body.done))

    @app.post("/api/chores", status_code=201)
    def add_chore(c: Chore):
        store.add_chore(c.name, c.interval_days, c.last_done)

    @app.post("/api/chores/{item_id}/done", status_code=204)
    def finish_chore(item_id: int):
        found(store.finish_chore(item_id, today()))

    @app.post("/api/garbage", status_code=201)
    def add_garbage(g: Garbage):
        store.add_garbage(g.name, g.weekdays, g.weeks)

    @app.delete("/api/{table}/{item_id}", status_code=204)
    def delete(table: str, item_id: int):
        try:
            found(store.delete(table, item_id))
        except ValueError:
            raise HTTPException(404, "見つかりません")

    return app
