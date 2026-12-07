#!/usr/bin/env bash
# End-to-end test of `session-tracker restore` on a private tmux server with stub agents.
#
# Safety: it must be impossible for this test to start a real agent. Pane shells run with
# --norc --noprofile and a PATH that holds only the stubs, and the test aborts before restoring
# unless every agent name resolves to a stub inside a pane. Session ids are synthetic.
set -euo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
W="$(mktemp -d)"; SOCK="st-test-$$"
T() { tmux -L "$SOCK" "$@"; }
cleanup() { T kill-server 2>/dev/null || true; rm -f "${TMUX_TMPDIR:-/tmp}/tmux-$(id -u)/$SOCK"; rm -rf "$W"; }
trap cleanup EXIT  # kill-server, then drop the socket file too
fail() { echo "FAIL: $*"; exit 1; }

AGENTS="claude codex agy opencode grok muse"
mkdir -p "$W/bin" "$W/state" "$W/work"
for a in $AGENTS; do
  printf '#!/bin/sh\necho "%s $*" >> %s/launched.log\nexec sleep 600\n' "$a" "$W" > "$W/bin/$a"
  chmod +x "$W/bin/$a"
done
cat > "$W/tmux.conf" <<EOF
set -g default-command "env -i HOME=$W TERM=screen PATH=$W/bin:/usr/bin:/bin bash --norc --noprofile"
set -g base-index 0
EOF

# a pre-existing session whose windows must never be typed into
T -f "$W/tmux.conf" new-session -d -s keep -n occupied -x 120 -y 40
T new-window -d -t =keep:1 -n mine
sleep 0.5
T send-keys -t =keep:0 "for a in $AGENTS; do command -v \$a; done > $W/which.txt" Enter
for _ in 1 2 3 4 5 6 7 8 9 10; do [ -s "$W/which.txt" ] && break; sleep 0.3; done
[ "$(grep -c "^$W/bin/" "$W/which.txt" 2>/dev/null)" -eq 6 ] || fail "agents do not resolve to stubs in panes; refusing to run restore: $(cat "$W/which.txt" 2>/dev/null)"
T send-keys -t =keep:0 clear Enter
sleep 0.3
KEEP0="$(T capture-pane -p -t =keep:0 | tr -d '[:space:]')"; KEEP1="$(T capture-pane -p -t =keep:1 | tr -d '[:space:]')"

L3='5a1d,200x50,0,0{100x50,0,0,1,99x50,101,0[99x25,101,0,2,99x24,101,26,3]}'
cat > "$W/snap.json" <<EOF
{"version": 2, "host": "test", "taken": "test", "panes": [
 {"session": "keep", "window": 0, "window_name": "occupied", "pane": 0, "cwd": "$W/work", "layout": "a,120x40,0,0,0",
  "agent": "claude", "argv": ["claude", "--resume", "00000000-0000-0000-0000-000000000000"], "session_id": "00000000-0000-0000-0000-000000000000"},
 {"session": "keep", "window": 3, "window_name": "new-in-live", "pane": 0, "cwd": "$W/work", "layout": "a,120x40,0,0,0",
  "agent": "codex", "argv": ["codex", "resume", "11111111-1111-1111-1111-111111111111"], "session_id": "11111111-1111-1111-1111-111111111111"},
 {"session": "multi", "window": 2, "window_name": "split3", "pane": 0, "cwd": "$W/work", "layout": "$L3",
  "agent": "claude", "argv": ["claude", "--model", "opus", "an old prompt", "--add-dir", "/a", "/b", "-r", "x"], "session_id": "22222222-2222-2222-2222-222222222222"},
 {"session": "multi", "window": 2, "window_name": "split3", "pane": 1, "cwd": "/", "layout": "$L3"},
 {"session": "multi", "window": 2, "window_name": "split3", "pane": 2, "cwd": "/nonexistent", "layout": "$L3",
  "agent": "antigravity", "argv": ["agy", "--model", "g", "-i", "a prompt"], "session_id": "33333333-3333-3333-3333-333333333333"},
 {"session": "multi", "window": 5, "window_name": "picker", "pane": 0, "cwd": "$W/work", "layout": "a,200x50,0,0,4",
  "agent": "codex", "argv": ["codex", "resume"], "session_id": null, "state": "picker"},
 {"session": "multi", "window": 6, "window_name": "grok", "pane": 0, "cwd": "$W/work", "layout": "a,200x50,0,0,5",
  "agent": "grok", "argv": ["grok", "-m", "grok-5", "write tests"], "session_id": null}
]}
EOF
echo '{"stagger_seconds": 0}' > "$W/config.json"
export ST_TMUX_SOCKET="$SOCK" SESSION_TRACKER_STATE="$W/state" SESSION_TRACKER_CONFIG="$W/config.json"

"$REPO/session-tracker" restore --dry-run --from "$W/snap.json" > "$W/dry.txt"
[ ! -e "$W/launched.log" ] || fail "dry run launched something"
grep -q "window 0 \[occupied\] exists, skipped" "$W/dry.txt" || fail "dry run did not report the skip"

"$REPO/session-tracker" restore --from "$W/snap.json" > "$W/run1.txt"
sleep 1.5
expect() { grep -qxF "$1" "$W/launched.log" || fail "expected launch: '$1'; got: $(cat "$W/launched.log")"; }
expect "codex resume 11111111-1111-1111-1111-111111111111"
expect "claude --model opus --add-dir /a /b --resume 22222222-2222-2222-2222-222222222222"
expect "agy --model g --conversation 33333333-3333-3333-3333-333333333333"
expect "codex resume"
[ "$(wc -l < "$W/launched.log")" -eq 4 ] || fail "expected 4 launches, got: $(cat "$W/launched.log")"
grep -q "grok" "$W/launched.log" && fail "unresolved grok pane must be typed, not run"
T capture-pane -p -t =multi:6 | grep -qF "grok -m grok-5" || fail "grok command was not typed into its pane"
[ "$(T capture-pane -p -t =keep:0 | tr -d '[:space:]')" = "$KEEP0" ] || fail "typed into pre-existing keep:0"
[ "$(T capture-pane -p -t =keep:1 | tr -d '[:space:]')" = "$KEEP1" ] || fail "typed into pre-existing keep:1"
[ "$(T display -p -t =multi:2 '#{window_panes}')" -eq 3 ] || fail "split window does not have 3 panes"
[ "$(T display -p -t =multi:2.1 '#{pane_current_path}')" = "/" ] || fail "pane order/cwd wrong in split window"
[ "$(T display -p -t =keep:3 '#{window_name}')" = "new-in-live" ] || fail "missing window added to a live session"

"$REPO/session-tracker" restore --from "$W/snap.json" > "$W/run2.txt"
sleep 1
[ "$(wc -l < "$W/launched.log")" -eq 4 ] || fail "second restore launched agents again: $(cat "$W/launched.log")"
grep -q "launched 0 agents" "$W/run2.txt" || fail "second restore should launch nothing"
echo "PASS: sandbox restore ($(wc -l < "$W/launched.log") launches, re-run idempotent, live panes untouched)"
