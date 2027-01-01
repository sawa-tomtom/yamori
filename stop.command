#!/bin/bash
# ダブルクリックで yamori を止める(Mac用)
# 以前の自動起動の設定が残っていれば消す
PLIST="$HOME/Library/LaunchAgents/local.yamori.plist"
if [ -f "$PLIST" ]; then
  launchctl bootout "gui/$(id -u)" "$PLIST" 2>/dev/null
  rm "$PLIST"
  echo "自動起動の設定を消しました"
  sleep 1
fi
if pkill -f -- '-m yamori$'; then
  echo "yamori を止めました"
else
  echo "yamori は動いていません"
fi
