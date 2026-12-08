"""Capture what is running now: every tmux pane (layout, cwd, the agent in it and its session id)
plus interactive agents running outside tmux."""
from __future__ import annotations

import json
import os
import time
from typing import Dict, List, Optional, Tuple

from . import proc, tmux
from .agents import Agent, Context

FORMAT_VERSION = 2


def find_agent(pid: int, agents: List[Agent], depth: int = 0) -> Optional[Tuple[Agent, int, List[str]]]:
    """First (top-most) agent process in a pane's process tree."""
    argv = proc.cmdline(pid)
    for a in agents:
        if a.matches(argv, pid):
            return a, pid, argv
    if depth < 4:
        for c in proc.children(pid):
            r = find_agent(c, agents, depth + 1)
            if r:
                return r
    return None


def describe(agent: Agent, pid: int, argv: List[str], ctx: Context, pane: Optional[Dict]) -> Dict:
    try:
        live = agent.live_session(pid, argv, ctx, pane) or {}
    except Exception as ex:  # an adapter bug must not lose the rest of the snapshot
        live = {"state": "error", "error": f"{type(ex).__name__}: {ex}"}
    e = dict(agent=agent.name, argv=argv, pid=pid, session_id=live.get("session_id"),
             id_source=live.get("id_source"))
    for k_live, k_out in (("session_cwd", "session_cwd"), ("title", "session_title"), ("home", "agent_home"),
                          ("state", "state"), ("variant", "variant"), ("error", "error")):
        if live.get(k_live):
            e[k_out] = live[k_live]
    return e


def take(cfg: Dict, agents: List[Agent], state: Optional[str] = None) -> Dict:
    """Build a snapshot dict. If `state` is given, also write scrollback files there."""
    ctx = Context(cfg)
    panes = tmux.list_panes()
    entries, pane_pids, keep_sb = [], set(), set()
    for p in panes:
        target = f"{p['session_name']}:{p['window_index']}.{p['pane_index']}"
        e = dict(session=p["session_name"], window=p["window_index"], window_name=p["window_name"],
                 pane=p["pane_index"], cwd=p["pane_current_path"], layout=p["window_layout"],
                 size=[p["window_width"], p["window_height"]])
        pane_pids.add(p["pane_pid"])
        screen = tmux.capture(target, cfg.get("scrollback_lines", 300))
        found = find_agent(p["pane_pid"], agents)
        if found:
            a, apid, argv = found
            e.update(describe(a, apid, argv, ctx, {"cwd": e["cwd"], "screen": screen}))
        if state is not None:
            name = f"{p['session_name']}_{p['window_index']}_{p['pane_index']}.txt".replace("/", "_")
            keep_sb.add(name)
            d = os.path.join(state, "scrollback")
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, name), "w") as f:
                f.write(screen)
        entries.append(e)

    outside = []
    for pid in proc.my_pids():
        argv = proc.cmdline(pid)
        a = next((x for x in agents if x.matches(argv, pid)), None)
        if not a or not a.is_interactive(argv):
            continue
        anc = proc.ancestors(pid)
        if pane_pids.intersection(anc):
            continue
        if any(any(x.matches(proc.cmdline(q), q) for x in agents) for q in anc):
            continue  # a child of another agent (e.g. a wrapper, or a tool call)
        e = describe(a, pid, argv, ctx, None)
        e.update(cwd=proc.cwd(pid), tty=proc.tty(pid), started=_iso(proc.start_time(pid)))
        outside.append(e)

    for a in agents:  # cross-pane passes (e.g. hand out unclaimed codex threads, drop duplicate guesses)
        fin = getattr(a, "finalize", None)
        if fin:
            fin(entries + outside, ctx)

    if state is not None:  # drop scrollback of panes that no longer exist
        d = os.path.join(state, "scrollback")
        for f in os.listdir(d) if os.path.isdir(d) else []:
            if f.endswith(".txt") and f not in keep_sb:
                os.remove(os.path.join(d, f))

    return {"version": FORMAT_VERSION, "host": _host(), "taken": time.strftime("%F %T"),
            "panes": entries, "outside_tmux": outside}


def _iso(ts):
    return time.strftime("%F %T", time.localtime(ts)) if ts else None


def _host():
    from .config import host
    return host()


def load(path: str) -> Dict:
    with open(path) as f:
        return json.load(f)


def save(snap: Dict, path: str) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(snap, f, indent=1)
    os.replace(tmp, path)


def summary_line(p: Dict) -> str:
    tgt = f"{p['session']}:{p['window']}.{p['pane']}"
    if not p.get("agent"):
        return f"{tgt:<18} [{p['window_name']}] - {p['cwd']}"
    sid = p.get("session_id") or f"<{p.get('state', 'no id')}>"
    src = f" ({p['id_source']})" if p.get("id_source") else ""
    return f"{tgt:<18} [{p['window_name']}] {p['agent']} {sid}{src} {p['cwd']}"
