from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import json
import os
import signal
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
ENGINE_PATH = REPO_ROOT / "scripts" / "fresh_engine.py"


def run_engine(
    args: list[str],
    cwd: Path,
    stdin_payload: dict | None = None,
    env_extra: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.pop("FRESH_SUPERVISOR_PID", None)
    env.pop("FRESH_RELAY_FILE", None)
    env.pop("FRESH_ROUND", None)
    if env_extra:
        env.update(env_extra)

    stdin_text = json.dumps(stdin_payload, ensure_ascii=False) if stdin_payload is not None else ""
    return subprocess.run(
        [sys.executable, "-B", str(ENGINE_PATH), *args],
        cwd=str(cwd),
        input=stdin_text,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        check=False,
    )


def init_git_repo(repo_dir: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=str(repo_dir), check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(repo_dir), check=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=str(repo_dir), check=True)


class FreshEngineTest(unittest.TestCase):
    def test_unsupervised_prompt_returns_strict_wire_json_for_claude_copilot_and_codex(self) -> None:
        with tempfile.TemporaryDirectory(prefix="fresh-test-unsupervised-") as tmp:
            root = Path(tmp).resolve()
            cwd = root / "work"
            cwd.mkdir()
            fake_rc = root / ".zshrc"
            fake_home = root / ".fresh-home"
            env_extra = {"FRESH_RC_FILE": str(fake_rc), "FRESH_HOME": str(fake_home)}

            # Codex linked skill mention [$fresh](...) with agent_id=null (NullableString in Codex)
            res = run_engine(
                ["hook", "user-prompt-submit"],
                cwd,
                stdin_payload={
                    "session_id": "codex-sess-1",
                    "cwd": str(cwd),
                    "agent_id": None,
                    "prompt": "[$fresh](/tmp/skills/fresh/SKILL.md) Fix race condition in pool.py",
                },
                env_extra=env_extra,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertFalse((cwd / "task.md").exists(), "Unsupervised hook must not scaffold files")

            out = json.loads(res.stdout)
            # Codex #[serde(deny_unknown_fields)] requires NO top-level additionalContext
            self.assertEqual(set(out.keys()), {"hookSpecificOutput"})
            self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "UserPromptSubmit")
            self.assertIn("setup-shell", out["hookSpecificOutput"]["additionalContext"])
            self.assertIn("$fresh", out["hookSpecificOutput"]["additionalContext"])

    def test_supervised_two_round_lifecycle_and_user_file_backup(self) -> None:
        with tempfile.TemporaryDirectory(prefix="fresh-test-lifecycle-") as tmp:
            cwd = Path(tmp).resolve()
            init_git_repo(cwd)

            original_user_task = "# Project Roadmap\n\nDo not lose this user file!\n"
            (cwd / "task.md").write_text(original_user_task, encoding="utf-8")
            (cwd / "main.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
            subprocess.run(["git", "add", "main.py"], cwd=str(cwd), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "initial"], cwd=str(cwd), check=True)

            dummy_sup = subprocess.Popen(
                [sys.executable, "-B", "-c", "import signal, sys, time; signal.signal(signal.SIGUSR1, lambda *_: sys.exit(0)); time.sleep(5)"]
            )
            try:
                sup_env = {"FRESH_SUPERVISOR_PID": str(dummy_sup.pid), "FRESH_ROUND": "1"}

                # 1. Activate via Codex $fresh prompt in UserPromptSubmit hook
                res = run_engine(
                    ["hook", "user-prompt-submit"],
                    cwd,
                    stdin_payload={
                        "session_id": "sess-r1",
                        "cwd": str(cwd),
                        "agent_id": None,
                        "prompt": "$fresh Fix add() bug in main.py and add tests",
                    },
                    env_extra=sup_env,
                )
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertTrue((cwd / "task.md").exists())
                self.assertTrue((cwd / "draft.md").exists())
                self.assertTrue((cwd / "log.md").exists())
                self.assertIn("Fix add() bug in main.py", (cwd / "task.md").read_text(encoding="utf-8"))

                exclude_txt = (cwd / ".git" / "info" / "exclude").read_text(encoding="utf-8")
                self.assertIn("/.fresh-archive/", exclude_txt)

                # 2. Subagent Stop events must be ignored
                sub_res = run_engine(
                    ["hook", "stop"],
                    cwd,
                    stdin_payload={"session_id": "sess-r1", "cwd": str(cwd), "agent_id": "sub-123"},
                    env_extra=sup_env,
                )
                self.assertEqual(sub_res.returncode, 0)
                self.assertEqual(sub_res.stdout.strip(), "")

                # 3. WAITING_FOR_USER passes through without blocking or resetting
                run_engine(["set-status", "WAITING_FOR_USER", "--cwd", str(cwd)], cwd)
                wait_res = run_engine(
                    ["hook", "stop"],
                    cwd,
                    stdin_payload={"session_id": "sess-r1", "cwd": str(cwd)},
                    env_extra=sup_env,
                )
                self.assertEqual(wait_res.returncode, 0)
                self.assertEqual(wait_res.stdout.strip(), "")
                status_after_wait = json.loads(run_engine(["status", "--cwd", str(cwd)], cwd).stdout)
                self.assertEqual(status_after_wait["state"]["round"], 1)
                self.assertEqual(status_after_wait["log_status"], "IN_PROGRESS")

                # 4. Premature Stop with untouched scaffold is blocked by gatekeeper
                block_res = run_engine(
                    ["hook", "stop"],
                    cwd,
                    stdin_payload={"session_id": "sess-r1", "cwd": str(cwd)},
                    env_extra=sup_env,
                )
                self.assertEqual(block_res.returncode, 0)
                block_json = json.loads(block_res.stdout)
                self.assertEqual(set(block_json.keys()), {"decision", "reason"})
                self.assertEqual(block_json["decision"], "block")
                self.assertIn("draft.md", block_json["reason"])

                # 5. Populate substantive Round 1 draft.md and log.md + DONE
                (cwd / "draft.md").write_text(
                    "<!-- FRESH_CONTEXT_ARTIFACT: v1 -->\n"
                    "# Draft\n\n## Analysis\n`add` subtracts instead of adding.\n"
                    "## Hypothesis\nH1: operator typo `-` vs `+` in `main.py`.\n"
                    "## Plan\nFix operator in `main.py` and verify.\n",
                    encoding="utf-8",
                )
                (cwd / "log.md").write_text(
                    "<!-- FRESH_CONTEXT_ARTIFACT: v1 -->\n"
                    "# Log\n\n## Actions\n1. Inspected `main.py` line 2.\n"
                    "2. Updated `return a - b` -> `return a + b`.\n"
                    "3. Verified `python3 -c 'import main; assert main.add(2, 3) == 5'` passed.\n\n"
                    "<!-- FRESH_STATUS: DONE -->\n",
                    encoding="utf-8",
                )

                r1_done_res = run_engine(
                    ["hook", "stop"],
                    cwd,
                    stdin_payload={"session_id": "sess-r1", "cwd": str(cwd)},
                    env_extra=sup_env,
                )
                self.assertEqual(r1_done_res.returncode, 0)
                self.assertEqual(r1_done_res.stdout.strip(), "")
                self.assertEqual(dummy_sup.wait(timeout=3), 0, "Dummy supervisor must receive SIGUSR1")
            finally:
                if dummy_sup.poll() is None:
                    dummy_sup.kill()
                    dummy_sup.wait()

            st_r2 = json.loads(run_engine(["status", "--cwd", str(cwd)], cwd).stdout)
            self.assertEqual(st_r2["state"]["round"], 2)
            # Round 1's DONE must be reset to IN_PROGRESS so Session 2 must sign off with its own DONE
            self.assertEqual(st_r2["log_status"], "IN_PROGRESS")
            prompt_file = Path(st_r2["state"]["round2_prompt_file"])
            prompt_txt = prompt_file.read_text(encoding="utf-8")
            self.assertTrue(prompt_txt.startswith("Fix add() bug in main.py and add tests"))
            self.assertIn("Complete the task in `./task.md`.", prompt_txt)
            self.assertNotIn("restore-baseline", prompt_txt)
            self.assertIn("diff-baseline", prompt_txt)
            self.assertIn("file-editing tools", prompt_txt)
            self.assertIn("WAITING_FOR_USER", prompt_txt)
            self.assertNotIn("Round 1", prompt_txt)
            self.assertNotIn("Round 2", prompt_txt)

            r2_submit = run_engine(
                ["hook", "user-prompt-submit"],
                cwd,
                stdin_payload={"session_id": "sess-r2", "cwd": str(cwd), "prompt": prompt_txt},
                env_extra={"FRESH_ROUND": "2"},
            )
            r2_submit.check_returncode()
            self.assertEqual(r2_submit.stdout.strip(), "")

            # 6. Round 2 Stop without DONE reminds once, then archives on DONE
            r2_remind = run_engine(
                ["hook", "stop"],
                cwd,
                stdin_payload={"session_id": "sess-r2", "cwd": str(cwd)},
                env_extra={"FRESH_ROUND": "2"},
            )
            self.assertEqual(json.loads(r2_remind.stdout)["decision"], "block")

            with (cwd / "log.md").open("a", encoding="utf-8") as fh:
                fh.write(
                    "\n## Verification\n"
                    "Independently verified parser fix and negative integer edge cases.\n\n"
                    "<!-- FRESH_STATUS: DONE -->\n"
                )

            r2_finish = run_engine(
                ["hook", "stop"],
                cwd,
                stdin_payload={"session_id": "sess-r2", "cwd": str(cwd)},
                env_extra={"FRESH_ROUND": "2"},
            )
            self.assertEqual(r2_finish.returncode, 0)
            self.assertEqual(r2_finish.stdout.strip(), "")

            self.assertFalse((cwd / "draft.md").exists())
            self.assertFalse((cwd / "log.md").exists())
            self.assertTrue((cwd / "task.md").exists())
            self.assertEqual((cwd / "task.md").read_text(encoding="utf-8"), original_user_task)

            final_st = json.loads(run_engine(["status", "--cwd", str(cwd)], cwd).stdout)["state"]
            self.assertFalse(final_st["active"])
            archive_dir = Path(final_st["last_archive_dir"])
            self.assertTrue((archive_dir / "task.md").exists())
            self.assertTrue((archive_dir / "draft.md").exists())
            self.assertTrue((archive_dir / "log.md").exists())
            self.assertTrue((archive_dir / "metadata.json").exists())

            after_done = run_engine(
                ["hook", "stop"],
                cwd,
                stdin_payload={"session_id": "sess-r2", "cwd": str(cwd)},
                env_extra={"FRESH_ROUND": "2"},
            )
            self.assertEqual(after_done.stdout.strip(), "")

    def test_dirty_git_baseline_diff_and_restore_from_subdirectory(self) -> None:
        with tempfile.TemporaryDirectory(prefix="fresh-test-git-") as tmp:
            repo_root = Path(tmp).resolve()
            init_git_repo(repo_root)
            sub_cwd = repo_root / "packages" / "service"
            sub_cwd.mkdir(parents=True)

            (sub_cwd / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
            (repo_root / "config.py").write_text("DEBUG = False\n", encoding="utf-8")
            (sub_cwd / "old_mod.py").write_text("X = 10\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=str(repo_root), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=str(repo_root), check=True)

            # Pre-existing dirty working tree BEFORE /fresh starts
            (repo_root / "config.py").write_text("DEBUG = True  # user uncommitted work\n", encoding="utf-8")
            (sub_cwd / "user_scratch.txt").write_text("keep me\n", encoding="utf-8")

            init_res = run_engine(["init", "--cwd", str(sub_cwd), "Refactor value logic"], sub_cwd)
            self.assertEqual(init_res.returncode, 0, init_res.stderr)

            # Simulate bad Round 1 edits across subdirectory and repo root
            (sub_cwd / "app.py").write_text("VALUE = 999  # wrong direction\n", encoding="utf-8")
            subprocess.run(["git", "mv", "old_mod.py", "new_mod.py"], cwd=str(sub_cwd), check=True)
            (sub_cwd / "round1_junk.tmp").write_text("discard me\n", encoding="utf-8")

            diff_out = run_engine(["diff-baseline", "--cwd", str(sub_cwd)], sub_cwd).stdout
            self.assertIn("app.py", diff_out)
            self.assertIn("round1_junk.tmp", diff_out)
            self.assertNotIn("user_scratch.txt", diff_out)
            self.assertNotIn("task.md", diff_out)

            restore_res = run_engine(["restore-baseline", "--cwd", str(sub_cwd), "--confirm"], sub_cwd)
            self.assertEqual(restore_res.returncode, 0, restore_res.stderr)

            self.assertEqual((sub_cwd / "app.py").read_text(encoding="utf-8"), "VALUE = 1\n")
            self.assertTrue((sub_cwd / "old_mod.py").exists())
            self.assertFalse((sub_cwd / "new_mod.py").exists())
            self.assertFalse((sub_cwd / "round1_junk.tmp").exists())
            self.assertEqual((repo_root / "config.py").read_text(encoding="utf-8"), "DEBUG = True  # user uncommitted work\n")
            self.assertEqual((sub_cwd / "user_scratch.txt").read_text(encoding="utf-8"), "keep me\n")
            self.assertTrue((sub_cwd / "task.md").exists())
            self.assertTrue((sub_cwd / "draft.md").exists())
            self.assertTrue((sub_cwd / "log.md").exists())

            # Test Codex $clean prompt via UserPromptSubmit hook
            clean_res = run_engine(
                ["hook", "user-prompt-submit"],
                sub_cwd,
                stdin_payload={"cwd": str(sub_cwd), "prompt": "[$clean](/tmp/skills/clean/SKILL.md)"},
            )
            self.assertEqual(clean_res.returncode, 0)
            self.assertFalse((sub_cwd / "task.md").exists())

    def test_gatekeeper_retry_cap_breaks_potential_loop(self) -> None:
        with tempfile.TemporaryDirectory(prefix="fresh-test-cap-") as tmp:
            cwd = Path(tmp).resolve()
            run_engine(["init", "--cwd", str(cwd), "Test retry cap"], cwd)

            r1 = json.loads(run_engine(["hook", "stop"], cwd, stdin_payload={"cwd": str(cwd)}).stdout)
            self.assertEqual(r1["decision"], "block")
            r2 = json.loads(run_engine(["hook", "stop"], cwd, stdin_payload={"cwd": str(cwd)}).stdout)
            self.assertEqual(r2["decision"], "block")
            r3 = run_engine(["hook", "stop"], cwd, stdin_payload={"cwd": str(cwd)})
            self.assertEqual(r3.stdout.strip(), "")

            st = json.loads(run_engine(["status", "--cwd", str(cwd)], cwd).stdout)["state"]
            self.assertEqual(st["round"], 2)


if __name__ == "__main__":
    unittest.main()
