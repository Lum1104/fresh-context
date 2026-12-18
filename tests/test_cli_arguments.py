from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import fresh_supervisor


class CliArgumentsTest(unittest.TestCase):
    def test_claude_required_values_survive_handoff(self) -> None:
        args = ["--name", "Document audit", "--debug-file", "trace.log", "--permission-prompts", "none", "-p", "old task"]
        command = fresh_supervisor.build_round2_cmd("claude", "claude", args, False, "new task")
        self.assertEqual(command[1:8], args[:7])
        self.assertNotIn("old task", command)
        self.assertEqual(command[-1], "new task")

    def test_claude_variadic_and_optional_values_survive_handoff(self) -> None:
        args = ["--add-dir", "one", "two", "--allowedTools", "Read", "Edit", "--debug", "--model", "sonnet", "-p", "old task"]
        command = fresh_supervisor.build_round2_cmd("claude", "claude", args, False, "new task")
        self.assertEqual(command[1:11], args[:10])
        self.assertNotIn("old task", command)

    def test_claude_resume_and_worktree_options_do_not_reopen_old_session(self) -> None:
        args = ["--from-pr", "123", "--teleport=old-session", "--fork-session", "--worktree", "branch", "--tmux=classic", "-p", "old task"]
        command = fresh_supervisor.build_round2_cmd("claude", "claude", args, False, "new task")
        self.assertEqual(command[:3], ["claude", "-p", "--dangerously-skip-permissions"])
        self.assertEqual(len(command), 6)

    def test_directory_options_are_consumed_once(self) -> None:
        for cli in ("copilot", "codex"):
            for directory_args in (["-C", "service"], ["-C=service"], ["-Cservice"]):
                with self.subTest(cli=cli, args=directory_args):
                    command = fresh_supervisor.build_round2_cmd(cli, cli, [*directory_args, "--model", "chosen"], False, "review")
                    self.assertFalse(any(arg.startswith("-C") for arg in command))
                    self.assertNotIn("service", command)
                    self.assertEqual(command[command.index("--model") + 1], "chosen")

    def test_wrapper_respects_literal_argument_separator(self) -> None:
        parsed = fresh_supervisor.parse_supervisor_args(["codex", "--", "--task=literal prompt"])
        self.assertIsNone(parsed["initial_task"])
        self.assertEqual(parsed["cli_args"], ["--", "--task=literal prompt"])

    def test_option_values_are_not_classified_as_management_commands(self) -> None:
        for args in (["--name", "review"], ["--debug-file", "help"], ["--resume", "help"], ["--add-dir", "one", "debug"]):
            with self.subTest(args=args):
                self.assertFalse(fresh_supervisor.is_passthrough_invocation(args))
        self.assertTrue(fresh_supervisor.is_passthrough_invocation(["--name", "review", "--help"]))

    @unittest.skipUnless(shutil.which("copilot"), "Requires an installed Copilot CLI")
    def test_real_copilot_resolves_handoff_directory_once(self) -> None:
        scratch = REPO_ROOT / ".fresh-archive" / "tests"
        scratch.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="copilot-cwd-", dir=scratch) as directory:
            service = Path(directory) / "service"
            service.mkdir()
            command = fresh_supervisor.build_round2_cmd(
                "copilot", shutil.which("copilot"), ["-C", "service"], False, "review"
            )
            result = subprocess.run([*command, "--help"], cwd=service, text=True, capture_output=True, check=True)
            self.assertIn("Usage:", result.stdout)
            self.assertFalse((service / "service").exists())


if __name__ == "__main__":
    unittest.main()
