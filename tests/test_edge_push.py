"""One edge build per zodiac sign (proposals/xlii-edge.md E2): sign-cycle
cadence, dry-run verdict, squashed staging push with zero lab history, guard
refusal, and the lab workflow contract."""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "push_edge.py"
WORKFLOW = ROOT / ".github" / "workflows" / "edge-export.yml"

pytestmark = pytest.mark.skipif(not SCRIPT.is_file(), reason="lab-only: push_edge.py is not in a public snapshot")


def _mod():
    spec = importlib.util.spec_from_file_location("_push_edge", SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _lab(tmp_path: Path, files: dict[str, str]) -> Path:
    root = tmp_path / "lab"
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "-C", str(root), "init", "-q"], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "private lab commit 1"], check=True)
    # Add a second commit so we can verify no lab history crosses into staging
    (root / "xlii" / "second.py").write_text("z = 2\n", encoding="utf-8")
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "private lab commit 2"], check=True)
    return root


def _bare_remote(tmp_path: Path, name: str = "edge.git") -> Path:
    remote = tmp_path / name
    subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
    return remote


def _staging(remote: Path) -> str:
    return subprocess.run(
        ["git", "-C", str(remote), "rev-parse", "staging"], capture_output=True, text=True, check=True,
    ).stdout.strip()


def _lists(tmp_path: Path, allow: str, markers: str) -> tuple[Path, Path]:
    a, m = tmp_path / "allow.txt", tmp_path / "markers.txt"
    a.write_text(allow, encoding="utf-8")
    m.write_text(markers, encoding="utf-8")
    return a, m


def test_fixed_clock_publishes_only_on_first_monday_of_each_sign():
    """source: spec proposals/xlii-edge.md (E2 gate: on a fixed clock it publishes on the first Monday of a new sign and on no other Monday of that sign)"""
    P = _mod()
    # Walk every Monday across 53 weeks (2026-11-02 through 2027-11-01), including Capricorn across Dec -> Jan
    start = dt.date(2026, 11, 2)
    assert start.weekday() == 0
    tags: list[str] = []
    published: list[tuple[dt.date, str]] = []
    for week in range(53):
        day = start + dt.timedelta(days=7 * week)
        d = P.decide(day, tags)
        if d.should_publish:
            published.append((day, d.today_sign))
            # Simulate E1 minting that day's edge tag
            tags.append(f"v0.{day.year % 100:02d}{day.timetuple().tm_yday:03d}.12000+edge.{d.today_sign}")

    # 13 signs visited over 53 weeks: scorpio (Nov 2026) through scorpio (Nov 2027) — never twice in one cycle
    signs = [s for _, s in published]
    assert signs[:12] == [
        "scorpio", "sagittarius", "capricorn", "aquarius", "pisces", "aries",
        "taurus", "gemini", "cancer", "leo", "virgo", "libra",
    ]
    assert signs[12] == "scorpio"
    # Capricorn straddles Dec 22 -> Jan 19: must publish only ONCE across the year boundary (Dec 28, not Jan 4/11/18)
    cap_dates = [day for day, s in published if s == "capricorn"]
    assert cap_dates == [dt.date(2026, 12, 28)]
    # Every published date is 0..6 days after its sign's start (except the initial empty-repo publish)
    for day, sign in published[1:]:
        _, cycle_start = P.sign_cycle(day)
        assert 0 <= (day - cycle_start).days <= 6, (day, sign, cycle_start)


@pytest.mark.parametrize("switch", [None, "true"], ids=["switch off", "switch on"])
def test_dry_run_prints_signs_and_verdict_without_pushing(tmp_path, capsys, monkeypatch, switch):
    """source: spec proposals/xlii-edge.md (E2 gate: a dry run prints today's sign, the last edge's sign and the verdict, even with the publish switch off; with it on, a dry run still pushes nothing)"""
    P = _mod()
    # With the switch off nothing is pushed, dry run or not. Only the run with it on shows that the flag itself
    # holds a push back, and that is the state the lab is in from the day the owner turns the switch on.
    if switch is None:
        monkeypatch.delenv("XLII_EDGE_PUBLISH", raising=False)
    else:
        monkeypatch.setenv("XLII_EDGE_PUBLISH", switch)
    root = _lab(tmp_path, {
        "xlii/a.py": "x = 1\n",
        "scripts/edge_workflow.yml": "name: edge\n",
    })
    remote = _bare_remote(tmp_path)
    allow, markers = _lists(tmp_path, "xlii/\n", "secret-box-name\n")

    code = P.main([
        "--dry-run", "--date", "2026-12-14", "--remote", str(remote),
        "--root", str(root), "--allowlist", str(allow), "--markers", str(markers),
    ])
    out = capsys.readouterr().out
    assert code == 0
    assert "today=sagittarius" in out and "last=none" in out and "verdict=publish" in out
    assert "nothing pushed" in out
    # Bare remote stays completely empty on dry-run
    refs = subprocess.run(["git", "-C", str(remote), "for-each-ref"], capture_output=True, text=True, check=True).stdout
    assert refs.strip() == ""


def test_push_edge_squashes_allowlisted_snapshot_onto_staging_with_no_lab_history(tmp_path, capsys, monkeypatch):
    """source: spec proposals/xlii-edge.md (E2: push one squashed commit with xlii-lab@<sha> subject and no lab history, skip once sign is minted)"""
    P = _mod()
    monkeypatch.setenv("XLII_EDGE_PUBLISH", "true")
    root = _lab(tmp_path, {
        "xlii/a.py": "x = 1\n",
        "xlii/help/manifest.yaml": "version: 1\nrepo: xlii-computer/xlii-lab\ntopics: []\n",
        "docs/help/manifest.yaml": "version: 1\nrepo: xlii-computer/xlii-lab\ntopics: []\n",
        "proposals/private.md": "never ships\n",
        "scripts/edge_workflow.yml": "name: edge\n",
        "scripts/push_edge.py": "# lab-only\n",
    })
    remote = _bare_remote(tmp_path)
    allow, markers = _lists(tmp_path, "xlii/\ndocs/help/\n", "secret-box-name\n")
    lab_sha = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--short=9", "HEAD"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()

    code = P.main([
        "--date", "2026-11-02", "--remote", str(remote),
        "--root", str(root), "--allowlist", str(allow), "--markers", str(markers),
    ])
    out = capsys.readouterr().out
    assert code == 0 and f"xlii-lab@{lab_sha}" in out

    # Inspect the pushed staging branch on the bare remote
    log = subprocess.run(
        ["git", "-C", str(remote), "log", "staging", "--format=%P|%s"],
        capture_output=True, text=True, check=True,
    ).stdout.strip().splitlines()
    assert log == [f"|xlii-lab@{lab_sha}"]          # single orphan commit, zero parents, exact subject for E1
    # the lab's history has an author too ("t <t@t>" here): the public commit is the bot's, as author and as committer
    who = subprocess.run(
        ["git", "-C", str(remote), "log", "staging", "--format=%an <%ae>|%cn <%ce>"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    assert who == f"{P.BOT_NAME} <{P.BOT_EMAIL}>|{P.BOT_NAME} <{P.BOT_EMAIL}>"
    first = _staging(remote)

    tree_files = set(subprocess.run(
        ["git", "-C", str(remote), "ls-tree", "-r", "--name-only", "staging"],
        capture_output=True, text=True, check=True,
    ).stdout.splitlines())
    assert ".github/workflows/edge.yml" in tree_files
    assert "xlii/a.py" in tree_files and "xlii/second.py" in tree_files
    assert "proposals/private.md" not in tree_files and "scripts/push_edge.py" not in tree_files
    manifest = subprocess.run(
        ["git", "-C", str(remote), "show", "staging:xlii/help/manifest.yaml"],
        capture_output=True, text=True, check=True,
    ).stdout
    assert "repo: xlii-computer/xlii-edge\n" in manifest

    # The lab moves on before the next two runs, so a snapshot made from here on is another commit than the one
    # on staging. (Two snapshots of one tree made within one second are the same commit: pushing the second
    # changes nothing on the remote, and a push that should not have happened would not show.)
    (root / "xlii" / "third.py").write_text("w = 3\n", encoding="utf-8")
    git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "private lab commit 3"], check=True)
    lab_sha3 = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--short=9", "HEAD"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()

    # Simulate E1 minting the scorpio tag on the remote; another Monday in scorpio must skip
    subprocess.run(
        ["git", "-C", str(remote), "tag", "v0.26306.12000+edge.scorpio", "staging"],
        check=True,
    )
    code2 = P.main([
        "--date", "2026-11-09", "--remote", str(remote),
        "--root", str(root), "--allowlist", str(allow), "--markers", str(markers),
    ])
    out2 = capsys.readouterr().out
    assert code2 == 0 and "today=scorpio" in out2 and "last=scorpio" in out2 and "verdict=skip" in out2
    assert _staging(remote) == first                # a skip on the remote too, not only in the words printed

    # First Monday of sagittarius publishes again (force-updating staging cleanly)
    code3 = P.main([
        "--date", "2026-11-23", "--remote", str(remote),
        "--root", str(root), "--allowlist", str(allow), "--markers", str(markers),
    ])
    out3 = capsys.readouterr().out
    assert code3 == 0 and "today=sagittarius" in out3 and "verdict=publish" in out3
    # staging is replaced, not added to: one root commit again, and it is the new one (unforced, git refuses it)
    log3 = subprocess.run(
        ["git", "-C", str(remote), "log", "staging", "--format=%P|%s"],
        capture_output=True, text=True, check=True,
    ).stdout.strip().splitlines()
    assert log3 == [f"|xlii-lab@{lab_sha3}"] and _staging(remote) != first


def test_planted_private_marker_aborts_push_and_leaves_remote_untouched(tmp_path, capsys, monkeypatch):
    """source: spec proposals/xlii-edge.md (design 2: private marker guard stops publication before anything is pushed)"""
    P = _mod()
    monkeypatch.setenv("XLII_EDGE_PUBLISH", "true")
    root = _lab(tmp_path, {"xlii/a.py": "HOST = 'deskbox.PLANTED-SECRET-9Z.ts.net'\n"})
    remote = _bare_remote(tmp_path)
    allow, markers = _lists(tmp_path, "xlii/\n", "planted-secret-9z\n")

    code = P.main([
        "--date", "2026-12-14", "--remote", str(remote),
        "--root", str(root), "--allowlist", str(allow), "--markers", str(markers),
    ])
    err = capsys.readouterr().err
    assert code == 1 and "xlii/a.py:1: private marker 'planted-secret-9z'" in err and "refused to push" in err
    refs = subprocess.run(["git", "-C", str(remote), "for-each-ref"], capture_output=True, text=True, check=True).stdout
    assert refs.strip() == ""


def _no_git(monkeypatch, P, seen):
    """Stand in for git: note what was asked and with which environment, and answer no. Nothing leaves the test."""
    def fake(cmd, *args, **kwargs):
        seen.append((list(cmd), dict(kwargs.get("env") or {})))
        return subprocess.CompletedProcess(cmd, 1, "", "the test's stand-in for git answers no")
    monkeypatch.setattr(P.subprocess, "run", fake)


@pytest.mark.parametrize("remote, key_given", [
    ("git@github.com:xlii-computer/xlii-edge.git", "no"),           # the script's own default remote
    ("ssh://git@github.com/xlii-computer/xlii-edge.git", "no"),
    ("git@github.com:xlii-computer/xlii-edge.git", "a file that is not there"),    # ssh would pass over it
    ("https://github.com/xlii-computer/xlii-edge.git", "no"),
    ("https://github.com/xlii-computer/xlii-edge.git", "yes"),      # over HTTPS a key is not what git would use
])
def test_a_push_without_the_edges_own_deploy_key_is_refused_before_the_remote_is_asked_anything(
        tmp_path, capsys, monkeypatch, remote, key_given):
    """source: spec proposals/xlii-edge.md (design 6: the push uses the edge's own deploy key and never the owner's account; speak-easy #46: run with no arguments, the script pushed to its default remote as whoever the machine's ssh was)"""
    P = _mod()
    monkeypatch.setenv("XLII_EDGE_PUBLISH", "true")
    root = _lab(tmp_path, {"xlii/a.py": "x = 1\n", "scripts/edge_workflow.yml": "name: edge\n"})
    allow, markers = _lists(tmp_path, "xlii/\n", "secret-box-name\n")
    key = tmp_path / "deploy_key"
    if key_given == "yes":
        key.write_text("not a key\n", encoding="utf-8")
    seen: list = []
    _no_git(monkeypatch, P, seen)

    code = P.main([
        "--date", "2026-12-14", "--remote", remote, *(["--ssh-key", str(key)] if key_given != "no" else []),
        "--root", str(root), "--allowlist", str(allow), "--markers", str(markers),
    ])
    captured = capsys.readouterr()
    assert code == 2 and "refused" in captured.err and "--ssh-key" in captured.err and "--dry-run" in captured.err
    assert seen == []                       # no tag read, no export, no push: git was never started
    assert "verdict=" not in captured.out


def test_the_deploy_key_and_a_dry_run_are_each_let_through_to_the_remote(tmp_path, capsys, monkeypatch):
    """source: spec proposals/xlii-edge.md (design 6 and the E2 gate: the weekly run pushes over ssh with the deploy key and GitHub's pinned host key; a dry run only reads the edge's tags)"""
    P = _mod()
    root = _lab(tmp_path, {"xlii/a.py": "x = 1\n", "scripts/edge_workflow.yml": "name: edge\n"})
    allow, markers = _lists(tmp_path, "xlii/\n", "secret-box-name\n")
    key, hosts = tmp_path / "deploy_key", tmp_path / "known_hosts"
    key.write_text("not a key\n", encoding="utf-8")
    hosts.write_text("github.com ssh-ed25519 AAAA\n", encoding="utf-8")
    common = ["--date", "2026-12-14", "--root", str(root), "--allowlist", str(allow), "--markers", str(markers)]

    # the workflow's own arguments for a Monday run: asked of the remote, through that key and that host file alone
    monkeypatch.setenv("XLII_EDGE_PUBLISH", "true")
    seen: list = []
    _no_git(monkeypatch, P, seen)
    code = P.main(["--remote", "git@github.com:xlii-computer/xlii-edge.git",
                   "--ssh-key", str(key), "--known-hosts", str(hosts), *common])
    assert code == 1 and "git ls-remote failed" in capsys.readouterr().err
    (cmd, env), = seen
    assert cmd == ["git", "ls-remote", "--tags", "--refs", "git@github.com:xlii-computer/xlii-edge.git"]
    ssh = env["GIT_SSH_COMMAND"].split()
    # no ssh config is read: a key the desk's own config names for github.com would be offered after this one
    assert ssh[:5] == ["ssh", "-F", "/dev/null", "-i", str(key)]
    for option in ("IdentitiesOnly=yes", "BatchMode=yes", "StrictHostKeyChecking=yes", f"UserKnownHostsFile={hosts}"):
        assert option in ssh, option
    assert env["GIT_TERMINAL_PROMPT"] == "0"

    # the workflow's dry run before the key exists (and with the publish switch off): HTTPS, no key, not refused up front
    monkeypatch.delenv("XLII_EDGE_PUBLISH", raising=False)
    seen.clear()
    code = P.main(["--dry-run", "--remote", "https://github.com/xlii-computer/xlii-edge.git", *common])
    assert code == 1 and "git ls-remote failed" in capsys.readouterr().err
    assert [c[:2] for c, _ in seen] == [["git", "ls-remote"]]


def test_edge_export_workflow_is_scheduled_weekly_and_least_privilege():
    """source: spec proposals/xlii-edge.md (E2: weekly Monday 09:00 UTC schedule, deploy key secret, no push/PR trigger, no pytest in lab)"""
    import yaml

    wf = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    triggers = wf[True]                                       # PyYAML reads `on:` as True
    assert triggers["schedule"] == [{"cron": "0 9 * * 1"}]
    assert "push" not in triggers and "pull_request" not in triggers
    assert triggers["workflow_dispatch"]["inputs"]["dry_run"]["default"] is True
    assert wf["permissions"] == {}
    job = wf["jobs"]["export"]
    assert job["permissions"] == {"contents": "read"}
    step_runs = "\n".join(str(s.get("run") or "") for s in job["steps"])
    assert "python3 scripts/push_edge.py" in step_runs
    assert "pytest" not in step_runs
    assert "XLII_EDGE_DEPLOY_KEY" in str(job["steps"])
    assert "StrictHostKeyChecking" not in step_runs or "known_hosts" in step_runs


def test_the_export_workflow_installs_the_labs_locked_dependencies_before_it_runs_the_script():
    """source: live 2026-12-14 (speak-easy #46: the workflow ran scripts/push_edge.py on a runner with nothing installed; the script imports xlii, whose root imports loguru, and stopped there before it had read a tag)"""
    import yaml

    steps = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["export"]["steps"]
    runs = [str(s.get("run") or "") for s in steps]
    uses = [str(s.get("uses") or "") for s in steps]

    def where(items, wanted):
        return next((i for i, item in enumerate(items) if wanted(item)), None)

    push = where(runs, lambda r: "scripts/push_edge.py" in r)
    install = where(runs, lambda r: "uv sync --frozen" in r)
    setup = where(uses, lambda u: u.startswith("astral-sh/setup-uv@"))
    assert None not in (setup, install, push), "the job needs a setup-uv step, a `uv sync --frozen` step and the push step"
    assert setup < install < push
    # the interpreter the install made is the one the script's `python3` finds
    assert '"$GITHUB_WORKSPACE/.venv/bin" >> "$GITHUB_PATH"' in runs[install]
    assert "--extra" not in runs[install]                    # the package's own imports, nothing more
    # pinned to a commit like the lab's other workflows, and no cache in the job that holds the deploy key
    assert re.fullmatch(r"astral-sh/setup-uv@[0-9a-f]{40}", uses[setup])
    assert steps[setup]["with"]["enable-cache"] is False


@pytest.mark.parametrize("raw_val", [None, "", "false", "FALSE", "0", "no", "1", "yes"])
def test_publish_switch_off_exits_green_without_touching_remote_or_push_step(
        tmp_path, capsys, monkeypatch, raw_val):
    """source: owner 2026-12-14 (speak-easy #46, choice C: with the publish switch off, nothing reaches xlii-edge from schedule, manual run, or desk script; the run says so plainly and exits green)"""
    P = _mod()
    if raw_val is None:
        monkeypatch.delenv("XLII_EDGE_PUBLISH", raising=False)
    else:
        monkeypatch.setenv("XLII_EDGE_PUBLISH", raw_val)
    gh_out = tmp_path / "github_output.txt"
    monkeypatch.setenv("GITHUB_OUTPUT", str(gh_out))

    root = _lab(tmp_path, {"xlii/a.py": "x = 1\n", "scripts/edge_workflow.yml": "name: edge\n"})
    remote = _bare_remote(tmp_path)
    allow, markers = _lists(tmp_path, "xlii/\n", "secret-box-name\n")
    key = tmp_path / "deploy_key"
    key.write_text("not a key\n", encoding="utf-8")

    # Even with --force and a deploy key against the public remote, git and build_and_push are never reached
    seen: list = []
    _no_git(monkeypatch, P, seen)
    push_calls: list = []
    monkeypatch.setattr(P, "build_and_push", lambda **kw: push_calls.append(kw))

    code = P.main([
        "--date", "2026-12-14", "--force",
        "--remote", "git@github.com:xlii-computer/xlii-edge.git",
        "--ssh-key", str(key),
        "--root", str(root), "--allowlist", str(allow), "--markers", str(markers),
    ])
    captured = capsys.readouterr()
    assert code == 0
    assert "publish switch is off" in captured.out and "XLII_EDGE_PUBLISH" in captured.out
    assert captured.err == ""
    assert seen == []
    assert push_calls == []
    out_text = gh_out.read_text(encoding="utf-8")
    assert "publish=false\n" in out_text and "switch=off\n" in out_text

    # Also prove against a local bare remote with real git: still exits 0 and leaves the remote empty
    monkeypatch.undo()
    if raw_val is None:
        monkeypatch.delenv("XLII_EDGE_PUBLISH", raising=False)
    else:
        monkeypatch.setenv("XLII_EDGE_PUBLISH", raw_val)
    code_local = P.main([
        "--date", "2026-12-14", "--force", "--remote", str(remote),
        "--root", str(root), "--allowlist", str(allow), "--markers", str(markers),
    ])
    assert code_local == 0
    assert "publish switch is off" in capsys.readouterr().out
    refs = subprocess.run(["git", "-C", str(remote), "for-each-ref"], capture_output=True, text=True, check=True).stdout
    assert refs.strip() == ""


def test_build_and_push_refuses_live_push_when_switch_is_off(tmp_path):
    """source: owner 2026-12-14 (speak-easy #46, choice C: defense in depth inside build_and_push so no live push can bypass the publish switch)"""
    P = _mod()
    root = _lab(tmp_path, {"xlii/a.py": "x = 1\n", "scripts/edge_workflow.yml": "name: edge\n"})
    remote = _bare_remote(tmp_path)
    allow, markers = _lists(tmp_path, "xlii/\n", "secret-box-name\n")

    with pytest.raises(RuntimeError, match="XLII_EDGE_PUBLISH"):
        P.build_and_push(
            root=root, remote=str(remote), repo=P.DEFAULT_REPO, ref="HEAD",
            allowlist=allow, markers=markers, dry_run=False, env={},
        )
    refs = subprocess.run(["git", "-C", str(remote), "for-each-ref"], capture_output=True, text=True, check=True).stdout
    assert refs.strip() == ""


def test_dry_run_still_runs_and_catches_markers_with_switch_off(tmp_path, capsys, monkeypatch):
    """source: owner 2026-12-14 (speak-easy #46, choice C: dry run stays possible with the switch off so the owner can inspect the first edge before publishing)"""
    P = _mod()
    monkeypatch.setenv("XLII_EDGE_PUBLISH", "false")
    root = _lab(tmp_path, {"xlii/a.py": "HOST = 'deskbox.PLANTED-SECRET-9Z.ts.net'\n"})
    remote = _bare_remote(tmp_path)
    allow, markers = _lists(tmp_path, "xlii/\n", "planted-secret-9z\n")

    code = P.main([
        "--dry-run", "--date", "2026-12-14", "--remote", str(remote),
        "--root", str(root), "--allowlist", str(allow), "--markers", str(markers),
    ])
    err = capsys.readouterr().err
    assert code == 1 and "planted-secret-9z" in err
    refs = subprocess.run(["git", "-C", str(remote), "for-each-ref"], capture_output=True, text=True, check=True).stdout
    assert refs.strip() == ""


def test_edge_export_workflow_holds_back_pushes_until_repo_variable_is_true(tmp_path):
    """source: owner 2026-12-14 (speak-easy #46, choice C: workflow switch lives in GitHub repo variable vars.XLII_EDGE_PUBLISH outside git; with it off, schedule and manual live runs skip green before checkout/push while manual dry runs still run)"""
    import yaml

    wf = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    # One job in this file, and one file among the lab's workflows that names the deploy key: a second job, or a
    # second workflow, that used the key would have no switch in front of it, and nothing below would see it.
    assert list(wf["jobs"]) == ["export"]
    named_in = sorted(p.name for p in WORKFLOW.parent.iterdir()
                      if p.is_file() and "XLII_EDGE_DEPLOY_KEY" in p.read_text(encoding="utf-8", errors="replace"))
    assert named_in == [WORKFLOW.name]
    steps = wf["jobs"]["export"]["steps"]
    gate = steps[0]
    assert gate["id"] == "gate"
    assert gate["env"]["PUBLISH"] == "${{ vars.XLII_EDGE_PUBLISH == 'true' }}"

    # Every step after the gate is skipped unless the gate sets run_export=true
    for step in steps[1:]:
        assert step.get("if") == "steps.gate.outputs.run_export == 'true'", step.get("name") or step.get("uses")

    # Run the gate step's exact shell logic for all 4 (PUBLISH, DRY_RUN) combinations
    for publish, dry_run, want_run in [
        ("false", "false", "false"),   # Monday schedule or manual dry_run=false with switch off -> skip green
        ("false", "true", "true"),     # Manual dry_run=true with switch off -> still runs dry-run
        ("true", "false", "true"),     # Switch on -> runs live check/push
        ("true", "true", "true"),      # Switch on + dry_run=true -> runs dry-run
    ]:
        gh_out = tmp_path / f"out_{publish}_{dry_run}.txt"
        gh_out.write_text("", encoding="utf-8")
        cp = subprocess.run(
            ["bash", "-c", gate["run"]],
            env={"PATH": "/usr/bin:/bin", "PUBLISH": publish, "DRY_RUN": dry_run, "GITHUB_OUTPUT": str(gh_out)},
            capture_output=True, text=True, check=False,
        )
        assert cp.returncode == 0, cp.stderr
        assert f"run_export={want_run}" in gh_out.read_text(encoding="utf-8")
        if want_run == "false":
            assert "publish switch is off" in cp.stdout and "XLII_EDGE_PUBLISH" in cp.stdout

    # Push step passes the repo variable to push_edge.py and does not expose the deploy key when switch is off or on dry-run
    push_step = steps[-1]
    assert push_step["env"]["XLII_EDGE_PUBLISH"] == "${{ vars.XLII_EDGE_PUBLISH == 'true' }}"
    # The whole expression, not its parts: with one `&&` turned into `||` every part is still there, and the key is
    # handed over with the switch off. Nothing here can work a GitHub expression out, so a change to it has to be
    # made in this test as well, where it is seen.
    assert push_step["env"]["XLII_EDGE_DEPLOY_KEY"] == (
        "${{ vars.XLII_EDGE_PUBLISH == 'true' && !(github.event_name == 'workflow_dispatch' && inputs.dry_run)"
        " && secrets.XLII_EDGE_DEPLOY_KEY || '' }}")
    # The gate and the push step mean the same by a dry run: a run the gate lets through as dry reaches the script
    # as dry, and Monday's run is never one.
    dry_run = "${{ github.event_name == 'workflow_dispatch' && inputs.dry_run || false }}"
    assert gate["env"]["DRY_RUN"] == dry_run and push_step["env"]["DRY_RUN"] == dry_run
    # Defense in depth inside the push step's shell block too: the test below runs that block itself.
    assert 'elif [ "${XLII_EDGE_PUBLISH}" != "true" ]' in push_step["run"]


_STAND_IN_KEY = "not a key: line one of the stand-in\nand its line two"      # two lines, as a real key file has many


@pytest.mark.parametrize("publish, dry_run, key, script_exit, want", [
    ("false", "false", _STAND_IN_KEY, 0, "off"),       # Monday's run, or a live run by hand, even if a key were handed over
    ("false", "true", _STAND_IN_KEY, 0, "dry"),        # the owner's look before the first edge
    ("true", "true", _STAND_IN_KEY, 0, "dry"),         # a look after the switch is on: the key is still not touched
    ("true", "false", _STAND_IN_KEY, 0, "live"),
    ("true", "false", _STAND_IN_KEY, 3, "live"),       # the script fails: the step fails with it, and the key file still goes
    ("true", "false", "", 0, "no key"),
], ids=["switch off, live", "switch off, dry run", "switch on, dry run", "switch on, live",
        "switch on, live, the script fails", "switch on, live, no key"])
def test_the_push_steps_own_shell_never_starts_the_script_with_the_switch_off_nor_writes_the_key_on_a_dry_run(
        tmp_path, publish, dry_run, key, script_exit, want):
    """source: owner 2026-12-14 "I agree. c" (speak-easy #46: of three ways to hold the first public push back, the switch. This is the push step's own shell, run as a runner's bash runs it, with a stand-in for python3)"""
    import yaml

    step = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["export"]["steps"][-1]
    runner_temp, fake_bin, note = tmp_path / "runner_temp", tmp_path / "bin", tmp_path / "started.json"
    runner_temp.mkdir()
    fake_bin.mkdir()
    # The stand-in notes its arguments and what the key file looks like while the script would be running.
    recorder = tmp_path / "recorder.py"
    recorder.write_text(
        "import json, os, stat, sys\n"
        "from pathlib import Path\n"
        "key = Path(os.environ['RUNNER_TEMP']) / 'xlii_edge_deploy_key'\n"
        "Path(os.environ['NOTE']).write_text(json.dumps({\n"
        "    'args': sys.argv[1:],\n"
        "    'key_mode': stat.S_IMODE(key.stat().st_mode) if key.exists() else None,\n"
        "    'key_text': key.read_text() if key.exists() else None,\n"
        "}))\n"
        "sys.exit(int(os.environ['SCRIPT_EXIT']))\n", encoding="utf-8")
    stand_in = fake_bin / "python3"
    stand_in.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(recorder))} "$@"\n',
                        encoding="utf-8")
    stand_in.chmod(0o755)

    cp = subprocess.run(
        ["bash", "-c", step["run"]],
        env={"PATH": f"{fake_bin}:/usr/bin:/bin", "RUNNER_TEMP": str(runner_temp), "NOTE": str(note),
             "SCRIPT_EXIT": str(script_exit), "XLII_EDGE_PUBLISH": publish, "DRY_RUN": dry_run, "FORCE": "false",
             "XLII_EDGE_DEPLOY_KEY": key},
        capture_output=True, text=True, check=False,
    )
    started = json.loads(note.read_text(encoding="utf-8")) if note.exists() else None
    # whatever happened, nothing outlives the step: not the key file, not the host file
    assert sorted(p.name for p in runner_temp.iterdir()) == [], cp.stderr

    if want == "off":
        assert cp.returncode == 0, cp.stderr
        assert started is None                              # the script was never started
        assert "publish switch is off" in cp.stdout and "XLII_EDGE_PUBLISH" in cp.stdout
        return
    if want == "no key":
        assert cp.returncode == 1 and started is None       # red, and said why: a live run with no key is not a skip
        assert "XLII_EDGE_DEPLOY_KEY is not set" in cp.stdout
        return
    assert started is not None and cp.returncode == script_exit, cp.stderr
    args = started["args"]
    assert args[0] == "scripts/push_edge.py"
    remote = args[args.index("--remote") + 1]
    if want == "dry":
        assert "--dry-run" in args and "--ssh-key" not in args
        assert remote == "https://github.com/xlii-computer/xlii-edge.git"
        assert started["key_mode"] is None                  # no key file while the script runs: a dry run reads the tags
    else:
        assert "--dry-run" not in args
        assert remote == "git@github.com:xlii-computer/xlii-edge.git"
        assert args[args.index("--ssh-key") + 1] == str(runner_temp / "xlii_edge_deploy_key")
        assert args[args.index("--known-hosts") + 1] == str(runner_temp / "github_known_hosts")
        assert started["key_mode"] == 0o600 and started["key_text"] == key + "\n"
