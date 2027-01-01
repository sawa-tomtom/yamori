"""yamori の方から話しかける。朝と夜のお知らせと、「なんか話しかけて」。"""
import logging
import os
import secrets
from pathlib import Path

import httpx

from .chat import ChatError, ask_ollama, system_prompt

log = logging.getLogger("yamori")
NTFY_URL = "https://ntfy.sh"


def hours():
    """話しかける時刻(朝, 夜)。"""
    return [int(h) for h in os.getenv("YAMORI_HOURS", "7,21").split(",") if h.strip()]


def due_hour(now):
    """今が話しかける時間(指定の時刻から2時間以内)なら、その時刻を返す。"""
    return next((h for h in hours() if h <= now.hour < h + 2), None)


def ntfy_topic(path):
    """通知の宛先名。推測されないように長い乱数にする。"""
    path = Path(path)
    if path.exists() and (topic := path.read_text().strip()):
        return topic
    topic = "yamori-" + secrets.token_hex(12)
    path.touch(mode=0o600)
    path.write_text(topic)
    return topic


async def send(topic):
    """公開サーバーを通るので、中身は書かない。成功したら True。"""
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            res = await client.post(NTFY_URL, json={
                "topic": topic, "title": "yamori", "message": "yamoriからお知らせがあるよ"})
            return res.is_success
    except httpx.HTTPError as e:
        log.warning("通知に失敗しました: %s", type(e).__name__)
        return False


async def _say(store, today, request):
    reply = await ask_ollama([{"role": "system", "content": system_prompt(store, today)},
                              {"role": "user", "content": request}], tools=None)
    return reply.get("content", "").replace("**", "").strip()


async def opener(store, today):
    """「なんか話しかけて」の返事。"""
    angle = secrets.choice(["覚えていることから話を広げる", "今日の過ごし方を提案する",
                            "軽い質問をして、利用者のことを知る", "ちょっとした豆知識を話す",
                            "季節の話をする", "小さな挑戦を一つすすめる"])
    text = await _say(store, today, f"あなたの方から話しかけてください。今回は「{angle}」。2〜3文で、最後は返事しやすく。")
    if not text:
        raise ChatError("うまく言葉が出ませんでした。もう一度押してください。")
    return text


async def greeting(store, today, morning):
    """朝と夜のお知らせ。伝えることがなければ空文字。日付や期限はアプリが書く。"""
    facts = store.message(today)
    if not facts:
        return ""
    try:
        word = await _say(store, today, ("朝" if morning else "夜") +
                          "の挨拶と一言を、あなたから1〜2文で。日付、ゴミ、期限の話は別に表示するので書かないでください。")
    except ChatError:
        word = ""
    return "\n".join(filter(None, [word or ("おはよう" if morning else "おつかれさま"), facts]))
