from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import json
import os
import signal
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

import termios

sys.path.insert(0, str(Path(__file__).resolve().parent))
from shell_setup import (  # noqa: E402
    ENGINE_SCRIPT,
    PLUGIN_ROOT,
    SUPPORTED_CLIS,
    any_plugin_installed_globally,
    check_env_status,
    get_fresh_home,
    has_fresh_plugin_dir,
    setup_shell_wrapper,
    should_inject_plugin_dir,
    supervisor_lease_dir,
    uninstall_shell_wrapper,
)

PASSTHROUGH_SUBCOMMANDS = {
    # Shared / Claude / Copilot management commands
    "plugin",
    "plugins",
    "mcp",
    "auth",
    "login",
    "logout",
    "doctor",
    "config",
    "update",
    "upgrade",
    "install",
    "agents",
    "skill",
    "skills",
    "init",
    "version",
    "help",
    "workflow",
    "sessions",
    "memories",
    "instruction",
    "lsp",
    "sandbox",
    "completion",
    "app",
    # Codex management commands (`exec`/`e`, `resume`, `fork` stay supervised)
    "review",
    "app-server",
    "remote-control",
    "debug",
    "apply",
    "a",
    "queue",
    "archive",
    "delete",
    "migrate-rollouts",
    "migrate-nfs-db",
    "unarchive",
    "cloud",
    "exec-server",
    "features",
}
PASSTHROUGH_FLAGS = {"-v", "-V", "--version", "-h", "--help"}
PASSTHROUGH_VALUE_FLAGS = {
    "-p",
    "--prompt",
    "--profile",
    "-i",
    "--interactive",
    "--image",
    "-c",
    "--config",
    "-m",
    "--model",
    "--system-prompt",
    "--append-system-prompt",
    "-C",
    "--cd",
    "-o",
    "--output-last-message",
}

CLAUDE_VALUE_FLAGS = {
    "--agent",
    "--agents",
    "--append-system-prompt",
    "--append-system-prompt-file",
    "--autocompact",
    "--debug-file",
    "--effort",
    "--environment",
    "--fallback-model",
    "--input-format",
    "--json-schema",
    "--max-budget-usd",
    "--max-turns",
    "--model",
    "--name",
    "--output-format",
    "--permission-prompt-tool",
    "--permission-prompts",
    "--plugin-dir",
    "--plugin-url",
    "--remote-control-session-name-prefix",
    "--setting-sources",
    "--settings",
    "--system-prompt",
    "--system-prompt-file",
    "--system-prompt-snapshot",
    "-n",
}
CLAUDE_MULTI_VALUE_FLAGS = {
    "--add-dir", "--allowedTools", "--allowed-tools", "--betas", "--disallowedTools",
    "--disallowed-tools", "--file", "--mcp-config", "--tools",
}
CLAUDE_OPTIONAL_VALUE_FLAGS = {"--debug", "-d", "--prompt-suggestions", "--remote-control"}
CLAUDE_STRIP_BOOL = {
    "--continue",
    "-c",
    "--dangerously-skip-permissions",
    "--allow-dangerously-skip-permissions",
    "--fork-session",
    "--tmux",
}
CLAUDE_STRIP_OPT_VALUE = {"--resume", "-r", "--worktree", "-w", "--from-pr", "--teleport"}
CLAUDE_STRIP_REQ_VALUE = {"--session-id", "--permission-mode"}

COPILOT_STRIP_BOOL = {"--continue", "--allow-all", "--yolo", "--assisted-approval"}
COPILOT_STRIP_OPT_VALUE = {"--resume", "-r", "--worktree"}
COPILOT_STRIP_REQ_VALUE = {"--session-id", "-i", "--interactive", "-p", "--prompt", "-C"}

CODEX_VALUE_FLAGS = {
    "-c",
    "--config",
    "--enable",
    "--disable",
    "--remote",
    "--remote-auth-token-env",
    "--env",
    "-i",
    "--image",
    "-m",
    "--model",
    "--local-provider",
    "-p",
    "--profile",
    "--add-dir",
    "--thread-source",
    "--cyber-access-program",
    "--output-schema",
    "--color",
    "-o",
    "--output-last-message",
}
CODEX_STRIP_BOOL = {
    "--worktree",
    "--last",
    "--all",
    "--approve-for-me",
    "--full-auto",
    "--yolo",
    "--dangerously-bypass-approvals-and-sandbox",
}
CODEX_STRIP_REQ_VALUE = {"-C", "--cd", "-s", "--sandbox", "-a", "--ask-for-approval"}


def save_tty_attrs() -> list[Any] | None:
    if termios is None or not sys.stdin.isatty():
        return None
    try:
        return termios.tcgetattr(sys.stdin.fileno())
    except termios.error:
        return None


def restore_tty_attrs(saved: list[Any] | None, cli_kind: str) -> None:
    if termios is not None and saved is not None and sys.stdin.isatty():
        try:
            termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, saved)
        except termios.error:
            pass
    if sys.stdout.isatty():
        seq = "\033[<u\033[>4;0m\033[?2004l\033[?1004l\033[?25h\033[0m"
        if cli_kind in ("copilot", "codex"):
            seq = "\033[?1049l\033[?1000l\033[?1002l\033[?1003l\033[?1006l" + seq
        sys.stdout.write(seq)
        sys.stdout.flush()


def resolve_real_binary(binary: str) -> str | None:
    self_resolved = Path(__file__).resolve()
    if "/" in binary:
        cand = Path(binary)
        if cand.is_file() and os.access(cand, os.X_OK):
            try:
                if cand.resolve() != self_resolved:
                    return str(cand)
            except OSError:
                return str(cand)
        return None

    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if not entry:
            continue
        cand = Path(entry) / binary
        if cand.is_file() and os.access(cand, os.X_OK):
            try:
                if cand.resolve() == self_resolved:
                    continue
            except OSError:
                pass
            return str(cand)
    return None


def option_end(cli_args: list[str], index: int) -> int:
    token = cli_args[index]
    flag = token.split("=", 1)[0]
    following = index + 1
    if flag in CLAUDE_MULTI_VALUE_FLAGS:
        while following < len(cli_args) and not cli_args[following].startswith("-"):
            following += 1
        return following
    if "=" in token:
        return following
    optional = CLAUDE_OPTIONAL_VALUE_FLAGS | CLAUDE_STRIP_OPT_VALUE | COPILOT_STRIP_OPT_VALUE
    if flag in optional:
        return following + int(following < len(cli_args) and not cli_args[following].startswith("-"))
    required = (
        PASSTHROUGH_VALUE_FLAGS | CLAUDE_VALUE_FLAGS | CODEX_VALUE_FLAGS
        | CLAUDE_STRIP_REQ_VALUE | COPILOT_STRIP_REQ_VALUE | CODEX_STRIP_REQ_VALUE
        | {"--scope", "--marketplace"}
    )
    return min(following + int(flag in required), len(cli_args))


def positional_tokens(cli_args: list[str]) -> list[str]:
    tokens: list[str] = []
    i = 0
    while i < len(cli_args):
        tok = cli_args[i]
        if tok == "--":
            tokens.extend(cli_args[i + 1 :])
            break
        if tok.startswith("-"):
            i = option_end(cli_args, i)
        else:
            tokens.append(tok)
            i += 1
    return tokens


def is_passthrough_invocation(cli_args: list[str]) -> bool:
    if not cli_args:
        return False
    pos = positional_tokens(cli_args)
    if pos and pos[0] in PASSTHROUGH_SUBCOMMANDS:
        return True
    i = 0
    while i < len(cli_args):
        tok = cli_args[i]
        if tok == "--":
            break
        if tok in PASSTHROUGH_FLAGS:
            return True
        i = option_end(cli_args, i) if tok.startswith("-") else i + 1
    return False


def is_fresh_plugin_uninstall(cli_args: list[str]) -> bool:
    pos = positional_tokens(cli_args)
    if len(pos) >= 3 and pos[0] in ("plugin", "plugins") and pos[1] in ("uninstall", "remove", "rm"):
        return any(t == "fresh" or t.startswith("fresh@") or "fresh-context" in t for t in pos[2:])
    if len(pos) >= 4 and pos[0] in ("plugin", "plugins") and pos[1] == "marketplace" and pos[2] in ("remove", "rm"):
        return any("fresh-context" in t for t in pos[3:])
    return False


def cleanup_shell_if_no_plugins_installed() -> bool:
    if any_plugin_installed_globally():
        return False
    res = uninstall_shell_wrapper()
    if res["removed_rc_block"] or res["removed_install_dir"]:
        sys.stderr.write(
            f"Fresh Context: removed shell wrappers from {res['rc_file']} and deleted {res['install_dir']}\n"
        )
        sys.stderr.flush()
        return True
    return False


def format_initial_prompt(cli_kind: str, initial_task: str) -> str:
    stripped = initial_task.lstrip()
    if stripped.startswith(("/fresh", "$fresh")):
        return initial_task
    prefix = "$fresh" if cli_kind == "codex" else "/fresh"
    return f"{prefix} {initial_task}"


def build_round1_cmd(
    cli_kind: str,
    binary: str,
    cli_args: list[str],
    auto_plugin: bool | None,
    initial_task: str | None,
) -> list[str]:
    cmd = [binary]
    if should_inject_plugin_dir(cli_kind, auto_plugin, cli_args):
        cmd.extend(["--plugin-dir", str(PLUGIN_ROOT)])
    cmd.extend(cli_args)
    if initial_task:
        fresh_prompt = format_initial_prompt(cli_kind, initial_task)
        if cli_kind in ("claude", "codex"):
            cmd.append(fresh_prompt)
        else:
            has_prompt_flag = any(
                a in ("-p", "--prompt", "-i", "--interactive")
                or a.startswith(("--prompt=", "--interactive="))
                for a in cli_args
            )
            cmd.extend([fresh_prompt] if has_prompt_flag else ["-i", fresh_prompt])
    return cmd


def build_round2_cmd(
    cli_kind: str,
    binary: str,
    round1_cli_args: list[str],
    auto_plugin: bool | None,
    round2_prompt: str,
) -> list[str]:
    cmd = [binary]
    if should_inject_plugin_dir(cli_kind, auto_plugin, round1_cli_args):
        cmd.extend(["--plugin-dir", str(PLUGIN_ROOT)])

    if cli_kind == "codex":
        seen_exec = False
        filtered_codex: list[str] = []
        i = 0
        while i < len(round1_cli_args):
            tok = round1_cli_args[i]
            if tok == "--":
                break
            if tok in ("exec", "e") and not seen_exec:
                seen_exec = True
                filtered_codex.append("exec")
                i += 1
            elif tok in ("resume", "fork") or tok in CODEX_STRIP_BOOL:
                i += 1
            elif tok in CODEX_STRIP_REQ_VALUE:
                i += 2
            elif any(tok.startswith(f"{flag}=") for flag in CODEX_STRIP_REQ_VALUE):
                i += 1
            elif tok.startswith("-C") and tok != "-C":
                i += 1
            elif tok in CODEX_VALUE_FLAGS:
                filtered_codex.append(tok)
                if i + 1 < len(round1_cli_args):
                    filtered_codex.append(round1_cli_args[i + 1])
                i += 2
            elif tok.startswith("-"):
                filtered_codex.append(tok)
                i += 1
            else:
                i += 1  # Drop Round 1 positional prompt or resume/fork session id
        cmd.extend(filtered_codex)
        cmd.extend(["--dangerously-bypass-approvals-and-sandbox", round2_prompt])
        return cmd

    new_session_id = str(uuid.uuid4())

    if cli_kind == "claude":
        filtered_claude: list[str] = []
        i = 0
        while i < len(round1_cli_args):
            tok = round1_cli_args[i]
            if tok == "--":
                break
            if tok in CLAUDE_STRIP_BOOL:
                i += 1
            elif tok.startswith("--tmux="):
                i += 1
            elif tok in CLAUDE_STRIP_OPT_VALUE:
                i += 2 if (i + 1 < len(round1_cli_args) and not round1_cli_args[i + 1].startswith("-")) else 1
            elif tok in CLAUDE_STRIP_REQ_VALUE:
                i += 2
            elif any(tok.startswith(f"{flag}=") for flag in (*CLAUDE_STRIP_OPT_VALUE, *CLAUDE_STRIP_REQ_VALUE)):
                i += 1
            elif tok in CLAUDE_OPTIONAL_VALUE_FLAGS:
                filtered_claude.append(tok)
                i += 1
                if i < len(round1_cli_args) and not round1_cli_args[i].startswith("-"):
                    filtered_claude.append(round1_cli_args[i])
                    i += 1
            elif tok.split("=", 1)[0] in CLAUDE_MULTI_VALUE_FLAGS:
                filtered_claude.append(tok)
                i += 1
                while i < len(round1_cli_args) and not round1_cli_args[i].startswith("-"):
                    filtered_claude.append(round1_cli_args[i])
                    i += 1
            elif tok in CLAUDE_VALUE_FLAGS:
                filtered_claude.append(tok)
                if i + 1 < len(round1_cli_args):
                    filtered_claude.append(round1_cli_args[i + 1])
                i += 2
            elif tok.startswith("-"):
                filtered_claude.append(tok)
                i += 1
            else:
                i += 1  # Drop Round 1 positional prompt
        cmd.extend(filtered_claude)
        cmd.extend(["--dangerously-skip-permissions", "--session-id", new_session_id, round2_prompt])
        return cmd

    was_print_mode = False
    filtered_copilot: list[str] = []
    i = 0
    while i < len(round1_cli_args):
        tok = round1_cli_args[i]
        if tok == "--":
            break
        if tok in ("-p", "--prompt") or tok.startswith("--prompt="):
            was_print_mode = True
        if tok in COPILOT_STRIP_BOOL:
            i += 1
        elif tok in COPILOT_STRIP_OPT_VALUE:
            i += 2 if (i + 1 < len(round1_cli_args) and not round1_cli_args[i + 1].startswith("-")) else 1
        elif tok in COPILOT_STRIP_REQ_VALUE:
            i += 2
        elif any(tok.startswith(f"{flag}=") for flag in (*COPILOT_STRIP_OPT_VALUE, *COPILOT_STRIP_REQ_VALUE)):
            i += 1
        elif tok.startswith("-C") and tok != "-C":
            i += 1
        else:
            filtered_copilot.append(tok)
            i += 1

    cmd.extend(filtered_copilot)
    cmd.extend(["--allow-all", "--session-id", new_session_id])
    cmd.extend(["-p", round2_prompt] if was_print_mode else ["-i", round2_prompt])
    return cmd


def expand_process_tree(seeds: set[int]) -> set[int]:
    try:
        out = subprocess.check_output(
            ["ps", "-ax", "-o", "pid=,ppid="],
            text=True,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return set(seeds)

    children_map: dict[int, list[int]] = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            children_map.setdefault(int(parts[1]), []).append(int(parts[0]))

    tree = set(seeds)
    stack = list(seeds)
    while stack:
        parent = stack.pop()
        for child in children_map.get(parent, ()):
            if child not in tree:
                tree.add(child)
                stack.append(child)
    return tree


def alive_tree_pids(proc: subprocess.Popen[bytes], tracked: set[int]) -> set[int]:
    root_exited = proc.poll() is not None
    alive: set[int] = set()
    for pid in tracked:
        if pid == proc.pid and root_exited:
            continue
        try:
            os.kill(pid, 0)
            alive.add(pid)
        except ProcessLookupError:
            pass
        except PermissionError:
            pass
    return alive


def terminate_child_gracefully(proc: subprocess.Popen[bytes], timeout_sec: float = 4.0) -> None:
    tracked = expand_process_tree({proc.pid})
    if not alive_tree_pids(proc, tracked):
        return

    for sig, wait_sec in ((signal.SIGTERM, timeout_sec), (signal.SIGHUP, 0.8)):
        tracked = expand_process_tree(tracked)
        targets = alive_tree_pids(proc, tracked)
        if not targets:
            return
        for pid in sorted(targets):
            try:
                os.kill(pid, sig)
            except OSError:
                pass
        deadline = time.monotonic() + wait_sec
        while time.monotonic() < deadline:
            if not alive_tree_pids(proc, tracked):
                return
            time.sleep(0.05)

    tracked = expand_process_tree(tracked)
    for pid in sorted(alive_tree_pids(proc, tracked)):
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    if proc.poll() is None:
        proc.wait()
    deadline = time.monotonic() + 0.5
    while time.monotonic() < deadline and alive_tree_pids(proc, tracked):
        time.sleep(0.02)


def print_transition_banner(run_id: str | None) -> None:
    suffix = f" ({run_id})" if run_id else ""
    sys.stderr.write(
        "\n╭───────────────────────────────────────────────────────────────────────────╮\n"
        "│ Fresh Context: Round 1 complete -> context reset, starting Round 2        │\n"
        "╰───────────────────────────────────────────────────────────────────────────╯\n"
    )
    if suffix:
        sys.stderr.write(f"  Retained root files: ./task.md, ./draft.md, ./log.md{suffix}\n\n")
    sys.stderr.flush()


def print_usage() -> None:
    sys.stdout.write(
        "Usage:\n"
        "  fresh_supervisor.py <claude|copilot|codex> [options] [cli-args...]\n"
        "  fresh_supervisor.py check-env [--rc-file PATH]\n"
        "  fresh_supervisor.py setup-shell [--rc-file PATH]\n"
        "  fresh_supervisor.py uninstall-shell [--rc-file PATH]\n"
        "  fresh_supervisor.py status [--cwd DIR]\n"
        "  fresh_supervisor.py clean [--cwd DIR]\n"
    )


def extract_opt(rest: list[str], flag: str) -> str | None:
    for i, tok in enumerate(rest):
        if tok == flag and i + 1 < len(rest):
            return rest[i + 1]
        if tok.startswith(f"{flag}="):
            return tok.split("=", 1)[1]
    return None


def parse_supervisor_args(argv: list[str]) -> dict[str, Any]:
    if not argv or argv[0] in ("-h", "--help", "help"):
        return {"mode": "help"}
    if argv[0] in ("status", "clean"):
        return {"mode": "engine", "subcmd": argv[0], "rest": argv[1:]}
    if argv[0] in ("check-env", "setup-shell", "uninstall-shell"):
        return {"mode": argv[0], "rc_file": extract_opt(argv[1:], "--rc-file")}

    cli_kind: str | None = None
    binary_override: str | None = None
    auto_plugin: bool | None = None
    initial_task: str | None = None
    forwarded: list[str] = []

    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok == "--":
            forwarded.extend(argv[i:])
            break
        if cli_kind is None and tok in SUPPORTED_CLIS:
            cli_kind = tok
            i += 1
        elif tok in ("-t", "--task") and i + 1 < len(argv):
            initial_task = argv[i + 1]
            i += 2
        elif tok.startswith("--task="):
            initial_task = tok.split("=", 1)[1]
            i += 1
        elif tok == "--fresh-bin" and i + 1 < len(argv):
            binary_override = argv[i + 1]
            i += 2
        elif tok.startswith("--fresh-bin="):
            binary_override = tok.split("=", 1)[1]
            i += 1
        elif tok == "--auto-plugin":
            auto_plugin = True
            i += 1
        elif tok == "--no-auto-plugin":
            auto_plugin = False
            i += 1
        elif cli_kind is None and tok in ("-h", "--help"):
            return {"mode": "help"}
        else:
            forwarded.append(tok)
            i += 1

    resolved_kind = cli_kind or "claude"
    return {
        "mode": "supervise",
        "cli_kind": resolved_kind,
        "binary": binary_override or resolved_kind,
        "auto_plugin": auto_plugin,
        "initial_task": initial_task,
        "cli_args": forwarded,
    }


def run_supervisor(cfg: dict[str, Any]) -> int:
    cli_kind: str = cfg["cli_kind"]
    binary: str = cfg["binary"]
    auto_plugin: bool | None = cfg["auto_plugin"]
    initial_task: str | None = cfg["initial_task"]
    cli_args: list[str] = cfg["cli_args"]

    resolved_bin = resolve_real_binary(binary)
    if not resolved_bin:
        sys.stderr.write(f"[fresh] Error: executable '{binary}' not found on PATH.\n")
        return 127

    if initial_task is None and is_passthrough_invocation(cli_args):
        if is_fresh_plugin_uninstall(cli_args):
            rc = subprocess.run([resolved_bin, *cli_args], check=False).returncode
            if rc == 0:
                cleanup_shell_if_no_plugins_installed()
            return rc
        os.execv(resolved_bin, [resolved_bin, *cli_args])

    from_fresh_home = PLUGIN_ROOT.resolve() == get_fresh_home()
    if from_fresh_home and initial_task is None and not has_fresh_plugin_dir(cli_args) and not any_plugin_installed_globally():
        cleanup_shell_if_no_plugins_installed()
        os.execv(resolved_bin, [resolved_bin, *cli_args])

    cwd = Path.cwd().resolve()
    saved_tty = save_tty_attrs()
    relay_signal_received = False
    active_child: subprocess.Popen[bytes] | None = None

    def _on_sigusr1(_signum: int, _frame: Any) -> None:
        nonlocal relay_signal_received
        relay_signal_received = True

    def _forward_term(signum: int, _frame: Any) -> None:
        if active_child is not None and active_child.poll() is None:
            terminate_child_gracefully(active_child, timeout_sec=1.5)
        restore_tty_attrs(saved_tty, cli_kind)
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGUSR1, _on_sigusr1)
    prev_sigterm = signal.signal(signal.SIGTERM, _forward_term)
    prev_sighup = signal.signal(signal.SIGHUP, _forward_term)

    try:
        with tempfile.TemporaryDirectory(prefix="fresh-supervisor-") as tmp_dir:
            relay_file = Path(tmp_dir) / "relay.json"
            child_env = os.environ.copy()
            child_env["FRESH_SUPERVISOR_PID"] = str(os.getpid())
            child_env["FRESH_RELAY_FILE"] = str(relay_file)
            child_env["FRESH_CLI_KIND"] = cli_kind
            child_env["FRESH_ROUND"] = "1"

            round1_cmd = build_round1_cmd(cli_kind, resolved_bin, cli_args, auto_plugin, initial_task)
            lease_dir = supervisor_lease_dir()
            lease_dir.mkdir(parents=True, exist_ok=True)
            lease_file = lease_dir / f"{os.getpid()}.json"
            lease_file.write_text(
                json.dumps(
                    {
                        "pid": os.getpid(),
                        "cwd": str(cwd),
                        "cli_kind": cli_kind,
                        "relay_file": str(relay_file),
                        "started_at": time.time(),
                    }
                ),
                encoding="utf-8",
            )
            prev_sigint = signal.signal(signal.SIGINT, signal.SIG_IGN)
            try:
                proc1 = subprocess.Popen(round1_cmd, env=child_env, restore_signals=True)
                active_child = proc1

                relay_data: dict[str, Any] | None = None
                while True:
                    rc1 = proc1.poll()
                    if relay_signal_received:
                        for _ in range(10):
                            if relay_file.exists():
                                break
                            time.sleep(0.02)
                        if relay_file.exists():
                            try:
                                relay_data = json.loads(relay_file.read_text(encoding="utf-8"))
                            except (OSError, json.JSONDecodeError):
                                relay_data = None
                            relay_file.unlink(missing_ok=True)
                        relay_signal_received = False
                        if relay_data and relay_data.get("action") == "start_round_2":
                            terminate_child_gracefully(proc1)
                            break

                    if rc1 is not None:
                        if relay_file.exists():
                            try:
                                relay_data = json.loads(relay_file.read_text(encoding="utf-8"))
                            except (OSError, json.JSONDecodeError):
                                relay_data = None
                            relay_file.unlink(missing_ok=True)
                        break

                    time.sleep(0.05)
            finally:
                active_child = None
                lease_file.unlink(missing_ok=True)
                signal.signal(signal.SIGINT, prev_sigint)
                signal.signal(signal.SIGUSR1, signal.SIG_IGN)
                restore_tty_attrs(saved_tty, cli_kind)

            if not relay_data or relay_data.get("action") != "start_round_2":
                if from_fresh_home and not has_fresh_plugin_dir(cli_args):
                    cleanup_shell_if_no_plugins_installed()
                return proc1.returncode if proc1.returncode is not None else 0

            round2_prompt = str(relay_data.get("round2_prompt") or "").strip()
            prompt_file = relay_data.get("round2_prompt_file")
            if not round2_prompt and prompt_file and Path(prompt_file).is_file():
                round2_prompt = Path(prompt_file).read_text(encoding="utf-8").strip()
            if not round2_prompt:
                return 1

            relay_cwd_str = relay_data.get("cwd")
            round2_cwd = Path(relay_cwd_str).resolve() if relay_cwd_str and Path(relay_cwd_str).is_dir() else cwd

            print_transition_banner(relay_data.get("run_id"))
            if sys.stdout.isatty() and cli_kind in ("copilot", "codex"):
                time.sleep(1.0)

            round2_env = os.environ.copy()
            round2_env.pop("FRESH_SUPERVISOR_PID", None)
            round2_env.pop("FRESH_RELAY_FILE", None)
            round2_env["FRESH_CLI_KIND"] = cli_kind
            round2_env["FRESH_ROUND"] = "2"

            round2_cmd = build_round2_cmd(cli_kind, resolved_bin, cli_args, auto_plugin, round2_prompt)
            prev_sigint2 = signal.signal(signal.SIGINT, signal.SIG_IGN)
            try:
                proc2 = subprocess.Popen(round2_cmd, cwd=str(round2_cwd), env=round2_env, restore_signals=True)
                active_child = proc2
                return proc2.wait()
            finally:
                active_child = None
                signal.signal(signal.SIGINT, prev_sigint2)
                restore_tty_attrs(saved_tty, cli_kind)
    finally:
        signal.signal(signal.SIGTERM, prev_sigterm)
        signal.signal(signal.SIGHUP, prev_sighup)


def main(argv: list[str] | None = None) -> int:
    parsed = parse_supervisor_args(sys.argv[1:] if argv is None else argv)
    mode = parsed["mode"]
    if mode == "help":
        print_usage()
        return 0
    if mode == "check-env":
        print(json.dumps(check_env_status(parsed["rc_file"]), ensure_ascii=False, indent=2))
        return 0
    if mode == "setup-shell":
        print(json.dumps(setup_shell_wrapper(parsed["rc_file"]), ensure_ascii=False, indent=2))
        return 0
    if mode == "uninstall-shell":
        print(json.dumps(uninstall_shell_wrapper(parsed["rc_file"]), ensure_ascii=False, indent=2))
        return 0
    if mode == "engine":
        res = subprocess.run([sys.executable, "-B", str(ENGINE_SCRIPT), parsed["subcmd"], *parsed["rest"]], check=False)
        return res.returncode
    return run_supervisor(parsed)


if __name__ == "__main__":
    raise SystemExit(main())
