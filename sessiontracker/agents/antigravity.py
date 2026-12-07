"""Google Antigravity CLI (`agy`).

Live:     a running agy holds an open fd (and flock) on <home>/presence/<conversation-id>.lock
On disk:  <home>/conversations/<id>.db, summaries in <home>/conversation_summaries.db
Resume:   agy [flags] --conversation <id>
<home> is ~/.gemini/antigravity-cli (override with agents.antigravity.home in config.json).
"""
from __future__ import annotations

import glob
import json
import os
import re
from typing import Dict, Iterable, List, Optional

from .. import proc
from .base import Agent, Context, iso
from .util import sqlite_ro

DEFAULT_HOME = "~/.gemini/antigravity-cli"
LOCK_RE = re.compile(r"/presence/(" + proc.UUID_RE + r")\.lock$")


def _uri_path(u: str) -> str:
    return u[len("file://"):] if u.startswith("file://") else u


class Antigravity(Agent):
    name = "antigravity"
    exe_names = ("agy", "antigravity")

    value_flags = {"--add-dir", "--agent", "--effort", "--log-file", "--mode", "--model", "--project",
                   "--settings"}
    drop_flags = {"-c", "--continue", "--new-project", "-p", "--print", "--prompt", "-h", "--help"}
    drop_with_value = {"--conversation", "-r", "--resume", "-i", "--prompt-interactive", "--print-timeout",
                       "--json-schema", "--input-format", "--output-format"}
    batch_flags = {"-p", "--print", "--prompt"}
    batch_subcommands = {"acp", "agent", "agents", "changelog", "conversations", "help", "install", "mcp",
                         "mic-serve"}
    unknown_flag_takes_value = False  # Go-style flags: booleans never take a separate value

    def home(self) -> str:
        return os.path.expanduser(self.cfg.get("home", DEFAULT_HOME))

    def summaries(self, ctx: Context) -> Dict[str, Dict]:
        def load():
            out = {}
            db = os.path.join(self.home(), "conversation_summaries.db")
            if not os.path.exists(db):
                return out
            try:
                con = sqlite_ro(db)
                for r in con.execute("select * from conversation_summaries"):
                    r = dict(r)
                    try:
                        ws = [_uri_path(u) for u in json.loads(r.get("workspace_uris") or "[]")]
                    except ValueError:
                        ws = []
                    out[r["conversation_id"]] = dict(
                        title=r.get("title") or None, updated=r.get("last_modified_time"),
                        cwd=ws[0] if ws else None,
                        kind="subagent" if r.get("parent_conversation_id") else "interactive")
                con.close()
            except Exception:
                pass
            return out
        return ctx.memo("agy-summaries", load)

    def live_session(self, pid, argv, ctx, pane=None) -> Dict:
        stack, seen = [pid], []
        while stack:
            q = stack.pop()
            seen.append(q)
            stack += proc.children(q)
        for q in seen:
            for f in proc.open_files(q):
                m = LOCK_RE.search(f)
                if m:
                    cid = m.group(1)
                    s = self.summaries(ctx).get(cid, {})
                    return dict(session_id=cid, id_source="presence-lock", title=s.get("title"),
                                session_cwd=s.get("cwd"))
        args = self.args_after_exe(argv)
        for i, a in enumerate(args[:-1]):
            if a.lstrip("-") in ("conversation", "r", "resume"):
                return dict(session_id=args[i + 1], id_source="argv")
        return {"state": "unresolved"}

    def resume_cmd(self, entry: Dict) -> Optional[str]:
        flags = self.keep_flags(self.args_after_exe(entry.get("argv") or ["agy"]))
        sid = entry.get("session_id")
        return self.join(["agy"] + flags + (["--conversation", sid] if sid else []))

    def resume_for(self, sess: Dict) -> Optional[str]:
        return self.join(["agy", "--conversation", sess["id"]])

    def inventory(self, ctx: Context) -> Iterable[Dict]:
        summ = self.summaries(ctx)
        seen = set()
        for path in glob.glob(os.path.join(self.home(), "conversations", "*.db")):
            cid = os.path.basename(path)[:-3]
            seen.add(cid)
            s = summ.get(cid, {})
            st = os.stat(path)
            yield dict(agent=self.name, id=cid, kind=s.get("kind", "interactive"), cwd=s.get("cwd"),
                       title=s.get("title"), created=None, updated=iso(st.st_mtime), path=path,
                       size=st.st_size, home=None)
        for cid, s in summ.items():  # summarized but transcript file gone (or kept elsewhere)
            if cid not in seen:
                yield dict(agent=self.name, id=cid, kind=s["kind"], cwd=s["cwd"], title=s["title"],
                           created=None, updated=s["updated"], path=None, size=None, home=None)
