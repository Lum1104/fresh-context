from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


class ShellPathsTest(unittest.TestCase):
    def setUp(self) -> None:
        scratch = REPO_ROOT / ".fresh-archive" / "tests"
        scratch.mkdir(parents=True, exist_ok=True)
        self.directory = tempfile.TemporaryDirectory(prefix="shell-paths-", dir=scratch)
        self.addCleanup(self.directory.cleanup)
        self.cwd = Path(self.directory.name).resolve()

    def detect(self, overrides: dict[str, str], explicit: str | None = None) -> Path:
        environment = {key: value for key, value in os.environ.items() if key not in {"SHELL", "ZDOTDIR", "FRESH_RC_FILE"}}
        environment.update(overrides)
        environment["PYTHONPATH"] = str(REPO_ROOT / "scripts")
        result = subprocess.run(
            [sys.executable, "-B", "-c", "import json, sys; from shell_setup import detect_rc_file; print(detect_rc_file(json.loads(sys.argv[1])))", json.dumps(explicit)],
            cwd=self.cwd, env=environment, capture_output=True, text=True, check=True,
        )
        return Path(result.stdout.strip())

    def test_zsh_uses_zdotdir_with_spaces(self) -> None:
        configuration = self.cwd / "shell configuration"
        self.assertEqual(self.detect({"SHELL": "/bin/zsh", "ZDOTDIR": str(configuration)}), configuration / ".zshrc")

    def test_explicit_and_environment_overrides_take_precedence(self) -> None:
        overrides = {"SHELL": "/bin/zsh", "ZDOTDIR": str(self.cwd / "zsh"), "FRESH_RC_FILE": str(self.cwd / "custom.rc")}
        self.assertEqual(self.detect(overrides), self.cwd / "custom.rc")
        self.assertEqual(self.detect(overrides, str(self.cwd / "explicit.rc")), self.cwd / "explicit.rc")

    def test_default_zsh_configuration_uses_home(self) -> None:
        self.assertEqual(self.detect({"SHELL": "/bin/zsh"}), Path.home() / ".zshrc")

    def test_zdotdir_does_not_change_bash_configuration(self) -> None:
        default = self.detect({"SHELL": "/bin/bash"})
        self.assertEqual(self.detect({"SHELL": "/bin/bash", "ZDOTDIR": str(self.cwd / "zsh")}), default)


if __name__ == "__main__":
    unittest.main()
