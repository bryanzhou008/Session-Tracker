"""Unit tests for the pure parts of the adapters. Run: python3 -m unittest discover -s tests"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from sessiontracker import agents  # noqa: E402
from sessiontracker.agents.codex import Codex  # noqa: E402

A = {a.name: a for a in agents.load({})}
SID = "12345678-1234-1234-1234-123456789abc"


class Matching(unittest.TestCase):
    def test_exe_names(self):
        self.assertTrue(A["claude"].matches(["claude", "--resume", SID]))
        self.assertTrue(A["claude"].matches(["/home/u/.local/bin/claude"]))
        self.assertTrue(A["codex"].matches(["node", "/usr/lib/node_modules/@openai/codex/bin/codex.js"]))
        self.assertTrue(A["antigravity"].matches(["agy"]))
        self.assertTrue(A["opencode"].matches(["/home/u/.opencode/bin/opencode", "-m", "x"]))
        self.assertTrue(A["muse"].matches(["/home/u/.local/bin/muse-bin-1.4.25-R9361.1"]))
        self.assertTrue(A["grok"].matches(["bun", "/home/u/.bun/install/global/node_modules/grok-dev/dist/index.js"]))
        self.assertFalse(A["claude"].matches(["bash"]))
        self.assertFalse(A["codex"].matches(["vim", "codex.py"]))

    def test_batch_processes_are_not_sessions(self):
        self.assertFalse(A["codex"].is_interactive(["codex", "app-server", "--listen", "unix://"]))
        self.assertFalse(A["codex"].is_interactive(["codex", "exec", "do x"]))
        self.assertFalse(A["claude"].is_interactive(["claude", "-p", "hi"]))
        self.assertFalse(A["opencode"].is_interactive(["opencode", "run", "hi"]))
        self.assertTrue(A["codex"].is_interactive(["codex", "resume", SID]))
        self.assertTrue(A["codex"].is_interactive(["codex", "fix the tests"]))


class ResumeCommands(unittest.TestCase):
    def test_claude_drops_prompt_and_old_resume_keeps_flags(self):
        e = dict(agent="claude", session_id=SID,
                 argv=["claude", "--model", "opus", "old prompt", "-r", "old-id", "--add-dir", "/a", "/b", "-c"])
        self.assertEqual(A["claude"].resume_cmd(e), f"claude --model opus --add-dir /a /b --resume {SID}")

    def test_claude_resume_without_value(self):
        e = dict(session_id=SID, argv=["claude", "-r", "--model", "x"])
        self.assertEqual(A["claude"].resume_cmd(e), f"claude --model x --resume {SID}")

    def test_claude_no_id_opens_picker_never_continue(self):
        self.assertEqual(A["claude"].resume_cmd(dict(session_id=None, argv=["claude", "-c"])), "claude --resume")

    def test_claude_custom_home(self):
        e = dict(session_id=SID, argv=["claude"], agent_home="/x/.claude-work")
        self.assertEqual(A["claude"].resume_cmd(e), f"CLAUDE_CONFIG_DIR=/x/.claude-work claude --resume {SID}")

    def test_codex(self):
        e = dict(session_id=SID, argv=["codex", "resume", "old", "-m", "gpt", "--search", "-i", "img.png"])
        self.assertEqual(A["codex"].resume_cmd(e), f"codex resume -m gpt --search {SID}")
        e = dict(session_id=None, argv=["codex", "a prompt", "-c", "k=v"])
        self.assertEqual(A["codex"].resume_cmd(e), "codex resume -c k=v")
        e = dict(session_id=SID, argv=["codex"], agent_home="/h/.codex-vllm")
        self.assertEqual(A["codex"].resume_cmd(e), f"CODEX_HOME=/h/.codex-vllm codex resume {SID}")

    def test_antigravity(self):
        e = dict(session_id=SID, argv=["agy", "--model", "g", "-i", "prompt", "--continue", "--mode", "auto"])
        self.assertEqual(A["antigravity"].resume_cmd(e), f"agy --model g --mode auto --conversation {SID}")

    def test_opencode(self):
        e = dict(session_id="ses_abc", argv=["opencode", "/some/project", "-m", "a/b", "-c"])
        self.assertEqual(A["opencode"].resume_cmd(e), "opencode -m a/b -s ses_abc")

    def test_grok_variants(self):
        e = dict(session_id=SID, argv=["grok", "-m", "grok-5", "do it", "--yolo"])
        self.assertEqual(A["grok"].resume_cmd(e), f"grok -m grok-5 --resume {SID}")
        self.assertEqual(A["grok"].resume_cmd(dict(e, variant="cli", session_id="abc123")), "grok -m grok-5 -s abc123")

    def test_muse(self):
        self.assertEqual(A["muse"].resume_cmd(dict(session_id=SID, argv=["muse"])), f"muse resume {SID}")


class CodexScreen(unittest.TestCase):
    def test_status_line(self):
        scr = "\n".join(["  Worked for 3m", "› Ask Codex to do anything",
                         "  GPT-6-Astra high · /home/u/proj · Refactor the config loader",
                         "  ← for agents · ? for shortcuts      ⚠ 3 warnings · f2 to view"])
        picker, st = Codex.read_screen(scr)
        self.assertFalse(picker)
        self.assertEqual(st, dict(model="GPT-6-Astra high", cwd="/home/u/proj", name="Refactor the config loader"))

    def test_status_line_without_name(self):
        _, st = Codex.read_screen("  GPT-6-Sol high · /home/u/main ·\n  ← for agents · ? for shortcuts")
        self.assertEqual(st["name"], "")

    def test_picker(self):
        scr = "  Type to search\n  › 7d ago  Download\n  enter resume   ^a archive   esc new   ^c quit\n"
        self.assertTrue(Codex.read_screen(scr)[0])

    def test_argv_id(self):
        self.assertEqual(Codex.argv_id(["resume", "-m", "x", SID]), SID)
        self.assertIsNone(Codex.argv_id(["resume"]))
        self.assertIsNone(Codex.argv_id([SID]))


class Index(unittest.TestCase):
    def test_gone_marking_and_adapter_errors(self):
        import tempfile
        from sessiontracker import inventory
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "sessions.json")
            inventory.update_index(p, [dict(agent="claude", id="a"), dict(agent="claude", id="b")])
            idx = inventory.update_index(p, [dict(agent="claude", id="a"), dict(agent="codex", id="c")])
            self.assertTrue(idx["sessions"]["claude:b"]["gone"])
            self.assertNotIn("gone", idx["sessions"]["claude:a"])
            idx = inventory.update_index(p, [dict(agent="claude", id=None, error="boom"), dict(agent="codex", id="c")])
            self.assertNotIn("gone", idx["sessions"]["claude:a"])  # a crashed adapter deleted nothing
            self.assertEqual(idx["sessions"]["claude:a"]["first_seen"], idx["sessions"]["claude:b"]["first_seen"])


if __name__ == "__main__":
    unittest.main()
