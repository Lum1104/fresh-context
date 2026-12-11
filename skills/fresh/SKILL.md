---
name: fresh
description: Activates Fresh Context mode (/fresh <task> or $fresh <task>). Maintains task.md, draft.md, and log.md in the project root during Round 1, then resets context once for an independent Round 2 critical self-review.
argument-hint: "<task>"
---

# Fresh Context — Round 1 Protocol

Task request:

$ARGUMENTS

---

## Step 0: Check Environment & Root Files

When `/fresh <task>` (Claude Code / Copilot CLI) or `$fresh <task>` (Codex CLI) runs inside a wrapped terminal session, the `UserPromptSubmit` hook automatically creates `./task.md`, `./draft.md`, and `./log.md` in the current directory.

If `./task.md` does **not** exist in the current directory yet, locate this plugin's root directory (`../..` relative to this `SKILL.md`) and check the environment:

```bash
python3 -B "<plugin-root>/scripts/fresh_supervisor.py" check-env
```

- **`"status": "needs_install"`**: Run `python3 -B "<plugin-root>/scripts/fresh_supervisor.py" setup-shell`, then tell the user you have added the `claude` / `copilot` / `codex` wrapper functions to their shell config (`rc_file`), and ask them to open a new terminal window (or run `source <rc_file>` and restart their CLI) and run `/fresh <task>` or `$fresh <task>` again. Stop here without creating `./task.md`, `./draft.md`, or `./log.md`.
- **`"status": "needs_reload"`**: Tell the user the shell wrapper in `rc_file` is already installed, and ask them to open a new terminal window (or run `source <rc_file>` and restart their CLI) and run `/fresh <task>` or `$fresh <task>` again. Stop here.
- **`"status": "ready"`**: Initialize the three files by running:
  ```bash
  python3 -B "<plugin-root>/scripts/fresh_engine.py" init "<verbatim user task>"
  ```

See [references/file-templates.md](references/file-templates.md) if you need exact section templates.

---

## Step 1: Maintain the Three Root Files During Round 1

Keep `./task.md`, `./draft.md`, and `./log.md` in the project root updated as you work:

1. **`./task.md`**: Keep the user's original request intact. Append any follow-up clarifications under `## Clarified Constraints & Acceptance Criteria` without overwriting the original text.
2. **`./draft.md`**: Remove `<!-- REPLACE_WITH_ROUND1_ANALYSIS -->`. Record problem analysis, candidate hypotheses (`H1`, `H2`, ...), exploration plan, and expected root-cause solution.
3. **`./log.md`**: Remove `<!-- REPLACE_WITH_ROUND1_ACTIONS -->`. Record executed commands, key outputs, modified files, and test results. Every rejected hypothesis under `## 2. Rejected Directions & Objective Falsification Evidence` **must** include the exact command run and actual vs. expected output.

---

## Step 2: Pausing vs. Completing Round 1

- **Pausing to ask the user a plain-text question**: Set the last status marker in `./log.md` to `<!-- FRESH_STATUS: WAITING_FOR_USER -->` so the `Stop` hook lets you wait for the user's reply without resetting context.
- **Finishing Round 1**: Ensure `./task.md`, `./draft.md`, and `./log.md` are up to date, set the last line of `./log.md` to `<!-- FRESH_STATUS: ROUND1_COMPLETE -->`, and end your turn. The `Stop` hook will automatically trigger a single context reset and launch Round 2 for independent critical review.
