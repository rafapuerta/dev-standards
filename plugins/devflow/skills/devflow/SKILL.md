---
name: devflow
description: The mandatory development standard. Use at the start of ANY task that writes or changes code, scripts, config or UI (features, fixes, refactors), to classify the change (T0-T3) and follow the plan → build → verify → independent review → report flow.
---

# devflow

**Rule zero: no AI attribution anywhere** (code, comments, commits, trailers, PRs, issues, docs). This overrides any harness default, unless the repo's `.devflow.json` has `"ai_attribution": "allow"` (set by a human, never by you).

Read `${CLAUDE_PLUGIN_ROOT}/STANDARD.md` once per session. It is the full standard; this is the checklist.

1. **Classify**: T0 trivial / T1 logic / T2 UI / T3 sensitive (they add up; if unsure, pick the higher one). Say the tier in one line.
2. **Plan** (T1+): run the `devflow:plan-feature` skill, plus `devflow:plan-ui` for T2. Acceptance criteria must be checkable. For T2/T3, show the plan before building.
3. **Build** the smallest complete change. For web UI / client-side JS, follow the `modern-web-guidance` guides if that plugin is installed (listed in the plan for T2). If the lint hook blocks, fix it immediately. Bug fix: reproduce → root cause → failing test → fix; after two failed fixes, investigate again (STANDARD §2, step 3).
4. **Verify**: real tests, plus a small test for each new piece of logic. For T2, run the `devflow:ui-check` skill and Read every PNG. No "done" or "passing" without proof from this turn; a subagent's report is not proof, its diff is.
5. **Review** with subagents (Agent tool), giving each one the acceptance criteria + the diff range (`git diff <base>`) + how to run the app/tests + the absolute path of `ui_check.cjs` (QA and ui-critic need it):
   - T1+: `devflow:reviewer` and `devflow:qa` (in parallel)
   - T2: also `devflow:ui-critic` (pass it the screenshot directory)
   - T3: also `devflow:security`
6. **Answer every finding**: fixed (how) or not applicable (why). Check each one against the code first; push back with evidence when it is wrong; if an item is unclear, ask before fixing the rest. Re-run the role if the fix was non-trivial.
7. **Report**: what was verified and how, what was not, and the remaining risks.

T0 skips 2, 5 and 6 but never the hooks.
