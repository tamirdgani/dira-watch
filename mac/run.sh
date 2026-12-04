#!/bin/bash
# One tracking run on the Mac: sync, fetch, save, publish to GitHub (the dashboard reads from there).
# Started by launchd (see mac/install.sh). Logs go to ~/dira-watch/logs/.
set -u
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
cd "$(dirname "$0")/.." || exit 1
mkdir -p logs
LOG="logs/$(date +%Y-%m).log"
exec >>"$LOG" 2>&1
echo "=== $(date '+%Y-%m-%d %H:%M:%S') ==="

# wait up to ~2 minutes for the network after the Mac wakes up
for i in $(seq 1 12); do
  curl -s -m 5 -o /dev/null https://github.com && break
  sleep 10
done

git pull -q --rebase --autostash || echo "git pull failed (continuing with local copy)"
/usr/bin/python3 -m tracker.run
status=$?

git add data docs/data.json
if git diff --cached --quiet; then
  echo "no changes"
else
  git commit -q -m "update $(date -u +%Y-%m-%dT%H:%MZ) (mac)" && git push -q && echo "pushed"
fi
echo "exit $status"
exit $status
