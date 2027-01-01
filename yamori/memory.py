"""利用者のことを覚える。会話から拾い、増えたら要約する(元の記録は残す)。"""
import json
import logging

from .chat import ChatError, ask_ollama

log = logging.getLogger("yamori")
KEEP_RECENT = 20   # 新しいものは要約せず、そのまま使う
BATCH = 40         # 1回で要約する数
CATEGORIES = ["好き・苦手", "仕事・学校", "生活の習慣", "家族・友人", "持ち物・住まい", "目標・予定", "その他"]
SECRET_WORDS = ("パスワード", "暗証番号", "password", "マイナンバー", "カード番号", "口座番号")


def acceptable(fact):
    return bool(fact) and not any(w in fact.lower() for w in SECRET_WORDS)


async def _json(prompt):
    reply = await ask_ollama([{"role": "user", "content": prompt}], tools=None, format="json")
    return json.loads(reply["content"])


async def learn(store, message):
    """利用者の発言から、今後も役立つことを拾う。"""
    if len(message) < 6:
        return
    known = "\n".join(f"- {m['text']}" for m in store.memories()[-40:]) or "- なし"
    try:
        data = await _json(
            '次の発言から、話した本人について今後も役立つ事実だけを抜き出し、{"facts": ["短い一文"]} の形で返してください。\n'
            "対象: 好み、苦手、仕事や学校、生活の習慣、家族や友人、持ち物、目標、住まい。\n"
            "1つの文には事実を1つだけ入れ、25字以内にします。\n"
            "質問、頼みごと、その場限りの気分、覚え済みのこと、推測は含めません。なければ空の配列。\n"
            f"覚え済み:\n{known}\n発言:\n{message[:1500]}")
        facts = data["facts"]
        for fact in facts[:8] if isinstance(facts, list) else []:
            fact = str(fact).strip()[:200]
            if acceptable(fact):
                store.add_memory(fact)
    except (ChatError, ValueError, KeyError, TypeError) as e:
        log.warning("記憶の抽出に失敗しました: %s", type(e).__name__)


async def summarize(store):
    """要約していない記憶が増えたら、古いものをまとめる。"""
    profile, upto = store.profile()
    pending = [m for m in store.memories() if m["id"] > upto]
    if len(pending) < KEEP_RECENT + BATCH:
        return
    batch = pending[:BATCH]
    try:
        data = await _json(
            'ある人についての記録を、事実を落とさず重複をまとめて、800字以内にしてください。{"profile": "..."} の形で返します。'
            "書かれていないことは足さないでください。食い違う場合は新しい記録を優先します。\n"
            f"これまでのまとめ:\n{profile or 'なし'}\n新しい記録(下ほど新しい):\n"
            + "\n".join(f"- {m['text']}" for m in batch))
        text = str(data["profile"]).strip()[:1500]
    except (ChatError, ValueError, KeyError, TypeError) as e:
        log.warning("記憶の要約に失敗しました: %s", type(e).__name__)
        return
    if text:
        store.set_profile(text, batch[-1]["id"])


async def classify(store):
    """まだ分類していない記憶に、種類を付ける。失敗したら次の機会に。"""
    pending = [m for m in store.memories() if not m["category"]][:20]
    if not pending:
        return
    try:
        data = await _json(
            f"次の記録を1つずつ分類してください。分類は: {'、'.join(CATEGORIES)}\n"
            '{"items": [{"id": 番号, "category": "分類"}]} の形で返してください。\n'
            + "\n".join(f"{m['id']}: {m['text']}" for m in pending))
        chosen = {int(i["id"]): i["category"] for i in data["items"]}
    except (ChatError, ValueError, KeyError, TypeError) as e:
        log.warning("記憶の分類に失敗しました: %s", type(e).__name__)
        return
    for m in pending:
        category = chosen.get(m["id"])
        store.set_memory_category(m["id"], category if category in CATEGORIES else "その他")


async def split(store):
    """文章のかたまりで覚えたものを、短い項目に分けて分類する。"""
    long = [m for m in store.memories() if not m["tidy"] and (len(m["text"]) > 30 or "\n" in m["text"])]
    for memory in long[:10]:
        try:
            data = await _json(
                "次の記録を、1項目に1つの事実だけを持つ短い文に分けて、分類してください。"
                "事実は落とさず、書かれていないことは足さないでください。\n"
                f"分類は: {'、'.join(CATEGORIES)}\n"
                '{"items": [{"text": "短い文", "category": "分類"}]} の形で返してください。\n'
                f"記録:\n{memory['text'][:1000]}")
            items = [(str(i["text"]).strip()[:100],
                      i["category"] if i["category"] in CATEGORIES else "その他") for i in data["items"]]
        except (ChatError, ValueError, KeyError, TypeError) as e:
            log.warning("記憶の整理に失敗しました: %s", type(e).__name__)
            return
        if items := [(text, category) for text, category in items if acceptable(text)]:
            store.split_memory(memory, items)


async def organize(store):
    await split(store)
    await classify(store)
