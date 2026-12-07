"""Meta Muse Code (`muse`; the launcher execs ~/.local/bin/muse-bin-<version>).

Documented by Meta (dev.meta.ai/docs/muse-code):
    resume:   muse resume <id|name>     -- scoped to the current workspace, so run it from there
    config:   $XDG_CONFIG_HOME/muse or ~/.config/muse
Reported by third-party tools that read Muse transcripts (NOT verified against a real install):
    data:     $XDG_DATA_HOME/muse or ~/.local/share/muse
    sessions: <data>/sessions/YYYY/MM/DD/<uuid>/session.jsonl   (subagents under <uuid>/subagent/)
              JSONL records with a `record_type`; workspace in ...metadata.workspace_root; title in
              `session.name.changed` records.
Muse is closed source, so the parsing below is deliberately lenient: the session id is taken from
the directory name, and cwd/title are found by key name anywhere in a record. If your install
differs, set agents.muse.data_dir / sessions_glob in config.json.

Live sessions: a running muse keeps files open inside its session directory, and it passes
MUSE_SESSION_ID to the MCP servers it starts; either one maps a pid to its session.
"""
from __future__ import annotations

import glob
import json
import os
import re
from typing import Dict, Iterable, Optional

from .. import proc
from .base import Agent, Context, iso
from .util import read_head, read_tail

SESS_DIR_RE = re.compile(r"/sessions/\d{4}/\d{2}/\d{2}/(" + proc.UUID_RE + r")(/|$)")


def _find_key(obj, key):
    if isinstance(obj, dict):
        if key in obj and isinstance(obj[key], str):
            return obj[key]
        for v in obj.values():
            r = _find_key(v, key)
            if r:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = _find_key(v, key)
            if r:
                return r
    return None


class Muse(Agent):
    name = "muse"
    exe_names = ("muse",)
    exe_prefixes = ("muse-bin-",)
    allowlist_only = True
    batch_subcommands = {"exec", "sessions", "login", "logout", "update", "mcp", "attach"}
    value_flags = {"-m", "--model"}

    def data_dir(self) -> str:
        if self.cfg.get("data_dir"):
            return os.path.expanduser(self.cfg["data_dir"])
        return os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "muse")

    def session_files(self):
        pat = self.cfg.get("sessions_glob") or os.path.join(self.data_dir(), "sessions", "*", "*", "*", "*",
                                                            "session.jsonl")
        return glob.glob(os.path.expanduser(pat))

    def describe(self, path: str, ctx: Context) -> Dict:
        def load():
            cwd = created = None
            for line in read_head(path, 128 * 1024)[:50]:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                cwd = cwd or _find_key(d, "workspace_root") or _find_key(d, "cwd")
                ra = d.get("recorded_at")
                if created is None and isinstance(ra, (int, float)):
                    created = iso(ra / 1e6 if ra > 1e14 else ra / 1e3 if ra > 1e11 else ra)
                if cwd and created:
                    break
            title = None
            for line in reversed(read_tail(path, 512 * 1024)):
                if "session.name" in line:
                    try:
                        d = json.loads(line)
                    except ValueError:
                        continue
                    title = _find_key(d.get("payload", d), "name") or _find_key(d, "title")
                    if title:
                        break
            return dict(cwd=cwd, created=created, title=title)
        return ctx.memo(("muse", path), load)

    def live_session(self, pid, argv, ctx, pane=None) -> Dict:
        tree, stack = [], [pid]
        while stack:
            q = stack.pop()
            tree.append(q)
            stack += proc.children(q)
        for q in tree:
            for f in proc.open_files(q):
                m = SESS_DIR_RE.search(f)
                if m:
                    return dict(session_id=m.group(1), id_source="open-file")
        for q in tree[1:]:
            sid = proc.environ(q).get("MUSE_SESSION_ID")
            if sid:
                return dict(session_id=sid, id_source="child-env")
        args = self.args_after_exe(argv)
        if len(args) >= 2 and args[0] == "resume" and not args[1].startswith("-"):
            return dict(session_id=args[1], id_source="argv")
        return {"state": "unresolved"}

    def resume_cmd(self, entry: Dict) -> Optional[str]:
        sid = entry.get("session_id")
        return self.join(["muse", "resume", sid]) if sid else "muse"

    def resume_for(self, sess: Dict) -> Optional[str]:
        return self.join(["muse", "resume", sess["id"]])

    def inventory(self, ctx: Context) -> Iterable[Dict]:
        for path in self.session_files():
            sid = os.path.basename(os.path.dirname(path))
            st = os.stat(path)
            d = self.describe(path, ctx)
            yield dict(agent=self.name, id=sid, kind="interactive", cwd=d["cwd"], title=d["title"],
                       created=d["created"], updated=iso(st.st_mtime), path=path, size=st.st_size, home=None)
