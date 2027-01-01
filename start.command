#!/bin/bash
# ダブルクリックで、最新版を取得して yamori を起動する(Mac用)
cd "$(dirname "$0")" || exit 1
git pull --ff-only || echo "更新できなかったので、今の版で起動します"
[ -d .venv ] || python3 -m venv .venv || exit 1
. .venv/bin/activate
pip install -q --disable-pip-version-check -r requirements.txt || echo "部品の追加に失敗しました"
# パスワードなどの設定は .env に書く(Gitには入らない)
if [ -f .env ]; then set -a; . ./.env; set +a; fi
# スマホから開けるようにする(QRコードで開いた端末だけ使える)
export YAMORI_HOST="${YAMORI_HOST:-0.0.0.0}"
exec caffeinate -i python -m yamori
