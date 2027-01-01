from datetime import date

import pytest
from fastapi.testclient import TestClient

from yamori.app import create_app
from yamori.store import Store, collects_on

H = {"x-yamori": "1"}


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
    assert s.claim_notification(day)
    assert not s.claim_notification(day)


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
    for path in ("/sw.js", "/static/manifest.webmanifest", "/static/icon-180.png",
                 "/static/icon-192.png", "/static/icon-512.png"):
        assert client.get(path).status_code == 200, path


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
