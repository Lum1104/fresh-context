# Fresh Context

English | [中文](README_zh.md)

> Give coding agents a fresh context to rethink assumptions, verify their work, and improve the solution.
>
> After the first pass finishes, Fresh Context automatically starts a clean session with the original request and the existing workspace. The agent develops its own understanding, checks the earlier results, and can revise or replace the approach.

Supports **Claude Code** (`claude`), **GitHub Copilot CLI** (`copilot`), and **OpenAI Codex CLI** (`codex`).

On [**FAIBench**](https://arxiv.org/abs/2609.10226), resetting context for an independent second pass improved overall scores by **+3.37** and pushed an SSD kernel optimization task from `377.5x` to **`2587x`** speedup (**+15.73** points) — [see Results](#results).

---

## Why a Fresh Context

During multi-step tasks, coding agents often keep patching around an early flawed judgment, or abandon a promising direction after a single noisy failure. Built-in context compaction (`compact`) does not fix this: mistaken conclusions survive inside the summary and continue steering later edits.

Fresh Context arranges an explicit second look once the task finishes. Code changes and experimental records remain on disk, while conversation history is wiped so early hypotheses and conclusions have to stand up to independent verification.

---

## How the Loop Works

Each `/fresh` (or `$fresh`) run executes a fixed **two-round workflow** with **one context reset**:

```text
/fresh <task>  ($fresh <task> in Codex)
   │
   ▼
1. Execute Task (Session 1)
   │  Solves the task, captures a non-invasive pre-run Git snapshot,
   │  and logs hypotheses, commands, and experimental outputs on disk.
   ▼
2. Reset Context
   │  Stop hook closes Session 1; terminal supervisor launches a clean
   │  Session 2 with the original request while keeping workspace files.
   ▼
3. Rethink & Act (Session 2)
      Forms an independent view from the task and code first, verifies
      earlier claims, and refines, fixes, or replaces the solution.
```

- **Execute the task**: Round 1 completes the implementation while recording the verbatim request, candidate hypotheses, executed commands, and test outputs in the workspace.
- **Reset the context**: When Round 1 finishes, Fresh Context automatically closes the old session and starts a clean session with the original task, leaving existing code and records in place.
- **Re-evaluate and continue executing**: Round 2 reads the original task and source/diff *before* inspecting Round 1's analysis so it builds its own understanding first. Instead of passively reviewing, Round 2 has full space to act: it re-runs verification, fixes subtle flaws, or rolls back Round 1's edits to the pre-run baseline and implements a better approach.

---

## Quick Start

### Requirements
- macOS / Linux with Bash or Zsh, Python `>= 3.9` (standard library only)
- Claude Code (`claude`), GitHub Copilot CLI (`copilot`), or OpenAI Codex CLI (`codex`)

### 1. Install

```bash
# Claude Code
claude plugin install fresh --marketplace Lum1104/fresh-context

# GitHub Copilot CLI
copilot plugin install Lum1104/fresh-context

# OpenAI Codex CLI (trust plugin hooks when prompted on first launch)
codex plugin marketplace add Lum1104/fresh-context
codex plugin add fresh@fresh-context
```

### 2. Run a Task

Launch `claude`, `copilot`, or `codex` the same way you normally do, then prefix your request with `/fresh` or `$fresh`:

```text
# Claude Code / Copilot CLI
/fresh Diagnose and fix the connection leak in the pool under concurrent timeouts

# Codex CLI
$fresh Diagnose and fix the connection leak in the pool under concurrent timeouts
```

What happens when you run this:
- **First-run shell setup**: On your first invocation, if shell wrappers are not active yet, the agent automatically writes lightweight `claude` / `copilot` / `codex` wrapper functions to your shell configuration and asks you to reopen your terminal once before re-running the command. Zsh uses `$ZDOTDIR/.zshrc` when `ZDOTDIR` is set, otherwise `~/.zshrc`. Bash uses `~/.bashrc`, or an existing `~/.bash_profile` on macOS when `~/.bashrc` is absent.
- **Automatic Session 2 handoff & permissions**: In every wrapped terminal afterward, Round 1 runs under your normal CLI flags and approval settings. When Round 1 completes, the supervisor starts a fresh Session 2 with the original CLI launch-time permission and sandbox options, using the CLI’s normal configuration and approval flow. Session-specific approvals are not carried into the new session; additional approvals may be requested. Workspace records are archived on completion.

---

## Results

### What Rethinking Uncovers (SSD Kernel Optimization)

On a representative GPU kernel optimization task (SSD), an agent using standard context compaction (`compact`) plateaued at a **`377.5x`** speedup (score **48.23**), treating its initial implementation choices as settled.

Switching to Fresh Context (`clear` + critical Round 2 verification) allowed the clean session to inspect the kernel and profiling outputs without inheriting Round 1's assumptions. Round 2 uncovered **residual duplicate computation** and **CPU launch overhead** left behind by Round 1, revised the implementation, and raised speedup to **`2587x`** — lifting the final score from **48.23** to **63.96 (+15.73)**.

### FAIBench Evaluation

Evaluated on [**FAIBench**](https://arxiv.org/abs/2609.10226) (DeepSeek Flash, A100 80GB):

| Mechanism | Tasks | Before | After | Gain |
| :--- | :---: | ---: | ---: | ---: |
| Replace `compact` with `clear` (retain workspace records, reset context) | 4 | 63.78 | 66.16 | **+2.37** |
| Add critical re-evaluation prompt after `clear` | 8 | 69.28 | 72.65 | **+3.37** |

**When to use `/fresh`**: Multi-step debugging, performance optimization, and complex engineering tasks where early wrong turns or premature stop conditions are common. For quick single-file edits, run your CLI normally without `/fresh`.

---

## Workspace Records and Controls

During an active `/fresh` run, Fresh Context maintains three files in the project root so evidence survives the context reset without carrying over conversational bias:

| File | Purpose |
| :--- | :--- |
| `./task.md` | Verbatim original task and follow-up clarifications (append-only; never overwrites the original request) |
| `./draft.md` | Problem analysis, candidate hypotheses, exploration plan, and expected solution |
| `./log.md` | Executed commands, experimental outputs, code edits, and concrete falsification evidence for rejected directions |

### Archiving, Backup & Git Safety

- **Automatic archiving**: When Round 2 finishes (or when you clean manually), the three root files move into `.fresh-archive/`. `.fresh-archive/` is added to `.git/info/exclude` automatically without touching `git status` or `.gitignore`.
- **Pre-existing file protection**: If your project root already has `task.md`, `draft.md`, or `log.md`, Fresh Context backs them up before Round 1 and restores them after archiving.
- **Non-invasive Git baseline**: Round 1 records a pre-run Git snapshot without disturbing uncommitted user work, letting Round 2 inspect changes with the read-only `diff-baseline` command and make corrections through file-editing tools.

### Controls

- `/fresh:clean` (`$clean` in Codex): Abort the active workflow at any time, archive the three root files into `.fresh-archive/`, and reset state.
- `python3 -B ~/.fresh-context/scripts/fresh_supervisor.py status`: Inspect current Fresh Context state in the working directory.

---

## Uninstall

```bash
# Claude Code
claude plugin uninstall fresh

# GitHub Copilot CLI
copilot plugin uninstall fresh

# OpenAI Codex CLI
codex plugin remove fresh@fresh-context
codex plugin marketplace remove fresh-context
```

Once uninstalled from all CLIs, the shell wrapper functions in your shell configuration and `~/.fresh-context` are removed automatically.

---

## Development

### Directory Structure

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

### Running Tests

```bash
python3 -B -m unittest discover -s tests -v
```

## Acknowledgments

Special thanks to [Shiwei Liu](https://shiweiliuiiiiiii.github.io/), [Wanqi Yang](https://superone77.github.io/), and [Mei Xie](https://github.com/xiemeimeiaaa).
