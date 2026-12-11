# Fresh Context Root File Specifications (`task.md`, `draft.md`, `log.md`)

All three files reside in the **project root directory** during Round 1 and Round 2, and are automatically archived into `.fresh-archive/<run-id>/` when Round 2 completes.

Always retain `<!-- FRESH_CONTEXT_ARTIFACT: v1 -->` on line 1 of each file so Fresh Context distinguishes managed artifacts from pre-existing user files.

---

## 1. `./task.md` — Original Task & Constraints

```markdown
<!-- FRESH_CONTEXT_ARTIFACT: v1 -->
# Original Task & Constraints (`task.md`)

## Verbatim User Request

<exact user request>

## Clarified Constraints & Acceptance Criteria

- Explicit functional requirements and edge cases
- Non-goals / files that must not be touched
- Clarifications provided by the user during execution (append-only)
```

---

## 2. `./draft.md` — Problem Analysis, Hypotheses & Solution Plan

```markdown
<!-- FRESH_CONTEXT_ARTIFACT: v1 -->
# Problem Analysis, Hypotheses & Solution Plan (`draft.md`)

## 1. Problem Analysis & Key Observations

- Entry points, data flow, and relevant invariants inspected in source code.

## 2. Candidate Hypotheses

- **H1**: <hypothesis statement> — Status: `[CONFIRMED | REJECTED | UNTESTED]`
- **H2**: <hypothesis statement> — Status: `[CONFIRMED | REJECTED | UNTESTED]`

## 3. Exploration Plan & Expected Solution

- Root cause vs. symptom distinction
- Selected design, affected files, and edge cases to test
```

---

## 3. `./log.md` — Execution Ledger & Objective Evidence

```markdown
<!-- FRESH_CONTEXT_ARTIFACT: v1 -->
# Execution Ledger & Objective Evidence (`log.md`)

## 1. Chronological Actions & Experimental Results

1. `<command or edit>` -> `<exact key output / observation>`

## 2. Rejected Directions & Objective Falsification Evidence

- **Rejected H1**: Ran `<exact command>`; expected `<X>`, observed `<actual Y>`. Therefore H1 cannot explain `<symptom>`.

## 3. Verification Summary

- Test/build commands executed and exact pass/fail counts.

<!-- FRESH_STATUS: ROUND1_COMPLETE -->
```

### Valid `FRESH_STATUS` Trailers (last occurrence in `./log.md` wins)

- `<!-- FRESH_STATUS: IN_PROGRESS -->` — active work in progress
- `<!-- FRESH_STATUS: WAITING_FOR_USER -->` — pausing to await user answer without triggering context reset
- `<!-- FRESH_STATUS: ROUND1_COMPLETE -->` — Round 1 finished; ready for single context reset into Round 2
- `<!-- FRESH_STATUS: ROUND2_COMPLETE -->` — Round 2 critical review & verification finished; triggers automatic `.fresh-archive/` cleanup
