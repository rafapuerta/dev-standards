"""PreToolUse(Bash|Edit|Write|MultiEdit): forbid AI attribution anywhere, scan staged secrets on commit."""
import json
import os
import re
import shlex
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import block, have, load_input, repo_config, run, warn_missing  # noqa: E402

# Matches attribution, not mere mentions: an app may legitimately talk about an "anthropic" provider.
ATTRIBUTION = re.compile(
    r"co-authored-by:[^\n]*\b(claude|anthropic|openai|chatgpt|copilot|gemini|codex)\b"
    r"|noreply@anthropic\.com"
    r"|generated\s+(with|by|using)\b[^\n]{0,40}\b(claude|ai|chatgpt|copilot|gemini|codex|llm)\b"
    r"|(written|authored|created)\s+(with|by)\s+(claude|an?\s+ai\b|chatgpt|copilot)"
    r"|claude\.com/claude-code"
    r"|\U0001F916\s*generated",
    re.IGNORECASE,
)
# Bash commands whose text ends up published: commits, tags, PRs, issues, releases, forge APIs.
# Broad triggers on the raw text (any options between git and the subcommand: -C dir, --no-pager, -P, a
# backslash-newline). Whether a real commit step runs is decided on the parsed steps, failing closed.
GIT_THEN = r"\bgit\b(?:[^\n;&|]|\\\n)*?\b"
PUBLISHING = re.compile(GIT_THEN + r"(commit|tag|notes)\b|\bgh\s+(pr|issue|release|api)\b|\btea\s|/api/v1/repos|api\.github\.com")
COMMIT = re.compile(GIT_THEN + r"commit\b")
# Repo targets pending_commit_paths cannot resolve statically.
OPAQUE_TARGET = re.compile(r"GIT_DIR|GIT_WORK_TREE|--git-dir|--work-tree|\b(cd|pushd)\s+[^;&|\n]*[$`~]|\s-C\s*\S*[$`~]")

MSG = ("devflow: AI attribution is forbidden (no Co-Authored-By, no 'Generated with ...', no AI mention "
       "in code, comments, commits, PRs or docs). Remove it and retry. Matched: {!r}")


def commit_message_files(cmd):
    """Contents of files passed with -F/--file to git commit."""
    try:
        args = shlex.split(cmd)
    except ValueError:
        return ""
    out = []
    for i, a in enumerate(args):
        path = None
        if a in ("-F", "--file") and i + 1 < len(args):
            path = args[i + 1]
        elif a.startswith("--file="):
            path = a.split("=", 1)[1]
        if path and path != "-" and os.path.isfile(path):
            with open(path, encoding="utf-8", errors="replace") as f:
                out.append(f.read())
    return "\n".join(out)



# Words that run the command after them (and their own -options): `env git commit`, `then git commit`.
WRAPPERS = {"env", "command", "sudo", "exec", "nice", "nohup", "time", "timeout", "xargs", "builtin",
            "then", "do", "else", "elif", "if", "while", "until", "{", "!"}
# Programs that only read or print. A step running one of them with no redirection writes nothing,
# so its arguments may mention `git commit` (a grep pattern) without counting as a commit.
READONLY = {"grep", "ag", "echo",  # not rg: `rg --pre CMD` runs a program
 "printf", "cat", "ls", "head", "tail", "wc", "true", "false"}
GIT_OPTS_WITH_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--config-env"}


def command_steps(cmd):
    """Split a shell command into the argv of each step, honouring quotes (a ';' inside -m "..." is not a separator).
    `&`, `|&`, parens and newlines also separate. Raise ValueError when it cannot be parsed.
    shortcut: heredoc bodies are lexed as shell, so `git commit -F- <<'EOF'` with an apostrophe in the body
    is unparseable and blocked; use -m "$(cat <<'EOF' ...)" or -F file. Strip quoted bodies if it bites often."""
    lex = shlex.shlex(cmd.replace("\\\n", " "), posix=True, punctuation_chars=";&|()\n")
    lex.whitespace = " \t\r"
    lex.whitespace_split = True
    lex.commenters = ""  # a '#' comment must not swallow the newline that ends its step
    toks = list(lex)
    steps, cur = [], []
    for i, tok in enumerate(toks):
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if tok == "&" and ((cur and cur[-1].endswith((">", "<"))) or nxt.startswith(">")):  # 2>&1, &>file
            cur.append(tok)
        elif set(tok) <= set(";&|()\n"):
            steps.append(cur)
            cur = []
        else:
            cur.append(tok)
    steps.append(cur)
    return [s for s in steps if s]


def command_index(args):
    """Index of the word a step actually runs, after VAR=val assignments, wrappers and their options."""
    i = 0
    while i < len(args):
        a = args[i].lstrip("`$")
        if not a or re.match(r"^\w+=", a) or a in WRAPPERS or (i and args[i - 1].lstrip("`$") in WRAPPERS and a[:1] in "-0123456789"):
            i += 1
            continue
        return i
    return None


def git_subcommand(args):
    """(dirs from -C, args from the subcommand on) for a step that runs git, else None."""
    i = command_index(args)
    if i is None or os.path.basename(args[i].lstrip("`$")) != "git":
        return None
    rest, dirs = args[i + 1:], []
    while rest and rest[0].startswith("-"):
        opt = rest[0]
        if opt in GIT_OPTS_WITH_VALUE and len(rest) > 1:
            if opt == "-C":
                dirs.append(rest[1])
            rest = rest[2:]
        else:
            if opt.startswith("-C") and len(opt) > 2:  # -Cdir
                dirs.append(opt[2:])
            rest = rest[1:]
    return dirs, rest


def classify(args):
    """'cd', 'git', 'commit', 'readonly', 'hidden' (may run a commit we cannot see into: sh -c, python -c,
    xargs ... git commit, a heredoc body) or 'other' (may write files)."""
    git = git_subcommand(args)
    if git and git[1][:1] == ["commit"]:
        return "commit"
    words = [os.path.basename(a.lstrip("`$")) for a in args]
    mentions = any(COMMIT.search(a) for a in args) or any(
        w == "git" and "commit" in words[n + 1:] for n, w in enumerate(words))
    if any("$(" in a or "`" in a for a in args):  # a substitution can write anything, even inside cd/git/echo
        return "hidden" if mentions else "other"
    if args[0] == "cd" or command_index(args) is None:  # cd, or only VAR=val assignments
        return "cd"
    if git:
        return "git"
    i = command_index(args)
    if i is not None and os.path.basename(args[i]) in READONLY and not any(">" in a for a in args):
        return "readonly"
    return "hidden" if mentions else "other"


def pending_commit_paths(cmd, cwd):
    """The hook runs before the command, so `git add x && git commit` has nothing staged yet.
    Return (cwd at the commit, paths this command will add or commit -a) so they are scanned too."""
    paths = set()
    try:
        steps = command_steps(cmd)
    except ValueError:
        steps = []
    for args in steps:
        if args[0] == "cd":
            dests = [a for a in args[1:] if not a.startswith("-")]  # skip -P, -L, --
            if dests:
                target = os.path.normpath(os.path.join(cwd, os.path.expanduser(dests[0])))
                cwd = target if os.path.isdir(target) else cwd  # a failed cd leaves the shell where it was
            continue
        git = git_subcommand(args)
        if git is None:
            continue
        dirs, rest = git
        for d in dirs:  # git -C dir add ...
            target = os.path.normpath(os.path.join(cwd, d))
            cwd = target if os.path.isdir(target) else cwd
        if not rest:
            continue
        everything = False
        if rest[0] == "add":
            targets = [a for a in rest[1:] if not a.startswith("-")]
            everything = any(a in ("-A", "--all", "-u", "--update") for a in rest[1:]) or "." in targets
            paths.update(os.path.join(cwd, t) for t in targets if t != ".")
        elif rest[0] == "commit":
            everything = any(a == "--all" or (a.startswith("-") and not a.startswith("--") and "a" in a[1:]) for a in rest[1:])
        if everything:
            _, top = run(["git", "rev-parse", "--show-toplevel"], cwd=cwd)
            _, out = run(["git", "status", "--porcelain", "--untracked-files=all"], cwd=cwd)
            paths.update(os.path.join((top or cwd).strip(), ln[3:].split(" -> ")[-1].strip('"')) for ln in (out or "").splitlines() if ln[:2].strip() != "D")
    return cwd, sorted(p for p in paths if os.path.exists(p))


def writes_before_commit(cmd):
    """The step that may write files before a commit in this command, if any. Fails closed: a step that
    mentions git commit and is not a plain git or read-only step counts as both a write and a commit."""
    try:
        steps = command_steps(cmd)
    except ValueError:
        return "an unparseable command"
    first_other = None
    for args in steps:
        kind = classify(args)
        if kind == "hidden":
            return first_other or args[0]
        if kind == "commit" and first_other:
            return first_other
        if kind == "other" and first_other is None:
            first_other = args[0]
    # shortcut: writes inside $(...) in a commit's own arguments are not seen (the common
    # -m "$(cat <<'EOF' ...)" must stay allowed); upgrade if an agent is seen abusing it.
    return None



def check_text(text, *wheres):
    """Block AI attribution unless every place the text lands in is a repo that allows it (None = unknown)."""
    if all(w is not None and repo_config(w).get("ai_attribution") == "allow" for w in wheres):  # requires AI disclosure
        return
    m = ATTRIBUTION.search(text or "")
    if m:
        block(MSG.format(m.group(0)))


def _attribution_setting(text):
    """(parsed ok, ai_attribution value) of a .devflow.json text."""
    try:
        data = json.loads(text.lstrip("\ufeff"))
    except ValueError:
        return False, None
    return True, data.get("ai_attribution") if isinstance(data, dict) else None


def guard_devflow_config(tool, ti):
    """ai_attribution is a human decision: block any agent edit that would turn "allow" on or off
    (escapes, value-only edits, case-insensitive names, Windows trailing dots/spaces and symlinks included).
    shortcut: shell writes (redirect, cp, sed -i, hardlinks) into .devflow.json are not seen; the standard forbids them."""
    path = ti.get("file_path") or ""
    names = {os.path.basename(p).rstrip(". ").lower() for p in (path, os.path.realpath(path))}
    if ".devflow.json" not in names:
        return
    try:
        with open(path, encoding="utf-8-sig") as f:
            old = f.read()
    except (OSError, ValueError):  # missing, unreadable or not UTF-8: treat as empty, the new text decides
        old = ""
    if tool == "Write":
        new = ti.get("content", "")
    else:
        new = old
        for e in ti.get("edits") or [ti]:
            a, b = e.get("old_string", ""), e.get("new_string", "")
            if not a or a not in new:  # the hook cannot predict a fuzzy match: refuse instead of guessing
                block("devflow: edit .devflow.json with an exact old_string, or rewrite it with Write.")
            new = new.replace(a, b) if e.get("replace_all") else new.replace(a, b, 1)
    ok, value = _attribution_setting(new)
    before = _attribution_setting(old)[1]
    if not ok or (value != before and "allow" in (value, before)):
        block("devflow: ai_attribution in .devflow.json is a human policy decision (and the file must stay valid "
              "JSON). Leave that key as it is and ask the human to change it.")


def main():
    data = load_input()
    tool = data.get("tool_name", "")
    ti = data.get("tool_input") or {}
    cwd = data.get("cwd") or os.getcwd()
    if tool == "Bash":
        cmd = ti.get("command", "")
        if PUBLISHING.search(cmd):
            # Both the session cwd and the dir the command reaches with cd / git -C must allow it.
            # Targets the parser cannot resolve (variables, substitutions, GIT_DIR, --git-dir) count as unknown.
            reached = None if OPAQUE_TARGET.search(cmd) else pending_commit_paths(cmd, cwd)[0]
            check_text(cmd + "\n" + commit_message_files(cmd), cwd, reached)
        if COMMIT.search(cmd):
            pre = writes_before_commit(cmd)
            if pre:
                block("devflow: run file-changing steps first, then commit in a command that only does cd/git "
                      f"(the secret scan runs before the command, so it cannot see what {pre!r} writes).")
            if not have("gitleaks"):
                return warn_missing("gitleaks")
            cwd, pending = pending_commit_paths(cmd, cwd)
            rc, out = run(["gitleaks", "protect", "--staged", "--no-banner", "--redact", "-v"], cwd=cwd)
            if rc not in (0, None):
                block(f"devflow: gitleaks found secrets in the staged changes. Unstage/remove them before committing:\n{out[:4000]}")
            for p in pending:
                rc, out = run(["gitleaks", "detect", "--no-git", "--no-banner", "--redact", "-v", "-s", p], cwd=cwd)
                if rc not in (0, None):
                    block(f"devflow: gitleaks found secrets in {p}, which this command stages for commit:\n{out[:4000]}")
    else:
        guard_devflow_config(tool, ti)
        edits = ti.get("edits") or []
        new = "\n".join([ti.get("content", ""), ti.get("new_string", "")] + [e.get("new_string", "") for e in edits])
        check_text(new, ti.get("file_path") or cwd)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001 - a crashed guard exits 1, which Claude Code does not block on
        block(f"devflow guard failed ({type(e).__name__}: {e}); blocking to stay safe. Retry differently or report it.")
