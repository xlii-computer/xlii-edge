"""@seat — a direct ask (owner, 2026-09-29): "@dj play pink floyd" goes
straight to the dj seat as /seat run, the path that never misrouted, instead of
through Mojo's reflex. One kernel rule (roster.direct_ask_line) so the face,
TUI and REPL — and later an agent handing work to another seat — agree."""

from __future__ import annotations

from types import SimpleNamespace

from xlii.roster import direct_ask_line

SEATS = ["dj", "scribe", "stork"]


def test_the_rule():
    """source: spec proposals/watch-engine.md (@seat, a direct ask, 2026-09-29)"""
    assert direct_ask_line("@dj play pink floyd", seats=SEATS) == "/seat run dj play pink floyd"
    assert direct_ask_line("  @DJ, play pink floyd", seats=SEATS) == "/seat run dj play pink floyd"
    assert direct_ask_line("@scribe: start a notepad on dune", seats=SEATS) == "/seat run scribe start a notepad on dune"
    # not a direct ask: no ask, @ mid-sentence, not a seat, no @
    for text in ("@dj", "@dj   ", "hey @dj play", "@nobody hi", "dj play", "", "@ dj play"):
        assert direct_ask_line(text, seats=SEATS) is None, text


def test_the_rule_reads_the_roster_by_default(monkeypatch):
    """source: spec proposals/watch-engine.md (@seat, a direct ask, 2026-09-29)"""
    monkeypatch.setattr("xlii.roster.load_roster", lambda *a, **k: SimpleNamespace(seats={"dj": object()}))
    assert direct_ask_line("@dj skip") == "/seat run dj skip"
    monkeypatch.setattr("xlii.roster.load_roster", lambda *a, **k: (_ for _ in ()).throw(OSError("no roster")))
    assert direct_ask_line("@dj skip") is None


def test_process_repl_input_rewrites_before_dispatch(monkeypatch):
    """source: spec proposals/watch-engine.md (@seat, a direct ask, 2026-09-29)
    The REPL, the TUI and the face's code posture all come through here."""
    from xlii import repl

    seen: list[str] = []
    monkeypatch.setattr("xlii.roster.load_roster", lambda *a, **k: SimpleNamespace(seats={"dj": object()}))

    def fake_dispatch(line, *a, **k):
        seen.append(line)
        return True

    monkeypatch.setattr("xlii.commands.dispatch_repl_command", fake_dispatch)
    state = SimpleNamespace(as_context_dict=lambda: {}, pending_persona_switch=None, save=lambda: None)
    try:
        repl.process_repl_input(state, "@dj play pink floyd")
    except Exception:  # noqa: BLE001 — a stand-in state may trip later steps; the dispatch is what we check
        pass
    assert seen and seen[0] == "/seat run dj play pink floyd"
    seen.clear()
    try:
        repl.process_repl_input(state, "@nobody hi")          # not a seat: never becomes a command
    except Exception:  # noqa: BLE001
        pass
    assert seen == []


def test_face_chat_hands_a_direct_ask_to_the_command_path_with_the_typed_line(tmp_path, monkeypatch):
    """source: spec proposals/watch-engine.md (@seat, a direct ask, 2026-09-29)"""
    from tests.test_serve_face import _fake_state
    from xlii.serve_face import FaceServer

    server = FaceServer(boot=SimpleNamespace(state=_fake_state(tmp_path)))
    server.send = lambda obj: None
    monkeypatch.setattr("xlii.roster.load_roster", lambda *a, **k: SimpleNamespace(seats={"dj": object()}))
    got: list[str] = []
    monkeypatch.setattr(server, "_run_chat_command_input", lambda text: got.append(text) or True)
    assert server._run_chat_input("@dj play pink floyd") is True
    assert got == ["@dj play pink floyd"]                     # echo shows what the owner typed
    got.clear()
    monkeypatch.setattr(server, "_agent_running", SimpleNamespace(is_set=lambda: True))
    server._run_chat_input("@nobody hello")                   # not a seat → ordinary talk
    assert got == []


def test_chrome_state_carries_the_seats_for_the_popup(tmp_path, monkeypatch):
    """source: shape"""
    from tests.test_serve_face import _fake_state
    from xlii.serve_face import FaceServer

    roster = SimpleNamespace(seats={"dj": SimpleNamespace(role="You are the DJ. Your instrument is mpv."),
                                    "scribe": SimpleNamespace(role="")})
    monkeypatch.setattr("xlii.roster.load_roster", lambda *a, **k: roster)
    server = FaceServer(boot=SimpleNamespace(state=_fake_state(tmp_path)))
    seats = server.chrome_state()["seats"]
    assert seats == [{"name": "dj", "hint": "the DJ"}, {"name": "scribe", "hint": ""}]


def test_the_face_popup_offers_seats_after_an_at():
    """source: shape"""
    from tests.test_face_assets import ASSETS

    js = (ASSETS / "js/input.js").read_text()
    assert "setSeats(seats)" in js and "value.match(/^@([^\\s]*)$/)" in js
    assert '`${c.sigil || "/"}${c.name}`' in js and '`${item.sigil || "/"}${item.name} `' in js
    assert "bar.setSeats(ev.seats)" in (ASSETS / "js/app.js").read_text()
