---
name: ui-check
description: Render a page at phone/tablet/desktop with Playwright, run axe-core accessibility checks, catch console/network errors and horizontal overflow, and save screenshots to look at. Use after any UI change (T2) and before the ui-critic review.
---

# ui-check

```bash
node "${CLAUDE_PLUGIN_ROOT}/skills/ui-check/ui_check.cjs" <url> [--storage-state state.json] [--wait ms] [--out dir]
```

- The first run installs `playwright` and `axe-core` into `~/.cache/devflow/node` (once).
- It writes `phone.png`, `tablet.png` and `desktop.png` (full page, scale 1) to the directory it prints, and prints axe serious/critical violations, console errors, failed requests, HTTP ≥ 400 and horizontal overflow.
- The exit code is 1 on critical axe violations or a page that fails to load.
- It updates the stamp that clears the Stop gate's "UI changed" reminder.

For pages behind a login, create a storage state once with Playwright (log in, then `context.storageState({path})`) and pass `--storage-state`. Never print or commit it.

**Then you must:**
1. Read each PNG with the Read tool and write down what is visibly wrong: overlap, clipping, misalignment, unreadable contrast, empty or broken states, inconsistent spacing.
2. Fix the blockers that ui-check reported, or justify them.
3. Hand the screenshot directory, the URL and the UI acceptance criteria to the `devflow:ui-critic` agent.

Test more than the happy path when the plan lists other states (empty, error): load them through URLs or fixtures and run ui-check on each.
