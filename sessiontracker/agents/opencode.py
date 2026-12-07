"""opencode (sst/opencode).

On disk:  <data>/opencode.db, table `session` (id, directory, title, parent_id, time_* in ms)
Resume:   opencode -s <id>   (run from the session's directory)
<data> is $XDG_DATA_HOME/opencode or ~/.local/share/opencode.

A running opencode does not record its session anywhere we can map to a pid, so unless argv
carries -s/--session, the live session is a guess: the newest top-level session in the process's
directory that was updated after the process started ("db-heuristic").
"""
from __future__ import annotations

import os
from typing import Dict, Iterable, List, Optional

from .. import proc
from .base import Agent, Context, iso
from .util import sqlite_ro


class OpenCode(Agent):
    name = "opencode"
    exe_names = ("opencode",)
    script_markers = ("/opencode-ai/", "/opencode/bin/")

    value_flags = {"-m", "--model", "--agent", "--log-level", "--port", "--hostname", "--mdns-domain",
                   "--replay-limit"}
    drop_flags = {"-c", "--continue", "--fork", "-h", "--help", "-v", "--version"}
    drop_with_value = {"-s", "--session", "--prompt"}
    unknown_flag_takes_value = False
    batch_subcommands = {"run", "serve", "acp", "mcp", "web", "debug", "models", "stats", "upgrade", "uninstall",
                         "providers", "auth", "agent", "completion", "github", "export", "import"}

    def db_path(self) -> str:
        if self.cfg.get("db"):
            return os.path.expanduser(self.cfg["db"])
        data = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
        return os.path.join(data, "opencode", "opencode.db")

    def rows(self, ctx: Context) -> List[Dict]:
        def load():
            p = self.db_path()
            if not os.path.exists(p):
                return []
            try:
                con = sqlite_ro(p)
                rs = [dict(r) for r in con.execute(
                    "select id, directory, title, parent_id, time_created, time_updated, time_archived "
                    "from session")]
                con.close()
                return rs
            except Exception:
                return []
        return ctx.memo("opencode-rows", load)

    def live_session(self, pid, argv, ctx, pane=None) -> Dict:
        args = self.args_after_exe(argv)
        for i, a in enumerate(args):
            name, eq, val = a.partition("=")
            if name in ("-s", "--session"):
                sid = val if eq else (args[i + 1] if i + 1 < len(args) else None)
                if sid:
                    return dict(session_id=sid, id_source="argv")
        cwd = proc.cwd(pid)
        started = (proc.start_time(pid) or 0) * 1000
        cands = [r for r in self.rows(ctx) if r["directory"] == cwd and not r["parent_id"]
                 and (r["time_updated"] or 0) >= started]
        if cands:
            r = max(cands, key=lambda r: r["time_updated"])
            return dict(session_id=r["id"], id_source="db-heuristic", title=r["title"], session_cwd=cwd)
        return {"state": "unresolved"}

    def finalize(self, entries: List[Dict], ctx: Context) -> None:
        """Two opencode panes in one directory can guess the same session: keep neither guess."""
        from collections import Counter
        guesses = Counter(e.get("session_id") for e in entries
                          if e.get("agent") == self.name and e.get("id_source") == "db-heuristic")
        for e in entries:
            if e.get("id_source") == "db-heuristic" and guesses[e.get("session_id")] > 1:
                e.update(session_id=None, id_source=None, state="unresolved")

    def resume_cmd(self, entry: Dict) -> Optional[str]:
        flags = self.keep_flags(self.args_after_exe(entry.get("argv") or ["opencode"]))
        sid = entry.get("session_id")
        return self.join(["opencode"] + flags + (["-s", sid] if sid else []))

    def resume_for(self, sess: Dict) -> Optional[str]:
        return self.join(["opencode", "-s", sess["id"]])

    def inventory(self, ctx: Context) -> Iterable[Dict]:
        for r in self.rows(ctx):
            if r.get("time_archived"):
                continue
            yield dict(agent=self.name, id=r["id"], kind="subagent" if r["parent_id"] else "interactive",
                       cwd=r["directory"], title=r["title"],
                       created=iso((r["time_created"] or 0) / 1000) if r["time_created"] else None,
                       updated=iso((r["time_updated"] or 0) / 1000) if r["time_updated"] else None,
                       path=self.db_path(), size=None, home=None)
