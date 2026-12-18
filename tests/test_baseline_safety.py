from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import fresh_engine


class BaselineSafetyTest(unittest.TestCase):
    def setUp(self) -> None:
        scratch = REPO_ROOT / ".fresh-archive" / "tests"
        scratch.mkdir(parents=True, exist_ok=True)
        self.directory = tempfile.TemporaryDirectory(prefix="baseline-", dir=scratch)
        self.addCleanup(self.directory.cleanup)
        self.cwd = Path(self.directory.name).resolve()
        self.git("init", "-q")
        self.git("config", "user.name", "Fresh Context Tests")
        self.git("config", "user.email", "tests@example.com")

    def git(self, *args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=self.cwd, check=True, text=True, capture_output=True,
            env={**os.environ, "GIT_CONFIG_NOSYSTEM": "1"},
        ).stdout

    def test_unborn_baseline_preserves_staged_and_unstaged_contents(self) -> None:
        document = self.cwd / "existing.txt"
        document.write_text("staged content\n", encoding="utf-8")
        self.git("add", "existing.txt")
        document.write_text("user working content\n", encoding="utf-8")
        before_status = self.git("status", "--porcelain", "--", "existing.txt")
        fresh_engine.init_round1(self.cwd, "Review the document")
        self.assertEqual(self.git("show", ":existing.txt"), "staged content\n")
        self.assertEqual(document.read_text(), "user working content\n")
        self.assertEqual(self.git("status", "--porcelain", "--", "existing.txt"), before_status)
        document.write_text("task revision\n", encoding="utf-8")
        (self.cwd / "new.txt").write_text("task addition\n", encoding="utf-8")
        self.git("add", "existing.txt", "new.txt")
        self.assertIn("task revision", fresh_engine.diff_against_baseline(self.cwd))
        fresh_engine.restore_to_baseline(self.cwd)
        self.assertEqual(document.read_text(), "user working content\n")
        self.assertEqual(self.git("show", ":existing.txt"), "staged content\n")
        self.assertEqual(self.git("status", "--porcelain", "--", "existing.txt"), before_status)
        self.assertFalse((self.cwd / "new.txt").exists())

    def test_empty_repository_baseline_removes_only_task_additions(self) -> None:
        original = self.cwd / "notes.txt"
        original.write_text("user notes\n", encoding="utf-8")
        fresh_engine.init_round1(self.cwd, "Review notes")
        (self.cwd / "added.txt").write_text("new document\n", encoding="utf-8")
        self.git("add", "added.txt")
        fresh_engine.restore_to_baseline(self.cwd)
        self.assertEqual(original.read_text(), "user notes\n")
        self.assertFalse((self.cwd / "added.txt").exists())
        self.assertEqual(self.git("ls-files"), "")

    def test_committed_repository_restores_index_and_worktree_independently(self) -> None:
        document = self.cwd / "existing.txt"
        document.write_text("committed\n", encoding="utf-8")
        self.git("add", "existing.txt")
        self.git("commit", "-qm", "Initial document")
        document.write_text("staged\n", encoding="utf-8")
        self.git("add", "existing.txt")
        document.write_text("unstaged\n", encoding="utf-8")
        fresh_engine.init_round1(self.cwd, "Review document")
        self.git("mv", "existing.txt", "renamed.txt")
        fresh_engine.restore_to_baseline(self.cwd)
        self.assertEqual(document.read_text(), "unstaged\n")
        self.assertEqual(self.git("show", ":existing.txt"), "staged\n")
        self.assertFalse((self.cwd / "renamed.txt").exists())

    def test_missing_baseline_ref_fails_before_changing_files(self) -> None:
        document = self.cwd / "existing.txt"
        document.write_text("user document\n", encoding="utf-8")
        self.git("add", "existing.txt")
        fresh_engine.save_state(self.cwd, {"git_baseline": {"is_git_repo": True, "repo_root": str(self.cwd)}})
        with self.assertRaisesRegex(RuntimeError, "snapshot is missing"):
            fresh_engine.restore_to_baseline(self.cwd)
        self.assertEqual(document.read_text(), "user document\n")
        self.assertEqual(self.git("show", ":existing.txt"), "user document\n")


if __name__ == "__main__":
    unittest.main()
