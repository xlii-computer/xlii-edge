"""packs:// — every lint pack you can see (2026-09-24): stock, the desk's
active packs, drafts awaiting /promote, and the shipped samples. Read from
disk each render, so what's in the works survives sessions."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from xlii.lint import pack_inventory
from xlii.panes import PREFILL, RETARGET_SLOT
from xlii.panes.packs import PacksPane

_GOOD = "---\nid: {id}\nkind: widget\nvocabulary: [go]\n---\n"


def _desk(tmp_path, *, active=(), drafts=(), broken=()):
    packs = tmp_path / "desk" / ".xlii" / "packs"
    (packs / "drafts").mkdir(parents=True)
    for n in active:
        (packs / f"{n}.pack.md").write_text(_GOOD.format(id=n))
    for n in drafts:
        (packs / "drafts" / f"{n}.pack.md").write_text(_GOOD.format(id=n))
    for n in broken:
        (packs / "drafts" / f"{n}.pack.md").write_text("# not a pack\n")
    return tmp_path / "desk"


@pytest.fixture
def on_desk(tmp_path, monkeypatch):
    def _use(root):
        state = SimpleNamespace(project=SimpleNamespace(project_root=tmp_path / "island"),
                                agent=SimpleNamespace(lab_project=SimpleNamespace(project_root=root)))
        monkeypatch.setattr("xlii.active_session.active_session", lambda: state)
    return _use


def test_inventory_groups_stock_active_drafts_samples(tmp_path):
    """source: shape"""
    inv = pack_inventory(_desk(tmp_path, active=["house-rules"], drafts=["cnc-mill"],
                               broken=["half-done"]))
    assert {r["id"] for r in inv["stock"]} >= {"gcode-spindle", "sql-migration", "shell-safety"}
    assert [r["id"] for r in inv["project"]] == ["house-rules"]
    drafts = {r["id"]: r for r in inv["drafts"]}
    assert drafts["cnc-mill"]["ok"] and drafts["cnc-mill"]["where"] == "draft"
    assert drafts["half-done"]["ok"] is False          # broken drafts still list
    assert "spindle-toolchange.nc" in {r["id"] for r in inv["samples"]}


def test_inventory_without_a_desk_is_stock_and_samples():
    """source: shape"""
    inv = pack_inventory(None)
    assert inv["stock"] and inv["samples"] and inv["project"] == [] == inv["drafts"]


def test_pane_reads_the_owners_desk_not_the_island(tmp_path, on_desk):
    """source: shape"""
    on_desk(_desk(tmp_path, drafts=["cnc-mill"]))
    rendered = PacksPane("packs://").render()
    texts = [r.text for r in rendered.rows]
    assert any(t.startswith("cnc-mill") for t in texts)
    assert "── drafts — inactive until /promote ──" in texts
    assert "1 draft(s)" in rendered.title


def test_open_shows_the_file_and_promote_is_only_for_drafts(tmp_path, on_desk):
    """source: invariant open shows the file and promote is only for drafts"""
    on_desk(_desk(tmp_path, active=["house-rules"], drafts=["cnc-mill"]))
    pane = PacksPane("packs://")
    ids = [r["id"] for r in pane._items]

    pane.select_index(ids.index("cnc-mill"))
    acts = {a.name: a.outcome for a in pane.actions()}
    assert acts["open"].kind == RETARGET_SLOT and acts["open"].address.endswith("cnc-mill.pack.md")
    assert acts["promote"].kind == PREFILL and acts["promote"].text == "/promote cnc-mill"

    pane.select_index(ids.index("house-rules"))
    assert "promote" not in {a.name for a in pane.actions()}   # already active
    pane.select_index(ids.index("gcode-spindle"))
    assert "promote" not in {a.name for a in pane.actions()}   # stock


def test_broken_drafts_render_in_the_removed_tone(tmp_path, on_desk):
    """source: shape"""
    on_desk(_desk(tmp_path, broken=["half-done"]))
    row = next(r for r in PacksPane("packs://").render().rows if r.text.startswith("half-done"))
    assert row.tone == "removed"


def test_packs_registered_everywhere_lint_is():
    """source: shape"""
    from xlii.face_panes.views import (
        _HTML_SLOT_PANES,
        _SCHEME_TO_PANE,
        _VIEW_TO_PANE,
        FACE_PANE_LABELS,
    )

    assert FACE_PANE_LABELS.get("packs") == "Lint packs"
    assert _SCHEME_TO_PANE.get("packs") == "packs" and _VIEW_TO_PANE.get("packs") == "packs"
    assert "packs" not in _HTML_SLOT_PANES            # a row list, not a form


def test_deck_mounts_packs(tmp_path):
    """source: shape"""
    import tests.test_face_panes as T

    deck, _server, _state = T._deck(tmp_path)
    assert deck.open_pane("packs")
    assert type(deck._dock.slots.get("packs")).__name__ == "PacksPane"


def test_lint_form_links_packs_and_offers_samples():
    """source: shape"""
    from xlii.lint_form import form_spec

    html = form_spec()["html"]
    assert 'id="packs"' in html and "xlii-open-pane" in html
    assert 'data-sample="spindle-toolchange.nc"' in html
