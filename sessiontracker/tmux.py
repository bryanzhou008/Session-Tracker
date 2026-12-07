"""Thin tmux wrapper. Honors ST_TMUX_SOCKET (passed as `tmux -L <name>`) so tests can use a
private tmux server without touching the real one."""
from __future__ import annotations

import os
import shlex
import subprocess
from typing import Dict, List, Optional

FIELDS = ["session_name", "window_index", "window_name", "pane_index", "pane_current_path",
          "pane_pid", "window_layout", "pane_id", "window_width", "window_height"]


def base() -> List[str]:
    sock = os.environ.get("ST_TMUX_SOCKET")
    return ["tmux", "-L", sock] if sock else ["tmux"]


def run(*args: str, check: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(base() + list(args), capture_output=True, text=True, timeout=15, check=check)


def available() -> bool:
    try:
        return run("list-sessions").returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def list_panes() -> List[Dict]:
    fmt = "\t".join("#{%s}" % f for f in FIELDS)
    try:
        r = run("list-panes", "-a", "-F", fmt)
    except (OSError, subprocess.TimeoutExpired):
        return []
    if r.returncode != 0:
        return []
    panes = []
    for line in r.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) != len(FIELDS):
            continue
        d = dict(zip(FIELDS, parts))
        for k in ("window_index", "pane_index", "pane_pid", "window_width", "window_height"):
            d[k] = int(d[k])
        panes.append(d)
    return panes


def capture(target: str, lines: int = 300) -> str:
    r = run("capture-pane", "-p", "-J", "-S", f"-{lines}", "-t", target)
    return r.stdout if r.returncode == 0 else ""


def session_exists(name: str) -> bool:
    return run("has-session", "-t", f"={name}").returncode == 0


def window_indices(session: str) -> List[int]:
    r = run("list-windows", "-t", f"={session}", "-F", "#{window_index}")
    return [int(x) for x in r.stdout.split()] if r.returncode == 0 else []


def fmt_cmd(args) -> str:
    return " ".join(base() + [shlex.quote(a) for a in args])
