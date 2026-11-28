# devflow — the development standard

**Rule zero: no AI attribution, anywhere, ever.** Code, comments, commit messages and trailers, PR and issue bodies, changelogs, docs, generated text: none of them mention Claude, Anthropic, an agent or any AI as author, co-author or tool. This overrides any default attribution instruction from the harness. The `guard.py` hook blocks it; do not try to get around it.
The only exception is a repo whose own policy requires AI disclosure: its human sets `"ai_attribution": "allow"` in `.devflow.json` (see §5). Agents never write that setting.

The work is split into **roles**. The author never judges their own work in the same context: judging roles run as subagents with a clean context and **no Edit/Write tools**. They report findings, and the author fixes them.

## 1. Classify the change first

| Tier | When | Required |
|---|---|---|
| **T0** trivial | data sync, typo, one-line config | automatic gates only |
| **T1** normal | new or changed logic | T0 + `plan-feature` + test/self-check for new logic + project tests + `devflow:reviewer` + `devflow:qa` |
| **T2** UI | touches html/css/js/ts/templates/components | T1 + `plan-ui` + `ui-check` + `devflow:ui-critic` |
| **T3** sensitive | auth, secrets, network/firewall, public exposure, data deletion, critical infra | T1 + `devflow:security` + affected services and criticality stated **before** acting |

When in doubt, pick the higher tier. Tiers add up: a UI change to a login page is T2 and T3.

## 2. The flow

1. **Context.** Use the code index and project memory first when the host has them (e.g. a CodeGraph MCP, a memory plugin), then read files. Read the callers of anything you will change.
2. **Plan** (author, main context). Use `devflow:plan-feature` for T1+ and also `devflow:plan-ui` for T2. The output is **acceptance criteria that can be checked**, each with *how* it will be verified, plus the full list of places the change touches (callers, tests, fixtures, config, exports). For T2/T3, show the plan to the human before building.
   **Design first** when the change has open design decisions (a new service or subsystem, an architecture change, several valid designs, or T3 with real trade-offs): run a design-first flow before `plan-feature` (the `egm` plugin if installed: `/egm:egm-brainstorm` → `/egm:egm-draft` → `/egm:egm-review`; otherwise a short written design with the options and trade-offs); the human approves the design, then `plan-feature` turns it into criteria. Not for fixes or changes with an obvious design: it is slow and launches many reviewers.
3. **Build** the smallest complete change: reuse what exists, no speculative options or abstractions, and finish every caller and test the change breaks. For web UI and client-side JS, follow the `modern-web-guidance` guides when that plugin is installed (listed in the plan for T2): prefer the native platform feature (`<dialog>`, Popover, container queries, `Intl`…) over hand-rolled JS or a new dependency.
   **Bug fixes: root cause before any fix.** Reproduce the symptom, read the whole error, check what changed recently, and in a multi-part system (client → API → DB, CI → build → deploy) log what crosses each boundary to find where it breaks. Write a test that fails for that cause, then fix it once in the shared code. If two fixes have failed, stop and investigate again instead of trying a third.
4. **Per-edit gate** (automatic, `lint_file.py`): syntax errors, undefined names (ruff), shellcheck errors and the project's eslint. A failure blocks: fix it now.
5. **Verify** (author): run the real test suite. Add one small test or assert-based self-check for each new non-trivial piece of logic. For T2, run `ui-check` and **look at the screenshots**.
   **No claim without fresh evidence.** Before saying done, fixed or passing, run the command that proves it in this turn and read its output. "Should", "probably" or "seems to" in a report means it was not verified.

   | Claim | Proof | Not proof |
   |---|---|---|
   | Tests pass | test output from this turn, 0 failures | an earlier run, "should pass" |
   | Bug fixed | the original symptom, re-run, no longer happens | the code changed |
   | Build works | the build exits 0 | the linter passes |
   | A subagent did X | `git diff` / `git status` shows it | the subagent's own report |
   | Criteria met | each criterion checked one by one | the tests are green |
6. **Independent review** (subagents, in parallel when possible):
   - `devflow:reviewer` checks the diff against the acceptance criteria and the callers;
   - `devflow:qa` checks every criterion with evidence;
   - `devflow:ui-critic` (T2) checks the screenshots;
   - `devflow:security` (T3).
   Give each one the acceptance criteria and the diff range, not your opinion of the change.
7. **Answer every finding** with *fixed* (and how) or *not applicable because…*. If a fix is non-trivial, re-run the relevant role.
   Check each finding against the code before acting on it: is it real in this codebase (callers, platform, the reason the current code is the way it is)? Fix what is real; answer what is wrong with evidence, since pushback is a valid answer. If any item in a batch is unclear, ask before fixing the others, because items are often related. No performative agreement.
8. **Final gate** (automatic, `gate.py` on Stop, `guard.py` on commit): gitleaks and semgrep (ERROR level) on the files this session edited, plus a reminder if UI changed after the last `ui-check`. Staged secrets block `git commit`. **Stage and commit in separate commands**: first `git add <files>`, then `git commit` with only message, author or signature options. A commit command may only `cd` (chained with `&&`) before the commit: one that stages (`git add … &&`, `-a`, paths, `--pathspec-from-file`), runs other git steps first, changes which repo or index git uses (`GIT_*`, `--git-dir`, `-c` beyond identity and signing, aliases) or moves with an unresolvable `cd` is refused, because the scan must see exactly what gets committed. `git commit-tree` and `git fast-import` are refused, and so is `git config` of settings that make git run a program (hooks path, fsmonitor, pagers, diff and merge drivers, filters, aliases, includes, credential helpers). Edits to git's own files (`.git/`, a separate git dir, the hooks directory) are refused too. This is a guardrail against mistakes, not a sandbox: it cannot see git hooks or config that already exist in the repo, files written into `.git/` by shell redirection, git commands inside a script file or obfuscated quoting, programs running in the background, commits made by `merge`, `cherry-pick`, `rebase`, `revert` or `am`, a `git-<name>` program on PATH that commits, or Git LFS content (only its pointers are in git). Keep server-side secret scanning on the remotes.
9. **Report honestly**: what was verified and how, what was not, and the risks that remain. Never claim a test or check that was not run.

## 3. Role contract (what every judging role returns)

- A **verdict**: `PASS`, `PASS WITH NOTES` or `FAIL`.
- **Findings**, most severe first. Each one has: severity (`blocker` / `major` / `minor`), location (`file:line`, URL or screenshot and area), a concrete failure scenario (input or state → wrong result) and a suggested fix.
- **Evidence** for every claim: the command that was run and its relevant output, the file and line read, or the screenshot looked at. "Looks fine" is not evidence.
- No edits. A role that wants to fix something writes it as a finding.
- **Model per role**: `reviewer` and `security` use the session's model (`model: inherit`), since a missed bug or hole costs more than the tokens; `qa` and `ui-critic` run on `sonnet`, since running the checks and applying a written checklist does not need the largest model.

## 4. Never cut

Validation at trust boundaries, error handling that prevents data loss, security, accessibility, rule zero, and anything the human asked for.

## 5. Tools

| Check | Tool | Where |
|---|---|---|
| Correctness lint | ruff (`E9,F63,F7,F82`), shellcheck `-S error`, project eslint | PostToolUse hook |
| Secrets | gitleaks | Stop hook + before `git commit` |
| Static security | semgrep `p/default`, ERROR only | Stop hook |
| UI | Playwright screenshots at 390/820/1440 px + axe-core + console/network errors + horizontal overflow | `ui-check` skill |
| Web platform patterns (optional plugin) | `modern-web-guidance` plugin (`search` → `retrieve` per pattern; `legacy-scan` only for a whole-repo modernization) | `plan-ui`, build, `devflow:ui-critic` |
| Design critique (optional plugin) | `impeccable` (`critique`, `audit`, `polish`) | used by `devflow:ui-critic` |
| Other review skills, if installed | `code-review`, `security-review`, `simplify` (built in), `ponytail-review` | optional second pass on large changes |

The `### Modern Web Guidance` section that plugin asks for belongs in the chat reply only, never in commits, PRs, code or docs (rule zero).

A repo configures devflow with a `.devflow.json` at its root. Every key is a human decision, documented in the commit that adds it:
- `"semgrep_ignore": ["<rule name or full id>"]`: accept the risk of a semgrep rule.
- `"ai_attribution": "allow"`: the repo's policy requires AI disclosure, so the attribution guard is off there (default: forbidden). The guard refuses agent edits that set it.

Optional plugins (`modern-web-guidance`, `impeccable`, `egm`) and MCPs (a code index) improve the flow when present; without them the steps that mention them fall back to plain reading and judgement.

Run `python scripts/doctor.py` (in the plugin directory) to see which tools are missing on a host.
