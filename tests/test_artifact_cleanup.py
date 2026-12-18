from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import fresh_engine


class ArtifactCleanupTest(unittest.TestCase):
    def setUp(self) -> None:
        scratch = REPO_ROOT / ".fresh-archive" / "tests"
        scratch.mkdir(parents=True, exist_ok=True)
        self.directory = tempfile.TemporaryDirectory(prefix="cleanup-", dir=scratch)
        self.addCleanup(self.directory.cleanup)
        self.cwd = Path(self.directory.name).resolve()
        subprocess.run(["git", "init", "-q", str(self.cwd)], check=True)

    def test_clean_hook_followed_by_skill_preserves_original_files(self) -> None:
        originals = {name: f"User document: {name}\n" for name in fresh_engine.ARTIFACT_FILES}
        for name, content in originals.items():
            (self.cwd / name).write_text(content, encoding="utf-8")
        fresh_engine.init_round1(self.cwd, "Review documents")
        fresh_engine.handle_hook_user_prompt_submit({"cwd": str(self.cwd), "prompt": "/fresh:clean"})
        archive = fresh_engine.load_state(self.cwd)["last_archive_dir"]
        self.assertEqual(fresh_engine.main(["clean", "--cwd", str(self.cwd)]), 0)
        self.assertEqual(fresh_engine.load_state(self.cwd)["last_archive_dir"], archive)
        for name, content in originals.items():
            self.assertEqual((self.cwd / name).read_text(), content)

    def test_inactive_workspace_preserves_unmanaged_documents(self) -> None:
        for name in fresh_engine.ARTIFACT_FILES:
            (self.cwd / name).write_text("Original user document\n", encoding="utf-8")
        self.assertIsNone(fresh_engine.clean_workspace(self.cwd))
        for name in fresh_engine.ARTIFACT_FILES:
            self.assertEqual((self.cwd / name).read_text(), "Original user document\n")

    def test_interrupted_artifacts_are_archived_without_unmanaged_documents(self) -> None:
        (self.cwd / "task.md").write_text("Project roadmap\n", encoding="utf-8")
        managed = fresh_engine.ARTIFACT_HEADER + "\nExecution records\n"
        (self.cwd / "log.md").write_text(managed, encoding="utf-8")
        archive = fresh_engine.clean_workspace(self.cwd)
        self.assertIsNotNone(archive)
        self.assertEqual((archive / "log.md").read_text(), managed)
        self.assertEqual((self.cwd / "task.md").read_text(), "Project roadmap\n")
        self.assertIsNone(fresh_engine.clean_workspace(self.cwd))

    def test_conflicting_document_keeps_backup_reference_until_restorable(self) -> None:
        task = self.cwd / "task.md"
        task.write_text("Original user roadmap\n", encoding="utf-8")
        fresh_engine.init_round1(self.cwd, "Review documents")
        task.write_text("New user document\n", encoding="utf-8")
        fresh_engine.clean_workspace(self.cwd)
        self.assertEqual(task.read_text(), "New user document\n")
        backup = fresh_engine.load_state(self.cwd)["backed_up_user_files"]["task.md"]
        self.assertEqual(Path(backup).read_text(), "Original user roadmap\n")
        self.assertIsNone(fresh_engine.clean_workspace(self.cwd))
        task.unlink()
        fresh_engine.clean_workspace(self.cwd)
        self.assertEqual(task.read_text(), "Original user roadmap\n")
        self.assertEqual(fresh_engine.load_state(self.cwd)["backed_up_user_files"], {})


if __name__ == "__main__":
    unittest.main()
