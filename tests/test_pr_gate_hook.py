"""The PR gate hook (scripts/pr_gate_hook.sh): a push or PR is refused until the
gate has passed on this tree — for Claude Code's payload (tool_input.command,
exit 2 + stderr) and Antigravity's (toolCall.args.CommandLine, a decision on
stdout). Each test runs the real hook in a throwaway repo."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HOOK = ROOT / "scripts" / "pr_gate_hook.sh"
GATE = ROOT / "scripts" / "pr_gate.sh"

pytestmark = pytest.mark.skipif(not (shutil.which("bash") and shutil.which("git")),
                                reason="the hook is a bash script over git")

FRESH_GATE = "#!/usr/bin/env bash\necho 'pr-gate: fresh (stub)'\nexit 0\n"


def _env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["XLII_PY"] = sys.executable
    return env


def _repo(tmp_path: Path, gate: str | None = None) -> Path:
    """A repo holding the hook and the real gate (or a stub), its marker stale."""
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    shutil.copy(HOOK, repo / "scripts" / "pr_gate_hook.sh")
    if gate is None:
        shutil.copy(GATE, repo / "scripts" / "pr_gate.sh")
    else:
        (repo / "scripts" / "pr_gate.sh").write_text(gate)
    env = _env()
    subprocess.run(["git", "init", "-q", str(repo)], check=True, env=env)
    subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t",
                    "commit", "-q", "--allow-empty", "-m", "init"], check=True, env=env)
    git_dir = subprocess.run(["git", "-C", str(repo), "rev-parse", "--absolute-git-dir"],
                             check=True, env=env, capture_output=True, text=True).stdout.strip()
    Path(git_dir, "pr-gate.ok").write_text("0000000000000000 2026-10-28T00:00 stale\n")
    return repo


def _hook(repo: Path, payload) -> subprocess.CompletedProcess:
    data = payload if isinstance(payload, str) else json.dumps(payload)
    return subprocess.run(["bash", str(repo / "scripts" / "pr_gate_hook.sh")], input=data,
                          capture_output=True, text=True, env=_env(), timeout=60)


def _agy(command: str) -> dict:
    return {"toolCall": {"name": "run_command", "args": {"CommandLine": command, "Cwd": "/w"}},
            "stepIdx": 4, "conversationId": "c", "workspacePaths": ["/w"]}


def test_a_commandline_push_with_a_stale_marker_is_denied(tmp_path):
    """source: spec proposals/antigravity-google-parity.md §1.4 (A0 gate: blocks an un-gated git push payload shaped with tool_input.CommandLine)"""
    repo = _repo(tmp_path)
    for payload in ({"tool_input": {"CommandLine": "git push origin feat"}}, _agy("git push origin feat"),
                    _agy("ruff check . && gh pr create --fill")):
        done = _hook(repo, payload)
        assert done.returncode == 0, payload
        answer = json.loads(done.stdout)
        assert answer["decision"] == "deny"
        assert answer["reason"].startswith("PR GATE: refusing the push/PR — pr-gate: STALE")
        assert "Run scripts/pr_gate.sh" in answer["reason"]


def test_claude_code_push_is_still_exit_2_on_stderr(tmp_path):
    """source: invariant Claude Code's payload is answered as before: exit 2, the reason on stderr, nothing on stdout"""
    repo = _repo(tmp_path)
    done = _hook(repo, {"tool_input": {"command": "git push origin feat"}})
    assert done.returncode == 2 and done.stdout == ""
    assert done.stderr.startswith("PR GATE: refusing the push/PR — pr-gate: STALE")
    quiet = _hook(repo, {"tool_input": {"command": "ls -la"}})
    assert (quiet.returncode, quiet.stdout, quiet.stderr) == (0, "", "")


def test_antigravity_gets_allow_for_everything_else(tmp_path):
    """source: spec antigravity.google/docs/hooks (PreToolUse output: decision is required; allow delegates to the default policy)"""
    repo = _repo(tmp_path)
    for command in ("npm test", "echo 'git push'", "git status"):
        done = _hook(repo, _agy(command))
        assert done.returncode == 0 and json.loads(done.stdout) == {"decision": "allow"}, command


def test_a_fresh_gate_lets_both_through(tmp_path):
    """source: spec CLAUDE.md (the hook refuses git push until scripts/pr_gate.sh --check passes)"""
    repo = _repo(tmp_path, gate=FRESH_GATE)
    agy = _hook(repo, _agy("git push origin feat"))
    assert agy.returncode == 0 and json.loads(agy.stdout) == {"decision": "allow"}
    claude = _hook(repo, {"tool_input": {"command": "git push origin feat"}})
    assert (claude.returncode, claude.stdout, claude.stderr) == (0, "", "")


def test_a_push_into_another_checkout_is_judged_by_that_checkouts_gate(tmp_path):
    """source: live 2026-10-31 — a worktree gated green was refused on the launch checkout's stale marker (and the reverse could pass)
    `cd <wt> && git push` and `git -C <wt> push` read the worktree's own gate;
    a bare push still reads the hook's own checkout."""
    home = _repo(tmp_path)                                   # the launch checkout: marker stale
    wt = _repo(tmp_path / "wt", gate=FRESH_GATE)             # the target checkout: its gate fresh
    for command in (f"cd {wt} && git push -u origin fix", f"git -C {wt} push", f"cd '{wt}'; git push"):
        done = _hook(home, {"tool_input": {"command": command}})
        assert (done.returncode, done.stderr) == (0, ""), command
    bare = _hook(home, {"tool_input": {"command": "git push origin fix"}})
    assert bare.returncode == 2 and "STALE" in bare.stderr
    back = _hook(wt, {"tool_input": {"command": f"cd {home} && git push"}})
    assert back.returncode == 2 and "STALE" in back.stderr  # a fresh tree never vouches for another
