#!/bin/bash
# One tracking run on the Mac: sync, fetch, save, publish to GitHub (the dashboard reads from there).
# Started by launchd (see mac/install.sh). Logs go to ~/dira-watch/logs/.
# On a problem it shows a macOS notification; when things work again after a problem, it says so once.
set -u
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
cd "$(dirname "$0")/.." || exit 1
mkdir -p logs
LOG="logs/$(date +%Y-%m).log"
STATE_FILE="logs/.last-state"
exec >>"$LOG" 2>&1
echo "=== $(date '+%Y-%m-%d %H:%M:%S') ==="

notify_alert() { local t=${2//\"/\'} s=${1//\"/\'}
  /usr/bin/osascript -e "display notification \"$t\" with title \"מעקב דירות\" subtitle \"$s\" sound name \"Glass\"" || true; }
notify() { # $1 = subtitle, $2 = message
  local t=${2//\"/\'} s=${1//\"/\'}
  /usr/bin/osascript -e "display notification \"$t\" with title \"מעקב דירות\" subtitle \"$s\" sound name \"Funk\"" || true
}

# Go easy on Madlan: after a block, rest a full day (skip the next run), and start each run at a
# random minute within ~25 minutes of its slot so the requests never arrive at the same clock time.
BLOCK_FILE="logs/.madlan-blocked"
if [ -f "$BLOCK_FILE" ] && [ $(( $(date +%s) - $(stat -f %m "$BLOCK_FILE") )) -lt 72000 ]; then
  echo "madlan blocked us at $(date -r "$BLOCK_FILE" '+%d/%m %H:%M'); resting until a day has passed - skipping this run"
  exit 0
fi
[ -z "${NO_WAIT:-}" ] && sleep $(( RANDOM % 1500 ))

# wait up to ~2 minutes for the network after the Mac wakes up
online=0
for i in $(seq 1 12); do
  curl -s -m 5 -o /dev/null https://github.com && { online=1; break; }
  sleep 10
done

problem=""
if [ $online -eq 0 ]; then
  problem="אין חיבור לאינטרנט, הבדיקה לא רצה. אנסה שוב בבדיקה הבאה."
else
  git pull -q --rebase --autostash || echo "git pull failed (continuing with local copy)"
  out=$(/usr/bin/python3 -m tracker.run 2>&1); status=$?
  echo "$out"
  echo "$out" | grep "^ALERT" | while IFS=$'\t' read -r _ sub msg; do notify_alert "$sub" "$msg"; done
  if echo "$out" | grep -q "blocked by site"; then
    problem="מדלן חסם את הבדיקה. נותנים לו לנוח יום שלם ומדלגים על הבדיקה הבאה."
    touch "$BLOCK_FILE"
  elif [ $status -ne 0 ]; then
    problem="הבדיקה נכשלה: $(echo "$out" | grep -m1 'FAILED' | sed 's/.*FAILED: //' | cut -c1-120)"
  elif echo "$out" | grep -q "skipping removals"; then
    problem="מדלן החזיר פחות מודעות מהרגיל. מודעות שחסרו לא סומנו כנמחקות."
  fi

  echo "$out" | grep -q "blocked by site" || rm -f "$BLOCK_FILE"
  git add data docs/data.json docs/yad2-known.json docs/madlan-known.json
  if git diff --cached --quiet; then
    echo "no changes"
  elif git commit -q -m "update $(date -u +%Y-%m-%dT%H:%MZ) (mac)" && git push -q; then
    echo "pushed"
  else
    problem="${problem:+$problem }הנתונים נשמרו במק אבל לא עלו לאתר (GitHub)."
  fi
fi

last=$(cat "$STATE_FILE" 2>/dev/null || echo ok)
if [ -n "$problem" ]; then
  echo "PROBLEM: $problem"
  notify "יש בעיה בבדיקה" "$problem"
  echo fail >"$STATE_FILE"
  exit 1
fi
if [ "$last" = "fail" ]; then
  notify "הבדיקות חזרו לעבוד" "הבדיקה האחרונה הצליחה והדשבורד מעודכן."
fi
echo ok >"$STATE_FILE"
echo "ok"
