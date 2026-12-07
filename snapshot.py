#!/usr/bin/env python3
"""Snapshot tmux layout + claude/codex sessions in each pane -> snapshot.json"""
import json, os, re, subprocess, time
HERE = os.path.dirname(os.path.abspath(__file__))
SESS = os.path.expanduser("~/.claude/sessions")

def children(pid):
    try:
        return [int(x) for x in open(f"/proc/{pid}/task/{pid}/children").read().split()]
    except Exception:
        return []

def cmdline(pid):
    try:
        return open(f"/proc/{pid}/cmdline", "rb").read().split(b"\0")[:-1]
    except Exception:
        return []

def find_agent(pid, depth=0):
    """Return (kind, pid, argv) of the first claude/codex process in pane's tree."""
    argv = [a.decode(errors="replace") for a in cmdline(pid)]
    base = os.path.basename(argv[0]) if argv else ""
    if base in ("claude", "codex") or (len(argv) > 1 and os.path.basename(argv[1]) in ("claude", "codex")):
        kind = base if base in ("claude", "codex") else os.path.basename(argv[1])
        return kind, pid, argv
    if depth < 4:
        for c in children(pid):
            r = find_agent(c, depth + 1)
            if r: return r
    return None

def codex_session(pid):
    """Find the main (source=cli) rollout among the codex process's open files (also check child procs)."""
    for q in [pid] + children(pid):
        try:
            fds = [os.readlink(f"/proc/{q}/fd/{f}") for f in os.listdir(f"/proc/{q}/fd")]
        except Exception:
            continue
        for f in fds:
            if "rollout-" in f and f.endswith(".jsonl"):
                try:
                    head = open(f).read(2000)
                except Exception:
                    continue
                if '"source":"cli"' in head:
                    m = re.search(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.jsonl$", f)
                    if m: return m.group(1)
    return None

fmt = "#{session_name}\t#{window_index}\t#{window_name}\t#{pane_index}\t#{pane_current_path}\t#{pane_pid}\t#{window_layout}"
out = subprocess.run(["tmux", "list-panes", "-a", "-F", fmt], capture_output=True, text=True, timeout=10).stdout
panes = []
for line in out.strip().splitlines():
    s, wi, wn, pi, cwd, ppid, layout = line.split("\t")
    p = dict(session=s, window=int(wi), window_name=wn, pane=int(pi), cwd=cwd, layout=layout)
    a = find_agent(int(ppid))
    if a:
        kind, apid, argv = a
        p["agent"] = kind
        p["argv"] = argv
        if kind == "claude":
            try:
                j = json.load(open(f"{SESS}/{apid}.json"))
                p["session_id"] = j.get("sessionId")
                p["claude_cwd"] = j.get("cwd")
                p["claude_name"] = j.get("name")
            except Exception as e:
                p["session_id"] = None
        elif kind == "codex":
            sid = codex_session(apid)
            if not sid:
                # a freshly resumed, idle codex has no rollout file open yet: fall back to `codex resume <id>` in argv
                m = re.search(r"\bresume\s+([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\b", " ".join(argv))
                sid = m.group(1) if m else None
            p["session_id"] = sid
    # save scrollback for reference
    tgt = f"{s}:{wi}.{pi}"
    sb = subprocess.run(["tmux", "capture-pane", "-p", "-S", "-300", "-t", tgt], capture_output=True, text=True, timeout=10).stdout
    os.makedirs(f"{HERE}/scrollback", exist_ok=True)
    open(f"{HERE}/scrollback/{s}_{wi}_{pi}.txt", "w").write(sb)
    panes.append(p)

json.dump({"taken": time.strftime("%F %T"), "panes": panes}, open(f"{HERE}/snapshot.json", "w"), indent=1)
for p in panes:
    print(f"{p['session']}:{p['window']}.{p['pane']} [{p['window_name']}] {p.get('agent','-')} {p.get('session_id') or ''} {p['cwd']}")
