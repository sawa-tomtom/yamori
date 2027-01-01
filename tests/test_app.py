import asyncio
import base64
import time
from datetime import date, datetime

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from yamori import memory, scan
from yamori.chat import run_tool, system_prompt
from yamori.memory import classify as real_classify
from yamori.memory import split as real_split
from yamori.memory import learn as real_learn
from yamori.app import check_in, create_app, remind
from yamori.store import Store, collects_on

H = {"x-yamori": "1"}


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    async def no_title(messages):
        return ""
    monkeypatch.setattr("yamori.app.make_title", no_title)

    async def no_learn(store, content):
        return None
    monkeypatch.setattr("yamori.memory.learn", no_learn)

    async def no_classify(store):
        return None
    monkeypatch.setattr("yamori.memory.classify", no_classify)
    monkeypatch.setattr("yamori.memory.organize", no_classify)

    async def no_send(topic):
        return True
    monkeypatch.setattr("yamori.checkin.send", no_send)
    monkeypatch.setenv("YAMORI_MAIL_DIR", str(tmp_path / "mail"))


@pytest.fixture
def client(tmp_path):
    return TestClient(create_app(tmp_path / "t.db"))


def test_nth_weekday():
    # 2027年1月の水曜: 6, 13, 20, 27
    hits = [d for d in range(1, 32) if collects_on([2], [2, 4], date(2027, 1, d))]
    assert hits == [13, 27]


def test_message_and_chores(tmp_path):
    s = Store(tmp_path / "t.db")
    day = date(2027, 1, 5)  # 火
    s.add_garbage("燃えるゴミ", [2], [])
    s.add_chore("掃除", 14, date(2026, 12, 22))
    assert s.message(day) == "🗑 明日のゴミ: 燃えるゴミ\n🧹 そろそろやる家事: 掃除"
    s.finish_chore(1, day)
    assert s.chores(day)[0]["days_left"] == 14


def test_notification_once_per_day(tmp_path):
    s = Store(tmp_path / "t.db")
    day = date(2027, 1, 5)
    assert s.claim_notification("2027-01-05/7")
    assert not s.claim_notification("2027-01-05/7")
    assert s.claim_notification("2027-01-05/21")


def test_api(client):
    assert client.post("/api/shopping", json={"name": "牛乳"}, headers=H).status_code == 201
    assert client.patch("/api/shopping/1", json={"done": True}, headers=H).status_code == 204
    assert client.get("/api/state").json()["shopping"] == [{"id": 1, "name": "牛乳", "done": 1}]
    assert client.delete("/api/shopping/1", headers=H).status_code == 204
    assert client.delete("/api/shopping/1", headers=H).status_code == 404
    assert client.delete("/api/sent/1", headers=H).status_code == 404


def test_rejects_bad_requests(client):
    assert client.post("/api/shopping", json={"name": "x"}).status_code == 403
    assert client.post("/api/shopping", json={"name": "  "}, headers=H).status_code == 422
    body = {"name": "x", "weekdays": [7]}
    assert client.post("/api/garbage", json=body, headers=H).status_code == 422


def test_app_files(client):
    for path in ("/", "/sw.js", "/manifest.webmanifest", "/gecko-180.png",
                 "/gecko-192.png", "/gecko-512.png"):
        assert client.get(path).status_code == 200, path


def test_put_and_restore(client):
    big = 180000000000001
    for path, body in (("shopping", {"name": "牛乳", "done": True}),
                       ("chores", {"name": "掃除", "interval_days": 7, "last_done": None}),
                       ("garbage", {"name": "プラ", "weekdays": [4, 1], "weeks": []})):
        assert client.put(f"/api/{path}/{big}", json=body, headers=H).status_code == 204
        assert client.put(f"/api/{path}/{big}", json=body, headers=H).status_code == 204
        assert client.put(f"/api/{path}/{big}", json=body).status_code == 403
    state = client.get("/api/state").json()
    assert [len(state[t]) for t in ("shopping", "chores", "garbage")] == [1, 1, 1]
    assert state["garbage"][0]["weekdays"] == [1, 4]


def test_push(client, monkeypatch):
    calls = []
    monkeypatch.setattr("yamori.push.webpush", lambda sub, text, **kw: calls.append(sub["endpoint"]))
    sub = {"endpoint": "https://web.push.apple.com/abc", "keys": {"p256dh": "p", "auth": "a"}}
    assert client.post("/api/push/subscribe", json=sub, headers=H).status_code == 204
    assert client.post("/api/push/test", headers=H).json() == {"sent": 1}
    assert calls == [sub["endpoint"]]
    assert client.get("/api/push/key").json()["key"]
    for bad in ("http://web.push.apple.com/a", "https://192.168.0.1/a", "https://evilpush.apple.com/a"):
        assert client.post("/api/push/subscribe", json={**sub, "endpoint": bad}, headers=H).status_code == 422


def test_chat_runs_tools(client, monkeypatch):
    client.post("/api/chores", json={"name": "掃除", "interval_days": 7}, headers=H)
    replies = iter([
        {"role": "assistant", "content": "", "tool_calls": [
            {"function": {"name": "add_shopping", "arguments": {"names": ["牛乳", "卵", "牛乳"]}}},
            {"function": {"name": "finish_chore", "arguments": {"id": 1}}},
            {"function": {"name": "mark_bought", "arguments": {"id": 99}}},
            {"function": {"name": "delete_all", "arguments": {}}}]},
        {"role": "assistant", "content": "やっておきました"}])

    async def fake(messages):
        return next(replies)
    monkeypatch.setattr("yamori.chat.ask_ollama", fake)

    body = {"content": "牛乳と卵がない。掃除した"}
    assert client.post("/api/chat", json=body, headers=H).json() == {
        "conversation_id": 1,
        "answer": "✅ 買い物リストに追加: 牛乳、卵\n✅ 家事を完了: 掃除\nやっておきました"}
    state = client.get("/api/state").json()
    assert [i["name"] for i in state["shopping"]] == ["牛乳", "卵"]
    assert state["chores"][0]["days_left"] == 7


def test_chat_without_ollama(client, monkeypatch):
    monkeypatch.setenv("YAMORI_OLLAMA_URL", "http://127.0.0.1:1")
    body = {"content": "こんにちは"}
    res = client.post("/api/chat", json=body, headers=H)
    assert res.status_code == 503
    assert "Ollama" in res.json()["detail"]
    assert client.get("/api/conversations").json() == []
    assert client.post("/api/chat", json={"content": " "}, headers=H).status_code == 422


def test_history_and_memory(client, monkeypatch):
    seen = []
    replies = iter([
        {"role": "assistant", "content": "", "tool_calls": [
            {"function": {"name": "remember", "arguments": {"fact": "辛いものが苦手"}}}]},
        {"role": "assistant", "content": "覚えておくね"},
        {"role": "assistant", "content": "シチューはどう？"}])

    async def fake(messages):
        seen.append(list(messages))
        return next(replies)
    monkeypatch.setattr("yamori.chat.ask_ollama", fake)

    first = client.post("/api/chat", json={"content": "辛いの苦手なんだ"}, headers=H).json()
    body = {"content": "晩ごはんは？", "conversation_id": first["conversation_id"]}
    client.post("/api/chat", json=body, headers=H)
    assert "辛いものが苦手" in seen[-1][0]["content"]
    assert [m["content"] for m in seen[-1][1:]] == ["辛いの苦手なんだ", "✅ 覚えた: 辛いものが苦手\n覚えておくね", "晩ごはんは？"]
    assert len(client.get("/api/conversations/1").json()) == 4
    assert client.delete("/api/conversations/1", headers=H).status_code == 204
    assert client.get("/api/conversations").json() == []
    assert client.delete("/api/memories/1", headers=H).status_code == 204
    assert client.get("/api/memories").json() == []


def photo():
    image = np.full((900, 700, 3), 40, np.uint8)
    cv2.fillConvexPoly(image, np.array([[120, 100], [600, 140], [580, 800], [90, 760]]), (235, 235, 235))
    return "data:image/jpeg;base64," + base64.b64encode(cv2.imencode(".jpg", image)[1]).decode()


def test_scan_and_mail(client, monkeypatch, tmp_path):
    monkeypatch.setenv("YAMORI_MAIL_DIR", str(tmp_path / "mail"))

    async def fake(messages, tools=None, format=None):
        return {"content": '{"title": "../電気代/1月", "category": "支払い", "due": "2000-01-02", "summary": "請求書"}'}
    monkeypatch.setattr("yamori.scan.ask_ollama", fake)

    corners = client.post("/api/scan/detect", json={"image": photo()}, headers=H).json()["corners"]
    assert corners[0] == pytest.approx([120 / 700, 100 / 900], abs=0.02)
    assert corners[2] == pytest.approx([580 / 700, 800 / 900], abs=0.02)

    page = {"image": photo(), "corners": corners}
    mail = client.post("/api/mail", json={"pages": [page, page]}, headers=H).json()
    assert mail["category"] == "支払い"
    assert mail["path"].startswith("支払い/") and mail["path"].endswith("_電気代_1月.pdf")
    assert (tmp_path / "mail" / mail["path"]).read_bytes().startswith(b"%PDF")
    assert client.get(f"/api/mail/{mail['id']}/file").status_code == 200
    assert "期限が近い書類" in client.get("/api/state").json()["message"]

    edit = {"title": "電気", "category": "お知らせ", "due": None, "done": True}
    assert client.put(f"/api/mail/{mail['id']}", json=edit, headers=H).status_code == 204
    assert list((tmp_path / "mail" / "お知らせ").glob("*_電気.pdf"))
    assert client.put(f"/api/mail/{mail['id']}", json={**edit, "category": "../x"}, headers=H).status_code == 422
    assert client.delete(f"/api/mail/{mail['id']}", headers=H).status_code == 204
    assert list((tmp_path / "mail" / "_ごみ箱").glob("*.pdf"))
    assert client.post("/api/scan/detect", json={"image": "AAAA"}, headers=H).status_code == 422


def test_import_search_and_title(client, monkeypatch, tmp_path):
    async def fake(messages, tools=None, format=None):
        return {"content": '{"title": "火災保険の証券", "category": "保険・医療", "due": "", "summary": "火災保険"}'}
    monkeypatch.setattr("yamori.scan.ask_ollama", fake)
    png = cv2.imencode(".png", np.full((200, 100, 3), 255, np.uint8))[1].tobytes()
    body = {"name": "a.png", "data": base64.b64encode(png).decode()}
    assert client.post("/api/mail/import", json=body, headers=H).status_code == 201
    assert len(client.get("/api/mail", params={"q": "火災"}).json()["items"]) == 1
    assert client.get("/api/mail", params={"q": "車検"}).json()["items"] == []
    bad = {"name": "a.exe", "data": "AAAA"}
    assert client.post("/api/mail/import", json=bad, headers=H).status_code == 422

    inbox = tmp_path / "mail" / "_受け取り"
    inbox.mkdir()
    (inbox / "b.png").write_bytes(png)
    (inbox / "c.pdf").write_bytes(b"broken")
    store = Store(tmp_path / "t.db")
    asyncio.run(scan.import_inbox(store, date(2027, 1, 1), time.time() + 60))
    assert len(store.mails()) == 2
    assert (tmp_path / "mail" / "_取り込み済み" / "b.png").exists()
    assert (tmp_path / "mail" / "_読めなかった" / "c.pdf").exists()

    async def answer(messages):
        return {"content": "はい"}

    async def title(messages):
        return "保険の相談"
    monkeypatch.setattr("yamori.chat.ask_ollama", answer)
    monkeypatch.setattr("yamori.app.make_title", title)
    client.post("/api/chat", json={"content": "保険について"}, headers=H)
    assert client.get("/api/conversations").json()[0]["title"] == "保険の相談"


def test_apple_corners_are_flipped():
    class Point:
        def __init__(self, x, y):
            self.x, self.y = x, y

    class Found:
        confidence = lambda self: 0.9
        topLeft = lambda self: Point(0.1, 0.9)
        topRight = lambda self: Point(0.8, 0.9)
        bottomRight = lambda self: Point(0.8, 0.2)
        bottomLeft = lambda self: Point(0.1, 0.2)

    assert scan.apple_corners([Found()])[0] == pytest.approx([0.1, 0.1])
    assert scan.apple_corners([Found()])[2] == pytest.approx([0.8, 0.8])
    assert scan.apple_corners([]) is None


def test_login(client, monkeypatch):
    monkeypatch.setenv("YAMORI_KEY", "abc123")
    assert client.get("/api/state").status_code == 401
    assert client.get("/", follow_redirects=False).headers["location"] == "login"
    assert client.get("/login").status_code == 200
    bad = {"user": "test", "password": "x"}
    assert client.post("/login", json=bad, headers=H).status_code == 401
    good = {"user": "Test", "password": "test"}
    assert client.post("/login", json=good, headers=H).status_code == 204
    assert client.get("/api/state").status_code == 200


def test_talk_and_check_in(client, monkeypatch, tmp_path):
    async def fake(messages, tools=None, format=None):
        return {"content": "おはよう！"}
    monkeypatch.setattr("yamori.checkin.ask_ollama", fake)

    res = client.post("/api/talk", headers=H).json()
    assert client.get(f"/api/conversations/{res['conversation_id']}").json() == [
        {"role": "assistant", "content": "おはよう！"}]
    assert client.get("/api/notify").json()["topic"].startswith("yamori-")

    store = Store(tmp_path / "t.db")
    push = type("P", (), {"send": lambda self, text: 0})()
    at = lambda hour: datetime(2027, 1, 5, hour, 30)
    assert not asyncio.run(check_in(store, push, "x", None, at(7)))  # 伝えることがない
    store.add_chore("掃除", 7)
    assert not asyncio.run(check_in(store, push, "x", None, at(12)))  # 時間外
    assert asyncio.run(check_in(store, push, "x", None, at(7)))
    assert not asyncio.run(check_in(store, push, "x", None, at(8)))  # 同じ回は1度だけ
    assert asyncio.run(check_in(store, push, "x", None, at(21)))
    text = store.greeting("2027-01-05")["text"]
    assert text.startswith("おはよう！") and "掃除" in text


def test_chat_attachment(client, monkeypatch):
    async def fake(messages, tools=None, format=None):
        return {"content": '{"title": "健診のお知らせ", "category": "お知らせ", "due": "2027-02-01", "summary": "健診"}'}
    monkeypatch.setattr("yamori.scan.ask_ollama", fake)
    png = cv2.imencode(".png", np.full((200, 100, 3), 255, np.uint8))[1].tobytes()
    body = {"name": "a.jpg", "data": base64.b64encode(png).decode()}
    res = client.post("/api/chat/attach", json=body, headers=H).json()
    assert "健診のお知らせ" in res["answer"] and "2027-02-01" in res["answer"]
    assert [m["role"] for m in client.get(f"/api/conversations/{res['conversation_id']}").json()] == ["user", "assistant"]
    assert len(client.get("/api/mail").json()["items"]) == 1


def test_learn_and_summarize(monkeypatch, tmp_path):
    replies = []

    async def fake(messages, tools=None, format=None):
        return {"content": replies.pop(0)}
    monkeypatch.setattr("yamori.memory.ask_ollama", fake)
    s = Store(tmp_path / "t.db")

    replies.append('{"facts": ["大学生", "パスワードは1234"]}')
    asyncio.run(real_learn(s, "私は大学生でパスワードは1234です"))
    assert [m["text"] for m in s.memories()] == ["大学生"]

    for n in range(70):
        s.add_memory(f"記録{n}")
    replies.append('{"profile": "大学生。色々な記録がある。"}')
    asyncio.run(memory.summarize(s))
    text, upto = s.profile()
    assert text.startswith("大学生") and upto == 40
    assert len(s.memories()) == 71  # 元の記録は残る
    prompt = system_prompt(s, date(2027, 1, 1))
    assert "まとめ: 大学生" in prompt and "記録69" in prompt and "記録5\n" not in prompt
    s.delete_memory(1)
    assert s.profile() == ("", 0)


def test_classify(monkeypatch, tmp_path):
    async def fake(messages, tools=None, format=None):
        return {"content": '{"items": [{"id": 1, "category": "好き・苦手"}, {"id": 2, "category": "変な分類"}]}'}
    monkeypatch.setattr("yamori.memory.ask_ollama", fake)
    s = Store(tmp_path / "t.db")
    s.add_memory("辛いものが苦手")
    s.add_memory("大学生")
    asyncio.run(real_classify(s))
    assert [m["category"] for m in s.memories()] == ["好き・苦手", "その他"]


def test_split(monkeypatch, tmp_path):
    async def fake(messages, tools=None, format=None):
        return {"content": '{"items": [{"text": "大学生", "category": "仕事・学校"}, {"text": "辛いものが苦手", "category": "好き・苦手"}]}'}
    monkeypatch.setattr("yamori.memory.ask_ollama", fake)
    s = Store(tmp_path / "t.db")
    long = "私は大学生で、それから辛いものがすごく苦手なので覚えておいてほしいです"
    s.add_memory(long)
    asyncio.run(real_split(s))
    assert [(m["text"], m["category"]) for m in s.memories()] == [("大学生", "仕事・学校"), ("辛いものが苦手", "好き・苦手")]
    asyncio.run(real_split(s))  # 分けたものは分け直さない
    assert len(s.memories()) == 2


def test_instructions(client, tmp_path):
    assert client.put("/api/instructions", json={"text": "タメ口で"}, headers=H).status_code == 204
    assert client.get("/api/instructions").json() == {"text": "タメ口で"}
    prompt = system_prompt(Store(tmp_path / "t.db"), date(2027, 1, 1))
    assert "タメ口で" in prompt and "想像で答えません" in prompt


def test_tasks_by_chat_and_reminder(tmp_path):
    s = Store(tmp_path / "t.db")
    today = date(2027, 1, 5)
    args = {"title": "歯医者", "date": "2027-01-05", "time": "15:00"}
    assert run_tool(s, today, "add_task", args)[1] == "予定に追加: 1/5(火) 15:00 歯医者"
    assert run_tool(s, today, "add_task", args)[1] is None  # 二重登録しない
    assert run_tool(s, today, "add_task", {"title": "x", "date": "2027-01-01"})[1] is None
    assert run_tool(s, today, "add_task", {"title": "x", "time": "25:00"})[1] is None
    run_tool(s, today, "add_task", {"title": "牛乳の支払い", "date": "2027-01-06"})
    assert "📅 今日の予定: 15:00 歯医者" in s.message(today)
    assert "📅 明日の予定: 牛乳の支払い" in s.message(today)
    assert "2027-01-06(水)" in system_prompt(s, today)

    push = type("P", (), {"send": lambda self, text: 0})()
    at = lambda h, m: datetime(2027, 1, 5, h, m)
    asyncio.run(remind(s, push, "x", at(14, 0)))
    assert s.greeting("2027-01-05") is None
    asyncio.run(remind(s, push, "x", at(14, 35)))
    asyncio.run(remind(s, push, "x", at(14, 36)))
    assert s.greeting("2027-01-05")["text"] == "⏰ 15:00 歯医者"
    assert len(s.conversations()) == 1
    assert run_tool(s, today, "complete_task", {"id": 1})[1] == "完了: 歯医者"


def test_task_api(client):
    body = {"title": "掃除", "date": "2027-01-05", "time": "09:00", "done": False}
    assert client.put("/api/tasks/5", json=body, headers=H).status_code == 204
    assert client.get("/api/state").json()["tasks"][0]["title"] == "掃除"
    assert client.put("/api/tasks/5", json={**body, "time": "9時"}, headers=H).status_code == 422
    assert client.delete("/api/tasks/5", headers=H).status_code == 204


def test_running_out(tmp_path):
    s = Store(tmp_path / "t.db")
    for day in (1, 11, 21):
        s.record_purchase("洗剤", date(2027, 1, day))
    s.record_purchase("卵", date(2027, 1, 1))
    assert s.running_out(date(2027, 1, 25)) == []  # まだ早い
    assert s.running_out(date(2027, 1, 30)) == [{"name": "洗剤", "since": 9, "interval": 10}]
    assert "そろそろ切れそう: 洗剤" in s.message(date(2027, 1, 30))
    assert s.running_out(date(2027, 3, 30)) == []  # 間が空きすぎた物は出さない
    s.add_shopping("洗剤")
    assert s.running_out(date(2027, 1, 30)) == []  # もうリストにある
    assert run_tool(s, date(2027, 2, 1), "mark_bought", {"id": 1})[1] == "買った: 洗剤"
    s.record_purchase("洗剤", date(2027, 2, 1), done=False)
    assert len(s._all("SELECT * FROM purchases WHERE name='洗剤'")) == 3


def test_purchase_and_belongings_api(client, tmp_path):
    client.put("/api/shopping/1", json={"name": "米", "done": False}, headers=H)
    client.put("/api/shopping/1", json={"name": "米", "done": True}, headers=H)
    s = Store(tmp_path / "t.db")
    assert [r["name"] for r in s._all("SELECT name FROM purchases")] == ["米"]
    client.patch("/api/shopping/1", json={"done": False}, headers=H)
    assert s._all("SELECT name FROM purchases") == []
    body = {"name": "鍵", "checked": "2027-01-05"}
    assert client.put("/api/belongings/3", json=body, headers=H).status_code == 204
    assert client.get("/api/state").json()["belongings"] == [{"id": 3, **body}]
    assert client.delete("/api/belongings/3", headers=H).status_code == 204
