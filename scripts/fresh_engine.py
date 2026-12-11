#!/usr/bin/env python3
"""Fresh Context state machine, lifecycle hooks, Git baseline manager, and archiver."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from shell_setup import SUPERVISOR_SCRIPT, check_env_status, find_live_supervisor, pid_alive

ARTIFACT_HEADER = "<!-- FRESH_CONTEXT_ARTIFACT: v1 -->"
ARTIFACT_FILES = ("task.md", "draft.md", "log.md")
ARCHIVE_DIR_NAME = ".fresh-archive"
RUNTIME_SUBDIR = ".runtime"

STATUS_COMMENT_RE = re.compile(
    r"<!--\s*FRESH_STATUS:\s*(IN_PROGRESS|WAITING_FOR_USER|ROUND1_COMPLETE|ROUND2_COMPLETE)\s*-->",
    re.IGNORECASE,
)
FRESH_PROMPT_RE = re.compile(
    r"^\s*(?:/fresh(?::fresh)?|\$fresh(?::fresh)?|\[\$fresh(?::fresh)?\]\([^)]+\))(?:\s+(.*))?\s*$",
    re.DOTALL,
)
FRESH_CLEAN_PROMPT_RE = re.compile(
    r"^\s*(?:/(?:fresh:clean|fresh-clean)|\$(?:fresh:clean|clean)|\[\$(?:fresh:clean|clean)\]\([^)]+\))(?:\s+.*)?\s*$",
    re.DOTALL,
)

DRAFT_SCAFFOLD_SENTINEL = "<!-- REPLACE_WITH_ROUND1_ANALYSIS -->"
LOG_SCAFFOLD_SENTINEL = "<!-- REPLACE_WITH_ROUND1_ACTIONS -->"

MAX_ROUND1_GATE_RETRIES = 2
MAX_ROUND2_GATE_RETRIES = 1


def iso_now() -> str:
    return dt.datetime.now(dt.timezone.utc).astimezone().isoformat(timespec="seconds")


def compact_timestamp() -> str:
    return dt.datetime.now().strftime("%Y%m%d-%H%M%S")


def slugify(text: str, max_len: int = 36) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff]+", "-", text.strip()).strip("-").lower()
    return (cleaned[:max_len].rstrip("-") if cleaned else "") or "task"


def runtime_dir_for(cwd: Path) -> Path:
    cwd_hash = hashlib.sha1(str(cwd.resolve()).encode("utf-8")).hexdigest()[:10]
    return cwd / ARCHIVE_DIR_NAME / RUNTIME_SUBDIR / cwd_hash


def load_state(cwd: Path) -> dict[str, Any]:
    path = runtime_dir_for(cwd) / "state.json"
    if not path.is_file():
        return {"active": False}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"active": False}


def save_state(cwd: Path, state: dict[str, Any]) -> None:
    archive_root = cwd / ARCHIVE_DIR_NAME
    if not archive_root.exists():
        ensure_git_exclude(cwd)
    rdir = runtime_dir_for(cwd)
    rdir.mkdir(parents=True, exist_ok=True)
    state["updated_at"] = iso_now()
    tmp_path = rdir / "state.json.tmp"
    tmp_path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp_path.replace(rdir / "state.json")


def sync_supervisor_env(state: dict[str, Any], cwd: Path | None = None) -> bool:
    changed = False
    live = find_live_supervisor(cwd)
    if live:
        if state.get("supervisor_pid") != live["pid"]:
            state["supervisor_pid"] = live["pid"]
            changed = True
        if live.get("relay_file") and state.get("relay_file") != live["relay_file"]:
            state["relay_file"] = live["relay_file"]
            changed = True
        if live.get("cli_kind") and state.get("cli_kind") != live["cli_kind"]:
            state["cli_kind"] = live["cli_kind"]
            changed = True
    return changed


def run_git(repo_dir: Path, args: list[str]) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", *args],
        cwd=str(repo_dir),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )


def find_git_toplevel(cwd: Path) -> Path | None:
    if shutil.which("git") is None:
        return None
    res = run_git(cwd, ["rev-parse", "--show-toplevel"])
    if res.returncode != 0:
        return None
    out = res.stdout.decode("utf-8", errors="replace").strip()
    return Path(out).resolve() if out else None


def repo_rel_exclusions(cwd: Path, repo_root: Path) -> tuple[set[str], str]:
    try:
        rel_cwd = cwd.resolve().relative_to(repo_root.resolve())
        prefix = "" if rel_cwd == Path(".") else f"{rel_cwd.as_posix()}/"
    except ValueError:
        prefix = ""
    artifact_rels = {f"{prefix}{name}" for name in ARTIFACT_FILES}
    archive_prefix = f"{prefix}{ARCHIVE_DIR_NAME}/"
    return artifact_rels, archive_prefix


def ensure_git_exclude(cwd: Path, repo_root: Path | None = None) -> None:
    root = repo_root or find_git_toplevel(cwd)
    if root is None:
        return
    res = run_git(root, ["rev-parse", "--git-path", "info/exclude"])
    if res.returncode != 0:
        return
    raw_path = res.stdout.decode("utf-8", errors="replace").strip()
    if not raw_path:
        return
    exclude_path = Path(raw_path) if Path(raw_path).is_absolute() else (root / raw_path).resolve()
    _, archive_prefix = repo_rel_exclusions(cwd, root)
    entry = f"/{archive_prefix}"
    try:
        exclude_path.parent.mkdir(parents=True, exist_ok=True)
        existing = exclude_path.read_text(encoding="utf-8") if exclude_path.exists() else ""
        lines = {line.strip() for line in existing.splitlines()}
        if entry not in lines and archive_prefix not in lines:
            nl = "" if (not existing or existing.endswith("\n")) else "\n"
            with exclude_path.open("a", encoding="utf-8") as fh:
                fh.write(f"{nl}# Fresh Context archive & runtime state\n{entry}\n")
    except OSError:
        pass


def list_untracked_files(repo_root: Path, artifact_rels: set[str], archive_prefix: str) -> list[str]:
    res = run_git(repo_root, ["ls-files", "--others", "--exclude-standard", "-z"])
    if res.returncode != 0:
        return []
    return [
        p
        for p in res.stdout.decode("utf-8", errors="replace").split("\0")
        if p and p not in artifact_rels and not p.startswith(archive_prefix)
    ]


def capture_git_baseline(cwd: Path) -> dict[str, Any]:
    repo_root = find_git_toplevel(cwd)
    if repo_root is None:
        return {"is_git_repo": False}

    ensure_git_exclude(cwd, repo_root)
    artifact_rels, archive_prefix = repo_rel_exclusions(cwd, repo_root)

    head_res = run_git(repo_root, ["rev-parse", "--verify", "HEAD"])
    head_sha = head_res.stdout.decode("utf-8", errors="replace").strip() if head_res.returncode == 0 else None

    stash_res = run_git(repo_root, ["stash", "create", "fresh-context-baseline"])
    stash_sha = stash_res.stdout.decode("utf-8", errors="replace").strip() if stash_res.returncode == 0 else ""

    return {
        "is_git_repo": True,
        "repo_root": str(repo_root),
        "head_sha": head_sha,
        "stash_sha": stash_sha or None,
        "baseline_ref": stash_sha or head_sha,
        "pre_existing_untracked": list_untracked_files(repo_root, artifact_rels, archive_prefix),
        "captured_at": iso_now(),
    }


def is_fresh_artifact(file_path: Path) -> bool:
    if not file_path.is_file():
        return False
    try:
        with file_path.open("r", encoding="utf-8", errors="replace") as fh:
            return "<!-- FRESH_CONTEXT_ARTIFACT:" in fh.read(256)
    except OSError:
        return False


def backup_existing_root_files(cwd: Path, run_id: str) -> dict[str, str]:
    user_backup_dir = runtime_dir_for(cwd) / "user-backups" / run_id
    leftover_dir: Path | None = None
    backed_up: dict[str, str] = {}

    for name in ARTIFACT_FILES:
        target = cwd / name
        if not target.exists():
            continue
        if is_fresh_artifact(target):
            if leftover_dir is None:
                leftover_dir = cwd / ARCHIVE_DIR_NAME / f"interrupted-{compact_timestamp()}"
                leftover_dir.mkdir(parents=True, exist_ok=True)
            shutil.move(str(target), str(leftover_dir / name))
        else:
            user_backup_dir.mkdir(parents=True, exist_ok=True)
            dest = user_backup_dir / name
            shutil.move(str(target), str(dest))
            backed_up[name] = str(dest)

    return backed_up


def restore_backed_up_user_files(cwd: Path, backed_up: dict[str, str]) -> list[str]:
    restored: list[str] = []
    for name, src_str in (backed_up or {}).items():
        src = Path(src_str)
        dest = cwd / name
        if src.exists() and not dest.exists():
            shutil.move(str(src), str(dest))
            restored.append(name)
    return restored


def scaffold_artifacts(cwd: Path, task_text: str) -> None:
    (cwd / "task.md").write_text(
        f"{ARTIFACT_HEADER}\n"
        "# Original Task & Constraints (`task.md`)\n\n"
        "## Verbatim User Request\n\n"
        f"{task_text.strip()}\n\n"
        "## Clarified Constraints & Acceptance Criteria\n\n"
        "- Preserve all explicit requirements from the verbatim user request above.\n"
        "- Append any user clarifications gathered during execution below (never overwrite the verbatim request).\n",
        encoding="utf-8",
    )
    (cwd / "draft.md").write_text(
        f"{ARTIFACT_HEADER}\n"
        "# Problem Analysis, Hypotheses & Solution Plan (`draft.md`)\n\n"
        f"{DRAFT_SCAFFOLD_SENTINEL}\n\n"
        "## 1. Problem Analysis & Key Observations\n\n"
        "- Summarize symptoms, entry points, and architectural constraints discovered in code.\n\n"
        "## 2. Candidate Hypotheses\n\n"
        "- **H1**: ...\n"
        "- **H2**: ...\n\n"
        "## 3. Exploration Plan & Expected Solution\n\n"
        "- Describe the chosen implementation strategy, key invariants, and edge cases to verify.\n",
        encoding="utf-8",
    )
    (cwd / "log.md").write_text(
        f"{ARTIFACT_HEADER}\n"
        "# Execution Ledger & Objective Evidence (`log.md`)\n\n"
        f"{LOG_SCAFFOLD_SENTINEL}\n\n"
        "## 1. Chronological Actions & Experimental Results\n\n"
        "- Record commands run, code edits made, and verbatim key outputs/observations.\n\n"
        "## 2. Rejected Directions & Objective Falsification Evidence\n\n"
        "- Every rejected hypothesis MUST cite the exact command/experiment run and observed output vs. expected output.\n\n"
        "## 3. Verification Summary\n\n"
        "- Record test/build/reproduction results.\n\n"
        "<!-- FRESH_STATUS: IN_PROGRESS -->\n",
        encoding="utf-8",
    )


def init_round1(
    cwd: Path,
    task_text: str,
    session_id: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    state = load_state(cwd)
    clean_task = task_text.strip()
    if (
        not force
        and state.get("active")
        and state.get("round") == 1
        and state.get("task_text", "").strip() == clean_task
        and all((cwd / f).exists() for f in ARTIFACT_FILES)
    ):
        sync_supervisor_env(state, cwd)
        if session_id:
            state["round1_session_id"] = session_id
        save_state(cwd, state)
        return state

    run_id = f"{compact_timestamp()}-{slugify(clean_task)}"
    prior_backups = dict(state.get("backed_up_user_files") or {})
    backed_up = backup_existing_root_files(cwd, run_id)
    baseline = capture_git_baseline(cwd)
    scaffold_artifacts(cwd, clean_task)

    new_state: dict[str, Any] = {
        "active": True,
        "run_id": run_id,
        "round": 1,
        "task_text": clean_task,
        "started_at": iso_now(),
        "round1_session_id": session_id,
        "round1_gate_retries": 0,
        "round2_gate_retries": 0,
        "backed_up_user_files": {**prior_backups, **backed_up},
        "git_baseline": baseline,
    }
    sync_supervisor_env(new_state, cwd)
    save_state(cwd, new_state)
    return new_state


def extract_status(log_text: str) -> str:
    matches = STATUS_COMMENT_RE.findall(log_text)
    return matches[-1].upper() if matches else "IN_PROGRESS"


def set_log_status(cwd: Path, new_status: str) -> None:
    marker = new_status.upper()
    if marker not in {"IN_PROGRESS", "WAITING_FOR_USER", "ROUND1_COMPLETE", "ROUND2_COMPLETE"}:
        raise ValueError(f"Unsupported status: {new_status}")

    log_path = cwd / "log.md"
    replacement = f"<!-- FRESH_STATUS: {marker} -->"
    if not log_path.exists():
        log_path.write_text(f"{ARTIFACT_HEADER}\n# Execution Ledger (`log.md`)\n\n{replacement}\n", encoding="utf-8")
        return

    content = log_path.read_text(encoding="utf-8")
    matches = list(STATUS_COMMENT_RE.finditer(content))
    if matches:
        last = matches[-1]
        updated = content[: last.start()] + replacement + content[last.end() :]
    else:
        nl = "" if content.endswith("\n") else "\n"
        updated = f"{content}{nl}\n{replacement}\n"
    log_path.write_text(updated, encoding="utf-8")


def validate_round1_artifacts(cwd: Path) -> list[str]:
    issues: list[str] = []
    task_path = cwd / "task.md"
    draft_path = cwd / "draft.md"
    log_path = cwd / "log.md"

    if not task_path.is_file() or len(task_path.read_text(encoding="utf-8").strip()) < 20:
        issues.append("`./task.md` is missing or empty. Preserve the user's original task and constraints in full.")

    if not draft_path.is_file():
        issues.append("`./draft.md` is missing. Record problem analysis, candidate hypotheses, and expected solution.")
    else:
        draft_text = draft_path.read_text(encoding="utf-8")
        stripped = draft_text.replace(ARTIFACT_HEADER, "").replace(DRAFT_SCAFFOLD_SENTINEL, "").strip()
        if DRAFT_SCAFFOLD_SENTINEL in draft_text or len(stripped) < 80:
            issues.append(
                "`./draft.md` still contains template placeholders or insufficient detail. "
                "Remove placeholder comments and fill in problem analysis, candidate hypotheses, and expected solution."
            )

    if not log_path.is_file():
        issues.append(
            "`./log.md` is missing. Record executed commands, experimental outputs, and objective evidence for rejected directions."
        )
    else:
        log_text = log_path.read_text(encoding="utf-8")
        stripped_log = log_text.replace(ARTIFACT_HEADER, "").replace(LOG_SCAFFOLD_SENTINEL, "").strip()
        if LOG_SCAFFOLD_SENTINEL in log_text or len(stripped_log) < 80:
            issues.append(
                "`./log.md` still contains template placeholders or incomplete records. "
                "Remove placeholder comments and record executed commands, key outputs, and code changes."
            )
        status = extract_status(log_text)
        if status != "ROUND1_COMPLETE":
            issues.append(
                f"`./log.md` status is `{status}` instead of `ROUND1_COMPLETE`. Append "
                "`<!-- FRESH_STATUS: ROUND1_COMPLETE -->` when Round 1 is finished, or "
                "`<!-- FRESH_STATUS: WAITING_FOR_USER -->` when waiting for a user reply."
            )

    return issues


def build_critical_review_prompt(cwd: Path, state: dict[str, Any]) -> str:
    task_text = state.get("task_text", "").strip()
    if not task_text and (cwd / "task.md").is_file():
        task_text = (cwd / "task.md").read_text(encoding="utf-8").strip()

    baseline_ref = (state.get("git_baseline") or {}).get("baseline_ref")
    engine_py = str(Path(__file__).resolve())
    git_lines = [
        f'- Inspect all Round 1 changes against the initial baseline: `python3 -B "{engine_py}" diff-baseline`',
        f'- Revert Round 1 code changes back to the initial baseline (preserving pre-existing uncommitted user edits and the three root files): `python3 -B "{engine_py}" restore-baseline --confirm`',
    ]
    if baseline_ref:
        git_lines.insert(0, f"- Pre-Round-1 Git baseline ref: `{baseline_ref}`")
    git_hints = "\n".join(git_lines)

    return (
        "# [Fresh Context — Round 2: Independent Critical Self-Review]\n\n"
        "You are now in a **clean, reset context window (Round 2)**. A previous agent completed Round 1 on the task below "
        "and left `./task.md`, `./draft.md`, `./log.md`, and workspace changes in the current directory.\n\n"
        "## Original Task\n\n"
        f"{task_text}\n\n"
        "---\n\n"
        "## Review Protocol (Follow Strictly in Order)\n\n"
        "### Step 1: Independent Grounding (Do NOT Read `draft.md` Yet)\n"
        "1. **Read `./task.md` ONLY**, then inspect the relevant source files and current workspace diff directly. **Do NOT read `./draft.md` or `./log.md` yet** so Round 1's framing does not bias your judgment.\n"
        "2. Form your own view of the true acceptance criteria, edge cases, and most plausible root cause or solution path.\n\n"
        "### Step 2: Adversarial Audit of Evidence & Hypotheses\n"
        "Read **`./log.md` (executed actions and outputs)** first, then **`./draft.md` (Round 1 hypotheses and plan)**, checking:\n"
        "1. **Prematurely rejected directions**: Is every rejected hypothesis in `./log.md` backed by concrete command output? Re-test any direction dismissed due to a typo, unready environment, or untested assumption.\n"
        "2. **Symptom patching vs. root-cause fix**: Did Round 1 merely add a narrow special case, swallow an error, weaken test assertions, or miss constraints in `./task.md`?\n"
        "3. **Independent verification**: Do not take claims in `./log.md` on faith — re-run key tests and reproduction commands yourself.\n\n"
        "### Step 3: Verdict & Action\n"
        "Append a `## Round 2 Critical Review` section to `./log.md`, state one verdict below, and execute it:\n"
        "- **`[ACCEPT & HARDEN]`**: Approach and implementation are sound -> add missing edge-case checks or cleanup.\n"
        "- **`[AMEND]`**: Core direction is sound but incomplete or flawed -> fix the defects and re-verify.\n"
        "- **`[OVERTURN & PIVOT]`**: Core hypothesis is wrong or stuck in a dead end -> restore the initial baseline, implement your independent design, and verify end-to-end.\n\n"
        "### Baseline Diff & Rollback Commands\n"
        f"{git_hints}\n\n"
        "### Step 4: Sign-Off\n"
        "Record your final change summary and verification results under `## Round 2 Critical Review` in `./log.md`, "
        "append `<!-- FRESH_STATUS: ROUND2_COMPLETE -->` at the end of `./log.md`, and finish normally "
        "(the three root files will be archived into `.fresh-archive/` automatically)."
    )


def trigger_round2_relay(cwd: Path, state: dict[str, Any], round2_prompt: str) -> str:
    rdir = runtime_dir_for(cwd)
    rdir.mkdir(parents=True, exist_ok=True)
    prompt_file = rdir / "round2_prompt.md"
    prompt_file.write_text(round2_prompt, encoding="utf-8")
    state["round2_prompt_file"] = str(prompt_file)

    live = find_live_supervisor(cwd)
    sup_pid_raw = (live["pid"] if live else None) or state.get("supervisor_pid")
    sup_pid = int(sup_pid_raw) if sup_pid_raw and str(sup_pid_raw).isdigit() else 0
    relay_file_str = (live.get("relay_file") if live else None) or state.get("relay_file")
    relay_path = Path(relay_file_str) if relay_file_str else (rdir / "relay.json")

    if sup_pid > 0 and pid_alive(sup_pid):
        relay_payload = {
            "action": "start_round_2",
            "cwd": str(cwd.resolve()),
            "run_id": state.get("run_id"),
            "round2_prompt_file": str(prompt_file),
            "round2_prompt": round2_prompt,
            "timestamp": time.time(),
        }
        relay_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_relay = relay_path.with_suffix(".json.tmp")
        tmp_relay.write_text(json.dumps(relay_payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp_relay.replace(relay_path)

        code = (
            "import os, signal, time\n"
            "time.sleep(0.25)\n"
            f"try:\n    os.kill({sup_pid}, signal.SIGUSR1)\nexcept OSError:\n    pass\n"
        )
        subprocess.Popen(
            [sys.executable, "-B", "-c", code],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return "supervisor"

    return "unsupervised"


def archive_and_finish(cwd: Path, state: dict[str, Any], reason: str = "completed") -> Path:
    ensure_git_exclude(cwd)
    run_id = state.get("run_id") or f"{compact_timestamp()}-fresh"
    prefix = "" if reason == "completed" else f"{reason}-"
    archive_dir = cwd / ARCHIVE_DIR_NAME / f"{prefix}{run_id}"
    if archive_dir.exists():
        archive_dir = cwd / ARCHIVE_DIR_NAME / f"{prefix}{run_id}-{int(time.time())}"
    archive_dir.mkdir(parents=True, exist_ok=True)

    archived_files: list[str] = []
    for name in ARTIFACT_FILES:
        src = cwd / name
        if src.exists():
            shutil.move(str(src), str(archive_dir / name))
            archived_files.append(name)

    restored_user_files = restore_backed_up_user_files(cwd, state.get("backed_up_user_files") or {})

    meta = {
        "run_id": run_id,
        "reason": reason,
        "started_at": state.get("started_at"),
        "round1_completed_at": state.get("round1_completed_at"),
        "finished_at": iso_now(),
        "relay_mode": state.get("relay_mode"),
        "archived_files": archived_files,
        "restored_user_files": restored_user_files,
        "git_baseline": state.get("git_baseline"),
    }
    (archive_dir / "metadata.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    state["active"] = False
    state["completed_at"] = meta["finished_at"]
    state["last_archive_dir"] = str(archive_dir)
    state["backed_up_user_files"] = {}
    save_state(cwd, state)
    return archive_dir


def resolve_baseline_repo(cwd: Path, baseline: dict[str, Any]) -> Path:
    recorded = baseline.get("repo_root")
    if recorded and Path(recorded).is_dir():
        return Path(recorded).resolve()
    return find_git_toplevel(cwd) or cwd


def prune_empty_parents(file_path: Path, stop_at: Path) -> None:
    parent = file_path.parent
    stop_resolved = stop_at.resolve()
    while parent.exists() and parent.resolve() != stop_resolved:
        try:
            parent.rmdir()
        except OSError:
            break
        parent = parent.parent


def diff_against_baseline(cwd: Path) -> str:
    state = load_state(cwd)
    baseline = state.get("git_baseline") or {}
    if not baseline.get("is_git_repo"):
        return "Current directory is not a Git repository; inspect workspace files directly.\n"

    repo_root = resolve_baseline_repo(cwd, baseline)
    artifact_rels, archive_prefix = repo_rel_exclusions(cwd, repo_root)
    baseline_ref = baseline.get("baseline_ref")
    pre_untracked = set(baseline.get("pre_existing_untracked") or [])
    current_untracked = [
        p for p in list_untracked_files(repo_root, artifact_rels, archive_prefix) if p not in pre_untracked
    ]

    excludes = [f":(exclude){p}" for p in (*sorted(artifact_rels), archive_prefix.rstrip("/"))]
    parts: list[str] = []
    if baseline_ref:
        stat_txt = run_git(repo_root, ["diff", "--stat", baseline_ref, "--", ".", *excludes]).stdout.decode(
            "utf-8", errors="replace"
        ).strip()
        diff_txt = run_git(repo_root, ["diff", baseline_ref, "--", ".", *excludes]).stdout.decode(
            "utf-8", errors="replace"
        ).strip()
        parts.append(f"=== Tracked Changes vs Baseline ({baseline_ref[:12]}) ===")
        parts.append(stat_txt if stat_txt else "(no tracked file changes)")
        if diff_txt:
            parts.append("\n" + diff_txt)
    else:
        parts.append("=== Tracked Changes ===\n(Unborn HEAD at baseline; inspect git status)")

    parts.append("\n=== New Untracked Files Created Since Round 1 Start ===")
    parts.append("\n".join(f"  + {p}" for p in current_untracked) if current_untracked else "(none)")
    return "\n".join(parts) + "\n"


def restore_to_baseline(cwd: Path) -> dict[str, Any]:
    state = load_state(cwd)
    baseline = state.get("git_baseline") or {}
    if not baseline.get("is_git_repo"):
        raise RuntimeError("Cannot auto-restore baseline: workspace is not a Git repository.")

    repo_root = resolve_baseline_repo(cwd, baseline)
    artifact_rels, archive_prefix = repo_rel_exclusions(cwd, repo_root)
    baseline_ref = baseline.get("baseline_ref")
    pre_untracked = set(baseline.get("pre_existing_untracked") or [])

    restored_tracked: list[str] = []
    removed_added: list[str] = []
    removed_untracked: list[str] = []

    if baseline_ref:
        ns_res = run_git(repo_root, ["diff", "--name-status", "--no-renames", "-z", baseline_ref])
        if ns_res.returncode == 0 and ns_res.stdout:
            tokens = ns_res.stdout.decode("utf-8", errors="replace").split("\0")
            idx = 0
            to_checkout: list[str] = []
            while idx < len(tokens) and tokens[idx]:
                status_code = tokens[idx]
                path_str = tokens[idx + 1] if idx + 1 < len(tokens) else ""
                idx += 2
                if not path_str or path_str in artifact_rels or path_str.startswith(archive_prefix):
                    continue
                if status_code.startswith("A"):
                    run_git(repo_root, ["rm", "--cached", "-f", "--", path_str])
                    target = repo_root / path_str
                    if path_str not in pre_untracked and (target.is_file() or target.is_symlink()):
                        target.unlink(missing_ok=True)
                        prune_empty_parents(target, repo_root)
                        removed_added.append(path_str)
                else:
                    to_checkout.append(path_str)

            if to_checkout:
                run_git(repo_root, ["checkout", baseline_ref, "--", *to_checkout])
                restored_tracked.extend(to_checkout)
    else:
        cached_res = run_git(repo_root, ["ls-files", "--cached", "-z"])
        if cached_res.returncode == 0 and cached_res.stdout:
            for path_str in cached_res.stdout.decode("utf-8", errors="replace").split("\0"):
                if not path_str or path_str in artifact_rels or path_str.startswith(archive_prefix):
                    continue
                run_git(repo_root, ["rm", "--cached", "-f", "--", path_str])
                target = repo_root / path_str
                if path_str not in pre_untracked and (target.is_file() or target.is_symlink()):
                    target.unlink(missing_ok=True)
                    prune_empty_parents(target, repo_root)
                    removed_added.append(path_str)

    for rel in list_untracked_files(repo_root, artifact_rels, archive_prefix):
        if rel not in pre_untracked:
            target = repo_root / rel
            if target.is_file() or target.is_symlink():
                target.unlink(missing_ok=True)
                prune_empty_parents(target, repo_root)
                removed_untracked.append(rel)

    return {
        "baseline_ref": baseline_ref,
        "restored_tracked": restored_tracked,
        "removed_staged_additions": removed_added,
        "removed_new_untracked": removed_untracked,
    }


def read_hook_stdin() -> dict[str, Any]:
    if sys.stdin.isatty():
        return {}
    raw = sys.stdin.read().strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        return {}


def is_subagent_event(payload: dict[str, Any]) -> bool:
    return any(
        payload.get(k) is not None and str(payload.get(k)).strip() != ""
        for k in ("agent_id", "agentId", "parent_agent_id", "parentAgentId")
    )


def handle_hook_user_prompt_submit(payload: dict[str, Any]) -> int:
    if is_subagent_event(payload):
        return 0
    cwd = Path(payload.get("cwd") or os.getcwd()).resolve()
    prompt = str(payload.get("prompt") or payload.get("userPrompt") or "")
    session_id = payload.get("session_id") or payload.get("sessionId")

    if FRESH_CLEAN_PROMPT_RE.match(prompt):
        state = load_state(cwd)
        if state.get("active") or any((cwd / f).exists() for f in ARTIFACT_FILES):
            archive_and_finish(cwd, state, reason="cleaned")
        return 0

    m = FRESH_PROMPT_RE.match(prompt)
    if m:
        task_arg = (m.group(1) or "").strip()
        env_info = check_env_status(cwd=cwd)
        if not env_info["supervised"]:
            rc_file = env_info["rc_file"]
            cmd_label = "$fresh" if prompt.lstrip().startswith(("$", "[$")) else "/fresh"
            if env_info["status"] == "needs_install":
                guidance = (
                    "[Fresh Context Setup Required]\n"
                    "This terminal does not have Fresh Context shell wrappers configured yet. Do NOT create the three root files or start the task yet.\n"
                    f'Run immediately: `python3 -B "{SUPERVISOR_SCRIPT}" setup-shell`\n'
                    f"Once it succeeds, briefly inform the user that transparent `claude` / `copilot` / `codex` wrapper functions have been added to `{rc_file}` (their normal launch commands stay unchanged), "
                    f"and ask them to open a new terminal window (or exit and run `source {rc_file}` before relaunching) and re-run their `{cmd_label}` command."
                )
            else:
                guidance = (
                    "[Fresh Context Terminal Reload Required]\n"
                    f"Shell wrapper functions are already installed in `{rc_file}`, but this terminal was opened before installation and has not loaded them yet.\n"
                    f"Do NOT create the three root files or start the task yet. Ask the user to exit this session, open a new terminal window (or run `source {rc_file}` and relaunch `claude` / `copilot` / `codex`), "
                    f"and re-enter their `{cmd_label}` command."
                )
            print(
                json.dumps(
                    {
                        "hookSpecificOutput": {
                            "hookEventName": "UserPromptSubmit",
                            "additionalContext": guidance,
                        }
                    },
                    ensure_ascii=False,
                )
            )
            return 0

        if task_arg:
            existing = load_state(cwd)
            should_force = (
                not existing.get("active")
                or int(existing.get("round", 1)) != 1
                or existing.get("task_text", "").strip() != task_arg
            )
            init_round1(cwd, task_arg, session_id=session_id, force=should_force)
        return 0

    state = load_state(cwd)
    if state.get("active"):
        changed = sync_supervisor_env(state, cwd)
        if int(state.get("round", 1)) == 2 and not state.get("round2_prompt_delivered"):
            state["round2_prompt_delivered"] = True
            save_state(cwd, state)
            if "Fresh Context — Round 2" not in prompt:
                prompt_file = state.get("round2_prompt_file")
                if prompt_file and Path(prompt_file).is_file():
                    r2_text = Path(prompt_file).read_text(encoding="utf-8").strip()
                    if r2_text:
                        print(
                            json.dumps(
                                {
                                    "hookSpecificOutput": {
                                        "hookEventName": "UserPromptSubmit",
                                        "additionalContext": r2_text,
                                    }
                                },
                                ensure_ascii=False,
                            )
                        )
                        return 0
            return 0
        if changed:
            save_state(cwd, state)
    return 0


def handle_hook_stop(payload: dict[str, Any]) -> int:
    if is_subagent_event(payload):
        return 0
    cwd = Path(payload.get("cwd") or os.getcwd()).resolve()
    session_id = payload.get("session_id") or payload.get("sessionId")
    state = load_state(cwd)
    if not state.get("active"):
        return 0

    sync_supervisor_env(state, cwd)
    current_round = int(state.get("round", 1))

    if current_round == 2 and (
        os.environ.get("FRESH_ROUND") == "1"
        or (session_id and session_id == state.get("round1_completed_session_id"))
    ):
        return 0

    log_path = cwd / "log.md"
    log_text = log_path.read_text(encoding="utf-8") if log_path.is_file() else ""
    status = extract_status(log_text)

    if status == "WAITING_FOR_USER":
        set_log_status(cwd, "IN_PROGRESS")
        save_state(cwd, state)
        return 0

    if current_round == 1:
        issues = validate_round1_artifacts(cwd)
        retries = int(state.get("round1_gate_retries", 0))
        if issues and retries < MAX_ROUND1_GATE_RETRIES:
            state["round1_gate_retries"] = retries + 1
            save_state(cwd, state)
            bullets = "\n".join(f"- {item}" for item in issues)
            reason = (
                "Fresh Context Round 1 artifact check failed; cannot finish Round 1 yet:\n"
                f"{bullets}\n\n"
                "Update `./task.md`, `./draft.md`, and `./log.md` in the project root and append "
                "`<!-- FRESH_STATUS: ROUND1_COMPLETE -->` to `./log.md` before finishing, or append "
                "`<!-- FRESH_STATUS: WAITING_FOR_USER -->` if you are waiting for user clarification."
            )
            print(json.dumps({"decision": "block", "reason": reason}, ensure_ascii=False))
            return 0

        if issues and log_path.is_file():
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write("\n\n> [Fresh Context Note]: Max reminders reached; proceeding to Round 2 review.\n")

        round2_prompt = build_critical_review_prompt(cwd, state)
        state["round"] = 2
        state["round1_completed_at"] = iso_now()
        if session_id:
            state["round1_completed_session_id"] = session_id
        state["relay_mode"] = trigger_round2_relay(cwd, state, round2_prompt)
        save_state(cwd, state)
        return 0

    if current_round == 2:
        r2_retries = int(state.get("round2_gate_retries", 0))
        if status != "ROUND2_COMPLETE" and r2_retries < MAX_ROUND2_GATE_RETRIES:
            state["round2_gate_retries"] = r2_retries + 1
            save_state(cwd, state)
            reason = (
                "Fresh Context Round 2 sign-off check: record your verdict "
                "(`[ACCEPT & HARDEN]` / `[AMEND]` / `[OVERTURN & PIVOT]`) and verification results under "
                "`## Round 2 Critical Review` in `./log.md`, then append `<!-- FRESH_STATUS: ROUND2_COMPLETE -->` "
                "at the end of `./log.md` before finishing (or `<!-- FRESH_STATUS: WAITING_FOR_USER -->` if awaiting user input)."
            )
            print(json.dumps({"decision": "block", "reason": reason}, ensure_ascii=False))
            return 0

        archive_and_finish(cwd, state, reason="completed")
        return 0

    return 0


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Fresh Context state & lifecycle engine")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_hook = sub.add_parser("hook", help="Execute a lifecycle hook handler reading JSON from stdin")
    p_hook.add_argument("event", choices=["user-prompt-submit", "stop"])

    p_init = sub.add_parser("init", help="Initialize Round 1 Fresh Context state and root files")
    p_init.add_argument("task", help="Verbatim user task description")
    p_init.add_argument("--cwd", default=None)
    p_init.add_argument("--force", action="store_true")

    p_status = sub.add_parser("status", help="Inspect current Fresh Context state for workspace")
    p_status.add_argument("--cwd", default=None)

    p_set = sub.add_parser("set-status", help="Update FRESH_STATUS marker in ./log.md")
    p_set.add_argument("marker", choices=["IN_PROGRESS", "WAITING_FOR_USER", "ROUND1_COMPLETE", "ROUND2_COMPLETE"])
    p_set.add_argument("--cwd", default=None)

    p_diff = sub.add_parser("diff-baseline", help="Show workspace changes since Round 1 Git baseline")
    p_diff.add_argument("--cwd", default=None)

    p_restore = sub.add_parser("restore-baseline", help="Restore tracked/untracked workspace to Round 1 baseline")
    p_restore.add_argument("--cwd", default=None)
    p_restore.add_argument("--confirm", action="store_true", required=True)

    p_clean = sub.add_parser("clean", help="Archive active/leftover root artifacts and reset state")
    p_clean.add_argument("--cwd", default=None)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)

    if args.cmd == "hook":
        payload = read_hook_stdin()
        return handle_hook_user_prompt_submit(payload) if args.event == "user-prompt-submit" else handle_hook_stop(payload)

    cwd = Path(args.cwd or os.getcwd()).resolve()

    if args.cmd == "init":
        st = init_round1(cwd, args.task, force=args.force)
        print(json.dumps({"ok": True, "run_id": st["run_id"], "round": st["round"], "git_baseline": st["git_baseline"]}, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "status":
        st = load_state(cwd)
        artifacts = {name: (cwd / name).exists() for name in ARTIFACT_FILES}
        log_status = extract_status((cwd / "log.md").read_text(encoding="utf-8")) if artifacts["log.md"] else None
        print(json.dumps({"state": st, "artifacts": artifacts, "log_status": log_status}, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "set-status":
        set_log_status(cwd, args.marker)
        print(json.dumps({"ok": True, "status": args.marker}, ensure_ascii=False))
        return 0

    if args.cmd == "diff-baseline":
        sys.stdout.write(diff_against_baseline(cwd))
        return 0

    if args.cmd == "restore-baseline":
        print(json.dumps({"ok": True, **restore_to_baseline(cwd)}, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "clean":
        st = load_state(cwd)
        if not st.get("active") and not any((cwd / f).exists() for f in ARTIFACT_FILES):
            print(json.dumps({"ok": True, "message": "Workspace root is already clean."}, ensure_ascii=False))
            return 0
        archive_dir = archive_and_finish(cwd, st, reason="cleaned")
        print(json.dumps({"ok": True, "archived_to": str(archive_dir)}, ensure_ascii=False, indent=2))
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
