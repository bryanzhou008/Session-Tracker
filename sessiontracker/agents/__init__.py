"""Agent registry: built-in adapters plus any `custom_agents` from config.json.

Per-agent config lives under config["agents"][<name>] (e.g. {"enabled": false} or {"home": ...}).
"""
from __future__ import annotations

from typing import Dict, List, Optional

from .antigravity import Antigravity
from .base import Agent, Context
from .claude import Claude
from .codex import Codex
from .generic import Generic
from .grok import Grok
from .muse import Muse
from .opencode import OpenCode

BUILTIN = [Claude, Codex, Antigravity, OpenCode, Grok, Muse]


def load(cfg: Dict) -> List[Agent]:
    per = cfg.get("agents", {})
    out: List[Agent] = []
    for cls in BUILTIN:
        c = per.get(cls.name, {})
        if c.get("enabled", True):
            out.append(cls(c))
    for c in cfg.get("custom_agents", []):
        if c.get("enabled", True) and c.get("name"):
            out.append(Generic(c))
    return out


def by_name(agents: List[Agent], name: Optional[str]) -> Optional[Agent]:
    return next((a for a in agents if a.name == name), None)


__all__ = ["Agent", "Context", "load", "by_name"]
