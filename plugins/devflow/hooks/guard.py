"""PreToolUse(Bash|Edit|Write|MultiEdit): forbid AI attribution anywhere, scan staged secrets on commit."""
import json
import os
import re
import shlex
import sys
import tempfile
import time
from pathlib import Path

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
# Repo targets the parser cannot resolve statically.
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
GIT_OPTS_WITH_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--config-env",
                       "--attr-source", "--list-cmds"}
GIT_OPTS_NO_VALUE = {"-p", "--paginate", "-P", "--no-pager", "--bare", "--no-replace-objects", "--no-lazy-fetch",
                     "--no-optional-locks", "--no-advice", "--literal-pathspecs", "--glob-pathspecs",
                     "--noglob-pathspecs", "--icase-pathspecs", "--version", "--help", "-h"}


def command_steps(cmd):
    return command_steps_seps(cmd)[0]


def command_steps_seps(cmd):
    """(steps, seps): seps[k] is the operator after steps[k] ('' after the last).
    Split a shell command into the argv of each step, honouring quotes (a ';' inside -m "..." is not a separator).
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
            steps.append((cur, tok))
            cur = []
        else:
            cur.append(tok)
    steps.append((cur, ""))
    out, seps = [], []
    for s, sep in steps:
        if s:
            out.append(s)
            seps.append(sep)
        elif seps:  # `) &&`: the operators between two steps
            seps[-1] += sep
    return out, seps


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


REDIRECT_OP = re.compile(r"^\d*(>>?|>\||<<<?|<>?)$")        # an operator alone: its target is the next word
REDIRECT_ATTACHED = re.compile(r"^\d*(>>?|>\||<<<?|<>?)\S")  # >file, 2>/dev/null, <<EOF
DEADLINE = [0.0]  # one budget for every call the hook makes: Claude Code kills it at 60 s, and a killed hook does not block
# The hook's own git calls: no fsmonitor, no lazy fetch from a partial clone, no prompts, no optional locks.
HOOK_GIT = ["git", "-c", "core.fsmonitor=false", "-c", "protocol.allow=never"]
HOOK_GIT_ENV = {"GIT_OPTIONAL_LOCKS": "0", "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0"}
ALLOW_MARKER = "gitleaks" + ":allow"  # split so this file can be committed through its own check


def left():
    return max(1, int(DEADLINE[0] - time.monotonic()))


def hook_git(args, cwd):
    """(returncode, output) of a git call made by the hook itself; rc None when it ran out of time."""
    return run(HOOK_GIT + args, cwd=cwd, timeout=left(), env=HOOK_GIT_ENV)


def strip_redirects(args):
    """A step's argv without shell redirections (`2>&1`, `> /dev/null`, `&>f`, `<<EOF`), which are not git arguments."""
    out, i = [], 0
    while i < len(args):
        a = args[i]
        if REDIRECT_OP.match(a):
            i += 1
            if i < len(args) and args[i] == "&":  # 2>&1 is lexed as `2>`, `&`, `1`
                i += 1
            i += 1
        elif a == "&" or REDIRECT_ATTACHED.match(a):  # `&>f` is lexed as `&`, `>f`
            i += 1
        else:
            out.append(a)
            i += 1
    return out


def cd_step(args, cwd, cdpath=False):
    """(True, the directory after the step, or None when it cannot be resolved) for cd/pushd/popd, else (False, cwd)."""
    i = command_index(args)
    word = args[i] if i is not None else ""
    if word in ("pushd", "popd"):
        return True, None
    if word != "cd":
        return False, cwd
    ops = [a for a in args[i + 1:] if a != "--" and not (a.startswith("-") and len(a) > 1)]  # -P, -L, --
    if len(ops) != 1 or ops[0] == "-" or re.search(r"[$`]", ops[0]):  # bare cd, cd -, cd a b, cd $X
        return True, None
    if cdpath and not ops[0].startswith(("/", "./", "../", "~")) and ops[0] not in (".", ".."):
        return True, None  # CDPATH may send it elsewhere
    joined = os.path.join(cwd, os.path.expanduser(ops[0]))
    target = os.path.realpath(joined) if "-P" in args[i + 1:] else os.path.normpath(joined)
    return True, target if os.path.isdir(target) else cwd  # a failed cd leaves the shell where it was


# Git subcommands that only read: the only ones allowed before a commit in the same command.
READ_ONLY_GIT = {"status", "diff", "log", "show", "rev-parse", "ls-files"}
# Built-in subcommands (an alias cannot shadow them); for any other word git may run an alias.
GIT_BUILTINS = READ_ONLY_GIT | {
    "add", "am", "apply", "archive", "bisect", "blame", "branch", "cat-file", "checkout", "cherry-pick", "clean",
    "clone", "commit", "config", "describe", "fetch", "for-each-ref", "format-patch", "gc", "grep", "help", "init",
    "ls-remote", "merge", "mv", "notes", "pull", "push", "read-tree", "rebase", "reflog", "remote", "reset",
    "restore", "revert", "rm", "shortlog", "show-ref", "sparse-checkout", "stage", "stash", "submodule", "switch",
    "tag", "update-index", "version", "worktree"}
# -c settings allowed on the git steps of a commit command: identity, signing and output only. Any other one
# (diff.external, core.fsmonitor, core.hooksPath, include.path, alias.*...) can run a program or stage content.
SAFE_CONFIG = {"user.name", "user.email", "user.signingkey", "commit.gpgsign", "tag.gpgsign", "gpg.format", "color.ui"}
# Settings that make later git commands run a program or read other config; `git config` may not set them.
RUNS_PROGRAM = re.compile(r"^(core\.(hookspath|fsmonitor|pager|sshcommand|editor|askpass)|diff\.external|diff\..+\.(command|textconv)"
                          r"|merge\..+\.driver|filter\..+|alias\..+|include(if)?\..+|pager\..+|gpg(\..+)?\.program"
                          r"|credential(\..+)?\.helper|sequence\.editor|interactive\.difffilter|trailer\..+\.(cmd|command)"
                          r"|gpg\.ssh\.defaultkeycommand|remote\..+\.(uploadpack|receivepack)|core\.(gitproxy|alternaterefscommand)"
                          r"|(merge|diff)tool\..+\.(cmd|path)|hook\..+)$", re.IGNORECASE)
CONFIG_OPTS = {"--global", "--system", "--local", "--worktree", "--file", "-f", "--blob", "--get", "--get-all",
               "--get-regexp", "--get-urlmatch", "--replace-all", "--add", "--unset", "--unset-all", "--list", "-l",
               "--fixed-value", "--type", "--bool", "--int", "--bool-or-int", "--path", "--expiry-date", "--no-type",
               "-z", "--null", "--name-only", "--show-origin", "--show-scope", "--default", "--comment", "--includes",
               "--no-includes", "--value", "--all", "--url", "--append", "-t"}
CONFIG_READS = {"--get", "--get-all", "--get-regexp", "--get-urlmatch", "--list", "-l", "--unset", "--unset-all"}
COMMITS_ITSELF = {"commit-tree", "fast-import"}  # plumbing that writes commits: not supported in agent commands
UNPARSEABLE = "an unparseable command"
# Options of the commit command that only shape the message, author, signature or output. Anything else
# (-a, -i, -o, paths, --pathspec-from-file, an abbreviation git would expand) stages content: refused.
COMMIT_SHORT = set("mFCctsSqvne")      # flags allowed in a short-option word
COMMIT_SHORT_VALUE = set("mFCct")      # ... of which these take a value (attached or the next word)
COMMIT_LONG = {"--message", "--file", "--reuse-message", "--reedit-message", "--fixup", "--squash", "--author",
               "--date", "--template", "--cleanup", "--trailer", "--signoff", "--no-signoff", "--gpg-sign",
               "--no-gpg-sign", "--quiet", "--verbose", "--no-verify", "--verify", "--amend", "--no-edit", "--edit",
               "--allow-empty", "--allow-empty-message", "--reset-author", "--dry-run", "--status", "--no-status",
               "--no-post-rewrite", "--short", "--porcelain", "--long", "--null"}
COMMIT_LONG_VALUE = {"--message", "--file", "--reuse-message", "--reedit-message", "--fixup", "--squash", "--author",
                     "--date", "--template", "--cleanup", "--trailer"}
GIT_ENV = re.compile(r"^GIT_\w*(=|$)")
ENV_REDIRECTS = re.compile(r"^(-S|--split-string|-C|--chdir)")  # env options that run a string or move


def commit_args_problem(args):
    """Why `git commit <args>` would stage content itself, or None."""
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--" or not a.startswith("-") or a == "-":
            return f"`{a}`: a commit with paths stages them itself"
        if a.startswith("--"):
            name = a.split("=", 1)[0]
            if name not in COMMIT_LONG:
                return f"`{name}` (only message, author and signature options are allowed)"
            i += 2 if name in COMMIT_LONG_VALUE and "=" not in a else 1
            continue
        for j, c in enumerate(a[1:], 1):
            if c not in COMMIT_SHORT:
                return f"`-{c}`" + (": it stages tracked changes" if c == "a" else "")
            if c in COMMIT_SHORT_VALUE:
                i += j == len(a) - 1  # the value is the next word unless attached (-mmsg)
                break
            if c == "S":  # -S[keyid]: the rest of the word is the key
                break
        i += 1
    return None


def git_alias(sub, cwd):
    """(found, expansion) for `git <sub>` in cwd; found is None when the lookup could not finish."""
    rc, out = hook_git(["config", "--get", f"alias.{sub}"], cwd)
    if rc is None or rc not in (0, 1):
        return None, ""
    return rc == 0 and bool(out.strip()), out.strip()


def config_problem(args):
    """Why `git config <args>` is refused (it would make git run a program), or None."""
    words, opts, k = [], [], 0
    while k < len(args):  # positional words, skipping the values of options that take one
        a = args[k]
        k += 2 if a in ("-f", "--file", "--blob", "--type", "-t", "--default", "--comment", "--value") else 1
        (opts if a.startswith("-") else words).append(a)
    if any(o in ("-e", "--edit") or "rename-section" in o or "copy-section" in o for o in opts) or (
            words and words[0] in ("edit", "rename-section", "copy-section")):
        return "`git config` editing or renaming sections (ask the human)"
    unknown = [o for o in opts if o.split("=", 1)[0] not in CONFIG_OPTS]
    if unknown:
        return f"the git config option `{unknown[0]}` (write it out in full)"
    if any(o in CONFIG_READS for o in opts) or not words or words[0] in ("get", "list", "unset"):
        return None
    key = words[1] if words[0] == "set" and len(words) > 1 else words[0]
    if re.search(r"[$`]", key):
        return f"`git config {key}` (a key the parser cannot read)"
    if words[0] != "set" and len(words) < 2:
        return None  # `git config <key>` only reads it
    return f"`git config {key}` (it makes git run a program; ask the human)" if RUNS_PROGRAM.match(key) else None


def commit_plan(cmd, cwd):
    """(directories the commits run in, problem, directories every git step runs in). problem says why the commit's content may differ from the
    index the hook scans: the command stages, runs a program through git, changes which repo or index git
    uses, hides a commit, or moves in a way the parser cannot follow."""
    try:
        steps, seps = command_steps_seps(cmd)
    except ValueError:
        return [], UNPARSEABLE, []
    cdpath = bool(os.environ.get("CDPATH")) or "CDPATH" in cmd
    steps = [strip_redirects(s) for s in steps]  # heredoc bodies stay: lexed as steps, they can only add refusals
    dirs, problems, last, first_cd, git_dirs, git_steps, commit_ns = [], [], -1, None, [], [], []
    for n, args in enumerate(steps):
        if not args:
            continue
        i = command_index(args)
        word = args[i] if i is not None else ""
        before = args[:i if i is not None else len(args)]
        env_words = args[1:] if args[0] in ("export", "declare", "typeset", "unset") else before
        if any(GIT_ENV.match(a) for a in env_words):
            problems.append((n, "a GIT_* environment variable"))
        if "env" in before and any(ENV_REDIRECTS.match(a) for a in before):
            problems.append((n, "`env -S/-C`"))
            last = max(last, n)
        if re.search(r"[$`]", word):
            problems.append((n, f"a command run through a substitution (`{word}`)"))
            last = max(last, n)  # it may be git commit
        if git_subcommand(args) is None and any("\n" in a for a in args):
            # bash may end this quote inside a heredoc body or a comment: the steps it holds would be invisible
            problems.append((n, "a multi-line argument outside a git step (use -m \"$(cat <<'EOF' ...)\" or -F file)"))
            if any(re.search(r"\bgit\b", a) for a in args):
                last = max(last, n)
        if git_subcommand(args) is None and classify(args) not in ("readonly",) and any(
                re.search(r"\bgit\b.*\bconfig\b", a) for a in args):
            problems.append((n, "`git config` run through another program"))
            last = max(last, n)
        if args[0] == "set" and any(a in ("-P", "-o") or a.startswith("-") and "P" in a for a in args[1:]):
            problems.append((n, "`set -P` (cd would follow symlinks)"))
        is_cd, cwd_after = cd_step(args, cwd, cdpath)
        if is_cd:
            first_cd = n if first_cd is None else first_cd
            if cwd_after is None:
                problems.append((n, f"`{' '.join(args)}`"))
            else:
                cwd = cwd_after
            continue
        git = git_subcommand(args)
        if git is None:
            continue
        cdirs, rest = git
        here = cwd  # -C changes the directory of this git step only, physically (git chdirs)
        for d in cdirs:
            if re.search(r"[$`]", d):
                problems.append((n, f"`git -C {d}`"))
            target = os.path.realpath(os.path.join(here, os.path.expanduser(d)))
            here = target if os.path.isdir(target) else here
        git_dirs.append(here)
        git_steps.append(n)
        gopts = args[i + 1:len(args) - len(rest)]
        has_config = False
        k = 0
        while k < len(gopts):  # an option git takes but the parser does not know may hide the subcommand
            o = gopts[k]
            k += 2 if o in GIT_OPTS_WITH_VALUE else 1
            if o.startswith("-") and o not in GIT_OPTS_WITH_VALUE | GIT_OPTS_NO_VALUE and "=" not in o \
                    and not o.startswith(("-C", "-c")):
                problems.append((n, f"the git option `{o}`"))
                last = max(last, n)
        for k, o in enumerate(gopts):
            name = o.split("=", 1)[0]
            if name in ("--git-dir", "--work-tree", "--config-env", "--exec-path", "--namespace"):
                problems.append((n, f"`git {o}`"))
            if o == "-c" or (o.startswith("-c") and o != "-C" and not o.startswith("-C")):
                setting = gopts[k + 1] if o == "-c" and k + 1 < len(gopts) else o[2:]
                has_config = True
                if setting.split("=", 1)[0].lower() not in SAFE_CONFIG:
                    problems.append((n, f"`git -c {setting}`"))
        if not rest:
            continue
        sub = rest[0]
        if sub in COMMITS_ITSELF:
            problems.append((n, f"`git {sub}` (use git commit)"))
            last = max(last, n)
            continue
        if sub not in GIT_BUILTINS:
            found, alias = git_alias(sub, here)
            first = re.split(r"\s+", alias.lstrip("!"))[0] if alias else ""
            if found is None:
                problems.append((n, f"`git {sub}` (its alias could not be checked in time)"))
                last = max(last, n)
            elif found and (alias.startswith("!") or first not in READ_ONLY_GIT
                            or re.search(r"--(output|ext-diff|textconv)\b", alias)):
                problems.append((n, f"the alias `git {sub}` (= {alias})"))
                last = max(last, n)  # it may commit, also through another alias
            elif found:
                sub = first
            elif has_config:  # an external git-<name> with -c, or an alias defined through -c include.path
                problems.append((n, f"`git {sub}` with -c"))
                last = max(last, n)
            else:
                problems.append((n, f"`git {sub}` before the commit"))
                continue
        if sub == "config" and (config_problem(rest[1:]) or "xargs" in before):
            problems.append((n, config_problem(rest[1:]) or "`xargs git config`"))
            last = max(last, n)  # refused in any command
        if sub == "commit":
            why = commit_args_problem(rest[1:])
            if why:
                problems.append((n, why))
            if "xargs" in before:
                problems.append((n, "`xargs git commit` (xargs adds arguments)"))
            commit_ns.append(n)
            dirs.append(here)
            last = n
        elif sub not in READ_ONLY_GIT:
            problems.append((n, f"`git {sub}` before the commit (it can change what is staged)"))
        elif any(a == "--output" or a.startswith("--output=") for a in rest[1:]):
            problems.append((n, f"`git {sub} --output` (it writes a file)"))
    if first_cd is not None and first_cd < last and any(s.replace("\n", "") != "&&" for s in seps[first_cd:last]):
        problems.append((last, "a `cd` not chained with `&&` (if a step fails, the commit runs somewhere else)"))
    last_commit = max((n for n in git_steps if n <= last), default=-1)
    for n in git_steps:  # read-only git steps can still run programs from the repo's config: none before a commit
        if n < last_commit and n not in commit_ns:
            problems.append((n, "a git step before the commit (run it in its own command)"))
    problem = next((what for n, what in sorted(problems, key=lambda x: x[0]) if n <= last), None)
    return dirs, problem, git_dirs


def added_lines(diff):
    """The lines a unified diff adds, read hunk by hunk (a content line may itself start with `++`)."""
    out, in_hunk = [], False
    for ln in diff.splitlines():
        if ln.startswith("diff --git "):
            in_hunk = False
        elif ln.startswith("@@"):
            in_hunk = True
        elif in_hunk and ln.startswith("+"):
            out.append(ln[1:])
    return out


def scan_index(top):
    """Scan what the index adds over HEAD in repo `top` with one gitleaks run. The diff is taken as text with
    no textconv or external driver (the repo's attributes cannot hide a file), only added lines are scanned
    (removing a secret is allowed), and gitleaks runs in an empty directory, so the repo's .gitleaks.toml and
    .gitleaksignore, which an agent can write, do not apply."""
    rc, diff = hook_git(["diff", "--cached", "--no-color", "--no-ext-diff", "--no-textconv", "--text",
                         "--no-renames", "-U0"], top)
    if rc != 0:
        block(f"devflow: the secret scan cannot diff the staged changes in {top}: {(diff or 'timed out')[:300]}")
    added = "\n".join(added_lines(diff))
    if not added.strip():
        return
    if ALLOW_MARKER in added:
        block(f"devflow: the staged changes contain a `{ALLOW_MARKER}` marker, which would hide a secret from the "
              "scan. Remove it, or ask the human to commit this change.")
    with tempfile.TemporaryDirectory(prefix="devflow-scan-") as empty:
        rc, out = run(["gitleaks", "detect", "--pipe", "--no-banner", "--redact", "-v"], cwd=empty, timeout=left(), stdin=added)
        if rc not in (0, None) and re.search(r"unknown (command|flag)", out or ""):  # gitleaks >= 8.19 without detect
            rc, out = run(["gitleaks", "stdin", "--no-banner", "--redact", "-v"], cwd=empty, timeout=left(), stdin=added)
    if rc is None:
        block(f"devflow: the secret scan did not finish ({out or 'timed out'}). Commit fewer files at a time.")
    if rc != 0:
        block(f"devflow: gitleaks found secrets in the staged changes of {top} (or could not run). "
              f"Unstage or remove them before committing:\n{out[:4000]}")


def refuse(problem, commit=True):
    if not commit:
        block(f"devflow: not allowed: {problem}.")
    block("devflow: stage in a separate command first (`git add <files>`), then run `git commit` with only "
          f"message, author or signature options. Not allowed here: {problem}.")


def scan_commits(cmd, cwd):
    """Before a commit: the command must not stage anything itself; then the real index is what gets committed.
    When the parser finds no commit step although the command mentions one, the index of every repo a git step
    runs in is scanned anyway (fail closed, as before this rule)."""
    dirs, problem, git_dirs = commit_plan(cmd, cwd)
    if problem:
        refuse(problem)
    must = bool(dirs)
    tops = []
    for d in dirs or git_dirs:
        rc, top = hook_git(["rev-parse", "--show-toplevel"], d)
        if rc != 0 and (must or rc is None):
            block(f"devflow: the secret scan cannot read the repository at {d}: {(top or 'timed out')[:300]}")
        if rc == 0 and top.strip() not in tops:
            tops.append(top.strip())
    for top in tops:
        scan_index(top)
    return dirs


def reached_dirs(cmd, cwd):
    """Every directory a step of the command runs in (cd and git -C), None for one the parser cannot resolve."""
    try:
        steps = command_steps(cmd)
    except ValueError:
        return [None]
    out = [cwd]
    cdpath = bool(os.environ.get("CDPATH")) or "CDPATH" in cmd
    for args in steps:
        is_cd, cwd_after = cd_step(args, cwd, cdpath)
        if is_cd:
            out.append(cwd_after)
            cwd = cwd_after or cwd
            continue
        git = git_subcommand(args)
        here = cwd
        for d in (git[0] if git else []):
            target = os.path.realpath(os.path.join(here, os.path.expanduser(d)))
            here = target if os.path.isdir(target) else here
        out.append(here)
    return out


def in_git_internals(path):
    """True for a path inside .git (any case, Windows trailing dots/spaces), the repo's git dir or its hooks dir."""
    real = os.path.realpath(path)
    if any(part.rstrip(". ").lower() == ".git" for part in (*Path(path).parts, *Path(real).parts)):
        return True
    d = os.path.dirname(real)
    while d and not os.path.isdir(d):
        d = os.path.dirname(d)
    d = d or "."
    rc, out = hook_git(["rev-parse", "--git-common-dir", "--git-path", "hooks"], d)
    if rc is None:
        return bool(out)  # timed out: refuse; no git installed: there is no repo to protect
    if rc != 0:
        return False  # not in a repo
    roots = [os.path.realpath(os.path.join(d, x.strip())) for x in out.splitlines() if x.strip()]  # relative to d
    return any(real == r or real.startswith(r.rstrip(os.sep) + os.sep) for r in roots)


def hides_commit(cmd):
    """True when a step that mentions commit is not a plain read-only, cd or git step."""
    try:
        steps = command_steps(cmd)
    except ValueError:
        return True
    return any(classify(s) not in ("readonly", "cd", "git") for s in steps
               if COMMIT.search(" ".join(s)) or "commit" in s)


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
        DEADLINE[0] = time.monotonic() + 45
        if PUBLISHING.search(cmd):
            # Both the session cwd and the dir the command reaches with cd / git -C must allow it.
            # Targets the parser cannot resolve (variables, substitutions, GIT_DIR, --git-dir) count as unknown.
            reached = [None] if OPAQUE_TARGET.search(cmd) else reached_dirs(cmd, cwd)
            check_text(cmd + "\n" + commit_message_files(cmd), cwd, *reached)
        if COMMIT.search(cmd):
            pre = writes_before_commit(cmd)
            if pre:
                block("devflow: run file-changing steps first, then commit in a command that only does cd/git "
                      f"(the secret scan runs before the command, so it cannot see what {pre!r} writes).")
            if not have("gitleaks"):
                return warn_missing("gitleaks")
            if not scan_commits(cmd, cwd) and hides_commit(cmd):
                refuse("a commit the parser cannot see (`git commit` run through another program)")
        elif re.search(r"\bgit\b", cmd):  # an alias or a config change can matter without the word commit
            problem = commit_plan(cmd, cwd)[1]
            if problem and problem != UNPARSEABLE:
                refuse(problem, commit=False)
    else:
        path = ti.get("file_path") or ""
        DEADLINE[0] = time.monotonic() + 20
        if path and in_git_internals(path):
            block("devflow: do not edit git's own files (.git, a separate git dir or the hooks directory): "
                  "hooks and config there run on the next git command. Ask the human to change it.")
        guard_devflow_config(tool, ti)
        edits = ti.get("edits") or []
        new = "\n".join([ti.get("content", ""), ti.get("new_string", "")] + [e.get("new_string", "") for e in edits])
        check_text(new, ti.get("file_path") or cwd)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001 - a crashed guard exits 1, which Claude Code does not block on
        block(f"devflow guard failed ({type(e).__name__}: {e}); blocking to stay safe. Retry differently or report it.")
