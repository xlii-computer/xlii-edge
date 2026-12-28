"""The local gate's proposals-only rule compares against the branch's upstream
(scripts/scope_base.sh): a proposal pushed to dev skips pytest even though dev
carries code main does not."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

pytestmark = pytest.mark.skipif(not (shutil.which("bash") and shutil.which("git")),
                                reason="the gate's scope rule is bash over git")


def _env() -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
    return env


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True,
                          env=_env()).stdout.strip()


def _sh(repo: Path, script: str, *args: str) -> str:
    return subprocess.run(["bash", f"scripts/{script}", *args], cwd=repo, check=True, capture_output=True,
                          text=True, env=_env()).stdout.strip()


def _commit(repo: Path, path: str, text: str) -> None:
    f = repo / path
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text)
    _git(repo, "add", path)
    _git(repo, "commit", "-q", "-m", f"add {path}")


@pytest.fixture
def house(tmp_path):
    remote, repo = tmp_path / "remote.git", tmp_path / "repo"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True, env=_env())
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True, env=_env())
    (repo / "scripts").mkdir()
    for s in ("scope_base.sh", "ci_scope.sh"):
        shutil.copy(ROOT / "scripts" / s, repo / "scripts" / s)
    _git(repo, "add", "scripts")
    _commit(repo, "xlii/a.py", "x = 1\n")
    _git(repo, "remote", "add", "origin", str(remote))
    _git(repo, "push", "-q", "-u", "origin", "main")
    return repo


def test_a_proposal_pushed_to_dev_is_scoped_against_dev_not_main(house):
    """source: owner 2026-11-02 "time is money. yes. do that" — a one-file proposal on dev ran the full suite because dev carries code main does not"""
    _git(house, "checkout", "-q", "-b", "dev")
    _commit(house, "xlii/b.py", "y = 2\n")                       # code dev has and main lacks
    _git(house, "push", "-q", "-u", "origin", "dev")            # gated before it was pushed
    _commit(house, "proposals/idea.md", "# an idea\n")
    assert _sh(house, "scope_base.sh") == "origin/dev"
    assert _sh(house, "ci_scope.sh", "origin/dev", "--tree") == "proposals"
    assert _sh(house, "ci_scope.sh", "origin/main", "--tree") == "code"      # the old rule: full suite


def test_code_since_the_upstream_still_runs_the_suite(house):
    """source: invariant only a change that is proposals-only since the last gated push skips pytest"""
    _git(house, "checkout", "-q", "-b", "dev")
    _git(house, "push", "-q", "-u", "origin", "dev")
    _commit(house, "proposals/idea.md", "# an idea\n")
    _commit(house, "xlii/c.py", "z = 3\n")
    assert _sh(house, "ci_scope.sh", _sh(house, "scope_base.sh"), "--tree") == "code"
    _git(house, "reset", "-q", "--hard", "HEAD~1")              # back to the proposal alone…
    assert _sh(house, "ci_scope.sh", "origin/dev", "--tree") == "proposals"
    (house / "xlii" / "d.py").write_text("w = 4\n")             # …and uncommitted code counts (--tree)
    assert _sh(house, "ci_scope.sh", "origin/dev", "--tree") == "code"


def test_a_branch_with_no_upstream_is_scoped_against_main(house):
    """source: shape"""
    _git(house, "checkout", "-q", "-b", "feat/x")
    assert _sh(house, "scope_base.sh") == "origin/main"
