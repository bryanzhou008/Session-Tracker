#!/usr/bin/env bash
# Recreate tmux sessions/windows from snapshot.json and resume claude/codex sessions.
# Usage: ./restore.sh [--dry-run]
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
DRY=0; [ "${1:-}" = "--dry-run" ] && DRY=1
python3 - "$HERE/snapshot.json" "$DRY" <<'PY'
import json, shlex, subprocess, sys, os, time
snap = json.load(open(sys.argv[1])); dry = sys.argv[2] == "1"
def tm(*a):
    print("tmux", " ".join(shlex.quote(x) for x in a))
    if not dry: subprocess.run(["tmux", *a], check=False)
def exists(s):
    return subprocess.run(["tmux", "has-session", "-t", f"={s}"], capture_output=True).returncode == 0

def resume_cmd(p):
    a = p.get("agent"); sid = p.get("session_id")
    if a == "claude":
        # keep extra flags (e.g. --model), drop any old --resume/-r/--continue
        extra, skip = [], False
        for x in p["argv"][1:]:
            if skip: skip = False; continue
            if x in ("--resume", "-r"): skip = True; continue
            if x in ("--continue", "-c"): continue
            extra.append(x)
        return " ".join(["claude"] + [shlex.quote(x) for x in extra] + (["--resume", sid] if sid else ["--continue"]))
    if a == "codex":
        return f"codex resume {sid}" if sid else "codex resume"
    return None

seen_win = set()
for p in sorted(snap["panes"], key=lambda p: (p["session"], p["window"], p["pane"])):
    s, w = p["session"], p["window"]; tgt = f"{s}:{w}"
    cwd = p["cwd"] if os.path.isdir(p["cwd"]) else os.path.expanduser("~")
    if (s, w) not in seen_win:
        seen_win.add((s, w))
        if not dry and not exists(s):
            tm("new-session", "-d", "-s", s, "-n", p["window_name"], "-c", cwd)
            # move the auto-created window to the right index if needed
            tm("move-window", "-s", f"{s}:{subprocess.run(['tmux','display','-p','-t',s,'#{window_index}'],capture_output=True,text=True).stdout.strip()}", "-t", tgt)
        elif dry and (s, 'new') not in seen_win:
            seen_win.add((s, 'new')); tm("new-session", "-d", "-s", s, "-n", p["window_name"], "-c", cwd)
        else:
            tm("new-window", "-d", "-t", tgt, "-n", p["window_name"], "-c", cwd)
        tm("set-option", "-w", "-t", tgt, "automatic-rename", "off")
    else:
        tm("split-window", "-d", "-t", tgt, "-c", cwd)
        tm("select-layout", "-t", tgt, p["layout"])
    cmd = resume_cmd(p)
    if cmd:
        tm("send-keys", "-t", f"{tgt}.{p['pane']}", f"cd {shlex.quote(cwd)} && {cmd}", "Enter")
        if not dry: time.sleep(1.5)   # stagger startups
PY
echo; echo "Done. 'tmux ls' to check; attach with: tmux attach -t <name>"
