"""roster:// groups the three SYSTEM AGENTS (stork, doctor, howie) at the
bottom in the lighter ``system`` tone, with no Remove action (2026-09-23)."""

from __future__ import annotations

import pytest

from xlii.roster import load_roster, save_roster, validate


@pytest.fixture
def cfg_env(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setattr("xlii.persona.PERSONAS_DIR", cfg_dir / "personas")
    return cfg_dir


def _with_hired(**seats):
    from xlii.stock_seats import ensure_core_seats

    ensure_core_seats()
    r = load_roster()
    r.seats.update(validate({"v": 1, "seats": seats}).seats)
    save_roster(r)


def _pane():
    from xlii.panes.roster import RosterPane

    return RosterPane("roster://")


def test_hired_first_then_system_group_in_the_system_tone(cfg_env):
    """source: shape"""
    _with_hired(zed={"cap": "worker", "hire": "read", "brain": "pool"},
                sample_seat={"cap": "worker", "hire": "read", "brain": "pool"})
    rows = _pane().render().rows
    leaves = [r for r in rows if r.kind == "leaf"]
    names = [r.address.split("://")[1] for r in leaves]
    assert names == ["sample_seat", "zed", "doctor", "howie", "stork"]
    assert [r.tone for r in leaves] == ["", "", "system", "system", "system"]
    captions = [r.text for r in rows if r.kind == "caption"]
    assert "── system agents ──" in captions
    # the caption sits right before the first system agent
    i = [r.text for r in rows].index("── system agents ──")
    assert rows[i + 1].address == "roster://doctor"


def test_title_counts_hired_and_system(cfg_env):
    """source: shape"""
    _with_hired(sample_seat={"cap": "worker", "hire": "read", "brain": "pool"})
    assert "4 seat(s) (3 system)" in _pane().render().title


def test_only_system_agents_points_at_stork(cfg_env):
    """source: shape"""
    _with_hired()
    rows = _pane().render().rows
    assert "/chat stork" in rows[0].text and rows[0].kind == "caption"


def test_system_agents_have_no_remove_but_keep_show_and_edit(cfg_env):
    """source: shape"""
    _with_hired(sample_seat={"cap": "worker", "hire": "read", "brain": "pool"})
    pane = _pane()
    names = pane._names
    pane.select_index(names.index("howie"))
    ids = {a.name for a in pane.actions()}
    pane.select_index(names.index("sample_seat"))
    ids_sample_seat = {a.name for a in pane.actions()}
    assert "rm" not in ids and {"show", "edit"} <= ids
    assert "rm" in ids_sample_seat
