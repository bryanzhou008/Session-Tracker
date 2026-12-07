"""Agent adapter interface.

An adapter answers four questions for one coding-agent CLI:
  matches(argv)              is this process that agent?
  live_session(pid, ...)     which session is this running process on?   (for tmux restore)
  resume_cmd(entry)          shell command that resumes a recorded pane
  inventory()                every session the agent has stored on disk  (for `sessions`)
"""
from __future__ import annotations

import os
import shlex
from typing import Dict, Iterable, List, Optional, Sequence, Set

INTERPRETERS = {"node", "nodejs", "bun", "deno", "python", "python3", "npx", "pnpm", "bunx", "uv", "uvx"}


def iso(ts: Optional[float]) -> Optional[str]:
    if ts is None:
        return None
    import time
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(ts))


class Agent:
    name: str = ""
    exe_names: Sequence[str] = ()       # basenames of the executable (argv[0], or argv[1] under an interpreter)
    script_markers: Sequence[str] = ()  # substrings of an interpreter's script path, e.g. "/grok-cli/"

    # argv handling for resume_cmd(): flags that take a value (kept with their value), flags to drop
    # (optionally with a value), and flags whose mandatory value must be dropped along with them.
    value_flags: Set[str] = set()
    drop_flags: Set[str] = set()
    drop_optional_value: Set[str] = set()
    drop_with_value: Set[str] = set()

    def __init__(self, cfg: Dict):
        self.cfg = cfg or {}

    # ---- detection -------------------------------------------------------------------------
    exe_prefixes: Sequence[str] = ()    # e.g. "muse-bin-" for versioned binaries
    exe_path_markers: Sequence[str] = ()  # substrings of /proc/<pid>/exe, for generic argv[0]s

    def matches(self, argv: List[str], pid: Optional[int] = None) -> bool:
        if not argv:
            return False
        b0 = os.path.basename(argv[0])
        names = set(self.exe_names) | set(self.cfg.get("exe_names", []))
        if b0 in names or any(b0.startswith(p) for p in self.exe_prefixes):
            return True
        if pid and self.exe_path_markers:
            try:
                exe = os.readlink(f"/proc/{pid}/exe")
            except OSError:
                exe = ""
            if any(m in exe for m in self.exe_path_markers):
                return True
        if b0 in INTERPRETERS or b0.startswith(("python3.", "node")):
            for a in argv[1:3]:
                if a.startswith("-"):
                    continue
                if os.path.basename(a) in names:
                    return True
                if any(m in a for m in list(self.script_markers) + self.cfg.get("script_markers", [])):
                    return True
                break
        return False

    def args_after_exe(self, argv: List[str]) -> List[str]:
        """argv without the executable (and without the interpreter + script, if any)."""
        b0 = os.path.basename(argv[0]) if argv else ""
        if b0 in INTERPRETERS or b0.startswith(("python3.", "node")):
            for i, a in enumerate(argv[1:], 1):
                if not a.startswith("-"):
                    return argv[i + 1:]
        return argv[1:]

    # ---- live sessions --------------------------------------------------------------------
    def live_session(self, pid: int, argv: List[str], ctx: "Context") -> Dict:
        """Return {"session_id", "id_source", "session_cwd", "title", "home"} (any may be None)."""
        return {}

    # ---- restore ---------------------------------------------------------------------------
    def keep_flags(self, args: List[str]) -> List[str]:
        """Filter an argv tail down to flags that are safe to replay on resume.

        Bare positionals are dropped: they are prompts or project paths, and replaying a prompt
        into a resumed session would send it again. A flag we do not know is kept, and so is the
        bare token after it (assumed to be its value)."""
        out: List[str] = []
        i = 0
        if self.allowlist_only:
            while i < len(args):
                name, eq, _ = args[i].partition("=")
                if name in self.value_flags:
                    out.append(args[i])
                    if not eq and i + 1 < len(args):
                        out.append(args[i + 1])
                        i += 1
                elif name in self.keep_bool_flags:
                    out.append(args[i])
                i += 1
            return out
        while i < len(args):
            a = args[i]
            nxt = args[i + 1] if i + 1 < len(args) else None
            name, eq, _ = a.partition("=")
            if not a.startswith("-") or a == "-":
                i += 1                                            # positional: drop
                continue
            if name in self.drop_flags:
                i += 1
            elif name in self.drop_optional_value:
                i += 1 if (eq or nxt is None or nxt.startswith("-")) else 2
            elif name in self.drop_with_value:
                i += 1 if eq else 2
            elif name in self.value_flags:
                out.append(a)
                if not eq and nxt is not None:
                    out.append(nxt)
                    i += 1
                i += 1
            else:
                out.append(a)
                if not eq and nxt is not None and not nxt.startswith("-") and self.unknown_flag_takes_value:
                    out.append(nxt)
                    i += 1
                i += 1
        return out

    unknown_flag_takes_value = True
    allowlist_only = False           # True: keep only value_flags/keep_bool_flags (flag set unknown)
    keep_bool_flags: Set[str] = set()
    has_picker = False               # True: resume_cmd without an id opens a session picker
    batch_subcommands: Set[str] = set()  # first positional that means "not an interactive session"
    batch_flags: Set[str] = set()

    def is_interactive(self, argv: List[str]) -> bool:
        args = self.args_after_exe(argv)
        if any(a.partition("=")[0] in self.batch_flags for a in args):
            return False
        first = next((a for a in args if not a.startswith("-")), None)
        return first not in self.batch_subcommands

    def resume_cmd(self, entry: Dict) -> Optional[str]:
        return None

    @staticmethod
    def join(parts: Iterable[str]) -> str:
        return " ".join(shlex.quote(p) for p in parts)

    # ---- inventory -------------------------------------------------------------------------
    def inventory(self, ctx: "Context") -> Iterable[Dict]:
        """Yield {"agent","id","kind","cwd","title","created","updated","path","home"}."""
        return []

    def resume_for(self, sess: Dict) -> Optional[str]:
        """Command that resumes an inventory entry (cd included)."""
        return None


class Context:
    """Per-run cache shared by adapters (process scans are expensive)."""

    def __init__(self, cfg: Dict):
        self.cfg = cfg
        self.cache: Dict = {}

    def memo(self, key, fn):
        if key not in self.cache:
            self.cache[key] = fn()
        return self.cache[key]

    def all_open_files(self) -> Dict[int, List[str]]:
        from .. import proc
        return self.memo("open_files", lambda: {p: proc.open_files(p) for p in proc.my_pids()})


def home_from_env(pid: int, var: str, default: str) -> str:
    from .. import proc
    return proc.environ(pid).get(var) or os.path.expanduser(default)
