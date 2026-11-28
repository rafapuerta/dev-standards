# dev-standards

A Claude Code marketplace with one plugin, **devflow**: a development standard for coding agents.

Agents are fast, but left alone they plan in their head, mark their own homework, say "done" without running anything, and sometimes commit a token or an "AI-generated" trailer. devflow turns a small set of engineering habits into something the agent cannot skip:

- every change is **classified** by risk and **planned** with acceptance criteria that can be checked;
- the work is **verified** with real commands, not described;
- it is **reviewed by subagents that did not write it** and cannot edit it;
- **hooks** block what must never happen: syntax errors, secrets, high-severity semgrep findings and AI attribution.

The full rules live in [`plugins/devflow/STANDARD.md`](plugins/devflow/STANDARD.md). This README explains how the pieces fit together.

## Contents

- [How it works](#how-it-works)
- [The flow](#the-flow)
- [Tiers](#tiers)
- [Roles: skills and subagents](#roles-skills-and-subagents)
- [Hooks](#hooks)
- [Committing with devflow](#committing-with-devflow)
- [What it does not do](#what-it-does-not-do)
- [Install](#install)
- [Per-repo settings](#per-repo-settings)
- [Repository layout](#repository-layout)
- [Development](#development)

## How it works

devflow has three layers. Each one covers what the others cannot.

```mermaid
flowchart LR
    subgraph Rules["1 · Rules (skills)"]
        S1[devflow: the flow]
        S2[plan-feature / plan-ui]
        S3[ui-check]
    end
    subgraph Roles["2 · Roles (read-only subagents)"]
        A1[reviewer]
        A2[qa]
        A3[ui-critic]
        A4[security]
    end
    subgraph Gates["3 · Gates (hooks)"]
        H1[guard.py<br/>before each command / edit]
        H2[lint_file.py<br/>after each edit]
        H3[gate.py<br/>when the turn ends]
    end
    Rules --> Roles
    Rules --> Gates
```

| Layer | What it is | Can the agent skip it? |
|---|---|---|
| **Rules** | Skills the agent loads at the start of a coding task: how to classify, plan, build, verify, review and report. | It is instructed not to; nothing enforces it mechanically. |
| **Roles** | Subagents with a clean context and no Edit/Write tools. They judge the change against the acceptance criteria and return a verdict with evidence. | The flow requires them per tier; the author must answer every finding. |
| **Gates** | Python hooks that Claude Code runs around tool calls. They exit with code 2 to block. | No. They run whatever the agent intends, and fail closed when they crash. |

The split is deliberate: the author never judges its own work in the same context, and the few things that must never happen are not left to judgement.

## The flow

```mermaid
flowchart TD
    C[1 · Context<br/>code index, memory, callers] --> K{Classify<br/>T0–T3}
    K -->|T0| B
    K -->|T1+| P[2 · Plan<br/>plan-feature, + plan-ui for T2]
    P -->|open design decisions| D[Design first<br/>egm or a short written design]
    D --> P
    P -->|T2/T3: shown to the human| B[3 · Build<br/>smallest complete change]
    B --> L[4 · Per-edit gate<br/>lint_file.py]
    L --> V[5 · Verify<br/>real tests, ui-check for T2]
    V --> R[6 · Independent review<br/>subagents in parallel]
    R --> F[7 · Answer every finding<br/>fixed, or not applicable because…]
    F -->|non-trivial fix| R
    F --> G[8 · Final gate<br/>gate.py, guard.py on commit]
    G --> E[9 · Report<br/>verified, not verified, risks]
```

1. **Context.** Use the code index and project memory when the host has them, then read files. Read the callers of anything that will change.
2. **Plan.** `plan-feature` produces numbered acceptance criteria, each with how it will be verified, plus the full touch list (callers, tests, fixtures, config, exports), out of scope, test plan and risks. T2 adds `plan-ui`. For T2 and T3 the plan is shown to the human before building. When the change has open design decisions (a new subsystem, several valid designs), a design-first step comes before the plan.
3. **Build.** The smallest change that is complete: reuse what exists, no speculative options, finish every caller and test the change breaks. Bug fixes start from a reproduced symptom and a root cause, with a failing test before the fix; after two failed fixes, investigate again instead of trying a third.
4. **Per-edit gate.** `lint_file.py` runs after every edit and blocks on real errors.
5. **Verify.** Run the real test suite and add a small test for each new piece of logic. **No claim without fresh evidence**: "tests pass" needs test output from this turn, "bug fixed" needs the original symptom re-run, and a subagent's report is not proof of what it did (its diff is). For UI, run `ui-check` and look at the screenshots.
6. **Independent review.** The roles for the tier run as subagents, in parallel, each given the acceptance criteria and the diff range, not the author's opinion.
7. **Answer every finding** with *fixed (how)* or *not applicable because…*, after checking it against the code. Pushback with evidence is a valid answer. A non-trivial fix sends the change back to the role.
8. **Final gate.** `gate.py` when the turn ends, `guard.py` on every commit.
9. **Report honestly**: what was verified and how, what was not, and the risks left.

## Tiers

| Tier | When | What runs |
|---|---|---|
| **T0** trivial | data sync, typo, one-line config | hooks only |
| **T1** logic | new or changed logic | T0 + `plan-feature` + tests + `reviewer` + `qa` |
| **T2** UI | pages, components, templates, client JS/CSS | T1 + `plan-ui` + `ui-check` + `ui-critic` |
| **T3** sensitive | auth, secrets, network, public exposure, data deletion, critical infrastructure | T1 + `security`, with affected services and criticality stated before acting |

Tiers add up (a UI change to a login page is T2 and T3). When in doubt, the higher tier wins.

## Roles: skills and subagents

### Skills (run in the author's context)

| Skill | Role | Produces |
|---|---|---|
| `devflow` | The checklist the agent follows for any code, script, config or UI change. Points to `STANDARD.md`. | The tier, then the flow above. |
| `plan-feature` | Feature planner, before any code is written. | Goal, acceptance criteria with how each is verified (including a failure path), touch list, out of scope, test plan, risks, tier. |
| `plan-ui` | UI planner for T2. Learns the existing design language first. | User tasks, hierarchy, every state (empty, loading, error, no permission, long content, success), layout at 390/820/1440 px, interaction and focus, accessibility targets, reuse list, UI acceptance criteria. |
| `ui-check` | Renders a page with Playwright. | `phone.png`, `tablet.png`, `desktop.png`, axe-core serious/critical violations, console errors, failed requests, horizontal overflow. Exit 1 on critical violations. |

### Subagents (judging roles, read-only)

None of them has Edit or Write. Bash is for read-only commands, tests and scanners. What they want changed comes back as a finding.

| Agent | Runs at | Model | Checks |
|---|---|---|---|
| `reviewer` | T1+ | session model (`inherit`) | correctness against each criterion, broken callers, data safety, security basics, load (N+1, unbounded reads, missing timeouts), tests that would fail without the change, excess code, AI attribution |
| `qa` | T1+ | `sonnet` | each criterion turned into test cases (happy path, failure path, boundaries), run for real: test suite, CLI, HTTP, Playwright; nearby regressions. A case with no executed command counts as not tested. |
| `ui-critic` | T2 | `sonnet` | the screenshots against the product's own design system: task hierarchy, layout per breakpoint, typography, contrast (APCA), states, consistency, accessibility, copy, native platform features, and a list of "slop tells" (generic gradients, emoji icons, glowing pills…) with their usual fix |
| `security` | T3 | session model (`inherit`) | secrets, authn/authz, untrusted input, exposure, destructive paths, dependencies, blast radius, plus semgrep and gitleaks. A finding is either an **attack** (lower-trust actor, input, missing control, boundary crossed, concrete result) or an **accident** (data loss or a critical outage without a full recovery path); severity follows the impact shown. |

`reviewer` and `security` use the session's model because a missed bug or hole costs more than the tokens; `qa` and `ui-critic` follow a written procedure and run on a smaller model.

Every role returns the same contract:

```
VERDICT: PASS | PASS WITH NOTES | FAIL
FINDINGS (most severe first): severity, location, a concrete failure scenario, evidence (command + output, file:line, screenshot), fix
NOT CHECKED: what it could not verify, and why
```

"Looks fine" is not evidence.

## Hooks

All hooks are Python 3.8+ scripts started by a small launcher that finds `python3` or `python`. A missing tool (gitleaks, semgrep, shellcheck, ruff) is skipped with a warning, never a silent pass. A hook that crashes blocks (exit 2) instead of letting the action through.

### `guard.py` — before every Bash command and file edit

- **AI attribution.** Blocks `Co-Authored-By` trailers naming an AI, "generated with/by" lines and similar, in commit messages, `-F` files, tags, notes, PR/issue/release commands, forge API calls and file content. A repo whose own policy requires disclosure can turn this off (see [per-repo settings](#per-repo-settings)); the guard refuses agent edits that change that setting.
- **Secrets on commit.** See [Committing with devflow](#committing-with-devflow).
- **Git's own files.** Refuses Edit/Write inside `.git` (any case), a separate git dir and the hooks directory, because hooks and config there run on the next git command.
- **Config that runs programs.** Refuses `git config` of settings that make git run a program (hooks path, fsmonitor, pagers, diff/merge drivers, filters, aliases, includes, credential helpers…), in any command.

### `lint_file.py` — after every edit

Correctness only, so editing a legacy file never forces unrelated clean-ups: ruff with `E9,F63,F7,F82` (syntax errors, broken comparisons, misplaced statements, undefined names), `shellcheck -S error`, and the project's own eslint when the repo has a config. An error blocks and is shown to the agent to fix immediately.

### `gate.py` — when the turn ends

Over the files **this session** edited (not the whole dirty tree): gitleaks, semgrep `p/default` at ERROR severity, and a reminder when UI files changed after the last `ui-check`. It blocks once per stop attempt and does not repeat the same findings.

## Committing with devflow

The secret scan runs before the command, so it must see exactly what will be committed. Stage and commit in **separate** commands:

```bash
git add src/app.py tests/test_app.py
```

```bash
git commit -m "fix: handle empty input"
```

The commit command may only `cd` (chained with `&&`) before the commit, and use message, author or signature options. The guard then scans the real index once per repository: a text diff with no textconv or external drivers (repo attributes cannot hide a file), added lines only (a commit that removes a secret is allowed), with gitleaks run outside the repo (the repo's `.gitleaks.toml` and `.gitleaksignore` do not apply). An inline gitleaks "allow" comment in the added lines is refused, since it would hide a secret from the scan.

| Refused | Why | Instead |
|---|---|---|
| `git add x && git commit …` | the add runs after the scan | two commands |
| `git status && git commit …` | read-only git steps can still run repo-configured programs | run them first, separately |
| `git commit -a`, `git commit -m x file`, `--pathspec-from-file` | the commit stages by itself | `git add` first |
| `GIT_DIR=…`, `--git-dir`, `-c core.hooksPath=…`, aliases that commit | they change what or where git commits | plain `git commit` |
| a bare `cd`, `cd -`, `cd` in a subshell, `CDPATH` | the scanned directory may not be the one committed | `cd ./dir && git commit …` |
| `git commit -F - <<EOF` whose body has lines starting with `$` | heredoc bodies are parsed as shell | `-m "$(cat <<'EOF' … EOF)"` or `-F file` |
| `git commit-tree`, `git fast-import` | plumbing that writes commits | `git commit` |

Every refusal says what to do instead.

## What it does not do

devflow is a guardrail against mistakes, not a sandbox against a hostile process. It does not see git hooks or config that already exist in a repo, files written into `.git` by shell redirection, git commands hidden in script files or obfuscated quoting, background processes, commits made by `merge`, `cherry-pick`, `rebase`, `revert` or `am`, or Git LFS content. Keep secret scanning on your remotes too.

The review by subagents is part of the written standard; no hook can prove it happened. The UI reminder counts any `.js`/`.ts` file as UI, backend code included.

## Install

1. **Tools.** Any missing one is skipped with a warning.

   | Tool | Linux | macOS | Windows |
   |---|---|---|---|
   | python 3.8+ | usually present | `brew install python` | python.org installer (adds `python` to PATH) |
   | gitleaks, shellcheck | `apt install gitleaks shellcheck` | `brew install gitleaks shellcheck` | `winget install Gitleaks.Gitleaks`, `winget install koalaman.shellcheck` |
   | ruff, semgrep | `uv tool install ruff` / `uv tool install semgrep` | same | same (semgrep on native Windows is limited; use WSL if it fails) |
   | node + npm (for `ui-check`) | distro or nvm | `brew install node` | `winget install OpenJS.NodeJS.LTS` |

   On Windows the hooks run in Git Bash (install Git for Windows); without it Claude Code falls back to PowerShell and the hooks do not run. Turn off the `python.exe`/`python3.exe` App execution aliases (Settings → Apps) if your Python is not from the Microsoft Store.

2. **Plugin.**

   ```bash
   claude plugin marketplace add rafapuerta/dev-standards
   claude plugin install devflow@dev-standards
   python3 ~/.claude/plugins/cache/dev-standards/devflow/*/scripts/doctor.py   # shows what is missing
   ```

3. **Global instructions.** Add to `~/.claude/CLAUDE.md` so it applies to every repo, then restart Claude Code so the hooks load:

   ```markdown
   - Follow the `devflow:devflow` skill for any task that writes or changes code, scripts, config or UI.
   - No AI attribution in code, comments, commits, PRs, issues or docs.
   ```

   Drop the second line if your organisation requires AI disclosure.

**Optional plugins** the standard uses when present:

- `modern-web-guidance`: native web platform patterns for UI work (`claude plugin marketplace add GoogleChrome/modern-web-guidance && claude plugin install modern-web-guidance@googlechrome`);
- `impeccable`: design critique for `ui-critic`;
- `egm`: the design-first flow (brainstorm → draft → review);
- a code-index MCP such as CodeGraph helps planning and the reviewers.

`doctor.py` lists each tool as `OK`, `MISS` or `OPT`.

## Per-repo settings

A `.devflow.json` at the repository root. Each key is a human decision; say why in the commit that adds it.

```json
{
  "semgrep_ignore": ["<semgrep rule name or full id>"],
  "ai_attribution": "allow"
}
```

- `semgrep_ignore`: accept the risk of a semgrep rule in this repo.
- `ai_attribution`: `"allow"` turns the attribution guard off in this repo, for teams whose policy requires disclosing AI use. The default is forbidden. Agents cannot set it.

## Repository layout

```
.claude-plugin/marketplace.json      the marketplace (one plugin)
plugins/devflow/
├── STANDARD.md                      the full standard
├── .claude-plugin/plugin.json       name and version
├── skills/
│   ├── devflow/                     the flow (checklist)
│   ├── plan-feature/                feature planner
│   ├── plan-ui/                     UI planner
│   └── ui-check/                    Playwright + axe-core runner (ui_check.cjs)
├── agents/                          reviewer, qa, ui-critic, security
├── hooks/
│   ├── hooks.json                   which hook runs on which event
│   ├── guard.py                     PreToolUse: attribution, commit scan, git internals
│   ├── lint_file.py                 PostToolUse: correctness lint
│   ├── gate.py                      Stop: secrets, semgrep, UI reminder
│   └── common.py                    shared helpers (run, block, repo config)
├── scripts/doctor.py                checks the tools on this host
└── tests/test_hooks.py              runs each hook as Claude Code does
```

## Development

```bash
cd plugins/devflow && uvx pytest -q tests
```

The tests feed each hook the same JSON Claude Code sends and check the exit code and message, including the bypass attempts the guard must refuse.

To release, bump `version` in `plugins/devflow/.claude-plugin/plugin.json` and push. On each host: `claude plugin marketplace update dev-standards && claude plugin update devflow@dev-standards`, then restart Claude Code.

## Acknowledgements

Some rules are adapted, in our own words, from other projects:
- the evidence table, root-cause debugging and handling of review findings, from [Superpowers](https://github.com/obra/superpowers) by Jesse Vincent (MIT);
- the five-part finding test and severity anchors in the security role, from Cloudflare's [security-audit skill](https://github.com/cloudflare/security-audit-skill) (MIT);
- the slop tells in the UI critic, from [unslop](https://github.com/heydamir/unslop) by Damir Sokolovsky ([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), changed and condensed).

## License

MIT, see [LICENSE](LICENSE).
