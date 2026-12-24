#!/usr/bin/env python3
"""Integration and unit tests for `scripts/fresh_supervisor.py` and `scripts/shell_setup.py`."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import json
import os
import stat
import subprocess
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
SUPERVISOR_PATH = SCRIPTS_DIR / "fresh_supervisor.py"
ENGINE_PATH = SCRIPTS_DIR / "fresh_engine.py"

sys.path.insert(0, str(SCRIPTS_DIR))
import fresh_supervisor  # noqa: E402
import shell_setup  # noqa: E402


MOCK_CLI_SOURCE = textwrap.dedent(
    """\
    #!/usr/bin/env python3
    import json
    import os
    import signal
    import subprocess
    import sys
    import time
    from pathlib import Path

    cwd = Path.cwd().resolve()
    args = sys.argv[1:]
    engine = os.environ["TEST_ENGINE_PATH"]
    invocations_log = Path(os.environ["TEST_INVOCATIONS_LOG"])
    cli_kind = os.environ.get("FRESH_CLI_KIND", "")

    entry = {
        "args": args,
        "fresh_round": os.environ.get("FRESH_ROUND"),
        "has_supervisor_pid": "FRESH_SUPERVISOR_PID" in os.environ,
        "cli_kind": cli_kind,
    }
    existing = json.loads(invocations_log.read_text()) if invocations_log.exists() else []
    existing.append(entry)
    invocations_log.write_text(json.dumps(existing, indent=2))

    prompt = ""
    if cli_kind == "copilot":
        for idx, tok in enumerate(args):
            if tok in ("-i", "--interactive", "-p", "--prompt") and idx + 1 < len(args):
                prompt = args[idx + 1]
                break
    if not prompt and args and not args[-1].startswith("-"):
        prompt = args[-1]

    round_num = len(existing)
    session_id = f"mock-session-{round_num}"
    hook_env = os.environ.copy()
    if os.environ.get("TEST_DAEMON_STRIP_ENV") == "1":
        hook_env.pop("FRESH_SUPERVISOR_PID", None)
        hook_env.pop("FRESH_RELAY_FILE", None)
        hook_env.pop("FRESH_ROUND", None)
        hook_env.pop("FRESH_CLI_KIND", None)

    subprocess.run(
        [sys.executable, "-B", engine, "hook", "user-prompt-submit"],
        input=json.dumps({"session_id": session_id, "cwd": str(cwd), "prompt": prompt}),
        text=True,
        env=hook_env,
        check=True,
    )

    if round_num == 1:
        (cwd / "solution.py").write_text("def compute(x):\\n    return x * 2  # Round 1 attempt\\n", encoding="utf-8")
        (cwd / "draft.md").write_text(
            "<!-- FRESH_CONTEXT_ARTIFACT: v1 -->\\n"
            "# Draft\\n\\n## Analysis\\nImplemented initial `compute(x)` multiplying by 2, "
            "but rejected handling `None` without testing.\\n"
            "## Plan\\nVerify basic integer path.\\n",
            encoding="utf-8",
        )
        (cwd / "log.md").write_text(
            "<!-- FRESH_CONTEXT_ARTIFACT: v1 -->\\n"
            "# Log\\n\\n## Actions\\n1. Created `solution.py`.\\n"
            "2. Tested `compute(3) == 6`.\\n"
            "3. Skipped `None` check assuming caller validates.\\n\\n"
            "<!-- FRESH_STATUS: DONE -->\\n",
            encoding="utf-8",
        )
        subprocess.run(
            [sys.executable, "-B", engine, "hook", "stop"],
            input=json.dumps({"session_id": session_id, "cwd": str(cwd)}),
            text=True,
            env=hook_env,
            check=True,
        )
        if os.environ.get("TEST_INTERACTIVE_HOLD") == "1":
            signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
            deadline = time.monotonic() + 8.0
            while time.monotonic() < deadline:
                time.sleep(0.05)
            sys.exit(2)
        sys.exit(0)

    elif round_num == 2:
        assert (cwd / "task.md").exists(), "task.md missing in Round 2"
        assert (cwd / "draft.md").exists(), "draft.md missing in Round 2"
        assert (cwd / "log.md").exists(), "log.md missing in Round 2"
        (cwd / "solution.py").write_text(
            "def compute(x):\\n    return 0 if x is None else x * 2\\n",
            encoding="utf-8",
        )
        with (cwd / "log.md").open("a", encoding="utf-8") as fh:
            fh.write(
                "\\n## Verification\\n"
                "Round 1 prematurely dismissed `None` input; added guard and verified.\\n\\n"
                "<!-- FRESH_STATUS: DONE -->\\n"
            )
        subprocess.run(
            [sys.executable, "-B", engine, "hook", "stop"],
            input=json.dumps({"session_id": session_id, "cwd": str(cwd)}),
            text=True,
            env=hook_env,
            check=True,
        )
        sys.exit(0)

    sys.exit(99)
    """
)


class SupervisorAndShellSetupTest(unittest.TestCase):
    def _make_mock_cli(self, dir_path: Path, name: str) -> Path:
        cli_path = dir_path / name
        cli_path.write_text(MOCK_CLI_SOURCE, encoding="utf-8")
        cli_path.chmod(cli_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        return cli_path

    def test_shell_setup_check_upgrade_and_uninstall(self) -> None:
        with tempfile.TemporaryDirectory(prefix="fresh-shell-test-") as tmp:
            root = Path(tmp).resolve()
            rc_file = root / ".zshrc"
            rc_file.write_text("export PATH=\"/usr/local/bin:$PATH\"\n", encoding="utf-8")
            fresh_home = root / ".fresh-context"

            env = os.environ.copy()
            env.pop("FRESH_SUPERVISOR_PID", None)
            env.pop("FRESH_ROUND", None)
            env["FRESH_HOME"] = str(fresh_home)
            env["FRESH_RC_FILE"] = str(rc_file)

            st1 = json.loads(
                subprocess.run(
                    [sys.executable, "-B", str(SUPERVISOR_PATH), "check-env"],
                    env=env,
                    text=True,
                    stdout=subprocess.PIPE,
                    check=True,
                ).stdout
            )
            self.assertEqual(st1["status"], "needs_install")

            setup_res = json.loads(
                subprocess.run(
                    [sys.executable, "-B", str(SUPERVISOR_PATH), "setup-shell"],
                    env=env,
                    text=True,
                    stdout=subprocess.PIPE,
                    check=True,
                ).stdout
            )
            self.assertTrue(setup_res["ok"])
            self.assertTrue((fresh_home / "scripts" / "fresh_supervisor.py").is_file())
            self.assertFalse((fresh_home / ".claude-plugin").exists())
            rc_text = rc_file.read_text(encoding="utf-8")
            for cli in ("claude", "copilot", "codex"):
                self.assertIn(f"{cli}() {{", rc_text)

            st2 = json.loads(
                subprocess.run(
                    [sys.executable, "-B", str(SUPERVISOR_PATH), "check-env"],
                    env=env,
                    text=True,
                    stdout=subprocess.PIPE,
                    check=True,
                ).stdout
            )
            self.assertEqual(st2["status"], "needs_reload")

            # Native CLI plugin uninstall via installed supervisor auto-cleans rc_file and fresh_home
            noop_cli = root / "noop-copilot"
            noop_cli.write_text("#!/usr/bin/env python3\nimport sys\nsys.exit(0)\n", encoding="utf-8")
            noop_cli.chmod(noop_cli.stat().st_mode | stat.S_IXUSR)
            env["CLAUDE_CONFIG_DIR"] = str(root / ".empty-claude")
            env["COPILOT_HOME"] = str(root / ".empty-copilot")
            env["CODEX_HOME"] = str(root / ".empty-codex")

            un_cli = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(fresh_home / "scripts" / "fresh_supervisor.py"),
                    "copilot",
                    "--fresh-bin",
                    str(noop_cli),
                    "plugin",
                    "uninstall",
                    "fresh",
                ],
                env=env,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=True,
            )
            self.assertIn("removed shell wrappers", un_cli.stderr)
            self.assertFalse(fresh_home.exists())
            self.assertNotIn(shell_setup.RC_BLOCK_START, rc_file.read_text(encoding="utf-8"))
            self.assertIn('export PATH="/usr/local/bin:$PATH"', rc_file.read_text(encoding="utf-8"))

    def test_command_builders_and_passthrough_rules(self) -> None:
        # Passthrough subcommands vs session-running commands
        self.assertTrue(fresh_supervisor.is_passthrough_invocation(["plugin", "add", "fresh@fresh-context"]))
        self.assertTrue(fresh_supervisor.is_passthrough_invocation(["-c", 'a="b"', "plugin", "list"]))
        self.assertTrue(fresh_supervisor.is_passthrough_invocation(["--model", "o3", "-V"]))
        self.assertFalse(fresh_supervisor.is_passthrough_invocation(["-p", "explain --version output"]))
        self.assertFalse(fresh_supervisor.is_passthrough_invocation(["exec", "--json", "$fresh fix bug"]))
        self.assertFalse(fresh_supervisor.is_passthrough_invocation(["resume", "--last"]))

        self.assertTrue(fresh_supervisor.is_fresh_plugin_uninstall(["plugin", "uninstall", "fresh"]))
        self.assertTrue(fresh_supervisor.is_fresh_plugin_uninstall(["plugins", "remove", "-s", "user", "fresh@fresh-context"]))
        self.assertTrue(fresh_supervisor.is_fresh_plugin_uninstall(["plugin", "remove", "fresh", "-m", "fresh-context"]))
        self.assertFalse(fresh_supervisor.is_fresh_plugin_uninstall(["plugin", "uninstall", "other-plugin"]))

        # Codex strips session and directory selectors while retaining permission options.
        r1_codex = fresh_supervisor.build_round1_cmd("codex", "/usr/bin/codex", ["-m", "o3"], True, "Fix bug")
        self.assertEqual(r1_codex, ["/usr/bin/codex", "-m", "o3", "$fresh Fix bug"])

        r2_codex_resume = fresh_supervisor.build_round2_cmd(
            "codex",
            "/usr/bin/codex",
            ["-m", "o3", "-C", "subdir", "-s", "workspace-write", "-a", "on-request", "--worktree", "resume", "--last", "old prompt"],
            True,
            "Fix bug",
        )
        self.assertEqual(
            r2_codex_resume,
            ["/usr/bin/codex", "-m", "o3", "-s", "workspace-write", "-a", "on-request", "Fix bug"],
        )

        r2_codex_exec = fresh_supervisor.build_round2_cmd(
            "codex",
            "/usr/bin/codex",
            ["-c", 'model="o3"', "e", "--json", "-p", "prod", "$fresh Fix bug"],
            None,
            "Fix bug",
        )
        self.assertEqual(
            r2_codex_exec,
            ["/usr/bin/codex", "-c", 'model="o3"', "exec", "--json", "-p", "prod", "Fix bug"],
        )

        # Claude and Copilot retain the explicitly selected permission policy.
        r2_claude = fresh_supervisor.build_round2_cmd(
            "claude",
            "/usr/bin/claude",
            ["--model", "sonnet", "--permission-mode", "default", "/fresh Fix bug"],
            False,
            "Fix bug",
        )
        self.assertNotIn("--dangerously-skip-permissions", r2_claude)
        self.assertEqual(r2_claude[r2_claude.index("--permission-mode") + 1], "default")
        self.assertEqual(r2_claude[-1], "Fix bug")

        r2_copilot = fresh_supervisor.build_round2_cmd(
            "copilot",
            "/usr/bin/copilot",
            ["--assisted-approval", "-i", "/fresh Fix bug"],
            False,
            "Fix bug",
        )
        self.assertNotIn("--allow-all", r2_copilot)
        self.assertIn("--assisted-approval", r2_copilot)
        self.assertNotIn("--name", r2_copilot)
        self.assertEqual(r2_copilot[-2:], ["-i", "Fix bug"])

    def test_claude_copilot_and_codex_process_relay(self) -> None:
        for cli_kind, extra_args in (
            ("claude", ["--model", "sonnet", "--permission-mode", "default"]),
            ("copilot", ["--assisted-approval", "--deny-tool=shell(git push)"]),
            ("codex", ["-m", "o3", "--no-alt-screen", "-s", "workspace-write", "-a", "on-request"]),
        ):
            with self.subTest(cli_kind=cli_kind):
                with tempfile.TemporaryDirectory(prefix=f"fresh-sup-{cli_kind}-") as tmp:
                    cwd = Path(tmp).resolve()
                    subprocess.run(["git", "init", "-q"], cwd=str(cwd), check=True)
                    mock_cli = self._make_mock_cli(cwd, f"mock-{cli_kind}")
                    inv_log = cwd / ".invocations.json"

                    env = os.environ.copy()
                    env["FRESH_HOME"] = str(cwd / ".isolated-fresh-home")
                    env["TEST_ENGINE_PATH"] = str(ENGINE_PATH)
                    env["TEST_INVOCATIONS_LOG"] = str(inv_log)
                    env["TEST_INTERACTIVE_HOLD"] = "1"
                    if cli_kind == "codex":
                        env["TEST_DAEMON_STRIP_ENV"] = "1"

                    task_desc = f"Implement compute(x) safely for {cli_kind}"
                    res = subprocess.run(
                        [
                            sys.executable,
                            "-B",
                            str(SUPERVISOR_PATH),
                            cli_kind,
                            "--fresh-bin",
                            str(mock_cli),
                            *extra_args,
                            "--task",
                            task_desc,
                        ],
                        cwd=str(cwd),
                        env=env,
                        text=True,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        timeout=20,
                        check=False,
                    )
                    self.assertEqual(res.returncode, 0, f"cli={cli_kind}\nstdout={res.stdout}\nstderr={res.stderr}")

                    invocations = json.loads(inv_log.read_text(encoding="utf-8"))
                    self.assertEqual(len(invocations), 2, f"{cli_kind}: expected exactly 2 rounds")

                    r1, r2 = invocations[0], invocations[1]
                    self.assertEqual(r1["fresh_round"], "1")
                    self.assertTrue(r1["has_supervisor_pid"])
                    self.assertEqual(r2["fresh_round"], "2")
                    self.assertFalse(r2["has_supervisor_pid"])

                    # The wrapper may prepend its own plugin location before the original options.
                    offset = 2 if r1["args"][:1] == ["--plugin-dir"] else 0
                    self.assertEqual(r2["args"][:offset], r1["args"][:offset])
                    self.assertEqual(r2["args"][offset:offset + len(extra_args)], extra_args)
                    if cli_kind == "codex":
                        self.assertNotIn("--plugin-dir", r1["args"])
                        self.assertNotIn("--session-id", r2["args"])
                        self.assertNotIn("--dangerously-bypass-approvals-and-sandbox", r2["args"])
                        self.assertTrue(r1["args"][-1].startswith("$fresh "))
                        self.assertTrue(r2["args"][-1].startswith(task_desc))
                        self.assertIn("Complete the task in `./task.md`.", r2["args"][-1])
                    elif cli_kind == "claude":
                        self.assertNotIn("--dangerously-skip-permissions", r2["args"])
                        self.assertIn("--session-id", r2["args"])
                        self.assertTrue(r2["args"][-1].startswith(task_desc))
                        self.assertIn("Complete the task in `./task.md`.", r2["args"][-1])
                    else:
                        self.assertNotIn("--allow-all", r2["args"])
                        self.assertNotIn("--name", r2["args"])
                        self.assertIn("--session-id", r2["args"])
                        i_idx = r2["args"].index("-i")
                        self.assertTrue(r2["args"][i_idx + 1].startswith(task_desc))
                        self.assertIn("Complete the task in `./task.md`.", r2["args"][i_idx + 1])

                    self.assertIn("x is None", (cwd / "solution.py").read_text(encoding="utf-8"))
                    self.assertFalse((cwd / "task.md").exists())
                    self.assertFalse((cwd / "draft.md").exists())
                    self.assertFalse((cwd / "log.md").exists())
                    archives = [p for p in (cwd / ".fresh-archive").iterdir() if p.is_dir() and p.name != ".runtime"]
                    self.assertEqual(len(archives), 1)
                    self.assertIn("Round 1 prematurely dismissed", (archives[0] / "log.md").read_text(encoding="utf-8"))

    def test_noninteractive_fast_exit_absorbs_delayed_sigusr1_cleanly(self) -> None:
        with tempfile.TemporaryDirectory(prefix="fresh-sup-fast-") as tmp:
            cwd = Path(tmp).resolve()
            subprocess.run(["git", "init", "-q"], cwd=str(cwd), check=True)
            mock_codex = self._make_mock_cli(cwd, "mock-codex-exec")
            inv_log = cwd / ".invocations.json"

            env = os.environ.copy()
            env["TEST_ENGINE_PATH"] = str(ENGINE_PATH)
            env["TEST_INVOCATIONS_LOG"] = str(inv_log)
            env["TEST_INTERACTIVE_HOLD"] = "0"

            res = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(SUPERVISOR_PATH),
                    "codex",
                    "--fresh-bin",
                    str(mock_codex),
                    "exec",
                    "--json",
                    "--task",
                    "Fast non-interactive codex exec run",
                ],
                cwd=str(cwd),
                env=env,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=20,
                check=False,
            )
            self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}")
            invocations = json.loads(inv_log.read_text(encoding="utf-8"))
            self.assertEqual(len(invocations), 2)
            self.assertEqual(invocations[1]["args"][:2], ["exec", "--json"])

    def test_wrapper_loader_descendant_process_terminated_cleanly(self) -> None:
        """Simulates `@github/copilot/npm-loader.js` (parent exits on SIGTERM without forwarding to child)."""
        with tempfile.TemporaryDirectory(prefix="fresh-sup-loader-") as tmp:
            cwd = Path(tmp).resolve()
            child_script = cwd / "inner_native_cli.py"
            child_script.write_text(
                "import os, pathlib, signal, sys, time\n"
                "pathlib.Path(sys.argv[1]).write_text(str(os.getpid()))\n"
                "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))\n"
                "time.sleep(30)\n",
                encoding="utf-8",
            )
            loader_script = cwd / "npm_loader.py"
            loader_script.write_text(
                "import subprocess, sys\n"
                "subprocess.run([sys.executable, '-B', sys.argv[1], sys.argv[2]])\n",
                encoding="utf-8",
            )
            pid_file = cwd / "inner.pid"
            proc = subprocess.Popen([sys.executable, "-B", str(loader_script), str(child_script), str(pid_file)])
            deadline = time.monotonic() + 3.0
            while not pid_file.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertTrue(pid_file.exists(), "Inner child did not start")
            inner_pid = int(pid_file.read_text(encoding="utf-8").strip())

            fresh_supervisor.terminate_child_gracefully(proc, timeout_sec=2.0)
            self.assertIsNotNone(proc.poll())
            with self.assertRaises(ProcessLookupError):
                os.kill(inner_pid, 0)


if __name__ == "__main__":
    unittest.main()
