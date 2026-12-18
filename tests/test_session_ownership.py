from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
ENGINE = REPO_ROOT / "scripts" / "fresh_engine.py"
sys.path.insert(0, str(ENGINE.parent))

import fresh_engine


class SessionOwnershipTest(unittest.TestCase):
    def setUp(self) -> None:
        scratch = REPO_ROOT / ".fresh-archive" / "tests"
        scratch.mkdir(parents=True, exist_ok=True)
        self.directory = tempfile.TemporaryDirectory(prefix="sessions-", dir=scratch)
        self.addCleanup(self.directory.cleanup)
        self.cwd = Path(self.directory.name).resolve()
        subprocess.run(["git", "init", "-q", str(self.cwd)], check=True)
        fresh_engine.init_round1(self.cwd, "Inspect documents", session_id="owner")

    def hook(self, event: str, session_id: str, prompt: str = "") -> str:
        environment = {key: value for key, value in os.environ.items() if not key.startswith("FRESH_")}
        environment["FRESH_HOME"] = str(self.cwd / ".fresh-archive" / "supervisor")
        result = subprocess.run(
            [sys.executable, "-B", str(ENGINE), "hook", event],
            input=json.dumps({"cwd": str(self.cwd), "session_id": session_id, "prompt": prompt}),
            text=True, capture_output=True, check=True, env=environment,
        )
        return result.stdout

    def complete_round1(self) -> str:
        detail = "Lifecycle test document containing enough content to pass the artifact completeness check.\n"
        for name in ("draft.md", "log.md"):
            (self.cwd / name).write_text(fresh_engine.ARTIFACT_HEADER + "\n" + detail, encoding="utf-8")
        fresh_engine.set_log_status(self.cwd, "DONE")
        self.hook("stop", "owner")
        state = fresh_engine.load_state(self.cwd)
        self.assertEqual(state["round"], 2)
        return Path(state["round2_prompt_file"]).read_text(encoding="utf-8")

    def test_other_session_stop_does_not_change_owner_state(self) -> None:
        before = fresh_engine.load_state(self.cwd)
        self.assertEqual(self.hook("stop", "other"), "")
        self.assertEqual(fresh_engine.load_state(self.cwd), before)
        self.assertEqual(json.loads(self.hook("stop", "owner"))["decision"], "block")

    def test_other_session_prompt_does_not_change_owner_state(self) -> None:
        before = fresh_engine.load_state(self.cwd)
        self.assertEqual(self.hook("user-prompt-submit", "other", "Explain this project"), "")
        self.assertEqual(fresh_engine.load_state(self.cwd), before)

    def test_new_task_cannot_replace_another_sessions_active_task(self) -> None:
        before = fresh_engine.load_state(self.cwd)
        with self.assertRaisesRegex(RuntimeError, "another session"):
            fresh_engine.init_round1(self.cwd, "Different task", session_id="other", force=True)
        self.assertEqual(fresh_engine.load_state(self.cwd), before)
        self.assertIn("Inspect documents", (self.cwd / "task.md").read_text())

    def test_round2_binds_handoff_and_ignores_unrelated_sessions(self) -> None:
        prompt = self.complete_round1()
        before = fresh_engine.load_state(self.cwd)
        self.assertEqual(self.hook("stop", "other"), "")
        self.assertEqual(self.hook("user-prompt-submit", "other", "Continue my separate task"), "")
        self.assertEqual(fresh_engine.load_state(self.cwd), before)
        self.assertEqual(self.hook("user-prompt-submit", "reviewer", prompt), "")
        self.assertEqual(fresh_engine.load_state(self.cwd)["round2_session_id"], "reviewer")
        fresh_engine.set_log_status(self.cwd, "DONE")
        self.assertEqual(self.hook("stop", "owner"), "")
        self.assertEqual(self.hook("stop", "other"), "")
        self.assertTrue(fresh_engine.load_state(self.cwd)["active"])
        self.assertEqual(self.hook("stop", "reviewer"), "")
        self.assertFalse(fresh_engine.load_state(self.cwd)["active"])

    def test_stop_without_session_id_cannot_mutate_owned_task(self) -> None:
        before = fresh_engine.load_state(self.cwd)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            fresh_engine.handle_hook_stop({"cwd": str(self.cwd)})
        self.assertEqual(output.getvalue(), "")
        self.assertEqual(fresh_engine.load_state(self.cwd), before)


if __name__ == "__main__":
    unittest.main()
