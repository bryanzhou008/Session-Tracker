"""Claude Code.

Live:      <home>/sessions/<pid>.json, written by each running claude ({"sessionId","cwd","name",...}).
On disk:   <home>/projects/<cwd-slug>/<session-id>.jsonl (one transcript per session).
Resume:    claude [flags] --resume <id>   (run from the session's cwd)
<home> is $CLAUDE_CONFIG_DIR or ~/.claude.
"""
from __future__ import annotations

import glob
import json
import os
from typing import Dict, Iterable, List, Optional

from .. import proc
from .base import Agent, Context, iso
from .util import read_head, read_tail

DEFAULT_HOME = "~/.claude"


class Claude(Agent):
    has_picker = True
    batch_flags = {"-p", "--print"}
    batch_subcommands = {"mcp", "config", "doctor", "update", "install", "setup-token", "plugin", "migrate-installer"}
    name = "claude"
    exe_names = ("claude",)
    script_markers = ("@anthropic-ai/claude-code",)

    value_flags = {"--agent", "--agents", "--append-system-prompt", "--append-system-prompt-file",
                   "--autocompact", "--debug-file", "--effort", "--fallback-model", "--model",
                   "--permission-mode", "--permission-prompts", "--plugin-dir", "--plugin-url",
                   "--setting-sources", "--settings", "--system-prompt", "--system-prompt-file",
                   "--system-prompt-snapshot", "--max-budget-usd", "--remote-control-session-name-prefix"}
    variadic_flags = {"--add-dir", "--allowedTools", "--allowed-tools", "--disallowedTools",
                      "--disallowed-tools", "--betas", "--mcp-config", "--tools"}
    drop_flags = {"-c", "--continue", "-p", "--print", "--fork-session", "--bg", "--background",
                  "--no-session-persistence", "--desktop", "-h", "--help", "-v", "--version", "--tmux",
                  "--replay-user-messages", "--include-partial-messages", "--include-hook-events"}
    drop_optional_value = {"-r", "--resume", "--from-pr", "--teleport", "--cloud", "-w", "--worktree",
                           "-d", "--debug"}
    drop_with_value = {"--session-id", "-n", "--name", "--environment", "--file", "--json-schema",
                       "--input-format", "--output-format", "--max-turns"}

    def home_for(self, pid: Optional[int]) -> str:
        if pid:
            h = proc.environ(pid).get("CLAUDE_CONFIG_DIR")
            if h:
                return h
        return os.path.expanduser(self.cfg.get("home", DEFAULT_HOME))

    def homes(self) -> List[str]:
        hs = [os.path.expanduser(self.cfg.get("home", DEFAULT_HOME))]
        hs += [os.path.expanduser(h) for h in self.cfg.get("extra_homes", [])]
        return [h for h in dict.fromkeys(hs) if os.path.isdir(h)]

    # ---- live ----------------------------------------------------------------------------
    def live_session(self, pid, argv, ctx, pane=None) -> Dict:
        home = self.home_for(pid)
        out = {"home": home if home != os.path.expanduser(DEFAULT_HOME) else None}
        try:
            with open(f"{home}/sessions/{pid}.json") as f:
                j = json.load(f)
        except (OSError, ValueError):
            j = {}
        if j.get("sessionId") and j.get("pid", pid) == pid:
            out.update(session_id=j["sessionId"], id_source="pid-file", session_cwd=j.get("cwd"),
                       title=j.get("name"))
        else:
            # older claude without pid files: fall back to --resume/--session-id in argv
            args = self.args_after_exe(argv)
            for i, a in enumerate(args[:-1]):
                if a in ("-r", "--resume", "--session-id") and not args[i + 1].startswith("-"):
                    out.update(session_id=args[i + 1], id_source="argv")
        return out

    # ---- restore -------------------------------------------------------------------------
    def keep_flags(self, args: List[str]) -> List[str]:
        # expand variadic flags so the base filter keeps every value that follows them
        out, i = [], 0
        while i < len(args):
            a = args[i]
            if a in self.variadic_flags:
                out.append(a)
                i += 1
                while i < len(args) and not args[i].startswith("-"):
                    out.append(args[i])
                    i += 1
                continue
            j = i + 1
            while j < len(args) and not args[j].startswith("-"):
                j += 1
            out += super().keep_flags(args[i:j])
            i = j
        return out

    def env_prefix(self, entry: Dict) -> List[str]:
        h = entry.get("agent_home")
        return [f"CLAUDE_CONFIG_DIR={h}"] if h else []

    def resume_cmd(self, entry: Dict) -> Optional[str]:
        argv = entry.get("argv") or ["claude"]
        flags = self.keep_flags(self.args_after_exe(argv))
        sid = entry.get("session_id")
        tail = ["--resume", sid] if sid else ["--resume"]  # no id: open the picker, never --continue
        return self.join(self.env_prefix(entry) + ["claude"] + flags + tail)

    def resume_for(self, sess: Dict) -> Optional[str]:
        env = self.env_prefix({"agent_home": sess.get("home")})
        return self.join(env + ["claude", "--resume", sess["id"]])

    # ---- inventory -----------------------------------------------------------------------
    def inventory(self, ctx: Context) -> Iterable[Dict]:
        default = os.path.expanduser(DEFAULT_HOME)
        for home in self.homes():
            for path in glob.glob(f"{home}/projects/*/*.jsonl"):
                sid = os.path.basename(path)[:-6]
                try:
                    st = os.stat(path)
                except OSError:
                    continue
                cwd = created = entry = None
                for line in read_head(path, 256 * 1024):
                    if '"cwd"' not in line and '"timestamp"' not in line:
                        continue
                    try:
                        d = json.loads(line)
                    except ValueError:
                        continue
                    cwd = cwd or d.get("cwd")
                    created = created or d.get("timestamp")
                    entry = entry or d.get("entrypoint")
                    if cwd and created:
                        break
                title = None
                for line in reversed(read_tail(path, 1024 * 1024)):
                    if '"custom-title"' in line or '"ai-title"' in line or '"type":"summary"' in line:
                        try:
                            d = json.loads(line)
                        except ValueError:
                            continue
                        title = d.get("customTitle") or d.get("aiTitle") or d.get("summary")
                        if title:
                            break
                kind = "interactive" if entry in (None, "cli") else entry
                yield dict(agent=self.name, id=sid, kind=kind, cwd=cwd, title=title, created=created,
                           updated=iso(st.st_mtime), path=path, size=st.st_size,
                           home=None if home == default else home)
