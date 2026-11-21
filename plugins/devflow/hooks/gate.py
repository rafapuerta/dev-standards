"""Stop: final gate over the files THIS session edited (not the whole dirty tree).

Blocks once per stop attempt (stop_hook_active breaks the loop) when:
  - gitleaks finds a secret in an edited file,
  - semgrep reports an ERROR-severity finding in an edited file,
  - UI files were edited after the last ui-check run.
"""
import hashlib
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import STATE_DIR, UI_EXT, UI_STAMP, block, edited_files, have, load_input, repo_config, run, warn_missing  # noqa: E402

SEMGREP_EXT = {".py", ".js", ".jsx", ".mjs", ".ts", ".tsx", ".sh", ".go", ".java", ".php", ".rb", ".html", ".yml", ".yaml", ".json", ".tf", ".dockerfile"}


def secrets(files):
    if not have("gitleaks"):
        return warn_missing("gitleaks")
    hits = []
    for f in files:
        rc, out = run(["gitleaks", "detect", "--no-git", "--no-banner", "--redact", "-v", "-s", f], timeout=60)
        if rc not in (0, None):
            # Keep only stable fields: the raw output has timings, which would defeat the no-nag digest.
            keep = [ln.strip() for ln in out.splitlines() if ln.strip().split(":")[0] in ("RuleID", "File", "Line", "Secret")]
            hits.append("\n".join(keep) or f"{f}: leak found")
    return hits


def semgrep(files):
    files = [f for f in files if os.path.splitext(f)[1].lower() in SEMGREP_EXT or os.path.basename(f).lower() == "dockerfile"]
    if not files:
        return []
    if not have("semgrep"):
        return warn_missing("semgrep")
    rc, out = run(["semgrep", "scan", "--config", "p/default", "--metrics", "off", "--severity", "ERROR",
                   "--json", "--quiet", "--disable-version-check", *files], timeout=180)
    if rc is None:
        return []  # offline / timeout: not the author's fault, do not block
    try:
        results = json.loads(out[out.find("{"):]).get("results", [])
    except ValueError:
        return []
    return [f"{r['path']}:{r['start']['line']} {r['check_id'].split('.')[-1]}: {r['extra']['message'][:200]}"
            for r in results if not ignored(r["check_id"], r["path"])]


def ignored(check_id, path):
    """A repo opts out of a rule (accepted risk) with .devflow.json: {"semgrep_ignore": ["<rule name or full id>"]}."""
    rules = repo_config(path).get("semgrep_ignore", [])
    return check_id in rules or check_id.split(".")[-1] in rules


def ui_unchecked(edits):
    """Epoch of the latest UI edit newer than the last ui-check, else 0."""
    ui = [t for f, t in edits.items() if os.path.splitext(f)[1].lower() in UI_EXT]
    stamp = os.path.getmtime(UI_STAMP) if os.path.exists(UI_STAMP) else 0
    return max(ui) if ui and max(ui) > stamp else 0


def main():
    data = load_input()
    if data.get("stop_hook_active"):
        return
    edits = edited_files(data.get("session_id"))
    if not edits:
        return
    files = sorted(edits)
    problems = []
    for h in secrets(files) or []:
        problems.append("SECRET (gitleaks):\n" + h)
    for h in semgrep(files) or []:
        problems.append("SEMGREP ERROR: " + h)
    last_ui = ui_unchecked(edits)
    if last_ui:
        problems.append(f"UI files changed (last at {time.strftime('%H:%M:%S', time.localtime(last_ui))}) after the last ui-check. Run the devflow ui-check skill, look at the "
                        "screenshots, and have the devflow:ui-critic agent review them (or say why it does not apply).")
    if problems:
        # Same findings as the last block in this session: already justified by the agent, do not nag every turn.
        seen = os.path.join(STATE_DIR, f"{data.get('session_id') or 'nosession'}.gate")
        digest = hashlib.sha256("\n".join(problems).encode()).hexdigest()
        if os.path.exists(seen) and open(seen).read() == digest:
            return
        os.makedirs(STATE_DIR, exist_ok=True)
        with open(seen, "w") as f:
            f.write(digest)
        block("devflow gate: fix or explicitly justify before finishing:\n- " + "\n- ".join(problems))


if __name__ == "__main__":
    main()
