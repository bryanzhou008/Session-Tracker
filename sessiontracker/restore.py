"""Recreate tmux sessions/windows/panes from a snapshot and resume the agent in each pane.

Safety rules (each fixes a failure of the original restore.sh):
  * Never type into a pane this run did not create. A window index that already exists in a live
    session is reported and left alone, so re-running restore (or restoring into a session you are
    sitting in) cannot send `cd ... && claude --resume ...` into a running agent as a prompt.
  * Keys go to the new pane's unique id (%N), not to a session:window.pane index.
  * A pane whose session id is unknown gets the agent's picker (claude --resume, codex resume)
    instead of --continue, which could attach a second pane to a session that is already open.
    Agents without a picker get the command typed but not run.
  * --dry-run checks the live tmux server, so it shows the skips that a real run would make.
"""
from __future__ import annotations

import os
import shlex
import time
from collections import OrderedDict
from typing import Dict, List, Optional

from . import tmux
from .agents import Agent, by_name


class Runner:
    def __init__(self, dry: bool):
        self.dry = dry
        self.n = 0

    def __call__(self, *args: str, out: bool = False) -> Optional[str]:
        print("  " + tmux.fmt_cmd(list(args)))
        if self.dry:
            self.n += 1
            return f"%dry{self.n}" if out else ""
        r = tmux.run(*args)
        if r.returncode != 0:
            print(f"    ! {r.stderr.strip()}")
            return None
        return r.stdout.strip() if out else ""


def _dir(p: Optional[str]) -> str:
    return p if p and os.path.isdir(p) else os.path.expanduser("~")


def _size(layout: str):
    try:
        w, h = layout.split(",")[1].split("x")
        return str(int(w)), str(int(h))
    except (IndexError, ValueError):
        return "200", "50"


def command_for(entry: Dict, agents: List[Agent]):
    """(shell command, press_enter, note) for one pane, or (None, False, note)."""
    a = by_name(agents, entry.get("agent"))
    if not entry.get("agent"):
        return None, False, ""
    if not a:
        return None, False, f"agent '{entry['agent']}' is disabled or unknown here"
    cmd = a.resume_cmd(entry)
    if not cmd:
        return None, False, "no resume command"
    sid = entry.get("session_id")
    cwd = _dir(entry.get("session_cwd") or entry.get("claude_cwd") or entry.get("cwd"))
    full = f"cd {shlex.quote(cwd)} && {cmd}"
    if sid:
        return full, True, ""
    if a.has_picker:
        return full, True, "no session id: opening the picker"
    return full, False, "no session id: command typed, not run"


def restore(snap: Dict, agents: List[Agent], dry: bool = False, only: Optional[List[str]] = None,
            skip: Optional[List[str]] = None, layout_only: bool = False, stagger: float = 1.5) -> Dict:
    tm = Runner(dry)
    panes = [p for p in snap.get("panes", [])
             if (not only or p["session"] in only) and (not skip or p["session"] not in skip)]
    tree: "OrderedDict[str, OrderedDict[int, List[Dict]]]" = OrderedDict()
    for p in sorted(panes, key=lambda p: (p["session"], p["window"], p["pane"])):
        tree.setdefault(p["session"], OrderedDict()).setdefault(p["window"], []).append(p)

    stats = dict(windows=0, panes=0, agents=0, skipped_windows=0, unresolved=0)
    for sess, windows in tree.items():
        live = tmux.session_exists(sess)
        occupied = set(tmux.window_indices(sess)) if live else set()
        print(f"\n# session {sess}" + (" (already running: existing windows are left alone)" if live else ""))
        for w, wpanes in windows.items():
            first = wpanes[0]
            if w in occupied:
                print(f"  - window {w} [{first['window_name']}] exists, skipped")
                stats["skipped_windows"] += 1
                continue
            cwd = _dir(first["cwd"])
            if not live:
                W, H = _size(first.get("layout", ""))
                out = tm("new-session", "-d", "-s", sess, "-n", first["window_name"], "-c", cwd, "-x", W, "-y", H,
                         "-P", "-F", "#{window_index} #{pane_id}", out=True)
                if out is None:
                    break
                idx, pane0 = (out.split() + ["0", out])[:2] if not dry else (str(w), out)
                if idx != str(w):
                    tm("move-window", "-s", f"={sess}:{idx}", "-t", f"={sess}:{w}")
                live = True
            else:
                pane0 = tm("new-window", "-d", "-t", f"={sess}:{w}", "-n", first["window_name"], "-c", cwd,
                           "-P", "-F", "#{pane_id}", out=True)
                if pane0 is None:
                    continue
            occupied.add(w)
            stats["windows"] += 1
            tm("set-option", "-w", "-t", pane0, "automatic-rename", "off")
            ids = [pane0]
            for p in wpanes[1:]:
                pid = tm("split-window", "-d", "-t", ids[-1], "-c", _dir(p["cwd"]), "-P", "-F", "#{pane_id}", out=True)
                if pid is None:
                    break
                ids.append(pid)
            if len(ids) > 1:
                tm("select-layout", "-t", pane0, first["layout"])
            for p, pid in zip(wpanes, ids):
                stats["panes"] += 1
                if layout_only:
                    continue
                cmd, enter, note = command_for(p, agents)
                if note:
                    print(f"  # {p['session']}:{p['window']}.{p['pane']}: {note}")
                if not cmd:
                    continue
                if not p.get("session_id"):
                    stats["unresolved"] += 1
                tm("send-keys", "-t", pid, "-l", cmd)
                if enter:
                    tm("send-keys", "-t", pid, "Enter")
                    stats["agents"] += 1
                    if not dry and stagger:
                        time.sleep(stagger)
    return stats
