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

## スマホアプリのように使う

yamori は家に置いたPCで動かし、スマホからは [Tailscale](https://tailscale.com/)
(個人利用は無料プランあり)で https 接続します。外出先からも使えて、
インターネットに公開せずに済みます。

1. PCとスマホの両方に Tailscale を入れ、同じアカウントでログインする
2. PCで `python -m yamori` を起動する
3. PCで `tailscale serve --bg 8000` を実行する(初回は HTTPS の有効化を案内されます)
4. 表示された `https://….ts.net` をスマホで開き、ホーム画面に追加する
   - iPhone: Safari の共有ボタン →「ホーム画面に追加」(iOS 16.4 以上)
   - Android: Chrome のメニュー →「ホーム画面に追加」または「アプリをインストール」
5. ホーム画面のアイコンから開き、「この端末で通知を受け取る」を押す

**ログイン機能はありません。** `tailscale funnel` などでインターネットに公開しないでください。

## 通知

毎日20時以降に1回、ゴミの日と期限が来た家事を、登録した端末に送ります。
PCでアプリを起動している間だけ動きます。

| 環境変数 | 内容 | 初期値 |
|---|---|---|
| `YAMORI_NOTIFY_HOUR` | 通知する時刻(時) | `20` |
| `YAMORI_TZ` | タイムゾーン | `Asia/Tokyo` |
| `YAMORI_DB` | データの保存先 | `yamori.db` |
| `YAMORI_DISCORD_WEBHOOK` | 設定すると Discord にも送る(秘密にしてください) | なし |

通知用の鍵は `yamori.vapid.pem` に自動で作られます。秘密にして、消さないでください
(消すと端末の再登録が必要です)。

## これから

- SwitchBot の状態表示と操作
- ローカルLLMから `yamori/store.py` の機能を呼ぶ

## テスト

```sh
pip install pytest
pytest
```
