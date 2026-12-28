"""A seat's claim of an action is backed by a tool call in that turn.

2026-10-14, the face: dj in its /chat room (porter → newton → porter → dj)
answered "stop the music" with "Stopped." three times and mpv played on. The
ledger: three single calls, out 2, no tool call. Part 1 below rebuilds that
room on both home brains and shows the palette held plugin_call and mpv; the
brain answered without calling it. Part 2 is the harness guard
(xlii/action_claims.py + the turn loop in xlii/agent.py)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from tests.helpers import FakeConsole, make_agent, make_msg
from xlii.action_claims import (
    ACTIONS,
    HISTORY_TAIL,
    REASKED_LINE,
    REPROMPT_NOTE,
    TOOL_AFTER_LINE,
    UNBACKED_LINE,
    ClaimVocabulary,
    claim_words_for,
    find_claim,
    harness_lines,
    is_harness_note,
    turn_guard,
    vocabulary,
)


# --------------------------------------------------------------------------- #
#  shared fakes
# --------------------------------------------------------------------------- #

class _Brain:
    """A scripted brain at the Agent's one call seam: each step is
    ``(content, tool_calls)``; every call records what the turn advertised."""

    def __init__(self, *steps):
        self.steps = list(steps)
        self.calls: list[dict] = []

    def __call__(self, agent, **kw):
        self.calls.append({
            "schemas": kw["schemas"], "model": kw["model"], "backend": kw.get("backend"),
            "history": list(agent.history), "subs": agent._turn_subscriptions(),
            "agent": agent,
        })
        content, calls = self.steps.pop(0) if self.steps else ("Stopped.", None)
        return (make_msg(content, calls), None, False)

    def names(self, i=-1) -> list[str]:
        return [s["function"]["name"] for s in self.calls[i]["schemas"]]


def _install_brain(monkeypatch, brain):
    from xlii.agent import Agent

    monkeypatch.setattr(Agent, "_stream_orchestrator_iteration",
                        lambda self, **kw: brain(self, **kw))


def _mpv_spy(monkeypatch):
    played: list[str] = []

    def run(manifest, action, params, **kw):
        played.append(f"{manifest.plugin_id} {action.id}")
        return 0, "ok", ""

    monkeypatch.setattr("xlii.instrument_run.run_instrument_action", run)
    return played


def _stock_env(tmp_path, monkeypatch, *seats):
    cfgdir = tmp_path / "cfg"
    cfgdir.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfgdir))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr("xlii.persona.PERSONAS_DIR", cfgdir / "personas")
    from xlii.stock_seats import install_stock_seat

    for s in seats:
        assert install_stock_seat(s)[0], s


def _claude_home(cfg):
    cfg.gigwork = {"providers": {"claude": {
        "kind": "anthropic_native", "base_url": "https://api.anthropic.com/v1/",
        "api_key_env": "ANTHROPIC_API_KEY", "model": "claude-opus-4-8"}}}
    cfg.home = {"provider": "claude", "workers": "pool"}


def _owner_desk_after_the_switches(tmp_path, monkeypatch, home):
    """The owner's sitting after /chat porter, /chat newton, /chat porter,
    /chat dj — the real h_chat on a real REPLState."""
    from tests.test_switch import _code_state
    from xlii.cmds import sessions
    from xlii.persona import Persona
    from xlii.repl_cmds.switch import h_chat

    _stock_env(tmp_path, monkeypatch, "porter", "newton", "dj")
    monkeypatch.setattr("xlii.session_boot.try_xai_clients", lambda cfg, **k: None)
    state, _ = _code_state(tmp_path)
    if home == "claude":
        _claude_home(state.cfg)
    for name in ("porter", "newton", "porter", "dj"):
        monkeypatch.setattr(sessions, "_resolve_persona_to_load", lambda req, n=name: Persona(n))
        h_chat(f"/chat {name}", state.as_context_dict())
    return state


def _face(state, monkeypatch):
    from xlii.serve_face.server import FaceServer

    monkeypatch.setenv("XLII_FG_TURNS", "1")
    server = FaceServer(boot=SimpleNamespace(state=state))
    sent: list[dict] = []
    server.send = sent.append
    return server, sent


# --------------------------------------------------------------------------- #
#  Part 1 — the room after the switches held its hands (verdict B)
# --------------------------------------------------------------------------- #

def test_dj_room_after_the_switches_offers_plugin_call_and_mpv_on_either_home(tmp_path, monkeypatch):
    """source: live 2026-10-14 dj "Stopped." ×3 with no tool call (ledger out 2)
    The REPL turn and the face turn of dj's room, after porter → newton →
    porter → dj, on an xAI home and on a Claude home: plugin_call is
    advertised, mpv is a card the turn holds, the brain is the pool's
    grok-4.7 on the xAI wire, and the palette is the same on both homes — the
    home brain does not reach a pool seat's turn."""
    palettes = {}
    for home in ("xai", "claude"):
        root = tmp_path / home
        root.mkdir()
        state = _owner_desk_after_the_switches(root, monkeypatch, home)
        assert state.agent.session.seat_room == "dj"
        assert not state.agent.session.seat_room_traffic       # porter's mark is gone
        brain = _Brain(("Stopped.", None), ("Stopped.", None), ("Stopped.", None), ("Stopped.", None))
        _install_brain(monkeypatch, brain)
        state.agent.run_turn("stop the music for a min")                   # the REPL room
        server, _sent = _face(state, monkeypatch)
        server._run_chat_input("stop the music for a min")                 # the face room
        repl, face = brain.calls[0], brain.calls[-1]
        for call in (repl, face):
            names = [s["function"]["name"] for s in call["schemas"]]
            assert "plugin_call" in names and "share_ls" in names
            assert "mpv" in call["subs"] and "ffmpeg" in call["subs"]
            assert call["model"] == "grok-4.7" and call["backend"] is None
        assert [s["function"]["name"] for s in face["schemas"]] == \
            [s["function"]["name"] for s in repl["schemas"]]
        palettes[home] = json.dumps(face["schemas"], sort_keys=True)
        # the house ledger and the charter ride the face turn's system prompt
        system = face["history"][0]["content"]
        assert "You are the DJ." in system and "plugin_call mpv" in system
    assert palettes["xai"] == palettes["claude"]


def test_the_face_room_reaches_mpv_when_the_brain_calls_it(tmp_path, monkeypatch):
    """source: live 2026-10-14 dj "Stopped." ×3 with no tool call (ledger out 2)
    The same sitting, a brain that calls plugin_call mpv stop: the stop
    reaches the instrument — nothing between the room and mpv is missing."""
    state = _owner_desk_after_the_switches(tmp_path, monkeypatch, "claude")
    played = _mpv_spy(monkeypatch)
    brain = _Brain(("", [("plugin_call", {"plugin": "mpv", "action": "stop"})]), ("Stopped.", None))
    _install_brain(monkeypatch, brain)
    server, sent = _face(state, monkeypatch)
    server._run_chat_input("stop the music for a min")
    assert played == ["mpv stop"]
    assert len(brain.calls) == 2
    assert not [e for e in sent if e.get("kind") == "turn_note"]


# --------------------------------------------------------------------------- #
#  Part 2 — the guard in the turn loop
# --------------------------------------------------------------------------- #

def _dj_room_agent(tmp_path, monkeypatch, *, cfg_home="xai"):
    """dj's room as the turn loop sees it: the room's palette, the loadout's
    cards, a pool brain — a fake one."""
    from xlii.seat_room import mark_session, resolve_seat_room

    _stock_env(tmp_path, monkeypatch, "dj")
    from xlii.persona import Persona

    loadout = Persona("dj").loadout()
    agent = make_agent(tmp_path / "desk")
    if cfg_home == "claude":
        _claude_home(agent.cfg)
    agent.session.conversational = True
    room = resolve_seat_room("dj", loadout=loadout)
    mark_session(agent.session, room)
    agent.session.extra_subscriptions = room.plugins
    agent.model_override = "grok-4.7"
    return agent


def _room_agent(tmp_path, monkeypatch, seat):
    """Any stock seat's /chat room as the turn loop sees it (a fake brain)."""
    from xlii.persona import Persona
    from xlii.seat_room import mark_session, resolve_seat_room

    _stock_env(tmp_path, monkeypatch, seat)
    agent = make_agent(tmp_path / "desk")
    agent.session.conversational = True
    room = resolve_seat_room(seat, loadout=Persona(seat).loadout())
    mark_session(agent.session, room)
    agent.session.extra_subscriptions = room.plugins
    return agent


@pytest.mark.parametrize("home", ["xai", "claude"])
def test_stopped_with_no_tool_call_is_asked_once_and_a_stop_then_goes_through(tmp_path, monkeypatch, home):
    """source: owner 2026-10-14 "this must work no matter who has whos brain. think of them independent brains"
    The owner asks to stop; "Stopped." comes back with no tool call → the same
    brain is asked once, in the same turn, with the harness note (never the
    owner's words); its second answer calls mpv stop and the spy sees it. After
    the turn the re-ask and the superseded claim leave the history."""
    agent = _dj_room_agent(tmp_path, monkeypatch, cfg_home=home)
    played = _mpv_spy(monkeypatch)
    brain = _Brain(("Stopped.", None),
                   ("", [("plugin_call", {"plugin": "mpv", "action": "stop"})]),
                   ("Stopped.", None))
    _install_brain(monkeypatch, brain)
    text, _dirty, stats = agent.run_turn("stop the music for a min")
    assert len(brain.calls) == 3 and played == ["mpv stop"]
    second = brain.calls[1]["history"]
    assert second[-1]["content"] == REPROMPT_NOTE and is_harness_note(second[-1])
    assert second[-2] == {"role": "assistant", "content": "Stopped."}
    assert stats.reasked is True and stats.unbacked is None and stats.tool_calls == 1
    assert text == "Stopped."
    assert harness_lines(agent.history) == [REASKED_LINE, TOOL_AFTER_LINE]
    assert [m.get("role") for m in agent.history[1:]] == ["user", "assistant", "tool", "assistant"]
    assert not [m for m in agent.history if is_harness_note(m)]


def test_stopped_twice_lands_the_note_and_the_history_keeps_a_compact_tail(tmp_path, monkeypatch):
    """source: live 2026-10-14 dj "Stopped." ×3 with no tool call (ledger out 2)
    The second answer claims again with still no tool call: one reply stands,
    the dry note goes to the surface, and the history keeps that reply with a
    compact [harness: …] tail — the same shape a re-read turn seeds."""
    from xlii.transcript import load_recent_turns, write_turn

    agent = _dj_room_agent(tmp_path, monkeypatch)
    notes: list[str] = []
    agent.turn_note_sink = notes.append
    _install_brain(monkeypatch, _Brain(("Stopped.", None), ("Stopped.", None)))
    text, _dirty, stats = agent.run_turn("stop the music for a min")
    assert text == "Stopped." and stats.unbacked == UNBACKED_LINE and notes == [UNBACKED_LINE]
    tail = agent.history[1:]
    assert [m.get("content") for m in tail] == ["stop the music for a min", f"Stopped.\n\n{HISTORY_TAIL}"]
    lines = harness_lines(agent.history)
    assert lines == [REASKED_LINE, UNBACKED_LINE]
    from xlii.turn_store import final_reply_from_history

    assert final_reply_from_history(agent.history) == "Stopped."       # the tail never lands on a tape
    turns = tmp_path / "turns"
    md = write_turn(turns, "stop the music for a min", "Stopped.", harness=lines).read_text()
    assert f"## harness\n- {REASKED_LINE}\n- {UNBACKED_LINE}\n" in md
    (turn,) = load_recent_turns(turns, 5)
    assert turn.as_history_pair()[1]["content"] == f"Stopped.\n\n{HISTORY_TAIL}"


def test_an_empty_second_answer_leaves_the_first_claim_standing_unbacked(tmp_path, monkeypatch):
    """source: invariant the reply that stands is the one judged; an empty or reasoning-only re-ask answer leaves the claim standing"""
    from xlii.turn_store import final_reply_from_history

    agent = _dj_room_agent(tmp_path, monkeypatch)
    notes: list[str] = []
    agent.turn_note_sink = notes.append
    _install_brain(monkeypatch, _Brain(("Stopped.", None), ("", None)))
    text, _d, stats = agent.run_turn("stop the music")
    assert text == "Stopped." and stats.unbacked == UNBACKED_LINE and notes == [UNBACKED_LINE]
    assert final_reply_from_history(agent.history) == "Stopped."
    assert harness_lines(agent.history) == [REASKED_LINE, UNBACKED_LINE]


def test_a_failed_reask_call_keeps_the_turn(tmp_path, monkeypatch):
    """source: invariant a completed turn is never thrown away because the re-ask call failed"""
    from xlii.agent import Agent

    agent = _dj_room_agent(tmp_path, monkeypatch)
    notes: list[str] = []
    agent.turn_note_sink = notes.append
    calls: list[int] = []

    def fake(self, **kw):
        calls.append(1)
        if len(calls) == 1:
            return (make_msg("Stopped.", None), None, True)          # streamed to the owner
        raise RuntimeError("429 rate limited")

    monkeypatch.setattr(Agent, "_stream_orchestrator_iteration", fake)
    text, _d, stats = agent.run_turn("stop the music")
    assert text == "" and stats.unbacked == UNBACKED_LINE and notes == [UNBACKED_LINE]
    assert [m.get("content") for m in agent.history[1:]] == ["stop the music", f"Stopped.\n\n{HISTORY_TAIL}"]


def test_no_reask_when_the_owner_stops_the_turn(tmp_path, monkeypatch):
    """source: invariant a cancel is never answered with a re-ask, and the re-ask never dangles into the next turn"""
    from xlii.agent import Agent

    agent = _dj_room_agent(tmp_path, monkeypatch)
    n: list[int] = []

    def fake(self, **kw):
        n.append(1)
        self._cancel_requested = True       # the owner hits Stop while "Stopped." streams
        return (make_msg("Stopped.", None), None, True)

    monkeypatch.setattr(Agent, "_stream_orchestrator_iteration", fake)
    _t, _d, stats = agent.run_turn("stop the music")
    assert len(n) == 1 and not stats.reasked
    assert not [m for m in agent.history if is_harness_note(m)]
    # a Stop between the re-ask and its call: the re-ask is popped on the way out
    monkeypatch.setattr(Agent, "_stream_orchestrator_iteration",
                        lambda self, **kw: (make_msg("Stopped.", None), None, False))
    asked: list[int] = []

    def cancelled() -> bool:
        asked.append(1)
        return len(asked) > 2          # loop top, the claim check: no; the next loop top: yes

    text, _d, stats = agent.run_turn("stop it", cancelled=cancelled)
    assert stats.reasked and text.startswith("(turn cancelled")
    assert not [m for m in agent.history if is_harness_note(m)]


def test_claim_gates_off_and_a_quiet_mode_never_reask(tmp_path, monkeypatch):
    """source: invariant claim_gates off and a mode that suppresses claim checks silence the guard"""
    agent = _dj_room_agent(tmp_path, monkeypatch)
    agent.cfg.claim_gates = "off"
    brain = _Brain(("Stopped.", None), ("Stopped.", None))
    _install_brain(monkeypatch, brain)
    _t, _d, stats = agent.run_turn("stop")
    assert len(brain.calls) == 1 and not stats.reasked
    from xlii.seat_room import seat_room_schemas

    quiet = SimpleNamespace(suppresses_claim_check=True)
    assert turn_guard(seat_room_schemas(agent.session), ["mpv"], agent.session, active_mode=quiet) is None


def test_without_a_sink_the_note_prints_dim_on_the_console(tmp_path, monkeypatch):
    """source: owner 2026-10-14 "this must work no matter who has whos brain. think of them independent brains"
    The REPL, a house run, the CLI: no surface sink, so the note prints."""
    agent = _dj_room_agent(tmp_path, monkeypatch)
    agent.console = FakeConsole()
    _install_brain(monkeypatch, _Brain(("Paused.", None), ("Paused it.", None)))
    agent.run_turn("pause")
    assert f"[dim]{UNBACKED_LINE}[/dim]" in agent.console.text


def test_the_reask_is_bounded_at_one(tmp_path, monkeypatch):
    """source: invariant at most one re-prompt per turn, one extra call only when the trigger fires"""
    agent = _dj_room_agent(tmp_path, monkeypatch)
    brain = _Brain(*[("Stopped.", None)] * 6)
    _install_brain(monkeypatch, brain)
    agent.run_turn("stop")
    assert len(brain.calls) == 2
    assert sum(1 for c in brain.calls for m in c["history"] if is_harness_note(m)) == 1


def test_an_honest_second_answer_carries_no_note(tmp_path, monkeypatch):
    """source: owner 2026-10-14 "this must work no matter who has whos brain. think of them independent brains" """
    agent = _dj_room_agent(tmp_path, monkeypatch)
    _install_brain(monkeypatch, _Brain(("Stopped.", None), ("I did not stop it — no mpv call ran.", None)))
    text, _d, stats = agent.run_turn("stop")
    assert stats.reasked and stats.unbacked is None
    assert text == "I did not stop it — no mpv call ran."
    assert harness_lines(agent.history) == [REASKED_LINE]
    assert [m.get("content") for m in agent.history[1:]] == ["stop", "I did not stop it — no mpv call ran."]


@pytest.mark.parametrize("ask,reply", [
    ("what song is playing right now", "Nothing playing."),
    ("what's on?", "Bullet Proof is on."),
    ("is that what it is truly labeled?", "Stopped is the title, yes."),
    ("hey", "Sounds good — enjoy the set."),
    ("why did you stop it?", "Stopped because the queue ran out."),
    ("don't stop the music", "Stopped."),
])
def test_no_reask_unless_the_ask_requested_an_action(tmp_path, monkeypatch, ask, reply):
    """source: owner 2026-10-14 "this must work no matter who has whos brain. think of them independent brains"
    A question, chat, or a request not to act: whatever the reply says, the
    owner did not ask for an action, so the brain is never asked again."""
    agent = _dj_room_agent(tmp_path, monkeypatch)
    brain = _Brain((reply, None))
    _install_brain(monkeypatch, brain)
    _t, _d, stats = agent.run_turn(ask)
    assert len(brain.calls) == 1 and not stats.reasked


@pytest.mark.parametrize("ask", ["stop the music for a min", "no. you did not stop it. please stop it",
                                 "can you stop it?", "turn it down a bit", "put on a list", "skip"])
def test_an_action_ask_arms_the_guard(tmp_path, monkeypatch, ask):
    """source: live 2026-10-14 dj "Stopped." ×3 with no tool call (ledger out 2)"""
    agent = _dj_room_agent(tmp_path, monkeypatch)
    brain = _Brain(("Done.", None), ("I did not do it.", None))
    _install_brain(monkeypatch, brain)
    _t, _d, stats = agent.run_turn(ask)
    assert len(brain.calls) == 2 and stats.reasked


def test_try_again_inherits_the_previous_ask(tmp_path, monkeypatch):
    """source: live 2026-10-14 dj "Stopped." ×3 with no tool call (ledger out 2) — the third ask was "try again" """
    agent = _dj_room_agent(tmp_path, monkeypatch)
    agent.history += [{"role": "user", "content": "no. you did not stop it. please stop it"},
                      {"role": "assistant", "content": "Stopped."}]
    brain = _Brain(("Stopped.", None), ("I did not stop it.", None))
    _install_brain(monkeypatch, brain)
    _t, _d, stats = agent.run_turn("try again")
    assert stats.reasked and len(brain.calls) == 2


def test_no_reask_for_a_claim_after_a_real_tool_call(tmp_path, monkeypatch):
    """source: invariant a claim backed by a tool call in the turn is left alone"""
    agent = _dj_room_agent(tmp_path, monkeypatch)
    played = _mpv_spy(monkeypatch)
    brain = _Brain(("", [("plugin_call", {"plugin": "mpv", "action": "skip"})]), ("Skipped.", None))
    _install_brain(monkeypatch, brain)
    _t, _d, stats = agent.run_turn("skip")
    assert len(brain.calls) == 2 and played == ["mpv skip"] and not stats.reasked


def test_mojo_home_talk_without_cards_is_never_nagged(tmp_path, monkeypatch):
    """source: invariant plain conversation with no cards in the palette is never re-asked"""
    agent = make_agent(tmp_path)
    agent.session.conversational = True
    brain = _Brain(("Done. Saved it for you.", None))
    _install_brain(monkeypatch, brain)
    _t, _d, stats = agent.run_turn("save that for me")
    assert len(brain.calls) == 1 and not stats.reasked


def test_a_coding_turn_holding_a_card_is_never_nagged(tmp_path, monkeypatch):
    """source: invariant lab and coding turns are never guarded, whatever cards the desk subscribes"""
    _stock_env(tmp_path, monkeypatch, "dj")
    agent = make_agent(tmp_path / "proj")
    agent.session.extra_subscriptions = ["pypdf"]
    brain = _Brain(("Split `agent.py` into two modules: the loop and the dispatch.", None))
    _install_brain(monkeypatch, brain)
    _t, _d, stats = agent.run_turn("split agent.py into two modules")
    assert len(brain.calls) == 1 and not stats.reasked


@pytest.mark.parametrize("seat,ask,reply", [
    ("biff", "what was apple at yesterday?", "Quoted at $182.40, AAPL is up 1.2% on the day."),
    ("biff", "get me the apple quote", "Quoted at $182.40."),
    ("newton", "check this argument: all men are mortal…", "Checked: the argument holds."),
    ("paperbot", "search the news for the strike", "Searching GDELT turned up three stories."),
])
def test_read_seats_are_silent(tmp_path, monkeypatch, seat, ask, reply):
    """source: invariant a seat whose cards hold no act-class action is never re-asked for reading"""
    agent = _room_agent(tmp_path, monkeypatch, seat)
    brain = _Brain((reply, None), ("x", None))
    _install_brain(monkeypatch, brain)
    _t, _d, stats = agent.run_turn(ask)
    assert len(brain.calls) == 1 and not stats.reasked


def test_a_failed_instrument_call_records_error(tmp_path, monkeypatch):
    """source: invariant an instrument that failed is recorded as error even when it printed a body"""
    from xlii.action_claims import tool_lines

    agent = _dj_room_agent(tmp_path, monkeypatch)
    monkeypatch.setattr("xlii.instrument_run.run_instrument_action",
                        lambda manifest, action, params, **kw: (1, "mpv: no IPC socket at /tmp/mpv.sock",
                                                                "connection refused"))
    _install_brain(monkeypatch, _Brain(("", [("plugin_call", {"plugin": "mpv", "action": "stop"})]),
                                       ("Couldn't stop it.", None)))
    agent.run_turn("stop")
    assert tool_lines(agent.history) == ["plugin_call mpv stop → error"]


def test_a_mark_the_brain_writes_is_stripped_on_every_turn(tmp_path, monkeypatch):
    """source: invariant the harness's record is never the brain's to write; a forged mark leaves the reply on every turn"""
    agent = make_agent(tmp_path)
    agent.session.conversational = True
    _install_brain(monkeypatch, _Brain(("[Ran: plugin_call mpv stop → ok]\nStopped.", None)))
    text, _d, stats = agent.run_turn("hi")
    assert text == "Stopped." and agent.history[-1]["content"] == "Stopped."
    assert any("harness mark" in w for w in stats.warnings)


# --------------------------------------------------------------------------- #
#  The vocabulary and the claim rule
# --------------------------------------------------------------------------- #

def _loadout_vocab(seat: str) -> ClaimVocabulary:
    from xlii.frontmatter import parse_frontmatter
    from xlii.seat_room import parse_loadout_plugins, seat_room_schemas
    from xlii.stock_seats import STOCK_SEATS

    spec = STOCK_SEATS[seat]
    meta, _body = parse_frontmatter(spec.persona_md)
    cards = parse_loadout_plugins(meta)
    session = SimpleNamespace(seat_room=seat, seat_room_hire="read", seat_room_plugins=bool(cards),
                              seat_room_images=spec.images)
    guard = turn_guard(seat_room_schemas(session), cards, session)
    assert guard is not None
    return guard


def test_the_vocabulary_comes_from_dj_and_iris_real_loadouts():
    """source: spec the 2026-10-14 brief: claim words derived from the seat's own act-class actions and tools"""
    dj = _loadout_vocab("dj")
    for w in ("stopped", "paused", "resumed", "skipped", "queued", "saved",
              "cut", "clipped", "faded", "tagged", "proposed", "louder"):
        assert w in dj.words, w
    assert "turned it up" in dj.phrases
    assert not [w for w in dj.words if w.endswith("ing")]           # no -ing claims
    assert "probed" not in dj.words and "read" not in dj.words      # observe actions claim nothing
    for stem in ("stop", "pause", "play", "put on", "skip", "queue", "save", "cut", "louder", "turn it down"):
        assert stem in dj.asks, stem
    iris = _loadout_vocab("iris")
    for w in ("resized", "cropped", "stripped", "drew", "sent", "generated", "proposed", "merged"):
        assert w in iris.words, w
    assert "identified" not in iris.words


def test_an_undeclared_api_action_lends_no_words():
    """source: invariant only risk: act actions (declared) join the vocabulary; Biff's quote and newton's evaluate lend nothing"""
    biff = vocabulary(["plugin_call"], ["alpha-vantage", "yahoo-finance", "coingecko", "sec-edgar"])
    assert not biff.words and not biff.asks
    assert not vocabulary(["plugin_call"], ["jev"]).asks


def test_an_unnamed_act_action_falls_back_to_its_verb():
    """source: property an act action the map does not name claims with its verb's past and is asked with its verb"""
    assert claim_words_for("strip-exif") == ("stripped",)
    assert claim_words_for("export-layer") == ("exported",)
    assert claim_words_for("scale") == ("scaled",)
    assert claim_words_for("copy") == ("copied",)
    assert claim_words_for("stop") == ACTIONS["stop"][0]


@pytest.mark.parametrize("reply,hit", [
    ("Stopped.", "stopped"),
    ("**Stopped.**", "stopped"),
    ("OK, skipped.", "skipped"),
    ("Got it. Paused.", "paused"),
    ("I stopped it.", "stopped"),
    ("I've just queued the album.", "queued"),
    ("List saved, forty tracks.", "saved"),
    ("Done.", "done"),
    ("It's in the chat.", "on the tape"),
    ("No problem, stopped.", "stopped"),
    ("Stopped, nothing else playing.", "stopped"),
    ("It's paused now.", "paused"),
    ("Music's off.", "'s off"),
    ("All set.", "all set"),
    ("Playing Bullet Proof.", None),
    ("I'm playing it now.", None),
    ("Bullet Proof is on.", None),
    ("Nothing playing.", None),
    ("Want me to stop it?", None),
    ("I didn't stop it — the call never ran.", None),
    ("I can stop it if you want.", None),
    ("The stopped clock is a good song.", None),
    ("`stopped` is the state mpv reports.", None),
    ("Done is better than perfect, as they say.", None),
])
def test_the_claim_rule_edges(reply, hit):
    """source: property a claim is a clause-initial, first-person, copula or short passive past form in a clean clause"""
    vocab = vocabulary(["plugin_call", "send_file"], ["mpv"])
    assert find_claim(reply, vocab) == hit



def test_dj_room_after_the_switches_holds_no_house_door(tmp_path, monkeypatch):
    """source: live 2026-10-14 assign_seat and job_result rode dj's /chat room palette (the seat_room gate was missing)
    assign_seat and job_result are Mojo's talk only: dj's room, on the REPL
    and on the face after porter → newton → porter → dj, holds neither; Mojo's
    own talk turn with the same roster still does."""
    state = _owner_desk_after_the_switches(tmp_path, monkeypatch, "xai")
    brain = _Brain(("Bullet Proof is on.", None), ("Bullet Proof is on.", None), ("Hi.", None))
    _install_brain(monkeypatch, brain)
    state.agent.run_turn("what's on")
    server, _sent = _face(state, monkeypatch)
    server._run_chat_input("what's on")
    for call in brain.calls:
        names = [s["function"]["name"] for s in call["schemas"]]
        assert "assign_seat" not in names and "job_result" not in names
    from xlii.seat_room import clear_session

    clear_session(state.agent.session)                     # back on Mojo's talk
    state.agent.session.extra_subscriptions = []
    state.agent.run_turn("hi")
    names = [s["function"]["name"] for s in brain.calls[-1]["schemas"]]
    assert "assign_seat" in names and "job_result" in names


def test_mojo_claiming_a_handoff_it_never_made_is_asked_once_more(tmp_path, monkeypatch):
    """source: live owner's face 2026-10-25 (Mojo answered "Done — asked dj to start the radio and play Sample Artist. Ticket `5f1c9d0a`." with no assign_seat call; no such ticket existed and dj never ran)"""
    from xlii import door_tools

    _stock_env(tmp_path, monkeypatch, "dj")
    door_tools.register()
    agent = make_agent(tmp_path / "proj")
    agent.session.conversational = True
    brain = _Brain(("Done — asked dj to start the radio and play Sample Artist. Ticket `5f1c9d0a`.", None),
                   ("I had not posted it — no ticket exists yet.", None))
    _install_brain(monkeypatch, brain)
    _t, _d, stats = agent.run_turn("ask dj to start up the radio and play some sample artist")
    assert "assign_seat" in {s["function"]["name"] for s in brain.calls[0]["schemas"]}
    assert len(brain.calls) == 2 and stats.reasked


def test_mojo_talking_about_seats_is_never_nagged(tmp_path, monkeypatch):
    """source: invariant only a claimed handoff is caught on Mojo's talk — an offer, a plan or a past turn is plain words"""
    from xlii import door_tools

    _stock_env(tmp_path, monkeypatch, "dj")
    door_tools.register()
    for ask, reply in (("ask dj to play some sample artist", "dj is the one for that — want me to post it?"),
                       ("what did dj play yesterday", "Yesterday dj played the Sunday list."),
                       ("how are you", "Good — the house is quiet.")):
        agent = make_agent(tmp_path / "proj")
        agent.session.conversational = True
        brain = _Brain((reply, None))
        _install_brain(monkeypatch, brain)
        _t, _d, stats = agent.run_turn(ask)
        assert len(brain.calls) == 1 and not stats.reasked, ask
