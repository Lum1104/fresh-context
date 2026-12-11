# Fresh Context

English | [中文](README_zh.md)

A context-reset and critical self-review plugin for **Claude Code**, **GitHub Copilot CLI**, and **OpenAI Codex CLI**.

Core idea: **Preserve workspace progress and objective evidence on disk, wipe the agent's conversation context, and run two independent exploration passes to eliminate anchoring bias from early flawed assumptions.**

---

## Benchmark Results (FAIBench)

Evaluated on [**FAIBench**](https://arxiv.org/abs/2609.10226) (DeepSeek Flash, A100 80GB):

| Mechanism | Tasks | Before | After | Gain |
| :--- | :---: | ---: | ---: | ---: |
| Replace `compact` with `clear` (retain workspace records, reset context) | 4 | 63.78 | 66.16 | **+2.37** |
| Add critical self-review prompt after `clear` | 8 | 69.28 | 72.65 | **+3.37** |

On a representative task (SSD kernel optimization), switching from `compact` to `clear` enabled Round 2 to uncover residual duplicate computation and CPU launch overhead, raising speedup from `377.5x` to `2587x` and the final score from **48.23** to **63.96 (+15.73)**.

---

## How It Works

During long tasks, coding agents often get anchored to early faulty hypotheses or abandon valid directions after a single noisy error; even after context compaction, mistaken conclusions remain in the summary and continue steering later decisions.

Fresh Context enforces a fixed two-round workflow with a single context reset:

```text
User input: /fresh <task>  ($fresh <task> in Codex)
   │
   ▼
Round 1: Exploration & Execution
  • Captures a non-invasive pre-run Git snapshot (leaves uncommitted user work untouched)
  • Maintains three files in the project root:
      - ./task.md  : Verbatim original task and constraints
      - ./draft.md : Problem analysis, candidate hypotheses, exploration plan, and expected solution
      - ./log.md   : Executed commands, experimental results, code edits, and objective evidence for rejected directions
   │
   ▼ Round 1 finishes -> Stop hook closes Session 1, launches a fresh Session 2 (full permissions), and resubmits the task
Round 2: Fresh Context Execution & Critical Evaluation
  • Re-receives the original task in a clean session with full permissions
  • Reads ./task.md and source/diff first to form an independent view before reading ./draft.md
  • Critically evaluates ./log.md and ./draft.md, re-runs verification, and continues, fixes, or overturns Round 1 to complete the task
  • Finishes normally and archives the three root files into .fresh-archive/
```

---

## Installation & Usage

### Requirements
- macOS / Linux, Python `>= 3.9` (standard library only)
- Claude Code (`claude`), GitHub Copilot CLI (`copilot`), or OpenAI Codex CLI (`codex`)

### 1. Install the Plugin

```bash
# Claude Code
claude plugin install fresh --marketplace Lum1104/fresh-context

# GitHub Copilot CLI
copilot plugin install Lum1104/fresh-context

# OpenAI Codex CLI (trust plugin hooks when prompted on first launch)
codex plugin marketplace add Lum1104/fresh-context
codex plugin add fresh@fresh-context
```

### 2. Daily Usage

Launch `claude`, `copilot`, or `codex` the exact way you normally do, then enter:

```text
# Claude Code / Copilot CLI
/fresh Diagnose and fix the connection leak in the pool under concurrent timeouts

# Codex CLI
$fresh Diagnose and fix the connection leak in the pool under concurrent timeouts
```

- **Automatic first-run setup**: On first invocation, if shell wrapper functions are not yet active, the agent automatically installs transparent `claude` / `copilot` / `codex` wrapper functions into `~/.zshrc` (or `~/.bashrc`) and asks you to reopen your terminal once.
- **Zero-friction workflow afterward**: Every subsequent `claude`, `copilot`, or `codex` session automatically resets context after Round 1 and launches Round 2 for independent review.

### 3. Uninstall

```bash
# Claude Code
claude plugin uninstall fresh

# GitHub Copilot CLI
copilot plugin uninstall fresh

# OpenAI Codex CLI
codex plugin remove fresh@fresh-context
codex plugin marketplace remove fresh-context
```

Once uninstalled from all CLIs, the shell wrapper functions in `~/.zshrc` (or `~/.bashrc`) and `~/.fresh-context` are cleaned up automatically.

---

## Files & Commands

### Three Root Files

| File | Purpose |
| :--- | :--- |
| `./task.md` | Stores the user's verbatim task and follow-up clarifications (append-only; never overwrites original text) |
| `./draft.md` | Records problem analysis, candidate hypotheses, exploration directions, and expected solution |
| `./log.md` | Records executed commands, experimental outputs, code changes, and concrete falsification evidence for rejected directions |

- Pre-existing user `task.md`, `draft.md`, or `log.md` files in the project root are automatically backed up before Round 1 and restored after Round 2 archives its artifacts.
- `.fresh-archive/` is automatically added to `.git/info/exclude` without touching `git status` or `.gitignore`.

### Helper Commands

- `/fresh:clean` (`$clean` in Codex): Abort the active workflow at any time, archive the three root files into `.fresh-archive/`, and reset state.
- `python3 -B ~/.fresh-context/scripts/fresh_supervisor.py status`: Inspect current Fresh Context state in the working directory.

---

## Directory Structure

```text
fresh-context/
├── .claude-plugin/             # Plugin & marketplace manifests (Claude / Copilot / Codex)
├── hooks/hooks.json            # UserPromptSubmit and Stop hook registration
├── scripts/
│   ├── fresh_supervisor.py     # Native-TTY session relay supervisor
│   ├── fresh_engine.py         # State machine, artifact validation, Git baseline diff/restore & archiving
│   └── shell_setup.py          # Shell wrapper detection, install/uninstall & plugin discovery
├── skills/
│   ├── fresh/                  # /fresh and $fresh Round 1 protocol & file templates
│   └── clean/                  # /fresh:clean and $clean archive/reset skill
└── tests/                      # State machine, Git rollback, shell setup & process-relay tests
```

## Running Tests

```bash
python3 -B -m unittest discover -s tests -v
```

## Acknowledgments

Special thanks to [Shiwei Liu](https://shiweiliuiiiiiii.github.io/), [Wanqi Yang](https://superone77.github.io/), and [Mei Xie](https://github.com/xiemeimeiaaa).
