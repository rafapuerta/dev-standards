"""Report which devflow tools are installed. Exit 1 if a required one is missing (optional plugins never fail it)."""
import os
import shutil
import sys

HINTS = {
    "python": "required to run the hooks",
    "ruff": "uv tool install ruff",
    "semgrep": "uv tool install semgrep",
    "gitleaks": "apt/brew/winget install gitleaks  (or the release binary from github.com/gitleaks/gitleaks)",
    "shellcheck": "apt/brew/winget install shellcheck",
    "node": "required by ui-check (it installs playwright + axe-core into ~/.cache/devflow on first run)",
    "npm": "required by ui-check",
}

missing = 0
for tool, hint in HINTS.items():
    path = shutil.which(tool) or (shutil.which("python3") if tool == "python" else None)
    print(f"{'OK  ' if path else 'MISS'} {tool:<11} {path or hint}")
    missing += not path
deps = os.path.join(os.path.expanduser("~"), ".cache", "devflow", "node", "node_modules")
print(f"{'OK  ' if os.path.isdir(os.path.join(deps, 'axe-core')) else 'LATER'} ui-check deps {deps}")
try:
    with open(os.path.join(os.path.expanduser("~"), ".claude", "plugins", "installed_plugins.json"), encoding="utf-8") as f:
        installed = f.read()
except OSError:
    installed = ""
OPTIONAL = {  # used by the standard when present, skipped when absent
    "modern-web-guidance@": "claude plugin marketplace add GoogleChrome/modern-web-guidance && claude plugin install modern-web-guidance@googlechrome",
    "impeccable@": "design critique lenses for devflow:ui-critic",
    "egm@": "design-first flow for changes with open design decisions",
}
for key, hint in OPTIONAL.items():
    print(f"{'OK  ' if key in installed else 'OPT '} {key[:-1]} plugin  {'' if key in installed else hint}")
print("INFO a code-index MCP (e.g. CodeGraph) and a memory plugin are used when present; not checked here")
sys.exit(1 if missing else 0)
