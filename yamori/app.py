import asyncio
import base64
import logging
import os
import secrets
from contextlib import asynccontextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Annotated
from zoneinfo import ZoneInfo

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi import Path as PathParam
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StringConstraints

from . import scan
from .chat import ChatError, chat
from .push import Push, allowed_endpoint
from .store import Store

log = logging.getLogger("yamori")
TZ = ZoneInfo(os.getenv("YAMORI_TZ", "Asia/Tokyo"))
# 画面は GitHub Pages 版と同じもの
WEB = Path(__file__).parent.parent / "docs"

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class Item(BaseModel):
    name: Name


class Done(BaseModel):
    done: bool


class Chore(Item):
    interval_days: int = Field(ge=1, le=3650)
    last_done: date | None = None


class ShoppingItem(Item):
    done: bool


class Garbage(Item):
    weekdays: list[Annotated[int, Field(ge=0, le=6)]] = Field(min_length=1)
    weeks: list[Annotated[int, Field(ge=1, le=5)]] = []


class Keys(BaseModel):
    p256dh: str = Field(max_length=200)
    auth: str = Field(max_length=100)


class Subscription(BaseModel):
    endpoint: str = Field(max_length=1000)
    keys: Keys


class Chat(BaseModel):
    content: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    conversation_id: int | None = None


class Memory(BaseModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


Corner = tuple[Annotated[float, Field(ge=0, le=1)], Annotated[float, Field(ge=0, le=1)]]


class Photo(BaseModel):
    image: str = Field(max_length=8_000_000)


class Page(Photo):
    corners: list[Corner] = Field(min_length=4, max_length=4)


class NewMail(BaseModel):
    pages: list[Page] = Field(min_length=1, max_length=2)


class MailEdit(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
    category: str
    due: date | None = None
    done: bool = False


def password_ok(header, password):
    """Basic認証。ユーザー名は何でもよい。"""
    try:
        kind, encoded = header.split(" ", 1)
        given = base64.b64decode(encoded).decode().split(":", 1)[1]
    except (ValueError, IndexError):
        return False
    return kind.lower() == "basic" and secrets.compare_digest(given.encode(), password.encode())


def today():
    return datetime.now(TZ).date()


async def deliver(push, text, webhook):
    """設定されている宛先すべてに送る。1つでも届けば True。"""
    ok = await asyncio.to_thread(push.send, text) > 0
    if webhook:
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                (await client.post(webhook, json={"content": text})).raise_for_status()
            ok = True
        except Exception as e:
            # 例外の本文には Webhook の URL が入ることがあるので、種類だけ記録する
            log.warning("Discord への通知に失敗しました: %s", type(e).__name__)
    return ok


async def notify_loop(store, push, webhook, hour):
    """毎日 hour 時以降に1回通知する。失敗したら次の分に再試行。"""
    while True:
        try:
            now = datetime.now(TZ)
            day = now.date()
            if (now.hour >= hour and (webhook or store.subscriptions())
                    and (text := store.message(day)) and store.claim_notification(day)):
                if not await deliver(push, text, webhook):
                    store.release_notification(day)
        except Exception as e:
            log.warning("通知に失敗しました: %s", type(e).__name__)
        await asyncio.sleep(60)


def create_app(db_path=None):
    db_path = Path(db_path or os.getenv("YAMORI_DB", "yamori.db"))
    store = Store(db_path)
    push = Push(store, db_path.with_suffix(".vapid.pem"))

    @asynccontextmanager
    async def lifespan(app):
        task = asyncio.create_task(notify_loop(
            store, push, os.getenv("YAMORI_DISCORD_WEBHOOK"),
            int(os.getenv("YAMORI_NOTIFY_HOUR", "20"))))
        yield
        task.cancel()

    app = FastAPI(title="yamori", lifespan=lifespan)

    @app.middleware("http")
    async def require_header(request: Request, call_next):
        # 他のサイトを開いたブラウザから勝手に操作されないようにする
        if request.method not in ("GET", "HEAD") and request.headers.get("x-yamori") != "1":
            return JSONResponse({"detail": "forbidden"}, status_code=403)
        return await call_next(request)

    @app.middleware("http")
    async def require_password(request: Request, call_next):
        password = os.getenv("YAMORI_PASSWORD")
        if password and not password_ok(request.headers.get("authorization", ""), password):
            return Response(status_code=401, headers={"WWW-Authenticate": 'Basic realm="yamori"'})
        return await call_next(request)

    def found(count):
        if not count:
            raise HTTPException(404, "見つかりません")

    @app.get("/api/push/key")
    def push_key():
        return {"key": push.public_key}

    @app.post("/api/push/subscribe", status_code=204)
    def subscribe(s: Subscription):
        if not allowed_endpoint(s.endpoint):
            raise HTTPException(422, "対応していない通知サービスです")
        store.add_subscription(s.endpoint, s.keys.p256dh, s.keys.auth)

    @app.post("/api/push/test")
    def test_push():
        return {"sent": push.send("テスト通知です 🦎")}

    @app.get("/api/state")
    def state():
        day = today()
        return {"today": day.isoformat(), "message": store.message(day),
                "shopping": store.shopping(), "chores": store.chores(day),
                "garbage": store.garbage()}

    @app.post("/api/chat")
    async def talk(body: Chat):
        past = store.messages(body.conversation_id) if body.conversation_id else []
        history = [{"role": m["role"], "content": m["content"][:1000]} for m in past[-12:]]
        try:
            result = await chat(store, today(), [*history, {"role": "user", "content": body.content}])
        except ChatError as e:
            raise HTTPException(503, str(e))
        # ✅ の行はアプリが実際に行った操作
        answer = "\n".join(filter(None, [*("✅ " + a for a in result["actions"]), result["reply"]]))
        answer = answer or "(返事がありません)"
        return {"conversation_id": store.add_exchange(body.conversation_id, body.content, answer),
                "answer": answer}

    def get_mail(mail_id):
        mail = store.mail(mail_id)
        found(mail)
        return mail

    def read_page(image):
        try:
            return scan.decode(image)
        except ValueError as e:
            raise HTTPException(422, str(e))

    @app.post("/api/scan/detect")
    def detect(photo: Photo):
        return {"corners": scan.detect(read_page(photo.image))}

    @app.post("/api/mail", status_code=201)
    async def add_mail(body: NewMail):
        try:
            pages = await asyncio.to_thread(
                lambda: [scan.flatten(read_page(p.image), p.corners) for p in body.pages])
        except ValueError as e:
            raise HTTPException(422, str(e))
        info = await scan.analyze(pages, today())
        day = today().isoformat()
        path = scan.free_path(info["category"], info["title"], day)
        await asyncio.to_thread(scan.save_pdf, pages, path)
        return store.mail(store.add_mail(info["title"], info["category"], info["due"],
                                         info["summary"], path, day))

    @app.get("/api/mail")
    def mails():
        return {"categories": scan.CATEGORIES, "folder": str(scan.mail_dir()), "items": store.mails()}

    @app.get("/api/mail/{mail_id}/file")
    def mail_file(mail_id: int):
        path = scan.mail_dir() / get_mail(mail_id)["path"]
        found(path.is_file())
        return FileResponse(path, media_type="application/pdf", filename=path.name,
                            content_disposition_type="inline")

    @app.put("/api/mail/{mail_id}", status_code=204)
    def edit_mail(mail_id: int, body: MailEdit):
        mail = get_mail(mail_id)
        if body.category not in scan.CATEGORIES:
            raise HTTPException(422, "分類が正しくありません")
        path = mail["path"]
        if (body.title, body.category) != (mail["title"], mail["category"]):
            path = scan.free_path(body.category, body.title, mail["created"])
            scan.move(mail["path"], path)
        store.update_mail(mail_id, body.title, body.category,
                          body.due and body.due.isoformat(), body.done, path)

    @app.delete("/api/mail/{mail_id}", status_code=204)
    def delete_mail(mail_id: int):
        scan.trash(get_mail(mail_id)["path"])
        store.delete_mail(mail_id)

    @app.get("/api/conversations")
    def conversations():
        return store.conversations()

    @app.get("/api/conversations/{conversation_id}")
    def conversation(conversation_id: int):
        return store.messages(conversation_id)

    @app.delete("/api/conversations/{conversation_id}", status_code=204)
    def delete_conversation(conversation_id: int):
        found(store.delete_conversation(conversation_id))

    @app.get("/api/memories")
    def memories():
        return store.memories()

    @app.post("/api/memories", status_code=201)
    def add_memory(m: Memory):
        store.add_memory(m.text)

    @app.delete("/api/memories/{memory_id}", status_code=204)
    def delete_memory(memory_id: int):
        found(store.delete_memory(memory_id))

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

    ItemId = Annotated[int, PathParam(ge=1, le=2**53)]
    join = lambda xs: ",".join(map(str, sorted(set(xs))))

    @app.put("/api/shopping/{item_id}", status_code=204)
    def put_shopping(item_id: ItemId, i: ShoppingItem):
        store.put("shopping", item_id, {"name": i.name, "done": int(i.done)})

    @app.put("/api/chores/{item_id}", status_code=204)
    def put_chore(item_id: ItemId, c: Chore):
        store.put("chores", item_id, {"name": c.name, "interval_days": c.interval_days,
                                      "last_done": c.last_done and c.last_done.isoformat()})

    @app.put("/api/garbage/{item_id}", status_code=204)
    def put_garbage(item_id: ItemId, g: Garbage):
        store.put("garbage", item_id, {"name": g.name, "weekdays": join(g.weekdays),
                                       "weeks": join(g.weeks)})

    @app.delete("/api/{table}/{item_id}", status_code=204)
    def delete(table: str, item_id: int):
        try:
            found(store.delete(table, item_id))
        except ValueError:
            raise HTTPException(404, "見つかりません")

    # API より後に置く
    app.mount("/", StaticFiles(directory=WEB, html=True), name="web")
    return app
