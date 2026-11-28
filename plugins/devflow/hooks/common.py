"""Shared helpers for the devflow hooks. Stdlib only, so the hooks run on any host."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

STATE_DIR = os.path.join(tempfile.gettempdir(), "devflow")
UI_STAMP = os.path.join(STATE_DIR, "ui-check.stamp")
UI_EXT = {".html", ".htm", ".css", ".scss", ".js", ".jsx", ".ts", ".tsx", ".vue", ".svelte", ".jinja", ".j2"}


def load_input():
    try:
        return json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        return {}


def run(cmd, cwd=None, timeout=90, stdin=None, env=None):
    """Run a command, return (returncode, combined output). Missing binary -> (None, ''). env: extra variables."""
    try:
        p = subprocess.run(cmd, cwd=cwd, input=stdin, capture_output=True, text=True, env={**os.environ, **env} if env else None,
                           errors="replace", timeout=timeout)  # replace: tools echo bytes from binary files (gitleaks matches)
    except OSError:  # missing binary, or a cwd that is a file / not reachable
        return None, ""
    except subprocess.TimeoutExpired:
        return None, f"{cmd[0]} timed out after {timeout}s"
    return p.returncode, (p.stdout + p.stderr).rstrip()  # rstrip: leading spaces matter (git status --porcelain)


def have(tool):
    return shutil.which(tool) is not None


def warn_missing(tool):
    """Tell the agent once per day that a check was skipped; never block for it."""
    os.makedirs(STATE_DIR, exist_ok=True)
    flag = os.path.join(STATE_DIR, f"missing-{tool}")
    if os.path.exists(flag) and time.time() - os.path.getmtime(flag) < 86400:
        return
    open(flag, "w").close()
    print(f"devflow: '{tool}' is not installed, that check was skipped. Run devflow's scripts/doctor.py.", file=sys.stderr)


def session_log(session_id):
    return os.path.join(STATE_DIR, f"{session_id or 'nosession'}.files")


def record_edit(session_id, path):
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(session_log(session_id), "a", encoding="utf-8") as f:
        f.write(f"{time.time()}\t{os.path.abspath(path)}\n")


def edited_files(session_id):
    """{abs_path: last_edit_epoch} for files this session edited that still exist."""
    out = {}
    try:
        with open(session_log(session_id), encoding="utf-8") as f:
            for line in f:
                ts, _, path = line.rstrip("\n").partition("\t")
                if path and os.path.isfile(path):
                    out[path] = max(out.get(path, 0), float(ts))
    except FileNotFoundError:
        pass
    return out


def repo_config(path):
    """The .devflow.json of the repo holding path (searched upwards, stops at the repo root), else {}."""
    d = path if os.path.isdir(path) else os.path.dirname(os.path.abspath(path))
    while True:
        cfg = os.path.join(d, ".devflow.json")
        if os.path.isfile(cfg):  # case-insensitive on macOS/Windows; the guard matches names the same way
            try:
                with open(cfg, encoding="utf-8-sig") as f:  # -sig: Notepad saves a BOM
                    data = json.load(f)
                return data if isinstance(data, dict) else {}
            except (OSError, ValueError):  # unreadable: no opt-outs, checks stay on
                return {}
        if os.path.exists(os.path.join(d, ".git")) or os.path.dirname(d) == d:
            return {}
        d = os.path.dirname(d)


def block(msg):
    """Exit 2: Claude Code feeds stderr back to the agent and it must act on it."""
    print(msg, file=sys.stderr)
    sys.exit(2)
