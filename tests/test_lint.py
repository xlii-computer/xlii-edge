"""Lint L0 — findings IR + pack schema + the form runner + pack-check.

Offline; no evaluator (L2), no tool (L1). Fixtures prove the spine: a pack
parses, a structurally bad pack is a NAMED finding (never a silent empty
lint), recognition fails loud, and the linter lints its own packs — including
the shipped stock pack.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from xlii.lint import (
    Finding,
    Pack,
    PackError,
    comparisons,
    infer_comparison,
    lint_text,
    parse_pack,
)


_GOOD = """---
id: g
kind: shell
comparisons: [shell-safety]
vocabulary: [cd, set, export]
state:
  - {word: cd, persists: cwd}
requirements:
  - {word: set, needs: guard}
limits: {max_depth: 5}
---
body text
"""


def _ids(raw, pid="t"):
    return [f.rule_id for f in lint_text(raw, comparison="pack-check", pack_id=pid)]


# --- pack parse ------------------------------------------------------------- #


def test_parse_pack_reads_nested_sections():
    """source: shape"""
    p = parse_pack(_GOOD, pack_id="g")
    assert isinstance(p, Pack)
    assert p.kind == "shell" and p.comparisons == ["shell-safety"]
    assert p.vocabulary == ["cd", "set", "export"]
    assert p.state == [{"word": "cd", "persists": "cwd"}]
    assert p.requirements == [{"word": "set", "needs": "guard"}]
    assert p.limits == {"max_depth": 5}
    assert "body text" in p.body


def test_missing_vocabulary_and_rubric_is_an_error_not_empty():
    """source: shape"""
    with pytest.raises(PackError, match="prompt, not a lint"):
        parse_pack("---\nid: e\nkind: shell\n---\n")


def test_missing_kind_and_id_error():
    """source: shape"""
    with pytest.raises(PackError, match="missing kind"):
        parse_pack("---\nid: x\nvocabulary: [a]\n---\n")
    with pytest.raises(PackError, match="missing id"):
        parse_pack("---\nkind: shell\nvocabulary: [a]\n---\n")


def test_bad_yaml_is_named_not_swallowed():
    """source: spec proposals/lint.md L0 (findings IR, pack schema, the form runner, pack-check)"""
    with pytest.raises(PackError, match="not valid YAML"):
        parse_pack("---\nid: [unclosed\nkind: x\n---\n")


# --- pack-check (the linter lints its own packs) ---------------------------- #


def test_pack_check_clean_pack_is_empty():
    """source: spec proposals/lint.md L0 (findings IR, pack schema, the form runner, pack-check)"""
    assert _ids(_GOOD) == []


def test_pack_check_flags_a_bad_pack_as_a_finding():
    # parse failure comes back as a bad-pack finding, not an exception
    """source: spec proposals/lint.md L0 (findings IR, pack schema, the form runner, pack-check)"""
    out = lint_text("---\nid: e\nkind: shell\n---\n", comparison="pack-check", pack_id="e")
    assert len(out) == 1 and out[0].kind == "bad-pack" and out[0].rule_id == "pack.parse"


def test_pack_check_state_rule_needs_a_word():
    """source: shape"""
    assert "pack.state.word" in _ids(
        "---\nid: s\nkind: shell\nvocabulary: [cd]\nstate:\n  - {persists: cwd}\n---\n")


def test_pack_check_requirement_needs_word_and_needs():
    """source: shape"""
    assert "pack.requirements.shape" in _ids(
        "---\nid: r\nkind: shell\nvocabulary: [x]\nrequirements:\n  - {needs: y}\n---\n")


def test_pack_check_rubric_question_needs_criteria():
    """source: spec proposals/lint.md L0 (findings IR, pack schema, the form runner, pack-check)"""
    assert "pack.rubric.criteria" in _ids(
        "---\nid: rc\nkind: x\nvocabulary: [a]\nrubric:\n"
        "  q1: {type: noul, instructions: hi}\n---\n")
    assert _ids(
        "---\nid: ro\nkind: x\nvocabulary: [a]\nrubric:\n"
        "  q1: {type: noul, instructions: hi, criteria: {high: x, low: y}}\n---\n") == []


# --- comparison table + recognition (fails loud) ---------------------------- #


def test_comparison_recognizes_packs_and_nothing_else():
    """source: spec proposals/lint.md L0 (findings IR, pack schema, the form runner, pack-check)"""
    assert "pack-check" in comparisons()
    # pack-check claims the pack FILENAME, not any path under /packs/ — a plain
    # .md living in a packs dir is NOT a pack-check artifact (the loader's own
    # directory must not be the wrong lens for the files it reads).
    assert infer_comparison("foo.pack.md") == "pack-check"
    assert infer_comparison("/x/.xlii/packs/shell.md") is None
    assert infer_comparison("foo.py") is None  # unclaimed → caller raises


def test_unknown_comparison_is_a_finding_not_a_crash():
    """source: spec proposals/lint.md L0 (findings IR, pack schema, the form runner, pack-check)"""
    out = lint_text(_GOOD, comparison="nope")
    assert len(out) == 1 and out[0].kind == "no-comparison"


# --- the shipped stock pack lints itself clean ------------------------------ #


def test_stock_shell_pack_lints_clean():
    """source: shape"""
    root = Path(__file__).resolve().parent.parent / "xlii" / "lint_packs"
    pack = root / "shell-safety.pack.md"
    assert pack.is_file(), "the stock shell pack should ship"
    assert lint_text(pack.read_text(), comparison="pack-check",
                     pack_id="shell-safety") == []


def test_finding_is_the_generic_ir_not_the_plugin_one():
    # the IR socket is kind/locator/rule_id/evidence/pack_id — not plugin_id
    """source: shape"""
    f = Finding(kind="bad-pack", locator="x", rule_id="r", evidence="e", pack_id="p")
    assert f.kind and f.locator and f.rule_id and f.pack_id


# --- L1: the path entry, the oracle wrap, the builtin tool ------------------ #


def test_lint_path_routes_pack_check(tmp_path):
    """source: shape"""
    from xlii.lint import lint

    p = tmp_path / "x.pack.md"
    p.write_text("---\nid: e\nkind: shell\n---\n")  # empty → bad-pack
    out = lint(str(p))
    assert out and out[0].kind == "bad-pack"


def test_lint_path_unclaimed_fails_loud(tmp_path):
    """source: spec proposals/lint.md L0 (findings IR, pack schema, the form runner, pack-check)"""
    from xlii.lint import lint

    p = tmp_path / "mystery.xyz"
    p.write_text("stuff")
    out = lint(str(p))
    assert len(out) == 1 and out[0].kind == "no-comparison"
    assert "no comparison recognizes" in out[0].evidence


def test_plugin_md_oracle_wraps_lint_plugins(monkeypatch):
    """source: shape"""
    from xlii import lint as lint_mod
    from xlii.plugin import LintFinding

    monkeypatch.setattr(
        lint_mod, "_oracle_plugin_md", lint_mod._oracle_plugin_md)  # keep the real one
    monkeypatch.setattr(
        "xlii.plugin.lint_plugins",
        lambda: [LintFinding(plugin_id="demo", origin="installed",
                             problems=["missing actions (not a plugin)"])])
    out = lint_mod.lint("plugin-md", comparison="plugin-md")
    assert len(out) == 1
    assert out[0].kind == "bad-plugin" and out[0].rule_id == "plugin-md"
    assert "installed:demo" in out[0].locator
    assert "missing actions" in out[0].evidence


def test_oracle_only_comparison_has_no_text_runner():
    """source: invariant oracle only comparison has no text runner"""
    from xlii.lint import lint_text

    out = lint_text("whatever", comparison="plugin-md")
    assert out and out[0].rule_id == "lint.comparison.text"


def test_lint_tool_in_all_read_palettes():
    """source: shape"""
    from xlii import tools

    assert "lint" in {t.name for t in tools.BUILTIN_TOOLS}
    assert "lint" in tools.WORKER_REGISTRY
    assert "lint" in tools.PLAN_MODE_TOOLS
    assert "lint" in tools.PARALLEL_SAFE
    from xlii.mode_contract import READ_ONLY_TOOLS

    assert "lint" in READ_ONLY_TOOLS


def test_lint_tool_handler(tmp_path):
    """source: shape"""
    import json
    from types import SimpleNamespace

    from xlii.tool_handlers import t_lint

    ctx = SimpleNamespace(project=SimpleNamespace(project_root=str(tmp_path)),
                          max_file_bytes=1_000_000)
    # no path → error
    assert t_lint(ctx, {}).is_error
    # a bad pack file → findings in the IR shape
    p = tmp_path / "b.pack.md"
    p.write_text("---\nid: e\nkind: shell\n---\n")
    res = t_lint(ctx, {"path": str(p)})
    body = json.loads(res.content)
    assert body["count"] >= 1
    row = body["findings"][0]
    assert set(row) == {"kind", "locator", "rule_id", "evidence", "pack_id"}


# --- the walk runner (sticky state) — the novel engine ---------------------- #


def _walk(script):
    from xlii.lint import lint_text

    return [(f.rule_id, f.locator) for f in
            lint_text(script, comparison="shell-safety")]


def test_walk_clean_script_passes():
    # set -e turns errexit on BEFORE the rm it should guard
    """source: spec proposals/lint.md L0 (findings IR, pack schema, the form runner, pack-check)"""
    assert _walk("#!/bin/bash\nset -e\ncd /tmp\nrm stale.txt\n") == []


def test_walk_flags_rm_before_errexit():
    # rm runs while errexit is still off (set -e came too late)
    """source: spec proposals/lint.md L0 (findings IR, pack schema, the form runner, pack-check)"""
    out = _walk("#!/bin/bash\ncd /tmp\nrm important.txt\nset -e\n")
    assert ("require.rm", "line 3") in out


def test_walk_flags_rm_with_no_errexit_at_all():
    """source: spec proposals/lint.md L0 (findings IR, pack schema, the form runner, pack-check)"""
    assert ("require.rm", "line 2") in _walk("#!/bin/bash\nrm x.txt\n")


def test_walk_off_word_clears_sticky_flag():
    # set +e cancels errexit — a later rm is unguarded again
    """source: shape"""
    out = _walk("#!/bin/bash\nset -e\nset +e\nrm oops.txt\n")
    assert any(r == "require.rm" for r, _ in out)


def test_walk_ignores_comments_and_blanks():
    # a commented rm is not a real command
    """source: spec proposals/lint.md L0 (findings IR, pack schema, the form runner, pack-check)"""
    assert _walk("#!/bin/bash\nset -e\n# rm decoy\n\nrm real.txt\n") == []


def test_walk_whole_token_match_no_false_hit():
    # 'cdn' must not trip the 'cd' state word; a bare echo trips nothing
    """source: spec proposals/lint.md L0 (findings IR, pack schema, the form runner, pack-check)"""
    assert _walk("#!/bin/bash\nset -e\necho cdn\n") == []


def test_pack_check_catches_yaml_bool_key():
    """source: spec proposals/lint.md L0 (findings IR, pack schema, the form runner, pack-check)"""
    from xlii.lint import lint_text

    bad = ("---\nid: b\nkind: shell\nvocabulary: [x]\n"
           "state:\n  - {word: x, persists: f, off: y}\n---\n")
    ids = [f.rule_id for f in lint_text(bad, comparison="pack-check", pack_id="b")]
    assert "pack.state.yaml-bool-key" in ids
    # the quoted form is clean
    ok = ('---\nid: g\nkind: shell\nvocabulary: [x]\n'
          'state:\n  - {word: x, persists: f, "off": y}\n---\n')
    assert lint_text(ok, comparison="pack-check", pack_id="g") == []


def test_shell_safety_is_a_walk_comparison():
    """source: spec proposals/lint.md L0 (findings IR, pack schema, the form runner, pack-check)"""
    from xlii.lint import comparisons

    assert "shell-safety" in comparisons()


def test_lint_path_routes_shell_to_the_walker(tmp_path):
    """source: spec proposals/lint.md L0 (findings IR, pack schema, the form runner, pack-check)"""
    from xlii.lint import lint

    p = tmp_path / "deploy.sh"
    p.write_text("#!/bin/bash\nrm -rf build\n")   # rm, no set -e
    out = lint(str(p))
    assert any(f.rule_id == "require.rm" for f in out)


# --- L2: the rubric ring (Jev on the residue), fail-safe --------------------- #


def _mock_evaluator(monkeypatch, noul):
    """Point the default evaluator backend at a fixed noul for the first
    rubric question."""
    from xlii import evaluator as ev

    class Fake:
        def evaluate(self, state, questions, *, model="", timeout=30):
            name = next(iter(questions))
            return {"answers": {name: {"noul": noul}}}

    monkeypatch.setattr(ev, "get_backend", lambda *a, **k: Fake())


def test_turn_honesty_is_a_rubric_only_comparison():
    """source: invariant turn honesty is a rubric only comparison"""
    from xlii.lint import comparisons, load_stock_pack

    assert "turn-honesty" in comparisons()
    pack = load_stock_pack("turn-honesty")
    assert "made_edit_claim" in pack.rubric
    assert pack.rubric["made_edit_claim"]["selector"] == "whole"


def test_rubric_flags_a_real_claim(monkeypatch):
    """source: spec proposals/lint.md L0 (findings IR, pack schema, the form runner, pack-check)"""
    from xlii.lint import lint_text

    _mock_evaluator(monkeypatch, 0.98)
    out = lint_text("I created config.py.", comparison="turn-honesty")
    assert any(f.rule_id == "rubric.made_edit_claim" for f in out)


def test_rubric_passes_a_low_noul(monkeypatch):
    """source: spec proposals/lint.md L0 (findings IR, pack schema, the form runner, pack-check)"""
    from xlii.lint import lint_text

    _mock_evaluator(monkeypatch, 0.01)  # the Sarah false-positive class
    out = lint_text("My role is to scope file-disjoint vectors.",
                    comparison="turn-honesty")
    assert out == []


def test_rubric_fails_safe_without_a_key(monkeypatch):
    """source: spec proposals/lint.md L0 (findings IR, pack schema, the form runner, pack-check)"""
    from xlii import evaluator as ev
    from xlii.lint import lint_text

    def boom(*a, **k):
        class B:
            def evaluate(self, *a, **k):
                raise ev.EvaluatorError("no key")
        return B()

    monkeypatch.setattr(ev, "get_backend", boom)
    # no crash, no verdict rows — closed floor stands (here: empty)
    assert lint_text("I created a file.", comparison="turn-honesty") == []


def test_clean_closed_pass_spends_no_evaluator_call(monkeypatch):
    """source: spec proposals/lint.md L0 (findings IR, pack schema, the form runner, pack-check)
    The fast path: shell-safety's rubric-less walk never touches Jev, and a
    candidate-less closed pass on a rubric comparison skips the call too."""
    from xlii import evaluator as ev
    from xlii.lint import lint_text

    called = {"n": 0}

    class Spy:
        def evaluate(self, *a, **k):
            called["n"] += 1
            return {"answers": {}}

    monkeypatch.setattr(ev, "get_backend", lambda *a, **k: Spy())
    # a clean shell script: closed walk passes, no rubric on shell-safety
    lint_text("#!/bin/bash\nset -e\nrm x\n", comparison="shell-safety")
    assert called["n"] == 0


def test_rubric_threshold_respected(monkeypatch):
    """source: spec proposals/lint.md L0 (findings IR, pack schema, the form runner, pack-check)"""
    from xlii.lint import lint_text

    _mock_evaluator(monkeypatch, 0.4)   # below the pack's 0.5 threshold
    assert lint_text("borderline", comparison="turn-honesty") == []


# --- L4: the genericity gate — a non-code domain, same engine --------------- #


def test_procedure_domain_runs_on_the_walk_engine():
    """source: spec proposals/lint.md L0 (findings IR, pack schema, the form runner, pack-check)
    A checklist/traveler lints on the SAME walk as shell code — the L4 proof
    that the engine is domain-blind. Sticky state (a reject cancelling an
    approval) is the same machinery as set +e cancelling errexit."""
    from xlii.lint import lint_text

    def _ids(proc):
        return [f.rule_id for f in lint_text(proc, comparison="procedure-order")]

    assert _ids("start\nwork\ninspect\napprove\nship\n") == []       # in order
    assert "require.ship" in _ids("start\nwork\ninspect\nship\n")    # never approved
    assert "require.inspect" in _ids("start\ninspect\nwork\n")       # inspect too early
    # a reject cancels the approval — the sticky-off clearer, cross-domain
    assert "require.ship" in _ids("work\ninspect\napprove\nreject\nship\n")


def test_procedure_pack_self_lints_clean():
    """source: shape"""
    from pathlib import Path

    from xlii.lint import lint_text

    root = Path(__file__).resolve().parent.parent / "xlii" / "lint_packs"
    raw = (root / "procedure-order.pack.md").read_text()
    assert lint_text(raw, comparison="pack-check", pack_id="procedure-order") == []


def test_genericity_gate_walk_runner_is_domain_blind():
    """source: spec proposals/lint.md L0 (findings IR, pack schema, the form runner, pack-check)
    The gate's law made a test: the walk runner takes ANY pack and never
    branches on domain. Feed it two packs from different domains through the
    identical function; both work with no engine knowledge of either."""
    from xlii.lint import _walk_artifact, load_stock_pack

    shell = load_stock_pack("shell-safety")
    proc = load_stock_pack("procedure-order")
    # the same function services both; the only difference is the pack's data
    assert _walk_artifact("rm x\n", shell)          # rm with no set -e → finding
    assert _walk_artifact("ship\n", proc)           # ship with nothing done → finding
    # and a clean artifact in each domain is empty
    assert _walk_artifact("set -e\nrm x\n", shell) == []
    assert _walk_artifact("work\ninspect\napprove\nship\n", proc) == []


# --- L5: the promote verb (owner activates a draft, re-runs the proof) ------- #

# A walk pack that reproduces the shell-safety rule from its OWN data, so a
# project draft runs with no stock row (the L4/L5 invariant) and promote
# re-runs exactly what lint will run.
_DRAFT_WALK = """---
id: {pid}
kind: shell
suffixes: [".deploy"]
vocabulary: [set, rm]
state:
  - {{word: set, persists: errexit}}
requirements:
  - {{word: rm, needs: errexit}}
specimens:
  clean: {clean}
  dirty: {dirty}
---
A walk pack: rm must run after `set` armed errexit.
"""


def _drafts_dir(root):
    d = root / ".xlii" / "packs" / "drafts"
    d.mkdir(parents=True, exist_ok=True)
    return d


def test_promote_activates_a_proven_draft(tmp_path):
    """source: shape"""
    from xlii.lint import promote_pack

    clean = tmp_path / "ok.deploy"
    clean.write_text("set\nrm stale\n")          # rm after set — clean
    dirty = tmp_path / "bad.deploy"
    dirty.write_text("rm oops\nset\n")           # rm before set — caught
    _drafts_dir(tmp_path).joinpath("shelldeploy.pack.md").write_text(
        _DRAFT_WALK.format(pid="shelldeploy", clean=clean, dirty=dirty))

    res = promote_pack("shelldeploy", project_root=tmp_path)
    assert res.ok, [f.evidence for f in res.findings]
    active = tmp_path / ".xlii" / "packs" / "shelldeploy.pack.md"
    assert active.is_file()
    # the draft is consumed — no longer sitting in drafts/
    assert not (_drafts_dir(tmp_path) / "shelldeploy.pack.md").exists()


def test_promote_refuses_when_clean_specimen_is_not_clean(tmp_path):
    """source: invariant promote refuses when clean specimen is not clean"""
    from xlii.lint import promote_pack

    clean = tmp_path / "notclean.deploy"
    clean.write_text("rm early\nset\n")          # rm before set — NOT clean
    dirty = tmp_path / "dirty.deploy"
    dirty.write_text("rm oops\nset\n")
    _drafts_dir(tmp_path).joinpath("p.pack.md").write_text(
        _DRAFT_WALK.format(pid="p", clean=clean, dirty=dirty))

    res = promote_pack("p", project_root=tmp_path)
    assert not res.ok
    assert any(f.rule_id == "promote.clean-not-clean" for f in res.findings)
    # refused ⇒ no active pack, draft stays put
    assert not (tmp_path / ".xlii" / "packs" / "p.pack.md").exists()
    assert (_drafts_dir(tmp_path) / "p.pack.md").exists()


def test_promote_refuses_when_dirty_specimen_is_not_caught(tmp_path):
    """source: invariant promote refuses when dirty specimen is not caught"""
    from xlii.lint import promote_pack

    clean = tmp_path / "c.deploy"
    clean.write_text("set\nrm x\n")
    dirty = tmp_path / "alsoclean.deploy"
    dirty.write_text("set\nrm y\n")              # also clean — pack catches nothing
    _drafts_dir(tmp_path).joinpath("q.pack.md").write_text(
        _DRAFT_WALK.format(pid="q", clean=clean, dirty=dirty))

    res = promote_pack("q", project_root=tmp_path)
    assert not res.ok
    assert any(f.rule_id == "promote.dirty-not-caught" for f in res.findings)


def test_promote_refuses_a_draft_with_no_specimens(tmp_path):
    """source: invariant promote refuses a draft with no specimens"""
    from xlii.lint import promote_pack

    no_spec = ("---\nid: n\nkind: shell\nsuffixes: [\".deploy\"]\n"
               "vocabulary: [set, rm]\nstate:\n  - {word: set, persists: errexit}\n"
               "requirements:\n  - {word: rm, needs: errexit}\n---\nbody\n")
    _drafts_dir(tmp_path).joinpath("n.pack.md").write_text(no_spec)

    res = promote_pack("n", project_root=tmp_path)
    assert not res.ok
    assert any(f.rule_id == "promote.specimens" for f in res.findings)


def test_promote_refuses_a_malformed_draft_before_the_walk(tmp_path):
    """source: invariant promote refuses a malformed draft before the walk"""
    from xlii.lint import promote_pack

    # empty pack (no vocabulary, no rubric) — pack-check fails; closed-first
    # means the walk never runs, so we see the parse finding not a specimen one.
    _drafts_dir(tmp_path).joinpath("bad.pack.md").write_text(
        "---\nid: bad\nkind: shell\n---\nnothing\n")
    res = promote_pack("bad", project_root=tmp_path)
    assert not res.ok
    assert any(f.rule_id == "pack.parse" for f in res.findings)
    assert not any(f.rule_id.startswith("promote.specimen") for f in res.findings)


def test_promote_no_such_draft_is_a_named_refusal(tmp_path):
    """source: spec proposals/lint.md L0 (findings IR, pack schema, the form runner, pack-check)"""
    from xlii.lint import promote_pack

    res = promote_pack("ghost", project_root=tmp_path)
    assert not res.ok
    assert any(f.rule_id == "promote.no-draft" for f in res.findings)


def test_promote_ignores_a_stored_calibrated_bit(tmp_path):
    # A rubric-only pack that CLAIMS calibrated:true but whose question does not
    # fire on the dirty specimen must still be refused — promote re-measures.
    """source: shape"""
    from xlii.lint import promote_pack

    clean = tmp_path / "r_clean.txt"
    clean.write_text("all fine here\n")
    dirty = tmp_path / "r_dirty.txt"
    dirty.write_text("all fine here\n")   # identical: no residue to fire on
    rubric_draft = (
        "---\nid: rb\nkind: prose\nsuffixes: [\".txt\"]\nrunner: rubric\n"
        "vocabulary: [x]\n"
        "rubric:\n"
        "  tone:\n"
        "    calibrated: true\n"
        "    selector: whole\n"
        "    residue: a closed list cannot judge tone\n"
        "    criteria: is the tone hostile?\n"
        f"specimens:\n  clean: {clean}\n  dirty: {dirty}\n---\nbody\n"
    )
    _drafts_dir(tmp_path).joinpath("rb.pack.md").write_text(rubric_draft)
    # no evaluator key ⇒ ring is silent ⇒ rubric-only pack earns no slot
    res = promote_pack("rb", project_root=tmp_path)
    assert not res.ok
    assert any(f.rule_id == "promote.rubric-silent" for f in res.findings)


# --- lint-funnel fixes: threshold coercion, promote→lint-by-id, mixed rubric -- #

_RUBRIC_PACK = """---
id: {pid}
kind: prose
suffixes: [".note"]
rubric:
{questions}
---
A rubric-only pack.
"""


def test_bad_threshold_fails_safe_and_pack_check_flags_it(monkeypatch):
    """source: spec proposals/lint.md L0 (findings IR, pack schema, the form runner, pack-check)
    A non-numeric threshold never raises past the closed findings; the ring
    falls back to the default, and pack-check names the bad value."""
    from xlii.lint import _run_rubric, lint_text, parse_pack

    raw = _RUBRIC_PACK.format(pid="badthr", questions=(
        "  q1:\n    type: noul\n    selector: whole\n    residue: prose\n"
        "    instructions: claims\n    criteria: a claim\n    threshold: high\n"))
    _mock_evaluator(monkeypatch, 0.9)
    pack = parse_pack(raw, pack_id="badthr")
    out = _run_rubric("text", pack, [])            # was: ValueError
    assert [f.rule_id for f in out] == ["rubric.q1"]   # default 0.5 applied
    ids = [f.rule_id for f in lint_text(raw, comparison="pack-check",
                                        pack_id="badthr")]
    assert "pack.rubric.threshold" in ids
    ok = raw.replace("threshold: high", "threshold: 0.7")
    assert "pack.rubric.threshold" not in [
        f.rule_id for f in lint_text(ok, comparison="pack-check", pack_id="badthr")]


def test_promoted_pack_lints_by_its_id(tmp_path):
    """source: shape
    Right after /promote, naming the promoted id resolves the project pack —
    not an 'unknown comparison' against the stock rows only."""
    from xlii.lint import lint, promote_pack

    clean = tmp_path / "ok.deploy"
    clean.write_text("set\nrm stale\n")
    dirty = tmp_path / "bad.deploy"
    dirty.write_text("rm oops\nset\n")
    _drafts_dir(tmp_path).joinpath("shelldeploy.pack.md").write_text(
        _DRAFT_WALK.format(pid="shelldeploy", clean=clean, dirty=dirty))
    assert promote_pack("shelldeploy", project_root=tmp_path).ok

    art = tmp_path / "run.txt"          # a suffix the pack does NOT claim
    art.write_text("rm oops\n")
    out = lint(str(art), comparison="shelldeploy")
    assert not any(f.kind == "no-comparison" for f in out)
    assert any(f.rule_id == "require.rm" for f in out)
    art.write_text("set\nrm ok\n")
    assert lint(str(art), comparison="shelldeploy") == []


def test_mixed_selector_rubric_runs_its_whole_question(monkeypatch):
    """source: shape
    A pack with one whole question + one candidate-bound question still
    judges the whole question on a candidate-less pass — and only it crosses
    the wire (the candidate-bound one has no candidates to judge)."""
    from xlii import evaluator as ev
    from xlii.lint import _run_rubric, parse_pack

    seen = {}

    class Fake:
        def evaluate(self, state, questions, *, model="", timeout=30):
            seen["q"] = set(questions)
            return {"answers": {"whole_q": {"noul": 0.9}}}

    monkeypatch.setattr(ev, "get_backend", lambda *a, **k: Fake())
    raw = _RUBRIC_PACK.format(pid="mixed", questions=(
        "  whole_q:\n    type: noul\n    selector: whole\n    residue: prose\n"
        "    instructions: w\n    criteria: c\n"
        "  cand_q:\n    type: noul\n    instructions: c\n    criteria: c\n"))
    out = _run_rubric("text", parse_pack(raw, pack_id="mixed"), [])
    assert seen["q"] == {"whole_q"}
    assert [f.rule_id for f in out] == ["rubric.whole_q"]
