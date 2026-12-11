#!/usr/bin/env python3
"""Shell wrapper installation and plugin discovery for Fresh Context."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import json
import os
import shlex
import shutil
import tempfile
from pathlib import Path
from typing import Any

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SUPERVISOR_SCRIPT = PLUGIN_ROOT / "scripts" / "fresh_supervisor.py"
ENGINE_SCRIPT = PLUGIN_ROOT / "scripts" / "fresh_engine.py"

SUPPORTED_CLIS = ("claude", "copilot", "codex")
RC_BLOCK_START = "# >>> fresh-context >>>"
RC_BLOCK_END = "# <<< fresh-context <<<"
BUNDLE_ITEMS = ("scripts",)


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def get_fresh_home() -> Path:
    custom = os.environ.get("FRESH_HOME")
    return Path(custom).expanduser().resolve() if custom else (Path.home() / ".fresh-context").resolve()


def supervisor_lease_dir() -> Path:
    if os.environ.get("FRESH_HOME"):
        return get_fresh_home() / ".leases"
    uid = os.getuid() if hasattr(os, "getuid") else 0
    return Path(tempfile.gettempdir()) / f"fresh-context-{uid}"


def find_live_supervisor(cwd: Path | None = None) -> dict[str, Any] | None:
    sup_pid = os.environ.get("FRESH_SUPERVISOR_PID", "")
    if sup_pid.isdigit() and pid_alive(int(sup_pid)):
        return {
            "pid": int(sup_pid),
            "relay_file": os.environ.get("FRESH_RELAY_FILE"),
            "cli_kind": os.environ.get("FRESH_CLI_KIND"),
        }
    if os.environ.get("FRESH_ROUND") == "2":
        return None
    lease_dir = supervisor_lease_dir()
    if not lease_dir.is_dir():
        return None
    target_cwd = cwd.resolve() if cwd else Path.cwd().resolve()
    best: dict[str, Any] | None = None
    for entry in lease_dir.glob("*.json"):
        try:
            data = json.loads(entry.read_text(encoding="utf-8"))
            pid = int(data.get("pid", 0))
        except (OSError, ValueError, json.JSONDecodeError):
            continue
        if not pid_alive(pid):
            entry.unlink(missing_ok=True)
            continue
        lease_cwd = Path(data.get("cwd", "")).resolve()
        if target_cwd == lease_cwd or lease_cwd in target_cwd.parents:
            if best is None or float(data.get("started_at", 0)) > float(best.get("started_at", 0)):
                best = data
    return best


def detect_rc_file(explicit_rc: str | None = None) -> Path:
    raw = explicit_rc or os.environ.get("FRESH_RC_FILE")
    if raw:
        return Path(raw).expanduser()
    shell_name = Path(os.environ.get("SHELL", "")).name.lower()
    home = Path.home()
    if "zsh" in shell_name:
        return home / ".zshrc"
    if "bash" in shell_name:
        if sys.platform == "darwin" and (home / ".bash_profile").exists() and not (home / ".bashrc").exists():
            return home / ".bash_profile"
        return home / ".bashrc"
    return home / (".zshrc" if sys.platform == "darwin" else ".bashrc")


def render_shell_block(installed_script: Path) -> str:
    default_script = (Path.home() / ".fresh-context" / "scripts" / "fresh_supervisor.py").resolve()
    script_ref = (
        '"$HOME/.fresh-context/scripts/fresh_supervisor.py"'
        if installed_script.resolve() == default_script
        else shlex.quote(str(installed_script))
    )
    lines = [RC_BLOCK_START]
    for cli in SUPPORTED_CLIS:
        lines.append(f"unalias {cli} 2>/dev/null || true")
    for cli in SUPPORTED_CLIS:
        lines.extend(
            [
                f"{cli}() {{",
                f"  if [ -f {script_ref} ]; then",
                f'    python3 -B {script_ref} {cli} "$@"',
                "  else",
                f'    command {cli} "$@"',
                "  fi",
                "}",
            ]
        )
    lines.append(RC_BLOCK_END)
    return "\n".join(lines) + "\n"


def strip_rc_block(text: str) -> tuple[str, bool]:
    out: list[str] = []
    inside = False
    removed = False
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped == RC_BLOCK_START:
            inside = True
            removed = True
            continue
        if inside and stripped == RC_BLOCK_END:
            inside = False
            continue
        if not inside:
            out.append(line)
    return "".join(out), removed


def check_env_status(explicit_rc: str | None = None, cwd: Path | None = None) -> dict[str, Any]:
    rc_file = detect_rc_file(explicit_rc)
    fresh_home = get_fresh_home()
    installed_script = fresh_home / "scripts" / "fresh_supervisor.py"
    rc_text = rc_file.read_text(encoding="utf-8", errors="replace") if rc_file.exists() else ""
    rc_has_block = RC_BLOCK_START in rc_text and all(f"{cli}() {{" in rc_text for cli in SUPPORTED_CLIS)
    shell_configured = rc_has_block and installed_script.is_file()
    live_sup = find_live_supervisor(cwd)
    supervised = live_sup is not None or os.environ.get("FRESH_ROUND") == "2"
    if supervised:
        status = "ready"
    elif shell_configured:
        status = "needs_reload"
    else:
        status = "needs_install"
    return {
        "status": status,
        "supervised": supervised,
        "shell_configured": shell_configured,
        "rc_file": str(rc_file),
        "install_dir": str(fresh_home),
        "supervisor_script": str(installed_script),
    }


def setup_shell_wrapper(explicit_rc: str | None = None) -> dict[str, Any]:
    fresh_home = get_fresh_home()
    src_root = PLUGIN_ROOT.resolve()
    if src_root != fresh_home:
        fresh_home.mkdir(parents=True, exist_ok=True)
        if not (fresh_home / ".git").exists():
            for stale in (".claude-plugin", "hooks", "skills"):
                stale_path = fresh_home / stale
                if stale_path.exists():
                    shutil.rmtree(stale_path) if stale_path.is_dir() else stale_path.unlink()
        for item in BUNDLE_ITEMS:
            src = src_root / item
            dst = fresh_home / item
            if not src.exists():
                continue
            if dst.exists():
                shutil.rmtree(dst) if dst.is_dir() else dst.unlink()
            if src.is_dir():
                shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"))
            else:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)

    installed_script = fresh_home / "scripts" / "fresh_supervisor.py"
    rc_file = detect_rc_file(explicit_rc)
    rc_file.parent.mkdir(parents=True, exist_ok=True)
    existing = rc_file.read_text(encoding="utf-8", errors="replace") if rc_file.exists() else ""
    cleaned, _ = strip_rc_block(existing)
    if cleaned and not cleaned.endswith("\n"):
        cleaned += "\n"
    if cleaned and not cleaned.endswith("\n\n"):
        cleaned += "\n"
    rc_file.write_text(cleaned + render_shell_block(installed_script), encoding="utf-8")

    return {
        "ok": True,
        "status": "installed",
        "rc_file": str(rc_file),
        "install_dir": str(fresh_home),
        "supervisor_script": str(installed_script),
    }


def uninstall_shell_wrapper(explicit_rc: str | None = None) -> dict[str, Any]:
    rc_file = detect_rc_file(explicit_rc)
    removed_block = False
    if rc_file.exists():
        cleaned, removed_block = strip_rc_block(rc_file.read_text(encoding="utf-8", errors="replace"))
        if removed_block:
            rc_file.write_text(cleaned, encoding="utf-8")

    shutil.rmtree(supervisor_lease_dir(), ignore_errors=True)

    fresh_home = get_fresh_home()
    removed_dir = False
    if fresh_home.exists() and not (fresh_home / ".git").exists():
        shutil.rmtree(fresh_home)
        removed_dir = True

    return {
        "ok": True,
        "removed_rc_block": removed_block,
        "rc_file": str(rc_file),
        "removed_install_dir": removed_dir,
        "install_dir": str(fresh_home),
    }


def is_fresh_plugin_root(path: Path) -> bool:
    manifest = path / ".claude-plugin" / "plugin.json"
    if not manifest.is_file():
        return False
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
        return isinstance(data, dict) and data.get("name") == "fresh"
    except (OSError, json.JSONDecodeError):
        return False


def has_fresh_plugin_dir(args: list[str]) -> bool:
    resolved_self = PLUGIN_ROOT.resolve()
    i = 0
    while i < len(args):
        tok = args[i]
        val: str | None = None
        if tok == "--plugin-dir" and i + 1 < len(args):
            val = args[i + 1]
            i += 2
        elif tok.startswith("--plugin-dir="):
            val = tok.split("=", 1)[1]
            i += 1
        else:
            i += 1
        if val:
            cand = Path(val).expanduser()
            try:
                if cand.resolve() == resolved_self or is_fresh_plugin_root(cand):
                    return True
            except OSError:
                pass
    return False


def is_plugin_installed_globally(cli_kind: str) -> bool:
    home = Path.home()
    if cli_kind == "claude":
        claude_dir = Path(os.environ.get("CLAUDE_CONFIG_DIR", home / ".claude")).expanduser()
        reg_path = claude_dir / "plugins" / "installed_plugins.json"
        if not reg_path.is_file():
            return False
        try:
            reg = json.loads(reg_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return False

        disabled: set[str] = set()
        settings_path = claude_dir / "settings.json"
        if settings_path.is_file():
            try:
                st = json.loads(settings_path.read_text(encoding="utf-8"))
                enabled = st.get("enabledPlugins")
                if isinstance(enabled, dict):
                    disabled = {k for k, v in enabled.items() if v is False}
            except (OSError, json.JSONDecodeError):
                pass

        plugins_obj = reg.get("plugins") if isinstance(reg, dict) and isinstance(reg.get("plugins"), dict) else reg
        if not isinstance(plugins_obj, dict):
            return False
        for key, entries in plugins_obj.items():
            if key in disabled:
                continue
            if key == "fresh" or key.startswith("fresh@"):
                if isinstance(entries, list) and entries and isinstance(entries[0], dict):
                    install_path = entries[0].get("installPath")
                    if install_path and not Path(install_path).exists():
                        continue
                return True
        return False

    if cli_kind == "codex":
        codex_dir = Path(os.environ.get("CODEX_HOME", home / ".codex")).expanduser() / "plugins" / "cache"
        if not codex_dir.is_dir():
            return False
        return any(is_fresh_plugin_root(p.parent.parent) for p in codex_dir.glob("**/.claude-plugin/plugin.json"))

    copilot_dir = Path(os.environ.get("COPILOT_HOME", home / ".copilot")).expanduser() / "installed-plugins"
    if not copilot_dir.is_dir():
        return False
    return any(is_fresh_plugin_root(p.parent.parent) for p in copilot_dir.glob("**/.claude-plugin/plugin.json"))


def any_plugin_installed_globally() -> bool:
    return any(is_plugin_installed_globally(cli) for cli in SUPPORTED_CLIS)


def should_inject_plugin_dir(cli_kind: str, auto_plugin: bool | None, cli_args: list[str]) -> bool:
    if cli_kind == "codex":
        return False
    if auto_plugin is False or has_fresh_plugin_dir(cli_args) or not is_fresh_plugin_root(PLUGIN_ROOT):
        return False
    if auto_plugin is True:
        return True
    return not is_plugin_installed_globally(cli_kind)
