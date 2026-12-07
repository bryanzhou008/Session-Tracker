"""Grok coding agents. Two different CLIs both install as `grok` and both use ~/.grok:

* Grok Build (official, xai-org/grok-build), native binary ~/.grok/downloads/grok-linux-<arch>,
  also linked as `agent`. Home: $GROK_HOME or ~/.grok.
    sessions:  <home>/sessions/<url-encoded cwd>/<session-id>/summary.json
               (info.id, info.cwd, generated_title|session_summary, created_at, updated_at,
               parent_session_id)
    live:      <home>/active_sessions.json = [{session_id, pid, cwd, opened_at}, ...]
    resume:    grok --resume <id>          (NB: -s/--session-id *creates* a session)
* grok-cli (community, superagent-ai/grok-cli, npm grok-dev), Bun binary or script.
    sessions:  ~/.grok/grok.db, table sessions(id, title, cwd_at_start, cwd_last, created_at,
               updated_at)
    live:      no pid mapping; newest session in the cwd updated since the process started
    resume:    grok -s <id>

Which one a process is: its /proc/<pid>/exe under ~/.grok/downloads/ means Grok Build; otherwise
grok.db present means grok-cli. Facts above are from each project's source (2026-12); neither CLI
was installed on the machine this adapter was written on, so it has not been run against them.
"""
from __future__ import annotations

import glob
import json
import os
from typing import Dict, Iterable, List, Optional

from .. import proc
from .base import Agent, Context, iso
from .util import sqlite_ro


def _ts(v) -> Optional[str]:
    """Normalize ISO strings / epoch seconds / epoch ms to local ISO."""
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return iso(v / 1000 if v > 1e11 else v)
    return str(v)


def _epoch(v) -> Optional[float]:
    if isinstance(v, (int, float)):
        return v / 1000 if v > 1e11 else float(v)
    if not v:
        return None
    from datetime import datetime
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


class Grok(Agent):
    name = "grok"
    exe_names = ("grok",)
    exe_path_markers = ("/.grok/downloads/grok-",)   # catches the `agent` alias of Grok Build
    script_markers = ("/grok-dev/", "/grok-cli/")
    allowlist_only = True
    batch_flags = {"-p", "--print", "--prompt"}
    batch_subcommands = {"sessions", "daemon", "login", "logout", "update", "mcp"}
    value_flags = {"-m", "--model"}

    def home(self) -> str:
        return os.path.expanduser(self.cfg.get("home") or os.environ.get("GROK_HOME") or "~/.grok")

    def variant(self, pid: Optional[int]) -> str:
        if pid:
            try:
                if "/.grok/downloads/" in os.readlink(f"/proc/{pid}/exe"):
                    return "build"
            except OSError:
                pass
        h = self.home()
        if os.path.exists(os.path.join(h, "grok.db")) and not os.path.isdir(os.path.join(h, "sessions")):
            return "cli"
        return "build"

    # ---- Grok Build ------------------------------------------------------------------------
    def build_summaries(self, ctx: Context) -> Dict[str, Dict]:
        def load():
            out = {}
            for p in glob.glob(os.path.join(self.home(), "sessions", "*", "*", "summary.json")):
                try:
                    with open(p) as f:
                        d = json.load(f)
                except (OSError, ValueError):
                    continue
                info = d.get("info") or {}
                sid = info.get("id") or os.path.basename(os.path.dirname(p))
                out[sid] = dict(cwd=info.get("cwd"), title=d.get("generated_title") or d.get("session_summary"),
                                created=_ts(d.get("created_at")),
                                updated=_ts(d.get("last_active_at") or d.get("updated_at")),
                                kind="subagent" if d.get("parent_session_id") else "interactive", path=p)
            return out
        return ctx.memo("grok-build", load)

    def active(self) -> List[Dict]:
        try:
            with open(os.path.join(self.home(), "active_sessions.json")) as f:
                d = json.load(f)
            return d if isinstance(d, list) else d.get("sessions", [])
        except (OSError, ValueError, AttributeError):
            return []

    # ---- grok-cli --------------------------------------------------------------------------
    def cli_rows(self, ctx: Context) -> List[Dict]:
        def load():
            p = os.path.join(self.home(), "grok.db")
            if not os.path.exists(p):
                return []
            try:
                con = sqlite_ro(p)
                rs = [dict(r) for r in con.execute("select * from sessions")]
                con.close()
                return rs
            except Exception:
                return []
        return ctx.memo("grok-cli", load)

    # ---- adapter API -----------------------------------------------------------------------
    def live_session(self, pid, argv, ctx, pane=None) -> Dict:
        args = self.args_after_exe(argv)
        if self.variant(pid) == "build":
            tree, stack = set(), [pid]
            while stack:
                q = stack.pop()
                tree.add(q)
                stack += proc.children(q)
            for a in self.active():
                if a.get("pid") in tree and a.get("session_id"):
                    s = self.build_summaries(ctx).get(a["session_id"], {})
                    return dict(session_id=a["session_id"], id_source="active-sessions",
                                session_cwd=a.get("cwd") or s.get("cwd"), title=s.get("title"), variant="build")
            for i, a in enumerate(args[:-1]):
                if a in ("-r", "--resume") and not args[i + 1].startswith("-"):
                    return dict(session_id=args[i + 1], id_source="argv", variant="build")
            return {"state": "unresolved", "variant": "build"}
        for i, a in enumerate(args[:-1]):
            if a in ("-s", "--session") and args[i + 1] not in ("latest",) and not args[i + 1].startswith("-"):
                return dict(session_id=args[i + 1], id_source="argv", variant="cli")
        cwd, started = proc.cwd(pid), proc.start_time(pid) or 0
        cands = [r for r in self.cli_rows(ctx) if cwd in (r.get("cwd_last"), r.get("cwd_at_start"))
                 and (_epoch(r.get("updated_at")) or 0) >= started]
        if cands:
            r = max(cands, key=lambda r: _epoch(r.get("updated_at")) or 0)
            return dict(session_id=r["id"], id_source="db-heuristic", title=r.get("title"),
                        session_cwd=cwd, variant="cli")
        return {"state": "unresolved", "variant": "cli"}

    def resume_cmd(self, entry: Dict) -> Optional[str]:
        flags = self.keep_flags(self.args_after_exe(entry.get("argv") or ["grok"]))
        sid = entry.get("session_id")
        if not sid:
            return self.join(["grok"] + flags)
        if entry.get("variant") == "cli":
            return self.join(["grok"] + flags + ["-s", sid])
        return self.join(["grok"] + flags + ["--resume", sid])

    def resume_for(self, sess: Dict) -> Optional[str]:
        if sess.get("variant") == "cli":
            return self.join(["grok", "-s", sess["id"]])
        return self.join(["grok", "--resume", sess["id"]])

    def inventory(self, ctx: Context) -> Iterable[Dict]:
        for sid, s in self.build_summaries(ctx).items():
            yield dict(agent=self.name, id=sid, kind=s["kind"], cwd=s["cwd"], title=s["title"],
                       created=s["created"], updated=s["updated"], path=s["path"], size=None, home=None,
                       variant="build")
        for r in self.cli_rows(ctx):
            yield dict(agent=self.name, id=r.get("id"), kind="interactive",
                       cwd=r.get("cwd_last") or r.get("cwd_at_start"), title=r.get("title"),
                       created=_ts(r.get("created_at")), updated=_ts(r.get("updated_at")),
                       path=os.path.join(self.home(), "grok.db"), size=None, home=None, variant="cli")
