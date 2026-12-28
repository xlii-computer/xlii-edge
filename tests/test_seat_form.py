"""seatmake:// form seeds /seat add; it does not write roster.json."""

from __future__ import annotations

from unittest.mock import patch

from xlii.roster import seat_add
from xlii.seat_form import form_spec, seed_add_command


def test_seed_add_omits_defaults():
    """source: shape"""
    assert seed_add_command("sample_seat", role="research scout") == (
        '/seat add sample_seat --role "research scout"'
    )
    assert seed_add_command("sample_seat") == "/seat add sample_seat"
    assert seed_add_command(
        "sample_seat",
        role="x",
        hire="write",
        brain="home",
        cap="operator",
    ) == '/seat add sample_seat --role "x" --hire write --brain home --cap operator'
    assert seed_add_command("sample_seat", brain="gig:kimi") == "/seat add sample_seat --brain gig:kimi"
    assert seed_add_command("") == ""
    assert seed_add_command("sample_seat", role='research "scout"') == (
        '/seat add sample_seat --role "research scout"'
    )


def test_form_spec_has_required_keys_and_fields(monkeypatch, tmp_path):
    """source: shape"""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path))
    spec = form_spec()
    for key in ("plugin", "action", "title", "lead", "html", "error", "rev"):
        assert key in spec
    assert spec["plugin"] == "seat"
    assert spec["action"] == "make"
    assert "seat" in spec["title"].lower()
    html = spec["html"]
    assert 'name="name" required' in html
    assert 'name="role" required' in html
    assert 'name="hire"' in html
    assert 'name="brain_kind"' in html
    assert 'name="cap"' in html
    assert "on staff" not in html
    assert "name — what you'll call this seat" in html
    assert "role — the job description; what Mojo delegates by" in html
    assert "hire — read: investigates only · write: can change files" in html
    assert "brain — who thinks for it: your key pool, the home brain, or a gig provider" in html
    assert "cap — worker: standard seat · operator: higher cap; config/kill/grant still refused" in html
    assert "if (!name) return" in html
    assert "if (!role) return" in html
    assert 'type:"xlii-open-pane"' in html
    assert 'pane:"roster"' in html
    assert 'name="lend"' not in html
    assert 'name="schedule"' not in html
    assert 'name="desk"' not in html
    assert "replace(/\"/g, \"\")" in html or 'replace(/"/g, "")' in html
    assert 'xlii-submit' in html


def test_form_html_omits_forbidden_controls(monkeypatch, tmp_path):
    """source: spec proposals/seat-roster-panel.md (the seatmake form)"""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path))
    html = form_spec()["html"]
    assert 'name="lend"' not in html
    assert 'name="schedule"' not in html
    assert 'name="desk"' not in html


def test_seatmake_pane_seeds_and_lists_staff(monkeypatch, tmp_path):
    """source: spec proposals/seat-roster-panel.md (the seatmake form)"""
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path))
    with patch("xlii.roster.create_persona"):
        seat_add("sample_seat", role="scout")
    from xlii.panes import PREFILL
    from xlii.panes.dock import Dock
    from xlii.panes.seat_make import SeatMakePane

    pane = Dock().open_address("seatmake://")
    assert isinstance(pane, SeatMakePane)
    painted = pane.render()
    assert painted.form and painted.form["plugin"] == "seat"
    assert not any("on staff" in (row.text or "") for row in painted.rows)
    seed = next(a for a in pane.actions() if a.name == "seed")
    assert seed.outcome.kind == PREFILL
    assert seed.outcome.text == "/seat add "
