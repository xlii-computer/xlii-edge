"""Gap review G0: the done-path judge that sees only the ask and the file list."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from xlii.config import CONFIG_TEMPLATE
from xlii.loop import LoopController
from xlii.loop_bundle import GAP_READ_DENY, READ_REFUSAL, fetch_read_excerpts, render_bundle_brief
from xlii.loop_judge import TEXT_GAP_JUDGE, coerce_gap_default, resolve_judges
from xlii.loop_verdict import Finding, ReadRequest, Verdict, parse_verdict
from xlii.repl_cmds import loop as loop_cmd
from xlii.secondary_ai import SecondaryResponse
from tests.test_loop_cmds import _ctx

GAPPER = {
    "gapper": {
        "kind": "cross_vendor",
        "provider": "anthropic",
        "model": "claude-sonnet-4-6",
        "api_key_env": "ANTHROPIC_API_KEY",
        "mode": "verify",
    }
}

ANTHROPIC = {
    "anthropic": {
        "kind": "cross_vendor",
        "provider": "anthropic",
        "model": "claude-sonnet-4-6",
        "api_key_env": "ANTHROPIC_API_KEY",
        "tier": "cross_org",
        "mode": "verify",
    }
}


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )


def _xli(tmp_path: Path) -> Path:
    d = tmp_path / ".xlii"
    d.mkdir()
    return d


def _pass(profile) -> Verdict:
    return Verdict(
        passed=True,
        summary="no gaps",
        signature="gap|pass",
        judge=profile.name,
    )


def _gap_fail(profile, text: str, *, signature: str = "gap|missing-export", tag: str = "gap") -> Verdict:
    return Verdict(
        passed=False,
        summary=text,
        signature=signature,
        judge=profile.name,
        findings=[Finding(text=text, tag=tag)],
    )


def test_gap_brief_is_ask_and_tracked_files_only(tmp_path, monkeypatch):
    """source: spec proposals/gap-review.md G0 (brief is ask and file list only)"""
    _git(tmp_path, "init")
    src = tmp_path / "src" / "widget.py"
    src.parent.mkdir()
    src.write_text("def widget():\n    return 1\n")
    _git(tmp_path, "add", "src/widget.py")
    _git(tmp_path, "commit", "-m", "baseline")

    captured: dict = {}

    def fake(profile, *, bundle, **kwargs):
        captured["profile"] = profile
        captured["bundle"] = bundle
        captured["kwargs"] = kwargs
        return _pass(profile)

    monkeypatch.setattr("xlii.loop.run_llm_judge", fake)

    ask = "ASK_NEEDLE ship the widget"
    ctrl = LoopController.start(
        xli_dir=_xli(tmp_path),
        goal="GOAL_NEEDLE a different sentence",
        judges=["tests"],
        max_cycles=2,
        test_command="python3 -c \"print('TEST_OUTPUT_NEEDLE')\"",
        success_criteria=["CRITERION_NEEDLE"],
        config_judges=GAPPER,
        project_root=tmp_path,
        ask=ask,
        gap_judge="gapper",
    )
    src.write_text("def widget():\n    return 1\n# DIFF_NEEDLE\n")
    ctrl.state.last_verdicts = [{
        "judge": "seed",
        "passed": False,
        "cycle": 1,
        "signature": "seed|prior",
        "summary": "PRIOR_FINDING_NEEDLE",
    }]
    ctrl.save()

    result = ctrl.advance_after_build(tmp_path)
    assert result.status == "done"
    bundle = captured["bundle"]
    assert captured["profile"].mode == "gap"
    brief = render_bundle_brief(bundle)

    assert ask in brief
    assert "src/widget.py" in brief
    assert "## The ask" in brief
    assert "## Tracked files" in brief
    for needle in (
        "GOAL_NEEDLE",
        "CRITERION_NEEDLE",
        "DIFF_NEEDLE",
        "TEST_OUTPUT_NEEDLE",
        "PRIOR_FINDING_NEEDLE",
        "success_criteria",
        "prior_findings",
    ):
        assert needle not in brief
        assert needle not in json.dumps(bundle.to_dict())
    assert bundle.task == {"ask": ask}
    assert "diff" not in bundle.artifact
    assert bundle.oracle == {}
    assert bundle.history == {}
    assert bundle.mode == "gap"


def test_gap_denied_read_is_refused_and_audited(tmp_path, monkeypatch):
    """source: spec proposals/gap-review.md G0 (denied read returns refusal and is audited)"""
    xli = _xli(tmp_path)
    briefs: list[str] = []

    def fake_query(brief, *, profile, mode="verify", pricing=None, system_prompt=None):
        briefs.append(brief)
        if "Additional excerpts" not in brief:
            return SecondaryResponse(
                text="READ_REQUEST:\n1. .xlii/loop-active.json:1-20\n",
                model="m",
                provider="anthropic",
            )
        return SecondaryResponse(text="PASS: refusal noted", model="m", provider="anthropic")

    monkeypatch.setattr("xlii.secondary_ai.query_verdict", fake_query)

    ctrl = LoopController.start(
        xli_dir=xli,
        goal="ship",
        judges=["tests"],
        max_cycles=2,
        test_command="true",
        config_judges=GAPPER,
        ask="ship the widget",
        gap_judge="gapper",
    )
    result = ctrl.advance_after_build(tmp_path)
    assert result.status == "done"
    assert len(briefs) == 2
    marker = "Additional excerpts (READ_REQUEST follow-up, one-shot):\n\n"
    excerpt = briefs[1].split(marker, 1)[1].split("\n\nNow respond", 1)[0]
    assert excerpt == READ_REFUSAL
    assert excerpt == "(not available to this reviewer)"
    assert "loop_id" not in briefs[1]

    audit = json.loads((xli / "loop-gap-1.json").read_text())
    assert audit["mode"] == "gap"
    refused = audit["refused_reads"]
    assert any(row.get("text") == "(not available to this reviewer)" for row in refused)
    assert any(row.get("path") == ".xlii/loop-active.json" for row in refused)
    assert "(not available to this reviewer)" in (xli / "loop-gap-1.json").read_text()


def test_gap_fail_then_pass_runs_one_extra_cycle_then_done(tmp_path, monkeypatch):
    """source: spec proposals/gap-review.md G0 (one gap FAIL then PASS runs one extra cycle then done)"""
    xli = _xli(tmp_path)
    calls: list[tuple[str, int, object]] = []
    gap_n = {"n": 0}
    finding = "the export command is missing"

    def fake(profile, *, bundle, read_budget=0, deny=None, **kwargs):
        calls.append((profile.mode, read_budget, deny))
        if profile.mode != "gap":
            return Verdict(passed=True, summary="verify ok", signature="verify|ok", judge=profile.name)
        gap_n["n"] += 1
        if gap_n["n"] == 1:
            return _gap_fail(profile, finding)
        return _pass(profile)

    monkeypatch.setattr("xlii.loop.run_llm_judge", fake)
    cfg = {**ANTHROPIC, **GAPPER}
    ctrl = LoopController.start(
        xli_dir=xli,
        goal="ship the widget",
        judges=["tests", "anthropic"],
        max_cycles=3,
        test_command="true",
        config_judges=cfg,
        ask="ship the widget",
        gap_judge="gapper",
    )
    first = ctrl.advance_after_build(tmp_path)
    assert first.status == "continue"
    assert first.next_prompt is not None
    assert finding in first.next_prompt
    assert ctrl.state.cycle == 2
    assert calls[0][0] == "verify"
    assert calls[1] == ("gap", 6, calls[1][2])
    assert ".xlii" in tuple(calls[1][2])

    second = ctrl.advance_after_build(tmp_path)
    assert second.status == "done"
    assert ctrl.state.status == "done"
    assert ctrl.state.gap_reviews == 1
    assert [mode for mode, _budget, _deny in calls].count("gap") == 2


def test_gap_second_fail_caps_and_prints_gaps(tmp_path, monkeypatch, capsys):
    """source: spec proposals/gap-review.md G0 (second gap FAIL ends capped and prints the gaps)"""
    finding = "GAP_FINDING_NEEDLE the export command is missing"

    def fake(profile, **kwargs):
        return _gap_fail(profile, finding, signature="gap|missing-export")

    monkeypatch.setattr("xlii.loop.run_llm_judge", fake)
    ctrl = LoopController.start(
        xli_dir=_xli(tmp_path),
        goal="ship the widget",
        judges=["tests"],
        max_cycles=5,
        test_command="true",
        config_judges=GAPPER,
        ask="ship the widget",
        gap_judge="gapper",
    )
    first = ctrl.advance_after_build(tmp_path)
    assert first.status == "continue"
    second = ctrl.advance_after_build(tmp_path)
    assert second.status == "capped"
    assert ctrl.state.status == "capped"
    assert ctrl.state.gap_reviews == 2
    assert "not progressing" not in (second.message or "")
    assert "same failure" not in (second.message or "")
    assert finding in (second.message or "")
    out = capsys.readouterr().out
    assert finding in out


def test_gap_fail_prompt_is_gap_fix_not_test_failure(tmp_path, monkeypatch):
    """source: spec proposals/gap-review.md G0 (gap FAIL prompt is the gap fix prompt)"""
    finding = "the export command is missing"

    def fake(profile, **kwargs):
        return _gap_fail(profile, finding)

    monkeypatch.setattr("xlii.loop.run_llm_judge", fake)
    ctrl = LoopController.start(
        xli_dir=_xli(tmp_path),
        goal="GOAL_TEXT ship the widget",
        judges=["tests"],
        max_cycles=3,
        test_command="true",
        config_judges=GAPPER,
        ask="ASK_TEXT ship the widget",
        gap_judge="gapper",
    )
    result = ctrl.advance_after_build(tmp_path)
    assert result.status == "continue"
    prompt = result.next_prompt or ""
    assert finding in prompt
    assert "gap review" in prompt
    assert "ASK_TEXT ship the widget" in prompt
    assert "The autonomous loop failed tests" not in prompt
    assert "Test command:" not in prompt
    assert "Exit code:" not in prompt


def test_verify_bundle_audit_remains_after_gap_review(tmp_path, monkeypatch):
    """source: spec proposals/gap-review.md G0 (verify bundle audit survives the gap review)"""
    xli = _xli(tmp_path)

    def fake(profile, **kwargs):
        if profile.mode == "gap":
            return _pass(profile)
        return Verdict(passed=True, summary="verify ok", signature="verify|ok", judge=profile.name)

    monkeypatch.setattr("xlii.loop.run_llm_judge", fake)
    ctrl = LoopController.start(
        xli_dir=xli,
        goal="ship the widget",
        judges=["tests", "anthropic"],
        max_cycles=2,
        test_command="true",
        success_criteria=["CRITERION_NEEDLE"],
        config_judges={**ANTHROPIC, **GAPPER},
        ask="ship the widget",
        gap_judge="gapper",
    )
    result = ctrl.advance_after_build(tmp_path)
    assert result.status == "done"
    verify = json.loads((xli / "loop-bundle-1.json").read_text())
    gap = json.loads((xli / "loop-gap-1.json").read_text())
    assert verify["mode"] == "verify"
    assert "CRITERION_NEEDLE" in json.dumps(verify)
    assert gap["mode"] == "gap"
    assert "CRITERION_NEEDLE" not in json.dumps(gap)
    assert (xli / "loop-bundle-1.json").exists()


def test_scope_finding_does_not_route_back(tmp_path, monkeypatch):
    """source: spec proposals/gap-review.md G0 (scope finding does not route back)"""
    ask_text = "a mobile client"

    def fake(profile, **kwargs):
        return _gap_fail(profile, ask_text, signature="scope|mobile", tag="scope")

    monkeypatch.setattr("xlii.loop.run_llm_judge", fake)
    xli = _xli(tmp_path)
    ctrl = LoopController.start(
        xli_dir=xli,
        goal="ship the widget",
        judges=["tests"],
        max_cycles=3,
        test_command="true",
        config_judges=GAPPER,
        ask="ship the widget",
        gap_judge="gapper",
    )
    result = ctrl.advance_after_build(tmp_path)
    assert result.status == "done"
    assert result.next_prompt is None
    assert ctrl.state.cycle == 1
    assert ctrl.state.gap_reviews == 0
    assert ask_text in (result.message or "")
    written = (xli / "loop-open-asks.md").read_text()
    assert ask_text in written


def test_gap_fail_runs_before_ci_judge(tmp_path, monkeypatch):
    """source: spec proposals/gap-review.md G0 (gap runs before CI)"""
    ci_calls: list[str] = []

    def fake_gap(profile, **kwargs):
        return _gap_fail(profile, "the export command is missing")

    def fake_ci(profile, **kwargs):
        ci_calls.append(profile.name)
        return Verdict(passed=True, summary="ci ok", signature="ci|ok", judge=profile.name)

    monkeypatch.setattr("xlii.loop.run_llm_judge", fake_gap)
    monkeypatch.setattr("xlii.loop.run_ci_judge", fake_ci)
    ctrl = LoopController.start(
        xli_dir=_xli(tmp_path),
        goal="ship the widget",
        judges=["tests", "github-ci"],
        max_cycles=3,
        test_command="true",
        push_mode="never",
        config_judges=GAPPER,
        ask="ship the widget",
        gap_judge="gapper",
    )
    result = ctrl.advance_after_build(tmp_path)
    assert result.status == "continue"
    assert ci_calls == []


def test_from_plan_records_user_text_as_ask(tmp_path):
    """source: spec proposals/gap-review.md G0 (from-plan records the user's text as ask)"""
    ctx = _ctx(tmp_path)
    plan = "PLAN_BODY_NEEDLE\n\nBuild every screen in the plan.\n"
    (tmp_path / ".xlii" / "plan-last.md").write_text(plan)
    user = "USER_ASK_NEEDLE ship the widget"
    handled = loop_cmd.h_loop(f'/loop "{user}" --from-plan --test true --max 2', ctx)
    assert handled is False
    state = ctx["state"].loop.state
    assert state.ask == user
    assert "PLAN_BODY_NEEDLE" not in state.ask
    assert "PLAN_BODY_NEEDLE" in state.goal
    assert user in state.goal


def test_unset_gap_judge_makes_no_call(tmp_path, monkeypatch):
    """source: spec proposals/gap-review.md G0 (unset gap judge makes no call)"""
    def boom(*_a, **_k):
        raise AssertionError("judge called with gap_judge unset")

    monkeypatch.setattr("xlii.loop.run_llm_judge", boom)

    xli = _xli(tmp_path)
    old = {
        "version": 1,
        "loop_id": "old-1",
        "goal": "keep this goal",
        "judges": ["tests"],
        "max_cycles": 2,
        "cycle": 1,
        "phase": "build",
        "status": "active",
        "test_command": "true",
        "obsolete_key": "drop me",
    }
    path = xli / "loop-active.json"
    path.write_text(json.dumps(old))
    raw = path.read_text()
    loaded = LoopController.load(xli)
    assert loaded is not None
    assert path.read_text() == raw
    assert loaded.state.goal == "keep this goal"
    assert loaded.state.ask == ""
    assert loaded.state.gap_judge is None
    assert loaded.state.gap_read_budget == 6
    assert loaded.state.gap_reviews == 0
    assert "obsolete_key" not in loaded.state.to_dict()

    result = loaded.advance_after_build(tmp_path)
    assert result.status == "done"
    assert not (xli / "loop-gap-1.json").exists()

    other = tmp_path / "fresh" / ".xlii"
    other.mkdir(parents=True)
    ctrl = LoopController.start(
        xli_dir=other,
        goal="keep this goal",
        judges=["tests"],
        max_cycles=2,
        test_command="true",
    )
    control = ctrl.advance_after_build(tmp_path / "fresh")
    assert control.status == "done"
    assert result.message == control.message


def test_gap_brief_includes_untracked_file(tmp_path, monkeypatch):
    """source: spec proposals/gap-review.md G0 (goldfish review B1)"""
    import xlii.loop_bundle as bundle_mod

    _git(tmp_path, "init")
    kept = tmp_path / "kept.py"
    kept.write_text("a = 1\n")
    _git(tmp_path, "add", "kept.py")
    _git(tmp_path, "commit", "-m", "baseline")
    (tmp_path / "brand_new.py").write_text("b = 2\n")

    real_untracked = bundle_mod._untracked_files

    def _via_helper(root: Path) -> list[str]:
        return [*real_untracked(root), "FROM_UNTRACKED_HELPER"]

    monkeypatch.setattr(bundle_mod, "_untracked_files", _via_helper)
    captured: dict = {}

    def fake(profile, *, bundle, **kwargs):
        captured["bundle"] = bundle
        return _pass(profile)

    monkeypatch.setattr("xlii.loop.run_llm_judge", fake)
    ctrl = LoopController.start(
        xli_dir=_xli(tmp_path),
        goal="ship the widget",
        judges=["tests"],
        max_cycles=2,
        test_command="true",
        config_judges=GAPPER,
        project_root=tmp_path,
        ask="ship the widget",
        gap_judge="gapper",
    )
    result = ctrl.advance_after_build(tmp_path)
    assert result.status == "done"
    files = list(captured["bundle"].artifact["files"])
    assert "brand_new.py" in files
    assert "FROM_UNTRACKED_HELPER" in files
    brief = render_bundle_brief(captured["bundle"])
    assert "brand_new.py" in brief


def test_gap_same_vendor_refused_default_is_text_judge(tmp_path):
    """source: spec proposals/gap-review.md G0 (goldfish review B2)"""
    _git(tmp_path, "init")
    ctx = _ctx(tmp_path)
    handled = loop_cmd.h_loop(
        '/loop "ship the widget" --gap xai-verify --test true --max 2',
        ctx,
    )
    assert handled is True
    assert ctx["state"].loop is None
    assert not (tmp_path / ".xlii" / "loop-active.json").exists()
    refusal = [ln for ln in ctx["console"].lines if "xai-verify" in ln]
    assert refusal == [
        "[red]/loop: gap judge 'xai-verify' uses tools; --gap needs a text judge[/red]"
    ]

    assert "gap" not in CONFIG_TEMPLATE["loop_defaults"]          # off by default (goldfish N1)
    assert coerce_gap_default("") is None and coerce_gap_default(None) is None
    assert coerce_gap_default("xai-verify") == TEXT_GAP_JUDGE != "xai-verify"
    default_name = TEXT_GAP_JUDGE
    profile = resolve_judges([default_name], CONFIG_TEMPLATE["judges"])[0]
    assert profile.kind == "cross_vendor"

    fresh = tmp_path / "fresh"
    fresh.mkdir()
    started = LoopController.start(
        xli_dir=_xli(fresh),
        goal="ship the widget",
        judges=["tests"],
        max_cycles=1,
        test_command="true",
        config_judges=CONFIG_TEMPLATE["judges"],
        ask="ship the widget",
        gap_judge=default_name,
    )
    gap = started._gap_profile()
    assert gap is not None
    assert gap.kind == "cross_vendor"
    assert gap.mode == "gap"
    assert (fresh / ".xlii" / "loop-active.json").exists()


def test_gap_judge_raise_fails_open(tmp_path, monkeypatch, capsys):
    """source: spec proposals/gap-review.md G0 (goldfish review B3)"""
    def boom(profile, **kwargs):
        raise TimeoutError("timed out")

    monkeypatch.setattr("xlii.loop.run_llm_judge", boom)

    def _start(root: Path, **extra):
        return LoopController.start(
            xli_dir=_xli(root),
            goal="ship the widget",
            judges=["tests"],
            max_cycles=2,
            test_command="true",
            config_judges=GAPPER,
            ask="ship the widget",
            **extra,
        )

    gap = _start(tmp_path, gap_judge="gapper")
    result = gap.advance_after_build(tmp_path)
    out = capsys.readouterr().out
    assert "gap review unavailable:" in out
    assert "timed out" in out
    assert result.status == "done"
    assert result.next_prompt is None
    assert gap.state.cycle == 1
    assert gap.state.gap_reviews == 0
    assert gap.state.status == "done"
    assert "FAIL" not in (result.message or "")

    plain_root = tmp_path / "plain"
    plain_root.mkdir()
    plain = _start(plain_root)
    plain_result = plain.advance_after_build(plain_root)
    assert result.status == plain_result.status
    assert result.message == plain_result.message
    assert gap.state.cycle == plain.state.cycle
    assert gap.state.status == plain.state.status
    assert [row.get("passed") for row in gap.state.last_verdicts] == [True]
    assert [row.get("judge") for row in gap.state.last_verdicts] == [
        row.get("judge") for row in plain.state.last_verdicts
    ]


def test_from_plan_without_text_skips_gap(tmp_path, monkeypatch, capsys):
    """source: spec proposals/gap-review.md G0 (goldfish review M2)"""
    calls: list[str] = []

    def fake(profile, **kwargs):
        calls.append(profile.mode)
        return _pass(profile)

    monkeypatch.setattr("xlii.loop.run_llm_judge", fake)
    ctx = _ctx(tmp_path)
    ctx["state"].cfg.judges = dict(GAPPER)
    plan = "PLAN_BODY_NEEDLE\n\nBuild the widget.\n"
    (tmp_path / ".xlii" / "plan-last.md").write_text(plan)
    handled = loop_cmd.h_loop("/loop --from-plan --gap gapper --test true --max 2", ctx)
    assert handled is False
    subject = ctx["state"].loop
    assert subject.state.ask == ""
    assert subject.state.ask_unknown is True
    assert "PLAN_BODY_NEEDLE" in subject.state.goal

    result = subject.advance_after_build(tmp_path)
    out = capsys.readouterr().out
    assert "the ask is unknown" in out
    assert calls == []
    assert result.status == "done"
    assert result.next_prompt is None
    assert subject.state.cycle == 1
    assert subject.state.gap_reviews == 0

    other = tmp_path / "plain"
    other.mkdir()
    plain = LoopController.start(
        xli_dir=_xli(other),
        goal=subject.state.goal,
        judges=list(subject.state.judges),
        max_cycles=subject.state.max_cycles,
        test_command=subject.state.test_command,
        commit_mode=subject.state.commit_mode,
        push_mode=subject.state.push_mode,
        read_budget=subject.state.read_budget,
        project_root=other,
    )
    plain_result = plain.advance_after_build(other)
    assert result.status == plain_result.status
    assert result.message == plain_result.message
    assert subject.state.cycle == plain.state.cycle


def test_parse_verdict_scope_tag_case_and_punctuation():
    """source: spec proposals/gap-review.md G0 (goldfish review M5)"""
    samples = (
        "FAIL\n[Scope]: the ask names a feature the plan excludes.",
        "FAIL\n[SCOPE]. the ask names a feature the plan excludes.",
        "FAIL\n[scope] - the ask names a feature the plan excludes.",
    )
    for text in samples:
        verdict = parse_verdict(text)
        assert len(verdict.findings) == 1
        finding = verdict.findings[0]
        assert finding.tag == "scope"
        assert finding.text == "the ask names a feature the plan excludes."


def test_gap_denylist_resolves_symlink_and_nested_xlii(tmp_path):
    """source: spec proposals/gap-review.md G0 (goldfish review M7)"""
    xli = tmp_path / ".xlii"
    (xli / "sub").mkdir(parents=True)
    (xli / "loop-active.json").write_text('{"loop_id": "SECRET_LOOP_ID"}\n')
    (xli / "sub" / "deep.json").write_text('{"k": "DEEP_SECRET"}\n')
    (tmp_path / "leak.json").symlink_to(Path(".xlii") / "loop-active.json")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "widget.py").write_text("ORDINARY_NEEDLE = 1\n")

    assert GAP_READ_DENY.count(".xlii") == 1
    for kept in ("plan-last.md", "verify-last.md", "peer-last.md"):
        assert kept in GAP_READ_DENY

    def excerpt(path: str) -> str:
        return fetch_read_excerpts(
            tmp_path,
            [ReadRequest(path=path, start_line=1, end_line=5)],
            deny=GAP_READ_DENY,
        )

    leaked = excerpt("leak.json")
    assert leaked == READ_REFUSAL
    assert "SECRET_LOOP_ID" not in leaked

    deep = excerpt(".xlii/sub/deep.json")
    assert deep == READ_REFUSAL
    assert "DEEP_SECRET" not in deep

    allowed = excerpt("src/widget.py")
    assert "ORDINARY_NEEDLE" in allowed
    assert allowed != READ_REFUSAL

    escaped = excerpt("src/../.xlii/loop-active.json")
    assert escaped == READ_REFUSAL
    assert "SECRET_LOOP_ID" not in escaped

    absolute = excerpt(str((tmp_path / "src" / "widget.py").resolve()))
    assert absolute == READ_REFUSAL
    assert "ORDINARY_NEEDLE" not in absolute


def test_a_dotted_name_is_opened_as_checked_never_with_its_dots_stripped(tmp_path):
    """source: spec proposals/gap-review.md G0 (goldfish review, second pass N2: lstrip("./") opened "link" for ".link")"""
    xli = tmp_path / ".xlii"
    xli.mkdir()
    (xli / "loop-active.json").write_text('{"loop_id": "SECRET_LOOP_ID"}\n')
    (tmp_path / "link").symlink_to(Path(".xlii") / "loop-active.json")
    (tmp_path / ".notes.md").write_text("DOTTED_NEEDLE\n")
    out = fetch_read_excerpts(tmp_path, [ReadRequest(path=".link", start_line=1, end_line=5)], deny=GAP_READ_DENY)
    assert "SECRET_LOOP_ID" not in out and "not found" in out
    dotted = fetch_read_excerpts(tmp_path, [ReadRequest(path="./.notes.md", start_line=1, end_line=5)],
                                 deny=GAP_READ_DENY)
    assert "DOTTED_NEEDLE" in dotted


def test_a_gap_fail_that_names_no_finding_fails_open(tmp_path, monkeypatch, capsys):
    """source: spec proposals/gap-review.md G0 (goldfish review, second pass: an empty or unparsed reply still counted as a gap)"""
    def fake(profile, **kwargs):
        if getattr(profile, "mode", "") == "gap":
            return Verdict(passed=False, summary="(no verdict parsed)", signature="gap|empty", judge=profile.name)
        return Verdict(passed=True, summary="verify ok", signature="verify|ok", judge=profile.name)

    monkeypatch.setattr("xlii.loop.run_llm_judge", fake)
    loop = LoopController.start(xli_dir=_xli(tmp_path), goal="ship the widget", judges=["tests"], max_cycles=3,
                                test_command="true", config_judges=GAPPER, ask="ship the widget",
                                gap_judge="gapper")
    result = loop.advance_after_build(tmp_path)
    assert "gap review unavailable: the judge named no finding" in capsys.readouterr().out
    assert (result.status, loop.state.gap_reviews, loop.state.cycle) == ("done", 0, 1)
