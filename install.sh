#!/usr/bin/env bash
# Set up session-tracker on this machine. Safe to re-run (idempotent).
#
#   ./install.sh                      # hourly cron snapshot, link into ~/.local/bin, first snapshot
#   ./install.sh --schedule "17 4 * * *"   # different cron schedule
#   ./install.sh --no-cron --no-link --no-snapshot
#
# What it does:
#   1. checks python3 (>= 3.8) and tmux
#   2. creates the machine-local state dir (<repo>/state/<host>/ unless overridden) and migrates the
#      files of the old tmux-restore layout (snapshot.json, history/, scrollback/, cron.log) into it
#   3. installs one crontab line tagged "# session-tracker" (replacing an older one, and the legacy
#      tmux-restore snapshot-daily.sh line); the previous crontab is saved in the state dir
#   4. links `session-tracker` into ~/.local/bin
#   5. takes a first snapshot and builds the session index
set -euo pipefail
REPO="$(cd "$(dirname "$0")" && pwd)"
SCHEDULE="17 * * * *"; CRON=1; LINK=1; SNAP=1; LINK_DIR="$HOME/.local/bin"
while [ $# -gt 0 ]; do
  case "$1" in
    --schedule) SCHEDULE="$2"; shift 2;;
    --no-cron) CRON=0; shift;;
    --no-link) LINK=0; shift;;
    --link-dir) LINK_DIR="$2"; shift 2;;
    --no-snapshot) SNAP=0; shift;;
    -h|--help) sed -n '2,16p' "$0"; exit 0;;
    *) echo "unknown option: $1" >&2; exit 2;;
  esac
done
say() { printf '\033[1m==>\033[0m %s\n' "$*"; }

# 1. dependencies
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)' \
  || { echo "python3 >= 3.8 is required" >&2; exit 1; }
command -v tmux >/dev/null || echo "warning: tmux not found; only the session index (sessions) will work" >&2
[ "$(uname -s)" = Linux ] || echo "warning: live-session detection reads /proc and needs Linux" >&2
chmod +x "$REPO/session-tracker" "$REPO/restore.sh"

# 2. state dir (+ migrate the legacy tmux-restore layout kept in the repo root)
STATE="$(python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); from sessiontracker import config; print(config.state_dir(config.load()))' "$REPO")"
say "state dir: $STATE"
if [ -f "$REPO/snapshot.json" ] && [ ! -f "$STATE/snapshot.json" ]; then
  say "migrating legacy tmux-restore files into the state dir"
  mkdir -p "$STATE/history"
  mv "$REPO/snapshot.json" "$STATE/snapshot.json"
  for f in "$REPO"/snapshot.20*.json; do [ -e "$f" ] && mv "$f" "$STATE/history/"; done
  [ -d "$REPO/history" ] && { mv "$REPO"/history/snapshot.*.json "$STATE/history/" 2>/dev/null || true; rmdir "$REPO/history" 2>/dev/null || true; }
  [ -d "$REPO/scrollback" ] && [ ! -e "$STATE/scrollback" ] && mv "$REPO/scrollback" "$STATE/scrollback"
  [ -f "$REPO/cron.log" ] && mv "$REPO/cron.log" "$STATE/cron.log"
  rm -f "$REPO/.last-run.txt" "$REPO/.snapshot.prev.json"
fi

# 3. cron
if [ "$CRON" -eq 1 ]; then
  if ! command -v crontab >/dev/null; then
    echo "warning: crontab not found; schedule \`$REPO/session-tracker snapshot --cron\` yourself" >&2
  else
    MARK="# session-tracker"
    current="$(crontab -l 2>/dev/null || true)"
    [ -n "$current" ] && printf '%s\n' "$current" > "$STATE/crontab.bak.$(date +%Y%m%d-%H%M%S)"
    kept="$(printf '%s\n' "$current" | grep -vF "$MARK" | grep -v '/snapshot-daily\.sh' \
            | grep -v '^# Daily tmux layout + claude/codex session snapshot' || true)"
    line="$SCHEDULE $REPO/session-tracker snapshot --cron >> $STATE/cron.log 2>&1 $MARK"
    { [ -n "$kept" ] && printf '%s\n' "$kept"
      echo "# tmux + coding-agent session snapshots, see $REPO/README.md $MARK"
      echo "$line"; } | crontab -
    say "cron: $line"
    # the legacy scripts are no longer referenced by cron: remove them
    if ! crontab -l 2>/dev/null | grep -q '/snapshot-daily\.sh'; then
      rm -f "$REPO/snapshot-daily.sh" "$REPO/snapshot.py"
    fi
  fi
fi

# 4. command on PATH
if [ "$LINK" -eq 1 ]; then
  mkdir -p "$LINK_DIR"
  ln -sfn "$REPO/session-tracker" "$LINK_DIR/session-tracker"
  say "linked $LINK_DIR/session-tracker"
  case ":$PATH:" in *":$LINK_DIR:"*) ;; *) echo "note: $LINK_DIR is not on your PATH" >&2;; esac
fi

# 5. first snapshot + index
if [ "$SNAP" -eq 1 ]; then
  say "first snapshot"
  "$REPO/session-tracker" snapshot --cron | tee -a "$STATE/cron.log"
fi
say "done. Try: session-tracker info | status | sessions | restore --dry-run"
