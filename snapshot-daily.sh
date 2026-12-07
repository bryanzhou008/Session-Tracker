#!/usr/bin/env bash
# Daily tmux snapshot (run from cron). Refreshes snapshot.json and keeps dated copies in history/.
# Safe after a reboot: does nothing if tmux isn't running, and won't replace snapshot.json with a
# much smaller layout (e.g. one session opened before running restore.sh). Use --force to override.
set -u
export PATH=/usr/local/bin:/usr/bin:/bin
HERE="$(cd "$(dirname "$0")" && pwd)"; cd "$HERE" || exit 1
FORCE=0; [ "${1:-}" = "--force" ] && FORCE=1
KEEP=30
log() { echo "$(date '+%F %T') $*"; }
count() { python3 -c 'import json,sys; print(len(json.load(open(sys.argv[1]))["panes"]))' "$1" 2>/dev/null || echo 0; }

live=$(tmux list-panes -a 2>/dev/null | wc -l)
if [ "$live" -eq 0 ]; then log "skip: no tmux server / no panes; snapshot.json left untouched"; exit 0; fi
old=0; [ -f snapshot.json ] && old=$(count snapshot.json)
if [ "$FORCE" -eq 0 ] && [ $((live * 2)) -lt "$old" ]; then
  log "skip: only $live live panes vs $old in snapshot.json (looks like a partial layout); run with --force to snapshot anyway"; exit 0
fi
mkdir -p history
[ -f snapshot.json ] && cp -p snapshot.json .snapshot.prev.json
if python3 snapshot.py > .last-run.txt 2>&1 && [ "$(count snapshot.json)" -gt 0 ]; then
  cp -p snapshot.json "history/snapshot.$(date +%F).json"
  ls -1t history/snapshot.*.json 2>/dev/null | tail -n +$((KEEP + 1)) | xargs -r rm -f
  noid=$(python3 -c 'import json; print(sum(1 for p in json.load(open("snapshot.json"))["panes"] if p.get("agent") and not p.get("session_id")))')
  log "ok: $(count snapshot.json) panes (was $old), $noid agent panes without a session id"
  rm -f .snapshot.prev.json
else
  log "FAILED: snapshot.py errored or wrote nothing; restoring previous snapshot.json (see .last-run.txt)"
  [ -f .snapshot.prev.json ] && mv -f .snapshot.prev.json snapshot.json
  exit 1
fi
