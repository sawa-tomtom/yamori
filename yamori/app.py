import asyncio
import base64
import logging
import os
import secrets
import time
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Annotated
from zoneinfo import ZoneInfo

import httpx
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi import Path as PathParam
from fastapi.responses import (FileResponse, HTMLResponse, JSONResponse, PlainTextResponse,
                               RedirectResponse, Response)
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StringConstraints

from . import checkin, memory, scan
from .chat import ChatError, chat, make_title
from .push import Push, allowed_endpoint
from .store import Store

log = logging.getLogger("yamori")
TZ = ZoneInfo(os.getenv("YAMORI_TZ", "Asia/Tokyo"))
# 画面は GitHub Pages 版と同じもの
WEB = Path(__file__).parent.parent / "docs"

Day = date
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
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


Corner = tuple[Annotated[float, Field(ge=0, le=1)], Annotated[float, Field(ge=0, le=1)]]


class Photo(BaseModel):
    image: str = Field(max_length=8_000_000)


class Page(Photo):
    corners: list[Corner] = Field(min_length=4, max_length=4)


class NewMail(BaseModel):
    pages: list[Page] = Field(min_length=1, max_length=2)


class Task(BaseModel):
    title: Name
    date: Day | None = None
    time: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    done: bool = False


class Belonging(Item):
    checked: date | None = None


class Instructions(BaseModel):
    text: str = Field(max_length=1000)


class Upload(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    data: str = Field(max_length=28_000_000)  # 約20MB


class Attachment(Upload):
    conversation_id: int | None = None


class MailEdit(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
    category: str
    due: date | None = None
    done: bool = False


LOGIN_PAGE = """<!DOCTYPE html>
<html lang="ja"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#faf6ec"><title>yamori</title>
<style>body{background:#faf6ec;color:#2b2a24;font:16px system-ui;max-width:20rem;margin:20vh auto 0;padding:0 1rem}
input,button{display:block;width:100%;box-sizing:border-box;font:inherit;min-height:48px;margin:.6rem 0;border-radius:12px;border:1px solid #ebe4d3;padding:0 1rem}
button{background:#2f6b52;color:#fffdf7;border:0}</style>
<h1>🦎 yamori</h1>
<form><input name="user" placeholder="ユーザー名" autocomplete="username" autocapitalize="none" required>
<input name="password" type="password" placeholder="パスワード" autocomplete="current-password" required>
<button>ログイン</button></form><p role="alert"></p>
<script>
document.querySelector("form").onsubmit = async (e) => {
  e.preventDefault();
  const res = await fetch("login", {method: "POST", headers: {"x-yamori": "1", "content-type": "application/json"},
    body: JSON.stringify(Object.fromEntries(new FormData(e.target)))});
  if (res.ok) location.replace("./");
  else document.querySelector("p").textContent = "ユーザー名かパスワードが違います";
};
</script></html>"""


class Login(BaseModel):
    user: str = Field(max_length=100)
    password: str = Field(max_length=200)


def same(a, b):
    return secrets.compare_digest(a.encode(), b.encode())


def today():
    return datetime.now(TZ).date()


async def check_in(store, push, topic, webhook, now):
    """朝と夜に話しかける。送ったら True。伝えることがなければ何もしない。"""
    hour = checkin.due_hour(now)
    day = now.date()
    if hour is None or not store.message(day) or not store.claim_notification(f"{day}/{hour}"):
        return False
    morning = hour < 12
    text = await checkin.greeting(store, day, morning)
    if not text:
        return False
    conversation_id = store.start_conversation("朝のyamori" if morning else "夜のyamori", text)
    store.add_greeting(day.isoformat(), conversation_id, text)
    await checkin.send(topic)
    await asyncio.to_thread(push.send, "yamoriからお知らせがあるよ")
    if webhook:
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                (await client.post(webhook, json={"content": "yamoriからお知らせがあるよ"})).raise_for_status()
        except Exception as e:
            # 例外の本文には Webhook の URL が入ることがあるので、種類だけ記録する
            log.warning("Discord への通知に失敗しました: %s", type(e).__name__)
    return True


async def remind(store, push, topic, now):
    """時刻がある予定は、30分前に知らせる(過ぎても1時間以内なら知らせる)。"""
    for task in store.tasks():
        if task["done"] or task["reminded"] or not task["time"] or task["date"] != now.date().isoformat():
            continue
        due = datetime.combine(now.date(), datetime.strptime(task["time"], "%H:%M").time(), now.tzinfo)
        if not due - timedelta(minutes=30) <= now <= due + timedelta(hours=1):
            continue
        if not store.mark_reminded(task["id"]):
            continue
        text = f"⏰ {task['time']} {task['title']}"
        conversation_id = store.start_conversation("リマインド", text)
        store.add_greeting(now.date().isoformat(), conversation_id, text)
        await checkin.send(topic)
        await asyncio.to_thread(push.send, "yamoriからお知らせがあるよ")


async def notify_loop(store, push, topic, webhook):
    while True:
        try:
            await remind(store, push, topic, datetime.now(TZ))
        except Exception as e:
            log.warning("リマインドに失敗しました: %s", type(e).__name__)
        try:
            await check_in(store, push, topic, webhook, datetime.now(TZ))
        except Exception as e:
            log.warning("お知らせに失敗しました: %s", type(e).__name__)
        await asyncio.sleep(60)


def create_app(db_path=None):
    db_path = Path(db_path or os.getenv("YAMORI_DB", "yamori.db"))
    store = Store(db_path)
    push = Push(store, db_path.with_suffix(".vapid.pem"))
    topic = checkin.ntfy_topic(db_path.with_suffix(".ntfy.key"))

    @asynccontextmanager
    async def lifespan(app):
        task = asyncio.create_task(notify_loop(
            store, push, topic, os.getenv("YAMORI_DISCORD_WEBHOOK")))

        async def watch_inbox():
            while True:
                try:
                    await scan.import_inbox(store, today(), time.time())
                except Exception as e:
                    log.warning("受け取りフォルダの取り込みに失敗しました: %s", type(e).__name__)
                await asyncio.sleep(30)

        inbox_task = asyncio.create_task(watch_inbox())
        # 起動時に、まとまったまま残っている記憶を整理する
        organize_task = asyncio.create_task(memory.organize(store))
        yield
        task.cancel()
        inbox_task.cancel()
        organize_task.cancel()

    app = FastAPI(title="yamori", lifespan=lifespan)

    @app.middleware("http")
    async def require_header(request: Request, call_next):
        # 他のサイトを開いたブラウザから勝手に操作されないようにする
        if request.method not in ("GET", "HEAD") and request.headers.get("x-yamori") != "1":
            return JSONResponse({"detail": "forbidden"}, status_code=403)
        return await call_next(request)

    @app.middleware("http")
    async def require_login(request: Request, call_next):
        """他の端末はログインが必要(端末ごとに1回)。この PC 自身は不要。"""
        key = os.getenv("YAMORI_KEY")
        local = request.client and request.client.host in ("127.0.0.1", "::1")
        if (not key or local or request.url.path == "/login"
                or same(request.cookies.get("yamori_key", ""), key)):
            return await call_next(request)
        if request.url.path == "/":
            return RedirectResponse("login", status_code=303)
        return PlainTextResponse("ログインしてください", status_code=401)

    @app.get("/login")
    def login_page():
        return HTMLResponse(LOGIN_PAGE)

    @app.post("/login", status_code=204)
    async def login(body: Login):
        user_ok = same(body.user.strip().lower(), os.getenv("YAMORI_USER", "test").lower())
        password_ok = same(body.password, os.getenv("YAMORI_PASSWORD") or "test")
        key = os.getenv("YAMORI_KEY")
        if not (user_ok and password_ok and key):
            await asyncio.sleep(1)  # 当てずっぽうを遅くする
            raise HTTPException(401, "違います")
        response = Response(status_code=204)
        response.set_cookie("yamori_key", key, max_age=400 * 86400, httponly=True, samesite="lax")
        return response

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
                "garbage": store.garbage(), "tasks": store.tasks(), "belongings": store.belongings(),
                "running_out": store.running_out(day), "greeting": store.greeting(day.isoformat())}

    @app.post("/api/chat")
    async def talk(body: Chat, background: BackgroundTasks):
        past = store.messages(body.conversation_id) if body.conversation_id else []
        history = [{"role": m["role"], "content": m["content"][:1000]} for m in past[-12:]]
        try:
            result = await chat(store, today(), [*history, {"role": "user", "content": body.content}])
        except ChatError as e:
            raise HTTPException(503, str(e))
        # ✅ の行はアプリが実際に行った操作
        answer = "\n".join(filter(None, [*("✅ " + a for a in result["actions"]), result["reply"]]))
        answer = answer or "(返事がありません)"
        conversation_id = store.add_exchange(body.conversation_id, body.content, answer)
        # 題名は最初と、話が進んだ時に付け直す(返事を待たせないように後で)
        if len(store.messages(conversation_id)) // 2 in (1, 3) or len(store.messages(conversation_id)) % 12 == 0:
            background.add_task(retitle, conversation_id)
        background.add_task(remember_from, body.content)
        return {"conversation_id": conversation_id, "answer": answer}

    async def remember_from(content):
        await memory.learn(store, content)
        await memory.organize(store)
        await memory.summarize(store)

    async def retitle(conversation_id):
        if title := await make_title(store.messages(conversation_id)):
            store.rename_conversation(conversation_id, title)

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
        return await scan.add_pages(store, pages, today())

    @app.post("/api/mail/import", status_code=201)
    async def import_mail(body: Upload):
        try:
            data = base64.b64decode(body.data.split(",", 1)[-1], validate=True)
            return await scan.add_file(store, body.name, data, today())
        except ValueError as e:
            raise HTTPException(422, str(e))

    @app.get("/api/mail")
    def mails(q: str = ""):
        return {"categories": scan.CATEGORIES, "folder": str(scan.mail_dir()),
                "inbox": str(scan.inbox()), "items": store.mails(q[:100])}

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

    @app.post("/api/talk")
    async def talk_to_me():
        try:
            text = await checkin.opener(store, today())
        except ChatError as e:
            raise HTTPException(503, str(e))
        return {"conversation_id": store.start_conversation("yamoriから", text), "answer": text}

    @app.get("/api/notify")
    def notify_settings():
        return {"topic": topic, "hours": checkin.hours()}

    @app.post("/api/notify/test")
    async def notify_test():
        if not await checkin.send(topic):
            raise HTTPException(503, "通知を送れませんでした")
        return {"sent": True}

    @app.post("/api/chat/attach", status_code=201)
    async def attach(body: Attachment):
        """チャットに送られたファイルを書類に保存して、会話にも残す。"""
        mail = await import_mail(body)
        answer = "\n".join(filter(None, [
            f"✅ 書類に保存: {mail['title']}({mail['category']})",
            mail["due"] and f"期限: {mail['due']}(念のため原本も確認してね)",
            mail["summary"]]))
        conversation_id = store.add_exchange(body.conversation_id, f"📎 {body.name}", answer)
        return {"conversation_id": conversation_id, "answer": answer}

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

    @app.post("/api/memories/organize", status_code=204)
    async def organize_memories():
        await memory.organize(store)

    @app.get("/api/instructions")
    def instructions():
        return {"text": store.instructions()}

    @app.put("/api/instructions", status_code=204)
    def set_instructions(body: Instructions):
        store.set_instructions(body.text.strip())

    @app.get("/api/memory-categories")
    def memory_categories():
        return memory.CATEGORIES

    @app.get("/api/profile")
    def profile():
        return {"text": store.profile()[0]}

    @app.post("/api/memories", status_code=201)
    def add_memory(m: Memory, background: BackgroundTasks):
        store.add_memory(m.text)
        background.add_task(memory.organize, store)

    @app.delete("/api/memories/{memory_id}", status_code=204)
    def delete_memory(memory_id: int):
        found(store.delete_memory(memory_id))

    @app.post("/api/shopping", status_code=201)
    def add_shopping(item: Item):
        store.add_shopping(item.name)

    @app.patch("/api/shopping/{item_id}", status_code=204)
    def check_shopping(item_id: int, body: Done):
        before = next((i for i in store.shopping() if i["id"] == item_id), None)
        found(store.set_shopping_done(item_id, body.done))
        if bool(before["done"]) != body.done:
            store.record_purchase(before["name"], today(), body.done)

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
        before = next((x for x in store.shopping() if x["id"] == item_id), None)
        store.put("shopping", item_id, {"name": i.name, "done": int(i.done)})
        if before and bool(before["done"]) != i.done:
            store.record_purchase(i.name, today(), i.done)

    @app.put("/api/chores/{item_id}", status_code=204)
    def put_chore(item_id: ItemId, c: Chore):
        store.put("chores", item_id, {"name": c.name, "interval_days": c.interval_days,
                                      "last_done": c.last_done and c.last_done.isoformat()})

    @app.put("/api/garbage/{item_id}", status_code=204)
    def put_garbage(item_id: ItemId, g: Garbage):
        store.put("garbage", item_id, {"name": g.name, "weekdays": join(g.weekdays),
                                       "weeks": join(g.weeks)})

    @app.put("/api/tasks/{item_id}", status_code=204)
    def put_task(item_id: ItemId, t: Task):
        store.put("tasks", item_id, {"title": t.title, "date": t.date and t.date.isoformat(),
                                     "time": t.time, "done": int(t.done)})

    @app.put("/api/belongings/{item_id}", status_code=204)
    def put_belonging(item_id: ItemId, b: Belonging):
        store.put("belongings", item_id, {"name": b.name, "checked": b.checked and b.checked.isoformat()})

    @app.delete("/api/{table}/{item_id}", status_code=204)
    def delete(table: str, item_id: int):
        try:
            found(store.delete(table, item_id))
        except ValueError:
            raise HTTPException(404, "見つかりません")

    # API より後に置く
    app.mount("/", StaticFiles(directory=WEB, html=True), name="web")
    return app
