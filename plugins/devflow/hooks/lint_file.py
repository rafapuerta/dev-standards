"""PostToolUse(Edit|Write|MultiEdit): lint the edited file, block on real errors.

Only correctness rules, no style: editing a legacy file must not force unrelated cleanups.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import block, have, load_input, record_edit, run, warn_missing  # noqa: E402

# Syntax errors, invalid comparisons, misplaced statements, undefined names.
RUFF_RULES = "E9,F63,F7,F82"
ESLINT_CONFIGS = ("eslint.config.js", "eslint.config.mjs", "eslint.config.cjs", "eslint.config.ts",
                  ".eslintrc", ".eslintrc.js", ".eslintrc.cjs", ".eslintrc.json", ".eslintrc.yml")


def find_up(start, names):
    d = os.path.dirname(os.path.abspath(start))
    while True:
        if any(os.path.exists(os.path.join(d, n)) for n in names):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            return None
        d = parent


def lint(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".py":
        if not have("ruff"):
            return warn_missing("ruff")
        return run(["ruff", "check", "--quiet", "--no-fix", "--output-format", "concise",
                    "--select", RUFF_RULES, path])
    if ext in (".sh", ".bash") or (ext == "" and _has_shell_shebang(path)):
        if not have("shellcheck"):
            return warn_missing("shellcheck")
        return run(["shellcheck", "-S", "error", "-f", "gcc", path])
    if ext in (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".vue", ".svelte"):
        root = find_up(path, ESLINT_CONFIGS)
        # On Windows the extensionless file in .bin is a sh script CreateProcess cannot run; the .cmd shim can.
        eslint = root and os.path.join(root, "node_modules", ".bin", "eslint.cmd" if os.name == "nt" else "eslint")
        if eslint and os.path.exists(eslint):
            return run([eslint, "--quiet", path], cwd=root)
    return None


def _has_shell_shebang(path):
    try:
        with open(path, "rb") as f:
            first = f.readline(200)
    except OSError:
        return False
    return first.startswith(b"#!") and (b"sh" in first.split(b"/")[-1])


def main():
    data = load_input()
    ti = data.get("tool_input") or {}
    path = ti.get("file_path") or ti.get("notebook_path") or ""
    if not path or not os.path.isfile(path):
        return
    record_edit(data.get("session_id"), path)
    res = lint(path)
    if res and res[0] not in (0, None):
        block(f"devflow lint: {path} has errors. Fix them before continuing:\n{res[1][:4000]}")


if __name__ == "__main__":
    main()
