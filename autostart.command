#!/bin/bash
# ダブルクリックするたびに、ログイン時の自動起動をオン/オフする(Mac用)
cd "$(dirname "$0")" || exit 1
DIR="$PWD"
PLIST="$HOME/Library/LaunchAgents/local.yamori.plist"
if [ -f "$PLIST" ]; then
  launchctl bootout "gui/$(id -u)" "$PLIST" 2>/dev/null
  rm "$PLIST"
  echo "自動起動をオフにして、止めました"
  exit 0
fi
mkdir -p "$HOME/Library/LaunchAgents"
XDIR=$(printf '%s' "$DIR" | sed 's/&/\&amp;/g; s/</\&lt;/g')
cat > "$PLIST" <<PLISTEND
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>local.yamori</string>
  <key>ProgramArguments</key><array><string>/bin/bash</string><string>$XDIR/start.command</string></array>
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>$XDIR/yamori.log</string>
  <key>StandardErrorPath</key><string>$XDIR/yamori.log</string>
</dict></plist>
PLISTEND
launchctl bootstrap "gui/$(id -u)" "$PLIST" && echo "自動起動をオンにして、起動しました。記録は $DIR/yamori.log です"
