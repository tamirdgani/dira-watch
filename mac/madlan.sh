#!/bin/bash
# Folds one Madlan check (collected in Chrome) (the collector's JSON output, saved to a file) into the tracker and publishes it.
#   bash ~/dira-watch/mac/madlan.sh <file.json>
# Run by the scheduled Madlan task after it collects in Chrome. Logs go to ~/dira-watch/logs/.
set -u
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
IN="$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"
cd "$(dirname "$0")/.." || exit 1
mkdir -p logs
LOG="logs/$(date +%Y-%m).log"
STATE_FILE="logs/.last-state-madlan"
exec > >(tee -a "$LOG") 2>&1
echo "=== madlan $(date '+%Y-%m-%d %H:%M:%S') ==="

notify_alert() { local t=${2//\"/\'} s=${1//\"/\'}
  /usr/bin/osascript -e "display notification \"$t\" with title \"מעקב דירות\" subtitle \"$s\" sound name \"Glass\"" || true; }
notify() { local t=${2//\"/\'} s=${1//\"/\'}
  /usr/bin/osascript -e "display notification \"$t\" with title \"מעקב דירות · מדלן\" subtitle \"$s\" sound name \"Funk\"" || true; }

git pull -q --rebase --autostash || echo "git pull failed (continuing with local copy)"
out=$(/usr/bin/python3 -m tracker.madlan_inbox "$IN" 2>&1); status=$?
echo "$out"
echo "$out" | grep "^ALERT" | while IFS=$'\t' read -r _ sub msg; do notify_alert "$sub" "$msg"; done
cp "$IN" logs/madlan-last.json 2>/dev/null

problem=""
if echo "$out" | grep -q "blocked by site"; then
  problem="מדלן חסם את הבדיקה או ביקש אימות. לא ניסיתי לעקוף. אם תפתח את מדלן בכרום ותתבקש לאשר שאתה לא רובוט, אשר; הבדיקה הבאה תמשיך כרגיל."
elif [ $status -ne 0 ]; then
  why=$(echo "$out" | grep -m1 'FAILED' | sed 's/.*FAILED: //; s/ - nothing changed//' | cut -c1-120)
  case "$why" in
    *"not approved"*|*"permission"*) problem="הבדיקה לא רצה: לא אושרה גישה לכרום בזמן. אשר את הבקשה בריצה, ועדיף 'אשר תמיד'.";;
    *"timeout"*) problem="הבדיקה לא הסתיימה בזמן. הבדיקה הבאה תנסה שוב.";;
    *) problem="הבדיקה נכשלה: ${why:-$(echo "$out" | tail -1 | cut -c1-120)}";;
  esac
fi

git add data docs/data.json docs/yad2-known.json docs/madlan-known.json
if git diff --cached --quiet; then echo "no changes"
elif git commit -q -m "madlan $(date -u +%Y-%m-%dT%H:%MZ) (mac)" && git push -q; then echo "pushed"
else problem="${problem:+$problem }הנתונים נשמרו במק אבל לא עלו לאתר."; fi

last=$(cat "$STATE_FILE" 2>/dev/null || echo ok)
if [ -n "$problem" ]; then echo "PROBLEM: $problem"; notify "יש בעיה בבדיקה" "$problem"; echo fail >"$STATE_FILE"; exit 1; fi
[ "$last" = "fail" ] && notify "הבדיקות חזרו לעבוד" "בדיקת מדלן האחרונה הצליחה."
echo ok >"$STATE_FILE"
echo "ok"
