"""Index of every agent session stored on this machine (not only the ones open in tmux).

sessions.json accumulates across runs: an entry whose files disappear (agents prune old
transcripts; Claude Code deletes them after `cleanupPeriodDays`, 30 by default) is kept with
"gone": true, so the index still tells you the session existed, where, and what it was about.
"""
from __future__ import annotations

import json
import os
import time
from typing import Dict, List

from .agents import Agent, Context


def scan(agents: List[Agent], cfg: Dict) -> List[Dict]:
    ctx = Context(cfg)
    out = []
    for a in agents:
        try:
            for s in a.inventory(ctx):
                if s.get("id"):
                    out.append(s)
        except Exception as ex:  # one broken adapter must not hide the others
            out.append(dict(agent=a.name, id=None, error=f"{type(ex).__name__}: {ex}"))
    return out


def update_index(path: str, found: List[Dict]) -> Dict:
    now = time.strftime("%F %T")
    try:
        with open(path) as f:
            idx = json.load(f)
    except (OSError, ValueError):
        idx = {"sessions": {}}
    sess = idx.setdefault("sessions", {})
    seen = set()
    for s in found:
        if not s.get("id"):
            continue
        key = f"{s['agent']}:{s['id']}"
        seen.add(key)
        old = sess.get(key, {})
        s = {k: v for k, v in s.items() if v is not None}
        s["first_seen"] = old.get("first_seen", now)
        s["last_seen"] = now
        sess[key] = s
    # only an adapter that scanned cleanly can report a deletion; an adapter error is not one
    agents_scanned = {s["agent"] for s in found} - {s["agent"] for s in found if s.get("error")}
    for key, s in sess.items():
        if key not in seen and s.get("agent") in agents_scanned and not s.get("gone"):
            s["gone"] = True
            s["gone_since"] = now
    idx["updated"] = now
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(idx, f, indent=0, sort_keys=True)
    os.replace(tmp, path)
    return idx
