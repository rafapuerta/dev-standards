# dev-standards

Claude Code marketplace with one plugin, **devflow**: a development standard for coding agents (see [`plugins/devflow/STANDARD.md`](plugins/devflow/STANDARD.md)). Every change is classified (T0–T3), planned with checkable acceptance criteria, verified, and reviewed by read-only subagents that did not write it. Hooks block lint errors, secrets, high-severity semgrep findings and AI attribution.

What it adds to every Claude Code session where it is installed:

| Piece | What it does |
|---|---|
| `guard.py` (PreToolUse) | blocks AI attribution in commits, PRs, issues, forge API calls and file edits; runs gitleaks on staged changes before `git commit` |
| `lint_file.py` (PostToolUse) | ruff (correctness rules only), shellcheck errors and the project eslint on each edited file; blocks on errors |
| `gate.py` (Stop) | gitleaks + semgrep ERROR on the files edited this session; reminder when UI changed without `ui-check` |
| skills | `devflow` (the flow), `plan-feature`, `plan-ui`, `ui-check` |
| agents (read-only) | `reviewer`, `qa`, `ui-critic`, `security` |

## Install

1. Tools. Any missing one is skipped with a warning, never blocking.

   | Tool | Linux | macOS | Windows |
   |---|---|---|---|
   | python 3 | usually present | `brew install python` | python.org installer (adds `python` to PATH) |
   | gitleaks, shellcheck | `apt install gitleaks shellcheck` | `brew install gitleaks shellcheck` | `winget install Gitleaks.Gitleaks`, `winget install koalaman.shellcheck` |
   | ruff, semgrep | `uv tool install ruff` / `uv tool install semgrep` | same | same (semgrep on native Windows is limited; use WSL if it fails) |
   | node + npm (for `ui-check`) | distro or nvm | `brew install node` | `winget install OpenJS.NodeJS.LTS` |

   On Windows the hooks run in Git Bash (install Git for Windows); without it Claude Code falls back to PowerShell and the hooks do not run. Turn off the `python.exe`/`python3.exe` App execution aliases (Settings → Apps) if Python is not from the Microsoft Store: the hooks skip those stubs, but a real Python must be on PATH.

2. Plugin:

   ```bash
   claude plugin marketplace add rafapuerta/dev-standards
   claude plugin install devflow@dev-standards
   python3 ~/.claude/plugins/cache/dev-standards/devflow/*/scripts/doctor.py   # what is missing
   ```

3. Add to `~/.claude/CLAUDE.md` so it applies to every repo, then restart Claude Code so the hooks load:

   ```markdown
   - Follow the `devflow:devflow` skill for any task that writes or changes code, scripts, config or UI.
   - No AI attribution in code, comments, commits, PRs, issues or docs.
   ```

   Drop the second line if your organisation requires AI disclosure (see below).

Optional plugins the standard uses when present: `modern-web-guidance` (`claude plugin marketplace add GoogleChrome/modern-web-guidance && claude plugin install modern-web-guidance@googlechrome`), `impeccable` (design critique) and `egm` (design-first flow). A code-index MCP such as CodeGraph helps the reviewers but is not required.

## Per-repo settings

A `.devflow.json` at the repo root. Each key is a human decision; say why in the commit that adds it.

```json
{
  "semgrep_ignore": ["<semgrep rule name or full id>"],
  "ai_attribution": "allow"
}
```

- `semgrep_ignore`: accept the risk of a semgrep rule in this repo.
- `ai_attribution`: `"allow"` turns the attribution guard off in this repo, for teams whose policy requires disclosing AI use. Default is forbidden. The guard refuses agent edits that set this key.

## Updating

Bump `version` in `plugins/devflow/.claude-plugin/plugin.json`, push, then on each host: `claude plugin marketplace update dev-standards && claude plugin update devflow@dev-standards`.

## Tests

```bash
cd plugins/devflow && uvx pytest -q tests
```

## License

MIT, see [LICENSE](LICENSE).
