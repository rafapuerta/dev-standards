"""Run each hook as Claude Code does (JSON on stdin) and check the exit code."""
import json
import os
import shlex
import shutil
import subprocess
import sys
import uuid

import pytest

HOOKS = os.path.join(os.path.dirname(__file__), "..", "hooks")
# Built by concatenation so this file never contains a literal attribution line itself.
TRAILER = "Co-Authored-" + "By: Claude <noreply@" + "anthropic.com>"
FAKE_TOKEN = "ghp_" + "R7x2Lq9VbN4mKp8sT1wZ3yH6jD5cF0aE9uGi"


def hook(name, payload, cwd=None):
    p = subprocess.run([sys.executable, os.path.join(HOOKS, name)], input=json.dumps(payload),
                       capture_output=True, text=True, cwd=cwd)
    return p.returncode, p.stderr


def sid():
    return "test-" + uuid.uuid4().hex


def needs(tool):
    return pytest.mark.skipif(not shutil.which(tool), reason=f"{tool} not installed")


@needs("ruff")
def test_lint_blocks_undefined_name(tmp_path):
    f = tmp_path / "bad.py"
    f.write_text("def f():\n    return undefined_name\n")
    rc, err = hook("lint_file.py", {"session_id": sid(), "tool_input": {"file_path": str(f)}})
    assert rc == 2 and "F821" in err


@needs("ruff")
def test_lint_ignores_style_in_legacy_code(tmp_path):
    f = tmp_path / "ok.py"
    f.write_text("import os\nx=1;y  =  2\n")  # unused import + ugly style: not our business
    assert hook("lint_file.py", {"session_id": sid(), "tool_input": {"file_path": str(f)}})[0] == 0


@needs("shellcheck")
def test_lint_blocks_shell_error(tmp_path):
    f = tmp_path / "bad.sh"
    f.write_text("#!/bin/bash\nif [ 1 = 1 ]\n  echo x\nfi\n")
    assert hook("lint_file.py", {"session_id": sid(), "tool_input": {"file_path": str(f)}})[0] == 2


def test_guard_blocks_attribution_in_commit():
    cmd = f'git commit -m "feat: x\n\n{TRAILER}"'
    rc, err = hook("guard.py", {"tool_name": "Bash", "tool_input": {"command": cmd}})
    assert rc == 2 and "attribution" in err


def test_guard_blocks_attribution_in_commit_file(tmp_path):
    msg = tmp_path / "msg"
    msg.write_text(f"fix: y\n\n{TRAILER}\n")
    rc, _ = hook("guard.py", {"tool_name": "Bash", "tool_input": {"command": f"git commit -F {msg}"}})
    assert rc == 2


def test_guard_blocks_generated_with_in_write():
    text = "Some PR body\n\n" + "Generated with " + "Claude Code"
    assert hook("guard.py", {"tool_name": "Write", "tool_input": {"file_path": "/x", "content": text}})[0] == 2


def test_guard_allows_normal_text_and_searches():
    assert hook("guard.py", {"tool_name": "Write", "tool_input": {"content": "provider = 'anthropic'  # LLM backend"}})[0] == 0
    assert hook("guard.py", {"tool_name": "Bash", "tool_input": {"command": f"grep -r '{TRAILER}' ."}})[0] == 0


@needs("gitleaks")
def test_guard_blocks_staged_secret(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "cfg.py").write_text(f'TOKEN = "{FAKE_TOKEN}"\n')
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    rc, err = hook("guard.py", {"tool_name": "Bash", "cwd": str(tmp_path), "tool_input": {"command": "git commit -m x"}})
    assert rc == 2 and "gitleaks" in err


def test_gate_respects_stop_hook_active():
    assert hook("gate.py", {"session_id": sid(), "stop_hook_active": True})[0] == 0


@needs("gitleaks")
def test_gate_blocks_secret_once(tmp_path):
    s = sid()
    f = tmp_path / "cfg.py"
    f.write_text(f'TOKEN = "{FAKE_TOKEN}"\n')
    hook("lint_file.py", {"session_id": s, "tool_input": {"file_path": str(f)}})
    rc, err = hook("gate.py", {"session_id": s})
    assert rc == 2 and "SECRET" in err
    assert hook("gate.py", {"session_id": s})[0] == 0  # same findings: already reported, no nagging


def test_gate_nags_on_unchecked_ui(tmp_path):
    s = sid()
    f = tmp_path / "page.html"
    f.write_text("<html lang='en'><title>t</title></html>\n")
    hook("lint_file.py", {"session_id": s, "tool_input": {"file_path": str(f)}})
    stamp = os.path.join(__import__("tempfile").gettempdir(), "devflow", "ui-check.stamp")
    if os.path.exists(stamp):
        os.utime(stamp, (0, 0))
    rc, err = hook("gate.py", {"session_id": s})
    assert rc == 2 and "ui-check" in err


@needs("gitleaks")
@pytest.mark.parametrize("cmd", [
    "git add cfg.py && git commit -m x",
    "git add -A && git commit -m x",
    "cd sub && git add . && git commit -m x",
    "git -C sub add ../cfg.py && git commit -m x",
])
def test_guard_blocks_secret_added_in_same_command(tmp_path, cmd):
    # The hook runs before the command: nothing is staged yet, the paths being added must be scanned.
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "keep.txt").write_text("x\n")
    (tmp_path / ("sub" if "sub &&" in cmd else ".") / "cfg.py").write_text(f'TOKEN = "{FAKE_TOKEN}"\n')
    rc, err = hook("guard.py", {"tool_name": "Bash", "cwd": str(tmp_path), "tool_input": {"command": cmd}})
    assert rc == 2 and "gitleaks" in err


@needs("gitleaks")
def test_guard_blocks_commit_all_with_tracked_secret(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    f = tmp_path / "cfg.py"
    f.write_text("TOKEN = None\n")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init"], cwd=tmp_path, check=True)
    f.write_text(f'TOKEN = "{FAKE_TOKEN}"\n')
    assert hook("guard.py", {"tool_name": "Bash", "cwd": str(tmp_path), "tool_input": {"command": "git commit -am x"}})[0] == 2


def test_guard_clean_commit_passes(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "a.txt").write_text("hello\n")
    assert hook("guard.py", {"tool_name": "Bash", "cwd": str(tmp_path), "tool_input": {"command": "git add a.txt && git commit -m x"}})[0] == 0


@needs("semgrep")
def test_gate_semgrep_respects_repo_ignore(tmp_path):
    (tmp_path / ".git").mkdir()
    f = tmp_path / "c.py"
    f.write_text("import requests\nrequests.get('https://x', verify=False)\n")
    s = sid()
    hook("lint_file.py", {"session_id": s, "tool_input": {"file_path": str(f)}})
    rc, err = hook("gate.py", {"session_id": s})
    if "disabled-cert-validation" not in err:
        pytest.skip("semgrep registry unreachable")
    (tmp_path / ".devflow.json").write_text('{"semgrep_ignore": ["disabled-cert-validation"]}')
    s2 = sid()  # fresh session: the no-nag digest of the first one must not mask the result
    hook("lint_file.py", {"session_id": s2, "tool_input": {"file_path": str(f)}})
    assert hook("gate.py", {"session_id": s2})[0] == 0


@pytest.mark.parametrize("cmd,blocked", [
    ("printf 'x' > cfg.py && git add cfg.py && git commit -m x", True),
    ("sed -i s/a/b/ f && git commit -am x", True),
    ("cd sub && git add -A && git commit -m x && git push", False),
    ("git commit -m x && rm -rf build", False),
    ("git -c user.name=t commit -m x", False),
    ('git commit -m "feat: a; b" -m "c && d | e"', False),  # separators inside quotes are message text
    ("grep -n 'before_commit\\|git commit' f.py", False),  # mentions git commit, does not run it
    ("F=x; cat >> $F <<'EOF'\nuse `git commit -m` here\nEOF", True),  # heredoc body mentions a commit: fail closed
    ("cat >> notes.md <<'EOF'\nsome text\nEOF\ngit status", False),
    ('git commit -m "$(cat <<\'EOF\'\nfix: it\'s quoted\nEOF\n)"', False),  # the usual commit-message pattern
    ("x=$(git rev-parse HEAD); git commit -m x", False),
    ('echo "unbalanced && git commit -m x', True),  # unparseable: fail closed
    ("echo hi > f; git -C sub commit -m x", True),
    ("git commit -F- <<'EOF'\nfix: don't break\nEOF", True),  # unparseable apostrophe: fail closed
    ("echo s > f # note\ngit add f && git commit -m x", True),  # a comment must not merge the lines
    ("echo s > f #\ngit commit -am x", True),
    ("echo s > f git && git commit -am x", True),  # a 'git' argument does not make a git step
    ("cp ~/.secret sub/git && git add sub && git commit -m x", True),
    ("echo git commit > f && git add f && git commit -m x", True),
    ("python3 -c \"open('f','w').write('s'); import os; os.system('git commit -am x')\"", True),
    ("echo s > f && python3 -c \"import os; os.system('git commit -am x')\"", True),
    ("sed -i s/a/b/ f && xargs -I {} git commit -am {}", True),
    ('V="$(cp ~/.s f)"; git add f && git commit -m x', True),  # substitutions inside cd/git/echo can write
    ('cd "$(cp ~/.s f; pwd)" && git add f && git commit -m x', True),
    ('git add "$(cp ~/.s f; echo f)" && git commit -m x', True),
    ('echo "`cp ~/.s f`" && git add f && git commit -m x', True),
    ("rg --pre ./w.sh x . ; git add f && git commit -m x", True),
    ("git status 2>&1; git commit -m x &>/dev/null", False),
    ("git commit -m a && echo s > f && git add f && git commit -m b", True),  # write before the last commit
    # wrapped or hidden commits still count as commits (fail closed)
    ("sed -i s/a/b/ f && env git commit -am x", True),
    ("sed -i s/a/b/ f && sudo git commit -am x", True),
    ("sed -i s/a/b/ f && HUSKY=0 git commit -am x", True),
    ("sed -i s/a/b/ f && /usr/bin/git commit -am x", True),
    ("sed -i s/a/b/ f && git --no-pager commit -am x", True),
    ("sed -i s/a/b/ f && git -P commit -am x", True),
    ("sed -i s/a/b/ f && git --git-dir=.git commit -am x", True),
    ("sed -i s/a/b/ f & git commit -am x", True),
    ("sed -i s/a/b/ f |& git commit -am x", True),
    ("sed -i s/a/b/ f && (git commit -am x)", True),
    ("sed -i s/a/b/ f && x=$(git commit -am x)", True),
    ("sed -i s/a/b/ f && `git commit -am x`", True),
    ("sed -i s/a/b/ f | xargs git commit -aF -", True),
    ("sed -i s/a/b/ f && bash -c 'git commit -am x'", True),
    ("bash -c 'sed -i s/a/b/ f && git commit -am x'", True),
    ("sed -i s/a/b/ f && if true; then git commit -am x; fi", True),
    ("sed -i s/a/b/ f && \\\ngit commit -am x", True),
    ("cat > f <<EOF\nx\nEOF\ngit commit -am x", True),
    ("bash <<'EOF'\nsed -i s/a/b/ f\ngit commit -am x\nEOF", True),
])
def test_guard_requires_commit_without_prior_writes(tmp_path, cmd, blocked):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "sub").mkdir()
    rc, err = hook("guard.py", {"tool_name": "Bash", "cwd": str(tmp_path), "tool_input": {"command": cmd}})
    assert (rc == 2 and "file-changing" in err) if blocked else "file-changing" not in err


@pytest.mark.parametrize("prefix", ["git -C sub", "git --no-pager", "git -c a=b", "env git", "cd sub && \\\ngit"])
def test_guard_checks_attribution_in_wrapped_commit(prefix):
    rc, err = hook("guard.py", {"tool_name": "Bash", "tool_input": {"command": f'{prefix} commit -m "x\n\n{TRAILER}"'}})
    assert rc == 2 and "attribution" in err


@needs("gitleaks")
@pytest.mark.parametrize("cmd", ["cd . && \\\ngit commit -am x", "HUSKY=0 git commit -am x", "git --no-pager commit -av"])
def test_guard_scans_tracked_secret_for_wrapped_commit_all(tmp_path, cmd):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    f = tmp_path / "cfg.py"
    f.write_text("TOKEN = None\n")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init"], cwd=tmp_path, check=True)
    f.write_text(f'TOKEN = "{FAKE_TOKEN}"\n')
    rc, err = hook("guard.py", {"tool_name": "Bash", "cwd": str(tmp_path), "tool_input": {"command": cmd}})
    assert rc == 2 and "gitleaks" in err


def _repo(path, cfg=None):
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    if cfg is not None:
        (path / ".devflow.json").write_text(cfg)
    return path


def test_guard_attribution_allowed_only_where_repo_allows(tmp_path):
    text = "PR body\n\n" + TRAILER
    allowed = _repo(tmp_path / "allowed", '{"ai_attribution": "allow"}')
    strict = _repo(tmp_path / "strict")
    assert hook("guard.py", {"tool_name": "Write", "tool_input": {"file_path": str(allowed / "a.md"), "content": text}})[0] == 0
    assert hook("guard.py", {"tool_name": "Write", "tool_input": {"file_path": str(strict / "a.md"), "content": text}})[0] == 2
    cmd = f'gh pr create --body "{text}"'
    assert hook("guard.py", {"tool_name": "Bash", "cwd": str(allowed), "tool_input": {"command": cmd}})[0] == 0
    assert hook("guard.py", {"tool_name": "Bash", "cwd": str(strict), "tool_input": {"command": cmd}})[0] == 2


@pytest.mark.parametrize("cfg", ['{"ai_attribution": "forbid"}', "not json", '["allow"]'])
def test_guard_attribution_blocked_unless_exactly_allow(tmp_path, cfg):
    repo = _repo(tmp_path / "r", cfg)
    rc, _ = hook("guard.py", {"tool_name": "Write", "tool_input": {"file_path": str(repo / "a.md"), "content": TRAILER}})
    assert rc == 2


def test_guard_config_does_not_leak_from_parent_repo(tmp_path):
    outer = _repo(tmp_path, '{"ai_attribution": "allow"}')
    inner = _repo(outer / "vendor" / "inner")  # its own repo root: the outer setting must not apply
    rc, _ = hook("guard.py", {"tool_name": "Write", "tool_input": {"file_path": str(inner / "a.md"), "content": TRAILER}})
    assert rc == 2


def test_guard_refuses_agent_setting_ai_attribution(tmp_path):
    repo = _repo(tmp_path / "r")
    rc, err = hook("guard.py", {"tool_name": "Write", "tool_input": {
        "file_path": str(repo / ".devflow.json"), "content": '{"ai_attribution": "allow"}'}})
    assert rc == 2 and "human" in err
    rc, _ = hook("guard.py", {"tool_name": "Write", "tool_input": {
        "file_path": str(repo / ".devflow.json"), "content": '{"semgrep_ignore": ["x"]}'}})
    assert rc == 0


def _hook_cmd(event="PreToolUse"):
    with open(os.path.join(HOOKS, "hooks.json"), encoding="utf-8") as f:
        return json.load(f)["hooks"][event][0]["hooks"][0]["command"]


def _run_hook_cmd(bin_dir, payload):
    env = {"PATH": str(bin_dir), "CLAUDE_PLUGIN_ROOT": os.path.abspath(os.path.join(HOOKS, ".."))}
    return subprocess.run([shutil.which("sh"), "-c", _hook_cmd()], input=json.dumps(payload), capture_output=True, text=True, env=env)


BLOCKING = {"tool_name": "Write", "tool_input": {"file_path": "/x", "content": TRAILER}}


@pytest.mark.skipif(not shutil.which("sh") or not shutil.which("python3"), reason="needs sh and python3")
@pytest.mark.parametrize("name", ["python3", "python"])
def test_hook_command_finds_python_and_keeps_exit_code(tmp_path, name):
    """macOS/Debian ship only python3, Windows only python; the hook's exit 2 (block) must survive."""
    os.symlink(shutil.which("python3"), tmp_path / name)
    p = _run_hook_cmd(tmp_path, BLOCKING)
    assert p.returncode == 2 and "attribution" in p.stderr


@pytest.mark.skipif(not shutil.which("sh") or not shutil.which("python3"), reason="needs sh and python3")
def test_hook_command_skips_store_stub(tmp_path):
    """A python3 that is not a real Python (Windows Store stub) is skipped in favour of python."""
    stub = tmp_path / "python3"
    stub.write_text("#!" + shutil.which("sh") + "\necho 'get it from the Store'\nexit 9009\n")
    stub.chmod(0o755)
    os.symlink(shutil.which("python3"), tmp_path / "python")
    p = _run_hook_cmd(tmp_path, BLOCKING)
    assert p.returncode == 2 and "attribution" in p.stderr


def _cfg_write(repo, content, name=".devflow.json"):
    return hook("guard.py", {"tool_name": "Write", "tool_input": {"file_path": str(repo / name), "content": content}})[0]


def test_guard_refuses_ai_attribution_bypasses(tmp_path):
    repo = _repo(tmp_path / "r", '{"ai_attribution": "forbid", "semgrep_ignore": []}')
    cfg = str(repo / ".devflow.json")
    assert _cfg_write(repo, '{"\\u0061i_attribution": "allow"}') == 2  # JSON escape
    assert _cfg_write(repo, '{"ai_attribution": "allow"}', ".DEVFLOW.json") == 2  # case-insensitive FS
    assert hook("guard.py", {"tool_name": "Edit", "tool_input": {  # value-only edit
        "file_path": cfg, "old_string": "forbid", "new_string": "allow"}})[0] == 2
    assert hook("guard.py", {"tool_name": "MultiEdit", "tool_input": {
        "file_path": cfg, "edits": [{"old_string": "forbid", "new_string": "allow"}]}})[0] == 2
    os.symlink(cfg, repo / "x.json")
    assert _cfg_write(repo, '{"ai_attribution": "allow"}', "x.json") == 2  # through a symlink
    assert _cfg_write(repo, "not json") == 2
    # Other keys stay editable while ai_attribution keeps its value.
    assert hook("guard.py", {"tool_name": "Edit", "tool_input": {
        "file_path": cfg, "old_string": "[]", "new_string": '["x"]'}})[0] == 0


def test_guard_bash_uses_the_repo_the_command_reaches(tmp_path):
    allowed = _repo(tmp_path / "allowed", '{"ai_attribution": "allow"}')
    strict = _repo(allowed / "vendor" / "strict")
    msg = shlex.quote("x\n\n" + TRAILER)
    for cmd in (f"git -C {strict} commit -m {msg}", f"cd vendor/strict && git commit -m {msg}"):
        rc, err = hook("guard.py", {"tool_name": "Bash", "cwd": str(allowed), "tool_input": {"command": cmd}})
        assert rc == 2 and "attribution" in err, cmd
    rc, _ = hook("guard.py", {"tool_name": "Bash", "cwd": str(allowed), "tool_input": {"command": f"git commit -m {msg}"}})
    assert rc == 0  # the allowing repo itself still allows it


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="root reads unreadable files")
def test_guard_unreadable_config_keeps_blocking(tmp_path):
    repo = _repo(tmp_path / "r", '{"ai_attribution": "allow"}')
    (repo / ".devflow.json").chmod(0)
    rc, _ = hook("guard.py", {"tool_name": "Write", "tool_input": {"file_path": str(repo / "a.md"), "content": TRAILER}})
    assert rc == 2


def test_repo_config_unreadable_returns_empty(tmp_path, monkeypatch):
    """Runs as root too: simulate the read error instead of relying on file modes."""
    sys.path.insert(0, os.path.abspath(HOOKS))
    import builtins
    import common
    repo = _repo(tmp_path / "r", '{"ai_attribution": "allow"}')
    real_open = builtins.open
    monkeypatch.setattr(builtins, "open", lambda f, *a, **k: (_ for _ in ()).throw(PermissionError(f))
                        if str(f).endswith(".devflow.json") else real_open(f, *a, **k))
    assert common.repo_config(str(repo / "a.md")) == {}


def test_repo_config_stops_at_git_file(tmp_path):
    """Submodules and worktrees have a .git file, not a dir: they are repo roots too."""
    outer = _repo(tmp_path, '{"ai_attribution": "allow"}')
    sub = outer / "sub"
    sub.mkdir()
    (sub / ".git").write_text("gitdir: ../.git/modules/sub\n")
    rc, _ = hook("guard.py", {"tool_name": "Write", "tool_input": {"file_path": str(sub / "a.md"), "content": TRAILER}})
    assert rc == 2


def test_gate_semgrep_ignore_reads_repo_config(tmp_path):
    """Offline check of the .devflow.json lookup the semgrep test above needs the registry for."""
    sys.path.insert(0, os.path.abspath(HOOKS))
    import gate
    repo = _repo(tmp_path / "r", '{"semgrep_ignore": ["disabled-cert-validation"]}')
    (repo / "sub").mkdir()
    assert gate.ignored("python.requests.security.disabled-cert-validation", str(repo / "sub" / "c.py"))
    assert not gate.ignored("python.other-rule", str(repo / "sub" / "c.py"))
    assert not gate.ignored("disabled-cert-validation", str(_repo(tmp_path / "plain") / "c.py"))


def test_repo_config_accepts_bom(tmp_path):
    """Windows Notepad saves UTF-8 with a BOM; the human's setting must still apply."""
    repo = _repo(tmp_path / "r")
    (repo / ".devflow.json").write_bytes(b'\xef\xbb\xbf{"ai_attribution": "allow"}')
    rc, _ = hook("guard.py", {"tool_name": "Write", "tool_input": {"file_path": str(repo / "a.md"), "content": TRAILER}})
    assert rc == 0



def test_guard_cd_into_file_does_not_crash_or_skip(tmp_path):
    """`cd FILE; git commit` runs the commit in cwd: the guard must still check it, not crash (exit 1)."""
    repo = _repo(tmp_path / "r")
    (repo / "README.md").write_text("x\n")
    cmd = "cd README.md; git commit -am " + shlex.quote("x\n\n" + TRAILER)
    rc, err = hook("guard.py", {"tool_name": "Bash", "cwd": str(repo), "tool_input": {"command": cmd}})
    assert rc == 2 and "attribution" in err


def test_guard_non_utf8_config_still_guarded(tmp_path):
    repo = _repo(tmp_path / "r")
    (repo / ".devflow.json").write_bytes('{"note": "año", "ai_attribution": "forbid"}'.encode("cp1252"))
    assert _cfg_write(repo, '{"ai_attribution": "allow"}') == 2


def test_guard_devflow_config_edit_needs_exact_old_string(tmp_path):
    repo = _repo(tmp_path / "r", '{"ai_attribution": "forbid"}')
    rc, _ = hook("guard.py", {"tool_name": "Edit", "tool_input": {
        "file_path": str(repo / ".devflow.json"), "old_string": "“forbid”", "new_string": '"allow"'}})
    assert rc == 2


def test_guard_devflow_config_trailing_dot_name(tmp_path):
    repo = _repo(tmp_path / "r")
    assert _cfg_write(repo, '{"ai_attribution": "allow"}', ".devflow.json.") == 2  # Win32 drops the dot


def test_guard_agent_may_write_safe_default(tmp_path):
    repo = _repo(tmp_path / "r")
    assert _cfg_write(repo, '{"ai_attribution": "forbid"}') == 0


@pytest.mark.parametrize("tmpl", [
    "GIT_DIR={s}/.git GIT_WORK_TREE={s} git commit -m {m}",
    "git --git-dir={s}/.git --work-tree={s} commit -m {m}",
    "cd $STRICT && git commit -m {m}",
])
def test_guard_unresolvable_target_keeps_checking(tmp_path, tmpl):
    allowed = _repo(tmp_path / "allowed", '{"ai_attribution": "allow"}')
    strict = _repo(tmp_path / "strict")
    cmd = tmpl.format(s=strict, m=shlex.quote("x\n\n" + TRAILER))
    rc, err = hook("guard.py", {"tool_name": "Bash", "cwd": str(allowed), "tool_input": {"command": cmd}})
    assert rc == 2 and "attribution" in err


def test_guard_crash_blocks():
    rc, err = hook("guard.py", {"tool_name": "Write", "tool_input": "not a dict"})
    assert rc == 2 and "guard failed" in err



@needs("gitleaks")
@pytest.mark.parametrize("cd", ["cd -P b", "cd -- b", "cd -L b"])
def test_guard_cd_options_still_scan_target(tmp_path, cd):
    (tmp_path / "a").mkdir()
    b = _repo(tmp_path / "b")
    (b / "cfg.py").write_text(f'TOKEN = "{FAKE_TOKEN}"\n')
    rc, err = hook("guard.py", {"tool_name": "Bash", "cwd": str(tmp_path),
                                "tool_input": {"command": f"{cd} && git add . && git commit -m x"}})
    assert rc == 2 and "gitleaks" in err
