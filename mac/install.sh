#!/bin/bash
# Installs (or reinstalls) the twice-daily job on this Mac.
#   bash mac/install.sh            install / update
#   bash mac/install.sh uninstall  remove
set -eu
LABEL="com.dirawatch.track"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
DIR="$(cd "$(dirname "$0")/.." && pwd)"

launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
if [ "${1:-}" = "uninstall" ]; then rm -f "$PLIST"; echo "removed"; exit 0; fi

case "$DIR" in "$HOME/Documents"*|"$HOME/Desktop"*|"$HOME/Downloads"*)
  echo "Run this from a copy outside Documents/Desktop/Downloads (macOS blocks background jobs there), e.g. ~/dira-watch"; exit 1;;
esac

chmod +x "$DIR/mac/run.sh"
mkdir -p "$HOME/Library/LaunchAgents"
cat >"$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array><string>/bin/bash</string><string>$DIR/mac/run.sh</string></array>
  <key>StartCalendarInterval</key>
  <array>
    <dict><key>Hour</key><integer>8</integer><key>Minute</key><integer>13</integer></dict>
    <dict><key>Hour</key><integer>18</integer><key>Minute</key><integer>43</integer></dict>
  </array>
  <key>StandardOutPath</key><string>$DIR/logs/launchd.log</string>
  <key>StandardErrorPath</key><string>$DIR/logs/launchd.log</string>
  <key>ProcessType</key><string>Background</string>
</dict>
</plist>
EOF
mkdir -p "$DIR/logs"
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "installed: runs daily at 08:13 and 18:43 (a missed run happens when the Mac wakes)"
