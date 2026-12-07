"""Config-defined agent, for CLIs without a built-in adapter. Example (config.json):

  "custom_agents": [{
    "name": "mycli",
    "exe_names": ["mycli"],
    "resume": "mycli --resume {id}",          # {id} is the session id
    "resume_no_id": "mycli --continue",       # optional; default: start the binary bare
    "id_flags": ["--resume", "-r"],           # argv flags whose value is the session id
    "live_file_regex": "/\\.mycli/sessions/([0-9a-f-]+)\\.jsonl$",  # open file -> id (group 1)
    "sessions_glob": "~/.mycli/sessions/*.jsonl",                    # inventory
    "sessions_id_regex": "([0-9a-f-]+)\\.jsonl$",
    "cwd_json_key": "cwd"                     # optional: read cwd from the file's first JSON line
  }]
"""
from __future__ import annotations

import glob
import json
import os
import re
from typing import Dict, Iterable, Optional

from .. import proc
from .base import Agent, Context, iso
from .util import read_head


class Generic(Agent):
    unknown_flag_takes_value = True

    def __init__(self, cfg: Dict):
        super().__init__(cfg)
        self.name = cfg["name"]
        self.exe_names = tuple(cfg.get("exe_names", [self.name]))
        self.script_markers = tuple(cfg.get("script_markers", []))
        self.drop_with_value = set(cfg.get("id_flags", []))
        self.drop_flags = set(cfg.get("drop_flags", []))

    def live_session(self, pid, argv, ctx, pane=None) -> Dict:
        rx = self.cfg.get("live_file_regex")
        if rx:
            stack = [pid]
            while stack:
                q = stack.pop()
                stack += proc.children(q)
                for f in proc.open_files(q):
                    m = re.search(rx, f)
                    if m:
                        return dict(session_id=m.group(1), id_source="open-file")
        args = self.args_after_exe(argv)
        for i, a in enumerate(args):
            name, eq, val = a.partition("=")
            if name in self.cfg.get("id_flags", []):
                sid = val if eq else (args[i + 1] if i + 1 < len(args) else None)
                if sid and not sid.startswith("-"):
                    return dict(session_id=sid, id_source="argv")
        return {"state": "unresolved"}

    def resume_cmd(self, entry: Dict) -> Optional[str]:
        sid = entry.get("session_id")
        if sid and self.cfg.get("resume"):
            return self.cfg["resume"].replace("{id}", sid)
        return self.cfg.get("resume_no_id") or self.exe_names[0]

    def resume_for(self, sess: Dict) -> Optional[str]:
        return self.cfg["resume"].replace("{id}", sess["id"]) if self.cfg.get("resume") else None

    def inventory(self, ctx: Context) -> Iterable[Dict]:
        pat = self.cfg.get("sessions_glob")
        if not pat:
            return
        rx = re.compile(self.cfg.get("sessions_id_regex", r"([^/]+?)(\.[^./]+)?$"))
        for path in glob.glob(os.path.expanduser(pat)):
            m = rx.search(path)
            if not m:
                continue
            cwd = None
            key = self.cfg.get("cwd_json_key")
            if key:
                for line in read_head(path, 64 * 1024)[:20]:
                    try:
                        cwd = json.loads(line).get(key)
                    except (ValueError, AttributeError):
                        continue
                    if cwd:
                        break
            st = os.stat(path)
            yield dict(agent=self.name, id=m.group(1), kind="interactive", cwd=cwd, title=None,
                       created=None, updated=iso(st.st_mtime), path=path, size=st.st_size, home=None)
