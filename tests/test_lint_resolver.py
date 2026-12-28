"""The project-pack resolver + the residue tighten (proposals/lint.md L5 prereq).

A project pack in .xlii/packs/ lints as DATA — no engine row. Precedence is the
comparison id: same-id fills the stock slot, two-ids conflict, a named arg
skips inference. pack-check claims the filename, not the packs dir."""

from __future__ import annotations

import pathlib

from xlii.lint import lint, lint_text, resolve_comparison


def _proj(tmp_path):
    packs = tmp_path / ".xlii" / "packs"
    packs.mkdir(parents=True)
    return packs


_RECIPE = """---
id: recipe-order
kind: recipe
suffixes: [".recipe"]
runner: walk
vocabulary: [preheat, bake, ice]
state:
  - {word: preheat, persists: hot}
  - {word: bake, persists: baked}
requirements:
  - {word: bake, needs: hot}
  - {word: ice, needs: baked}
---
r
"""


# --- residue tighten -------------------------------------------------------- #


def test_whole_question_requires_a_residue_reason():
    """source: spec proposals/lint.md L5 (the project-pack resolver, the residue tighten)"""
    lazy = ("---\nid: lz\nkind: turn\nvocabulary: [x]\nrubric:\n"
            "  q1:\n    type: noul\n    selector: whole\n"
            "    instructions: is it off\n    criteria: {high: h, low: l}\n---\n")
    ids = [f.rule_id for f in lint_text(lazy, comparison="pack-check", pack_id="lz")]
    assert "pack.rubric.residue" in ids


def test_candidate_bound_question_needs_no_residue():
    """source: spec proposals/lint.md L5 (the project-pack resolver, the residue tighten)"""
    bound = ("---\nid: b\nkind: shell\nvocabulary: [x]\nrubric:\n"
             "  q1:\n    type: noul\n    instructions: judge\n"
             "    criteria: {high: h, low: l}\n---\n")
    assert lint_text(bound, comparison="pack-check", pack_id="b") == []


def test_turn_honesty_pack_carries_its_residue():
    """source: shape"""
    from xlii.lint import load_stock_pack

    pack = load_stock_pack("turn-honesty")
    assert pack.rubric["made_edit_claim"].get("residue")
    # and it self-lints clean now
    p = (pathlib.Path(__file__).resolve().parent.parent
         / "xlii" / "lint_packs" / "turn-honesty.pack.md")
    assert lint_text(p.read_text(), comparison="pack-check",
                     pack_id="turn-honesty") == []


def test_residue_key_never_reaches_the_evaluator(monkeypatch):
    """source: invariant residue key never reaches the evaluator"""
    from xlii import evaluator as ev

    seen = {}

    class Fake:
        def evaluate(self, state, questions, *, model="", timeout=30):
            seen["q"] = questions
            return {"answers": {"made_edit_claim": {"noul": 0.9}}}

    monkeypatch.setattr(ev, "get_backend", lambda *a, **k: Fake())
    lint_text("I created the file.", comparison="turn-honesty")
    assert set(seen["q"]["made_edit_claim"]) == {"type", "instructions", "criteria"}


# --- the project-pack resolver --------------------------------------------- #


def test_project_pack_lints_as_data_no_engine_row(tmp_path):
    """source: shape"""
    packs = _proj(tmp_path)
    (packs / "recipe.pack.md").write_text(_RECIPE)
    art = tmp_path / "cake.recipe"
    art.write_text("bake\nice\n")   # bake before preheat, ice before baked
    name, pack, conflict = resolve_comparison(str(art))
    assert name == "recipe-order" and pack is not None and conflict is None
    ids = [f.rule_id for f in lint(str(art))]
    assert "require.bake" in ids
    # clean recipe passes
    art.write_text("preheat\nbake\nice\n")
    assert lint(str(art)) == []


def test_same_id_project_pack_fills_the_stock_slot(tmp_path):
    """source: shape"""
    packs = _proj(tmp_path)
    (packs / "shell-safety.pack.md").write_text(
        "---\nid: shell-safety\nkind: shell\nsuffixes: [\".sh\"]\nrunner: walk\n"
        "vocabulary: [rm, guard]\nstate:\n  - {word: guard, persists: guard}\n"
        "requirements:\n  - {word: rm, needs: guard, note: project rule}\n---\nx\n")
    sh = tmp_path / "x.sh"
    sh.write_text("rm data\n")
    name, pack, conflict = resolve_comparison(str(sh))
    assert name == "shell-safety" and pack is not None  # project override, not stock
    assert any("project rule" in f.evidence for f in lint(str(sh)))


def test_two_ids_one_suffix_is_a_bind_conflict(tmp_path):
    """source: shape"""
    packs = _proj(tmp_path)
    for pid in ("alpha", "beta"):
        (packs / f"{pid}.pack.md").write_text(
            f"---\nid: {pid}\nkind: config\nsuffixes: [\".cfg\"]\n"
            f"vocabulary: [x]\nstate:\n  - {{word: x, persists: f}}\n---\n{pid}\n")
    art = tmp_path / "app.cfg"
    art.write_text("x\n")
    name, pack, conflict = resolve_comparison(str(art))
    assert name is None and conflict is not None
    assert conflict.kind == "bind-conflict"
    assert [f.kind for f in lint(str(art))] == ["bind-conflict"]


def test_named_arg_skips_inference_and_clash(tmp_path):
    """source: shape"""
    packs = _proj(tmp_path)
    for pid in ("alpha", "beta"):
        (packs / f"{pid}.pack.md").write_text(
            f"---\nid: {pid}\nkind: config\nsuffixes: [\".cfg\"]\n"
            f"vocabulary: [x]\nstate:\n  - {{word: x, persists: f}}\n---\n{pid}\n")
    art = tmp_path / "app.cfg"
    art.write_text("x\n")
    # a named comparison points at one slot — no inference, no conflict raised
    out = lint(str(art), comparison="shell-safety")
    assert not any(f.kind == "bind-conflict" for f in out)


def test_drafts_dir_is_not_loaded(tmp_path):
    """source: shape"""
    packs = _proj(tmp_path)
    drafts = packs / "drafts"
    drafts.mkdir()
    (drafts / "wip.pack.md").write_text(_RECIPE)   # a draft claiming .recipe
    art = tmp_path / "cake.recipe"
    art.write_text("bake\n")
    # the draft is UNLOADED → no comparison recognizes .recipe → unclaimed
    name, pack, conflict = resolve_comparison(str(art))
    assert name is None and pack is None and conflict is None


def test_broken_project_pack_is_skipped_not_crash(tmp_path):
    """source: spec proposals/lint.md L5 (the project-pack resolver, the residue tighten)"""
    packs = _proj(tmp_path)
    (packs / "bad.pack.md").write_text("---\nid: [unclosed\n---\n")
    art = tmp_path / "whatever.sh"
    art.write_text("set -e\nrm x\n")
    # a broken pack in the dir does not crash resolution; shell still resolves
    assert resolve_comparison(str(art))[0] == "shell-safety"
