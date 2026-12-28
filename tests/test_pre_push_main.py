"""The pre-push hook (.githooks/pre-push): main takes PRs only, whoever
pushes — a harness with its permissions auto-approved included, and a version
stamp too (the GitHub ruleset on main, 2026-11-01). Each
test runs the real hook in a throwaway repo, the gate stubbed fresh."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HOOK = ROOT / ".githooks" / "pre-push"
ZERO = "0" * 40

pytestmark = pytest.mark.skipif(not (shutil.which("bash") and shutil.which("git")),
                                reason="the hook is a bash script over git")


def _git(repo: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True, env=env).stdout.strip()


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "scripts" / "pr_gate.sh").write_text("#!/usr/bin/env bash\nexit 0\n")
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    return repo


def _commit(repo: Path, subject: str) -> str:
    _git(repo, "commit", "-q", "--allow-empty", "-m", subject)
    return _git(repo, "rev-parse", "HEAD")


def _push(repo: Path, line: str, **env: str) -> subprocess.CompletedProcess:
    full = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") and k != "XLII_PUSH_MAIN"}
    full.update(env)
    return subprocess.run(["bash", str(HOOK), "origin", "url"], cwd=repo, input=line + "\n",
                          capture_output=True, text=True, env=full)


def test_main_takes_prs_only_even_a_version_stamp(tmp_path):
    """source: live xlii-lab ruleset 26337781 on main, PR required, no bypass actors, 2026-11-01
    A feature commit and a stamp commit pushed to main are both refused with the
    PR line; a branch push passes; deleting main is refused."""
    repo = _repo(tmp_path)
    base = _git(repo, "rev-parse", "HEAD")
    feat = _commit(repo, "feat: a harness's edit")
    out = _push(repo, f"refs/heads/main {feat} refs/heads/main {base}")
    assert out.returncode == 1 and "main takes PRs only" in out.stderr
    assert _push(repo, f"refs/heads/x {feat} refs/heads/feat/x {ZERO}").returncode == 0

    _git(repo, "reset", "-q", "--hard", base)
    stamp = _commit(repo, "chore: stamp 1.26302.11067 after #916 (11067 green)")
    out = _push(repo, f"refs/heads/main {stamp} refs/heads/main {base}")
    assert out.returncode == 1 and "a version stamp too" in out.stderr

    gone = _push(repo, f"(delete) {ZERO} refs/heads/main {base}")
    assert gone.returncode == 1 and "never delete main" in gone.stderr


def test_no_env_var_opens_main_any_more(tmp_path):
    """source: live xlii-lab ruleset 26337781 on main, no bypass actors, 2026-11-01
    XLII_PUSH_MAIN used to let the owner push main by name; GitHub now refuses
    every direct push, so the hook no longer pretends otherwise."""
    repo = _repo(tmp_path)
    base = _git(repo, "rev-parse", "HEAD")
    feat = _commit(repo, "fix: the owner's hotfix")
    line = f"refs/heads/main {feat} refs/heads/main {base}"
    assert _push(repo, line).returncode == 1
    assert _push(repo, line, XLII_PUSH_MAIN="1").returncode == 1
