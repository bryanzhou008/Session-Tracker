"""OpenAI Codex CLI.

On disk:  <home>/sessions/YYYY/MM/DD/rollout-<ts>-<thread-id>.jsonl; first line is session_meta
          (cwd, source, originator). <home>/session_index.jsonl maps thread id -> thread_name.
Resume:   codex resume [flags] <id>
<home> is $CODEX_HOME or ~/.codex.

Finding the thread of a *running* codex is the hard part. Since codex started routing threads
through a per-user app-server daemon, the TUI process no longer holds its rollout file open, and
nothing on disk maps a TUI pid to a thread. So we combine evidence, strongest first:
  1. a rollout open by the TUI process tree itself          (older codex)       -> "open-file"
  2. `codex resume <id>` in argv, confirmed by the thread name codex prints in its status line
  3. the status-line thread name (may be truncated) + cwd, among threads some process holds open
  4. after all panes: one unclaimed open thread whose cwd matches                -> "daemon-cwd"
argv alone can be stale (the user may have switched threads inside the TUI), so a status line that
contradicts it wins.
"""
from __future__ import annotations

import json
import os
import re
from typing import Dict, Iterable, List, Optional

from .. import proc
from .base import Agent, Context, iso
from .util import read_head

DEFAULT_HOME = "~/.codex"
ID_RE = re.compile(r"(" + proc.UUID_RE + r")\.jsonl$")
UUID = re.compile(r"^" + proc.UUID_RE + r"$")
STATUS_RE = re.compile(r"^\s*(\S.*?) · (/\S*?) · ?(.*?)\s*$")
PICKER_MARKERS = ("enter resume", "esc new")


class Codex(Agent):
    has_picker = True
    batch_subcommands = {"exec", "e", "app-server", "mcp", "mcp-server", "login", "logout", "apply", "a",
                         "completion", "debug", "sandbox", "cloud", "features", "proto", "review", "help"}
    name = "codex"
    exe_names = ("codex",)
    script_markers = ("@openai/codex",)

    value_flags = {"-c", "--config", "--enable", "--disable", "--remote", "--remote-auth-token-env",
                   "--local-provider", "-m", "--model", "-p", "--profile", "-s", "--sandbox", "-C", "--cd",
                   "--add-dir", "-a", "--ask-for-approval"}
    drop_flags = {"--last", "--all", "--include-non-interactive", "-h", "--help", "-V", "--version",
                  "--worktree"}
    drop_with_value = {"-i", "--image"}
    unknown_flag_takes_value = False  # codex booleans are common (--search, --oss, ...)

    # ---- homes and on-disk index ----------------------------------------------------------
    def home_for(self, pid: Optional[int]) -> str:
        if pid:
            h = proc.environ(pid).get("CODEX_HOME")
            if h:
                return h
        return os.path.expanduser(self.cfg.get("home", DEFAULT_HOME))

    def homes(self) -> List[str]:
        hs = [os.path.expanduser(self.cfg.get("home", DEFAULT_HOME))]
        hs += [os.path.expanduser(h) for h in self.cfg.get("extra_homes", [])]
        if self.cfg.get("autodetect_homes", True):
            parent = os.path.expanduser("~")
            hs += sorted(os.path.join(parent, d) for d in os.listdir(parent)
                         if d.startswith(".codex-") and os.path.isdir(os.path.join(parent, d, "sessions")))
        return [h for h in dict.fromkeys(hs) if os.path.isdir(os.path.join(h, "sessions"))]

    def rollouts(self, home: str, ctx: Context) -> Dict[str, str]:
        def scan():
            out = {}
            for root, _, files in os.walk(os.path.join(home, "sessions")):
                for f in files:
                    m = ID_RE.search(f)
                    if m and f.startswith("rollout-"):
                        out[m.group(1)] = os.path.join(root, f)
            return out
        return ctx.memo(("codex-rollouts", home), scan)

    def names(self, home: str, ctx: Context) -> Dict[str, str]:
        def load():
            out = {}
            try:
                with open(os.path.join(home, "session_index.jsonl")) as f:
                    for line in f:
                        try:
                            d = json.loads(line)
                        except ValueError:
                            continue
                        if d.get("id") and d.get("thread_name"):
                            out[d["id"]] = d["thread_name"]  # later lines win (renames)
            except OSError:
                pass
            return out
        return ctx.memo(("codex-names", home), load)

    def meta(self, path: str, ctx: Context) -> Dict:
        def load():
            lines = read_head(path, 64 * 1024) or [""]
            first = lines[0]
            try:
                p = json.loads(first).get("payload", {})
            except ValueError:
                # session_meta can be longer than 64 KiB (it embeds base instructions): regex it
                p = {}
                for k in ("id", "cwd", "timestamp", "originator", "thread_source"):
                    m = re.search(r'"%s":"((?:[^"\\]|\\.)*)"' % k, first)
                    if m:
                        p[k] = json.loads('"%s"' % m.group(1))
                m = re.search(r'"source":("(\w+)"|\{)', first)
                if m:
                    p["source"] = m.group(2) if m.group(2) else {}
            src = p.get("source")
            if isinstance(src, dict):
                kind = "subagent"
            elif src == "exec":
                kind = "exec"
            else:
                kind = "interactive"
            return dict(cwd=p.get("cwd"), created=p.get("timestamp"), kind=kind)
        return ctx.memo(("codex-meta", path), load)

    def open_threads(self, ctx: Context) -> Dict[str, int]:
        """thread id -> pid of a process (TUI or app-server daemon) holding its rollout open."""
        def scan():
            out = {}
            for pid, files in ctx.all_open_files().items():
                for f in files:
                    if "/rollout-" in f:
                        m = ID_RE.search(f)
                        if m:
                            out.setdefault(m.group(1), pid)
            return out
        return ctx.memo("codex-open", scan)

    # ---- live ----------------------------------------------------------------------------
    @staticmethod
    def argv_id(args: List[str]) -> Optional[str]:
        if args and args[0] in ("resume", "fork"):
            for a in args[1:]:
                if UUID.match(a):
                    return a
        return None

    @staticmethod
    def read_screen(screen: str):
        tail = [l for l in (screen or "").splitlines() if l.strip()][-15:]
        picker = all(any(m in l for l in tail) for m in PICKER_MARKERS)
        status = None
        for l in reversed(tail):
            m = STATUS_RE.match(l)
            if m:
                status = dict(model=m.group(1), cwd=m.group(2), name=m.group(3))
                break
        return picker, status

    def live_session(self, pid, argv, ctx, pane=None) -> Dict:
        home = self.home_for(pid)
        out = {"home": home if home != os.path.expanduser(DEFAULT_HOME) else None}
        rollouts, names = self.rollouts(home, ctx), self.names(home, ctx)
        cwd = (pane or {}).get("cwd") or proc.cwd(pid)

        # 1. rollout open in the TUI's own process tree
        tree, stack = [], [pid]
        while stack:
            q = stack.pop()
            tree.append(q)
            stack += proc.children(q)
        own = []
        for q in tree:
            for f in proc.open_files(q):
                m = ID_RE.search(f)
                if m and "/rollout-" in f and self.meta(f, ctx)["kind"] == "interactive":
                    own.append(m.group(1))
        if own:
            sid = own[0]
            return self._found(out, sid, "open-file", home, ctx)

        args = self.args_after_exe(argv)
        aid = self.argv_id(args)
        picker, status = self.read_screen((pane or {}).get("screen", ""))
        if picker:
            out.update(state="picker")
            return out
        sname = ((status or {}).get("name") or "").rstrip("…").rstrip()

        if aid and (not sname or names.get(aid, "").startswith(sname)):
            return self._found(out, aid, "argv+screen" if sname else "argv", home, ctx)

        # 3. thread name on screen + cwd, preferring threads some process holds open
        if sname:
            open_ids = self.open_threads(ctx)
            cands = [i for i, n in names.items() if n.startswith(sname) and i in rollouts
                     and self.meta(rollouts[i], ctx)["cwd"] == cwd
                     and self.meta(rollouts[i], ctx)["kind"] == "interactive"]
            live = [i for i in cands if i in open_ids]
            pick = live if live else cands
            if len(pick) == 1:
                return self._found(out, pick[0], "screen", home, ctx)
        if aid:  # screen disagreed and could not name the thread: keep argv, flagged
            return self._found(out, aid, "argv(unconfirmed)", home, ctx)
        out.update(state="unresolved")
        return out

    def _found(self, out, sid, source, home, ctx):
        r = self.rollouts(home, ctx).get(sid)
        out.update(session_id=sid, id_source=source, title=self.names(home, ctx).get(sid),
                   session_cwd=self.meta(r, ctx)["cwd"] if r else None)
        return out

    def finalize(self, entries: List[Dict], ctx: Context) -> None:
        """Give each still-unresolved codex pane the one open thread with its cwd that no other
        pane has claimed (step 4)."""
        claimed = {e.get("session_id") for e in entries if e.get("session_id")}
        todo = [e for e in entries if e.get("agent") == self.name and not e.get("session_id")
                and e.get("state") == "unresolved"]
        for e in todo:
            home = e.get("agent_home") or os.path.expanduser(self.cfg.get("home", DEFAULT_HOME))
            rollouts = self.rollouts(home, ctx)
            cands = [i for i in self.open_threads(ctx) if i not in claimed and i in rollouts
                     and self.meta(rollouts[i], ctx)["kind"] == "interactive"
                     and self.meta(rollouts[i], ctx)["cwd"] == e["cwd"]]
            if len(cands) == 1:
                o = self._found({}, cands[0], "daemon-cwd", home, ctx)
                e.update(session_id=o["session_id"], id_source=o["id_source"], session_title=o["title"],
                         session_cwd=o["session_cwd"])
                e.pop("state", None)
                claimed.add(cands[0])

    # ---- restore -------------------------------------------------------------------------
    def env_prefix(self, entry: Dict) -> List[str]:
        h = entry.get("agent_home")
        return [f"CODEX_HOME={h}"] if h else []

    def resume_cmd(self, entry: Dict) -> Optional[str]:
        args = self.args_after_exe(entry.get("argv") or ["codex"])
        if args and not args[0].startswith("-"):
            args = args[1:]  # subcommand (resume/fork/exec/...) or an initial prompt
        flags = self.keep_flags(args)
        sid = entry.get("session_id")
        return self.join(self.env_prefix(entry) + ["codex", "resume"] + flags + ([sid] if sid else []))

    def resume_for(self, sess: Dict) -> Optional[str]:
        return self.join(self.env_prefix({"agent_home": sess.get("home")}) + ["codex", "resume", sess["id"]])

    # ---- inventory -----------------------------------------------------------------------
    def inventory(self, ctx: Context) -> Iterable[Dict]:
        default = os.path.expanduser(DEFAULT_HOME)
        for home in self.homes():
            names = self.names(home, ctx)
            for sid, path in self.rollouts(home, ctx).items():
                try:
                    st = os.stat(path)
                except OSError:
                    continue
                m = self.meta(path, ctx)
                yield dict(agent=self.name, id=sid, kind=m["kind"], cwd=m["cwd"], title=names.get(sid),
                           created=m["created"], updated=iso(st.st_mtime), path=path, size=st.st_size,
                           home=None if home == default else home)
