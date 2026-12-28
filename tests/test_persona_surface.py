"""Persona surface (punch-list 1/2/11, 2026-09-28): the active persona shows
consistently — the badge model follows the seat's brain, the footer shows the
named seat next to the mode, and the background carries a +cast tag."""

from __future__ import annotations

from types import SimpleNamespace


from xlii.serve_face.catalogs_mixin import FaceCatalogsMixin


# --- item 1: the badge model follows the active persona's brain -------------------------


def test_persona_display_model_follows_a_gig_seat_not_home(monkeypatch):
    """source: shape"""
    from xlii.serve_face.catalogs_mixin import persona_display_model

    class Seat:
        def __init__(self, brain):
            self.brain = brain

    class Provider:
        model = "muse-spark-1.3"

    roster = SimpleNamespace(seats={"scribe": Seat("gig:meta-muse"), "dj": Seat("pool")})
    monkeypatch.setattr("xlii.roster.load_roster", lambda *a, **k: roster)
    monkeypatch.setattr("xlii.chat_backend.gig_providers", lambda cfg: {"meta-muse": Provider()})

    cfg = SimpleNamespace(system_brain="model:grok-4.7")
    # a gig seat shows ITS model, read from config — never resolve_gig_backend (vault)
    assert persona_display_model("scribe", cfg, "grok-4.20") == "muse-spark-1.3"
    # a pool seat shows the system agents' standard brain it runs on (2026-10-25:
    # it used to keep the orchestrator fallback, and the pill said Claude while
    # dj answered on grok-4.7)
    assert persona_display_model("dj", cfg, "claude-opus-4-8") == "grok-4.7"
    # an unknown persona / blank keeps the fallback
    assert persona_display_model("nobody", cfg, "grok-4.20") == "grok-4.20"
    assert persona_display_model("", cfg, "grok-4.20") == "grok-4.20"


def test_persona_display_model_never_raises_and_never_touches_the_vault(monkeypatch):
    """source: shape"""
    from xlii.serve_face.catalogs_mixin import persona_display_model

    # if the provider lookup blows up, the badge degrades to the fallback
    def boom(*a, **k):
        raise RuntimeError("no")

    monkeypatch.setattr("xlii.roster.load_roster", boom)
    assert persona_display_model("scribe", SimpleNamespace(), "grok-4.20") == "grok-4.20"


# --- items 11 + 2: mode_state carries the named chat persona ----------------------------


class _Cat(FaceCatalogsMixin):
    posture = "chat"
    view_posture = "desk"

    def __init__(self):
        self.state = SimpleNamespace(project=None, cfg=None,
                                     agent=SimpleNamespace(session=None))


def test_mode_state_shows_a_named_seat_but_not_the_default_journal(monkeypatch):
    """source: shape"""
    m = _Cat()
    monkeypatch.setattr(m, "_named_chat_persona", lambda: "scribe")
    ev = m.mode_state()
    assert ev["mode"] == "chat" and ev.get("persona") == "scribe"

    monkeypatch.setattr(m, "_named_chat_persona", lambda: "")
    ev2 = m.mode_state()
    assert ev2["mode"] == "chat" and ev2.get("persona", "") == ""


def test_named_chat_persona_blanks_the_default_ids(monkeypatch):
    """source: shape"""
    import xlii.persona as P
    m = _Cat()
    for pid, want in [("mojo", ""), ("default", ""),
                      ("scribe", "scribe"), ("sarah", "sarah")]:
        monkeypatch.setattr(P, "talk_persona_id", lambda _pid=pid, **k: _pid)
        assert m._named_chat_persona() == want, pid


# --- the client wiring is present -------------------------------------------------------


def test_face_wires_persona_into_footer_and_cast():
    """source: shape"""
    from tests.test_face_assets import ASSETS
    inp = (ASSETS / "js/input.js").read_text()
    assert "ev.persona" in inp and "`${mode} · ${persona}`" in inp
    assert "stream-cast" in inp and "`+ ${persona}`" in inp
    html = (ASSETS / "index.html").read_text()
    assert 'id="stream-cast"' in html
    css = (ASSETS / "css/face.css").read_text()
    assert ".stream-cast" in css


# --- item 7: recent chat agents + the Mojo menu reorder ---------------------------------


def test_recent_agents_are_newest_first_skip_lend_and_empty(tmp_path):
    """source: shape"""
    import os
    import time

    import xlii.recent_desks as R

    def seat(name, age, turns=True):
        d = tmp_path / name / "turns"
        d.mkdir(parents=True)
        if turns:
            f = d / "0001.md"
            f.write_text("x")
            t = time.time() - age
            os.utime(f, (t, t))

    seat("scribe", 10)
    seat("dj", 100)
    seat("sarah", 50)
    seat("dj__lend", 1)            # a lend island — never listed
    seat("empty", 0, turns=False)  # no turns — never listed
    rows = R.list_recent_agents(root=tmp_path)
    assert [r["name"] for r in rows] == ["scribe", "sarah", "dj"]
    assert [r["name"] for r in R.list_recent_agents(root=tmp_path, limit=2)] == ["scribe", "sarah"]
    assert R.list_recent_agents(root=tmp_path / "missing") == []


def test_chrome_state_carries_recent_agents_and_ticks_the_current_one(monkeypatch):
    """source: shape"""
    from xlii.turn_events import ChromeState

    assert ChromeState().recent_agents == []
    import xlii.recent_desks as R
    monkeypatch.setattr(R, "list_recent_agents", lambda **k: [{"name": "scribe"}, {"name": "dj"}])
    src = (__import__("pathlib").Path(R.__file__).parent / "serve_face" / "catalogs_mixin.py").read_text()
    assert "recent_agents=recent_agents" in src and 'row["current"] = True' in src


def test_mojo_menu_order_separator_and_agent_rows():
    """source: shape"""
    from tests.test_face_assets import ASSETS
    js = (ASSETS / "js/menubar.js").read_text()
    hub = js.index('id: "pane:home", label: `${tick(hubOpen)}Home Hub`')
    stream = js.index('id: "door:home", label: `${tick(this._isHome)}Home Stream`')
    clear = js.index('id: "xlii:clear", label: "  Clear stream"')
    sep = js.index('{ kind: "separator" }')
    assert hub < stream < clear < sep                      # Hub · Stream · Clear · ─── · recents
    assert "Clear transcript" not in js                    # renamed to the tape vocabulary
    assert "id: `chat:${name}`" in js and '{ type: "switch_seat", seat: name }' in js   # no line on the tape (2026-10-10)
    assert 'hr.className = "menu-sep"' in js
    assert ".menu-sep" in (ASSETS / "css/face.css").read_text()
