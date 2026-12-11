---
name: clean
description: Archives any active or leftover root task.md, draft.md, and log.md files into .fresh-archive/, restores backed-up user files, and resets Fresh Context state (/fresh:clean or $clean).
---

# Fresh Context — Archive & Clean (`/fresh:clean` / `$clean`)

Locate `../../scripts/fresh_engine.py` relative to this `SKILL.md` file and run:

```bash
python3 -B "<plugin-root>/scripts/fresh_engine.py" clean
```

Confirm to the user that the workspace root has been cleaned and report the `.fresh-archive/` path if files were archived.
