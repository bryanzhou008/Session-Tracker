"""Configuration and state locations.

config.json is optional. It is looked up at $SESSION_TRACKER_CONFIG, then <repo>/config.json, then
~/.config/session-tracker/config.json. See config.example.json for every key.

State (snapshots, history, scrollback, session index, logs) is machine-local and never committed:
  $SESSION_TRACKER_STATE, else config "state_dir", else <repo>/state/<short-hostname>/
The hostname level keeps servers apart when the repo sits on a shared (NFS) home directory.
"""
from __future__ import annotations

import json
import os
import socket
from typing import Dict

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

DEFAULTS = {
    "keep_history": 30,          # dated snapshots kept in history/
    "scrollback_lines": 300,     # per pane, saved for reference only
    "stagger_seconds": 1.5,      # pause between agent launches during restore
    "partial_guard": True,       # refuse to overwrite a snapshot with < half as many panes
    "agents": {},                # per-agent overrides, e.g. {"codex": {"extra_homes": ["~/.codex-x"]}}
    "custom_agents": [],         # see sessiontracker/agents/generic.py
}


def host() -> str:
    return socket.gethostname().split(".")[0]


def config_path() -> str:
    for p in (os.environ.get("SESSION_TRACKER_CONFIG"), os.path.join(REPO, "config.json"),
              os.path.expanduser("~/.config/session-tracker/config.json")):
        if p and os.path.exists(p):
            return p
    return ""


def load() -> Dict:
    cfg = dict(DEFAULTS)
    p = config_path()
    if p:
        with open(p) as f:
            text = f.read()
        if text.strip():
            try:
                cfg.update(json.loads(text))
            except ValueError as ex:
                raise SystemExit(f"session-tracker: cannot parse {p}: {ex}")
        cfg["_path"] = p
    return cfg


def state_dir(cfg: Dict) -> str:
    d = os.environ.get("SESSION_TRACKER_STATE") or cfg.get("state_dir") or os.path.join(REPO, "state", host())
    d = os.path.expanduser(d)
    os.makedirs(d, mode=0o700, exist_ok=True)
    return d
