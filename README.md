# yamori

家の生活アプリ。今できることは次の3つです。

- 🛒 買い物リスト
- 🧹 定期的な家事(前回から何日たったかで知らせる)
- 🗑 ゴミの日(毎週、または第2・4水曜などの指定)

## 起動

Python 3.10 以上が必要です。

```sh
python3 -m venv .venv
. .venv/bin/activate        # Windows は .venv\Scripts\activate
pip install -r requirements.txt
python -m yamori
```

ブラウザで http://127.0.0.1:8000 を開きます。データは `yamori.db` に保存されます。

## スマホから使う

同じ Wi-Fi のスマホから開くには、次のように起動して
`http://(PCのIPアドレス):8000` を開きます。

```sh
YAMORI_HOST=0.0.0.0 python -m yamori
```

**ログイン機能はありません。** 家の中のネットワークだけで使い、インターネットには公開しないでください。

## 通知(任意)

Discord の Webhook URL を設定すると、毎日20時以降に1回、
ゴミの日と期限が来た家事を送ります。アプリを起動している間だけ動きます。

| 環境変数 | 内容 | 初期値 |
|---|---|---|
| `YAMORI_DISCORD_WEBHOOK` | Webhook の URL(秘密にしてください) | なし |
| `YAMORI_NOTIFY_HOUR` | 通知する時刻(時) | `20` |
| `YAMORI_TZ` | タイムゾーン | `Asia/Tokyo` |
| `YAMORI_DB` | データの保存先 | `yamori.db` |

## これから

- SwitchBot の状態表示と操作
- ローカルLLMから `yamori/store.py` の機能を呼ぶ

## テスト

```sh
pip install pytest
pytest
```
