# yamori

家の生活アプリ。今できることは次のとおりです。

- 🛒 買い物リスト
- 🧹 定期的な家事(前回から何日たったかで知らせる)
- 🗑 ゴミの日(毎週、または第2・4水曜などの指定)
- 💬 ローカルLLMに話しかけて操作

## スマホ版(GitHub Pages)

`docs/` は、PCなしで動く版です。買い物リスト・家事・ゴミの日だけが使え、
データはスマホのブラウザの中に保存されます(通知とチャットはありません)。
GitHub の Settings → Pages で、ブランチと `/docs` を選ぶと公開できます。

以下は PC で動かす版の説明です。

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

画面は GitHub Pages 版と同じ `docs/` を使います。PC版では「チャット」が使え、
リスト・会話・覚えたことは PC の `yamori.db` に保存されます(GitHub Pages 版とは共有されません)。

## 書類の管理(PC版)

「書類」タブで紙を撮ると、角を補正(Macでは標準の書類検出を使用)して PDF にし、
名前と分類を付けて保存します。PDFや画像の取り込み、中の文字の検索もできます。
保存先は `~/yamori-docs/`(`YAMORI_MAIL_DIR` で変更可)で、その中の `_受け取り`
フォルダに置いたファイルは自動で取り込みます。
自動の名前や期限は間違うことがあるので確認してください。削除すると `_ごみ箱` に移ります。

## Macでかんたんに起動

`start.command` をダブルクリックすると、更新して起動します。
起動すると、スマホで開くアドレスが表示されます。最初の1回だけログインします
(初期値はユーザー名 `test`、パスワード `test`。`.env` の `YAMORI_USER` と
`YAMORI_PASSWORD` で変更できます)。初期値は公開されているので、書類を入れるなら
変えてください。通信は暗号化されないので、自宅や自分のテザリングで使ってください。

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

## チャット(ローカルLLM)

[Ollama](https://ollama.com/download) を入れて起動し、モデルを取得します。

```sh
ollama pull qwen3.5:4b
```

画面の「yamoriに話しかける」で、買い物の追加、「買った」の記録、
家事の完了、ゴミの日の質問ができます。削除はできません。
✅ の付いた行が、実際に行われた操作です。

| 環境変数 | 内容 | 初期値 |
|---|---|---|
| `YAMORI_MODEL` | 使うモデル(例: `qwen3.5:9b`) | `qwen3.5:4b` |
| `YAMORI_OLLAMA_URL` | Ollama の場所 | `http://127.0.0.1:11434` |

## これから

- SwitchBot の状態表示と操作

## テスト

```sh
pip install pytest
pytest
```
