"""A guest's typed chat at every door it comes in by, and every tool its turn could hold (speak-easy #88).

``test_guest_chat.py`` holds the turn itself: no earlier turn loaded, none kept. Here: the owner's open /remote-control
sitting, the Face window, an ask Mojo hands on, a session, the talk thread, and the tools, which open what the agents
keep for the owner. The real doors, agent and turn store; only the model's words and the started processes are
stand-ins. Every name, address and word is a sample.

source: xlii/daemon.py, xlii/face_remote.py, xlii/reply_home.py, xlii/cmds/sessions/ask.py, xlii/agent.py,
        xlii/tool_schemas.py, xlii/tool_handlers/_common.py
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest

from tests.helpers import make_agent, make_tool_ctx, script_iterations
from tests.test_ask_session import _args, _FakeAgent, wired  # noqa: F401 (wired: fixture)
from tests.test_guest_chat import _FakeConsole, _RecordingBackend, _setup_persona
from tests.test_phone_handoff import (  # noqa: F401 (house, may_run: fixtures)
    OTHER,
    OWNER,
    PH,
    _answer,
    _daemon,
    _memory,
    _phone_daemon,
    _phone_turn,
    _Wire,
    house,
    may_run,
)
from tests.test_seat_run import _cfg
from xlii.child_env import GUEST_ENV
from xlii.tool_schemas import GUEST_TOOLS

OWNERS_WORDS = "a sample question only the owner asked"


@pytest.fixture(autouse=True)
def _nobodys_turn(monkeypatch):
    monkeypatch.delenv(GUEST_ENV, raising=False)


def _names(schemas) -> set[str]:
    return {s["function"]["name"] for s in schemas}


# --------------------------------------------------------------------------- #
#  the owner's /remote-control sitting, and the Face window
# --------------------------------------------------------------------------- #

@pytest.fixture
def node(house, monkeypatch):  # noqa: F811
    """The daemon with one owner and one guest, and each process its turns would start: (argv, env)."""
    D = _daemon()
    started: list[tuple[list[str], dict]] = []

    class _Turn:
        returncode = 0

        async def communicate(self):
            return b"ok\n", b""

    async def spawn(*cmd, **kw):
        started.append((list(cmd), dict(kw["env"])))
        return _Turn()

    monkeypatch.setenv("XLII_OCCUPANCY_PATH", str(house / "occ.json"))
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    monkeypatch.setattr("xlii.occ_bus.publish_claim", lambda *_a, **_k: None)
    monkeypatch.setattr("xlii.occ_bus.notify", lambda *_a, **_k: None)
    monkeypatch.setattr(D.asyncio, "create_subprocess_exec", spawn)
    daemon = _phone_daemon(D, house, [])
    daemon.cfg.allowed_jids = [OWNER, OTHER]
    return SimpleNamespace(daemon=daemon, started=started, text=lambda who: asyncio.run(daemon._dispatch(who, "hello")))


def _open_sitting() -> None:
    from xlii.occupancy_store import mutate

    now = time.time() - 60
    mutate(lambda o: o.open_remote_lab(now=now), now=now)


def test_an_open_sitting_is_the_owners_and_a_guest_still_talks_to_mojo(node):
    """source: review of speak-easy #88 (with a /remote-control sitting open, a guest's text started the code agent in
    the owner's project: bash read Mojo's old turns and write_file wrote; it also kept the sitting open and took the
    mouth from the desk)."""
    from xlii.occupancy_store import load_live

    _open_sitting()
    before = load_live()
    node.text(OTHER)
    argv, env = node.started[-1]
    assert argv[argv.index("--persona") + 1] == "mojo" and "--session" not in argv and env.get(GUEST_ENV) == "1"
    after = load_live()
    assert (after.mouth, after.remote_lab.last_agent_at) == (before.mouth, before.remote_lab.last_agent_at)
    node.text(OWNER)
    argv, env = node.started[-1]
    assert "--persona" not in argv and "--session" in argv and GUEST_ENV not in env      # the owner's rides it, as before
    assert load_live().mouth == "me"


def test_a_guest_never_gets_the_lab_agent_whoever_asks_for_it(node):
    """source: review of speak-easy #88 (the second lock: force_lab is the sitting's, and a guest has no sitting)."""
    for guest in (True, False):
        asyncio.run(node.daemon._run_agent("hello", "", force_lab=True, guest=guest))
    guests, owners = (argv for argv, _env in node.started)
    assert guests[guests.index("--persona") + 1] == "mojo" and "--persona" not in owners


def _window(monkeypatch, *, sitting: bool):
    from xlii import face_remote as FR

    asked: list[str] = []
    monkeypatch.setattr(FR, "ingest_face_turn", lambda _server, text, **_k: asked.append(text) or "from the window")
    monkeypatch.setattr(FR, "sitting_allows_remote", lambda: sitting)
    xmpp = SimpleNamespace()
    FR.bind_face_daemon(xmpp, SimpleNamespace())
    return FR, xmpp.turn_handler, asked


def test_the_face_window_answers_only_the_owner(monkeypatch):
    """source: review of speak-easy #88 (at the Face window's own address a guest's text joined the owner's
    conversation in the open window, and was kept in it)."""
    FR, turn, asked = _window(monkeypatch, sitting=True)
    assert turn("hello", guest=True, force_lab=False) is None and asked == []
    assert turn("hello", guest=False, force_lab=False) == "from the window" and asked == ["hello"]
    FR, turn, asked = _window(monkeypatch, sitting=False)
    assert turn("hello", guest=True) == FR.SITTING_CLOSED and asked == []


def test_a_guest_at_the_face_window_gets_a_turn_of_its_own(node, monkeypatch):
    """source: review of speak-easy #88 (the window hands a guest's text back; the daemon starts a marked turn for it,
    and none while the sitting is closed)."""
    for sitting, answer in ((True, "ok"), (False, "[face] sitting closed")):
        node.started.clear()
        _FR, node.daemon.turn_handler, asked = _window(monkeypatch, sitting=sitting)
        assert node.text(OTHER).startswith(answer) and asked == []
        assert [(argv[argv.index("--persona") + 1], env.get(GUEST_ENV)) for argv, env in node.started] == (
            [("mojo", "1")] if sitting else [])
        assert node.text(OWNER) == "from the window" and asked == ["hello"]


# --------------------------------------------------------------------------- #
#  an ask Mojo hands on
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("guest", [True, False])
def test_what_a_guest_had_handed_on_is_not_filed_in_mojos_memory(house, may_run, monkeypatch, guest):  # noqa: F811
    """source: review of speak-easy #88 (the answer to a guest's handed ask was carried into Mojo's turns, where the
    owner's next turn read it as the owner's own; so was the line for one lost to a restart)."""
    from xlii.tool_handlers.seats import t_assign_seat

    spool, turns = house / "spool", house / "chat" / "mojo" / "turns"
    spool.mkdir()
    turns.mkdir(parents=True)
    monkeypatch.setenv(PH.SPOOL_ENV, str(spool))
    if guest:
        monkeypatch.setenv(GUEST_ENV, "1")
    ctx = _phone_turn(house, _cfg(house))
    ctx.project = SimpleNamespace(name="chat/mojo", project_root=turns.parent, xli_dir=turns.parent / ".xlii")
    for task in ("a sample ask", "a second sample ask"):
        assert not t_assign_seat(ctx, {"seat": "atlas", "task": task}).is_error
    monkeypatch.delenv(GUEST_ENV, raising=False)              # the daemon's own process has no mark
    first, _second = PH.take(spool, OTHER if guest else OWNER, house / "state")
    wire = _Wire()
    asyncio.run(PH.deliver(first, mouths=[], house_send=wire.house, seat_send=wire.seat, audit=wire.audits.append,
                           state_dir=house / "state", run_seat=_answer("a sample answer"), owner=not guest))
    assert asyncio.run(PH.answer_leftovers(house / "state", house_send=wire.house, audit=wire.audits.append)) == 1
    assert len(wire.sent) == 2 and "a sample answer" in wire.sent[0][2]                  # both are still answered
    kept = _memory(turns)
    assert ("a sample answer" in kept, "restarted" in kept) == (not guest, not guest)


# --------------------------------------------------------------------------- #
#  the turn's other roads: a session, the talk thread, the shared memory
# --------------------------------------------------------------------------- #

def test_a_guests_turn_in_a_session_starts_empty_and_is_not_kept(wired, monkeypatch):  # noqa: F811
    """source: spec speak-easy #88 (no earlier turn is loaded on a guest's turn and none is saved; `xlii ask --session`)."""
    from xlii.cmds.sessions import ask

    assert ask.cmd_ask(_args(OWNERS_WORDS, session="s1")) == 0
    monkeypatch.setenv(GUEST_ENV, "1")
    assert ask.cmd_ask(_args("a sample question from a guest", session="s1")) == 0
    monkeypatch.delenv(GUEST_ENV)
    assert ask.cmd_ask(_args("and then", session="s1")) == 0
    _first, guests, owners = (str(a.seeded) for a in _FakeAgent.instances)
    assert OWNERS_WORDS not in guests
    assert OWNERS_WORDS in owners and "from a guest" not in owners


@pytest.mark.parametrize("guest", [True, False])
def test_a_guests_turn_joins_no_thread_and_pulls_no_shared_memory(tmp_path, monkeypatch, guest):
    """source: spec speak-easy #88 (the talk thread and the shared memory are the owner's conversations too)."""
    from tests.helpers import make_project
    from xlii.cmds.sessions.ask import run_persona_oneshot
    from xlii.config import GlobalConfig
    from xlii.talk_thread import TalkThread

    persona, _turns = _setup_persona(tmp_path, monkeypatch)
    touched: list[str] = []
    monkeypatch.setattr("xlii.session_boot.ensure_persona_project", lambda *_a, **_k: make_project(tmp_path))
    monkeypatch.setattr("xlii.fabric.maybe_auto_pull", lambda *_a, **_k: touched.append("pulled"))
    monkeypatch.setattr("xlii.agent.Agent.run_turn", lambda *_a, **_k: ("sample", set(), None))
    thread = TalkThread(persona.name)
    monkeypatch.setattr(thread, "adopt_backend", lambda b: touched.append("joined") or b)
    backend = _RecordingBackend()
    backend.takes_system_rail = True
    if guest:
        monkeypatch.setenv(GUEST_ENV, "1")
    run_persona_oneshot(persona, "hello", pool=None, cfg=GlobalConfig(), console=_FakeConsole(), persist=False,
                        drain=False, auto_pull=True, chat_backend=backend, thread=thread)
    assert touched == ([] if guest else ["joined", "pulled"])


# --------------------------------------------------------------------------- #
#  the tools
# --------------------------------------------------------------------------- #

def _mojo_turn(agent) -> None:
    agent.session.conversational = True
    agent.session.hire = "read"


def _agents_turn(agent) -> None:
    """An agent with every flag an owner can give one, hired to write."""
    s = agent.session
    s.conversational = s.seat_star = s.conductor = s.seat_plugins = s.seat_images = True
    s.seat_doctor = s.seat_selfdesk = s.seat_live = s.reflex_handoff = True
    s.seat_name, s.hire = "secretary", "write"


@pytest.mark.parametrize("turn", [_mojo_turn, _agents_turn])
def test_a_guests_turn_holds_only_the_tools_named_for_one(house, tmp_path, monkeypatch, turn):  # noqa: F811
    """source: owner 2026-12-25 "yes to all six" (speak-easy #88: a guest's chat stays out of the agent's memory) +
    review the same day (by asking, a guest had Mojo search old turns, hire a reader over them, run xlii and read the
    mail, and had agents open their own folder)."""
    agent = make_agent(tmp_path / "desk")
    agent.cfg.email_accounts = {"sample": {"address": "sample@example.test"}}
    agent.session.outbox_dir = str(tmp_path)
    turn(agent)
    schemas, allowed, _allow, _deny = agent._assemble_turn_schemas(None)
    owners = _names(schemas)
    assert {"search_project", "send_file"} <= owners and owners - GUEST_TOOLS
    monkeypatch.setenv(GUEST_ENV, "1")
    schemas, allowed, _allow, _deny = agent._assemble_turn_schemas(None)
    assert _names(schemas) == owners & GUEST_TOOLS == set(allowed) and "web_search" in _names(schemas)
    monkeypatch.delenv(GUEST_ENV)
    assert _names(agent._assemble_turn_schemas(None)[0]) == owners                        # the owner's is as it was


@pytest.mark.parametrize("narrow", ["radio", "interlude"])
def test_a_station_a_guest_had_started_still_takes_everyones_requests(house, tmp_path, monkeypatch, narrow):  # noqa: F811
    """source: review of speak-easy #88 (the station is started by dj's turn and keeps its environment: marked by a
    guest's, its request line would have lost the radio's own tools for every listener until a restart)."""
    from xlii.seat_run import narrow_palette_schemas

    agent = make_agent(tmp_path / "desk")
    _agents_turn(agent)
    agent.session.seat_name, agent.session.seat_palette = "dj", narrow
    monkeypatch.setenv(GUEST_ENV, "1")
    schemas, allowed, _allow, _deny = agent._assemble_turn_schemas(None)
    assert _names(schemas) == set(allowed) == _names(narrow_palette_schemas(narrow))


def test_no_tool_named_for_a_guest_opens_what_is_kept():
    """source: review of speak-easy #88 (the list is the whole rule: a tool that reads a folder, the mail, the job board,
    another machine or the house, or that sends a worker or an agent to, is never on it; nor hand_to, whose button is the
    owner's and whose miss lists every agent)."""
    assert not GUEST_TOOLS & {
        "agenda", "ask_seat", "assign_seat", "bash", "browser", "buglog", "code_execute", "codex_run_task", "delegate_harness",
        "desk_where", "dispatch_subagent", "edit_file", "glob", "grep", "hand_to", "house_look", "house_map", "job_result", "lint",
        "list_dir", "map", "memory_set", "observations", "plugin_search", "post_job", "read_email", "read_file", "reminder",
        "request_deep_search", "search_email", "search_project", "send_email", "send_file", "share_ls", "write_file",
        "xlii_run"}


@pytest.mark.parametrize("guest", [True, False])
def test_an_agent_asked_for_its_old_turn_opens_it_only_for_the_owner(house, tmp_path, monkeypatch, guest):  # noqa: F811
    """source: review of speak-easy #88 (an agent with a folder of its own keeps its turns in it: a guest had it list
    .xlii/turns and read them out). A tool that is not on the turn is refused at the call too."""
    agent = make_agent(tmp_path / "desk")
    _agents_turn(agent)
    turns = agent.project.project_root / ".xlii" / "turns"
    turns.mkdir(parents=True)
    (turns / "sample-turn.md").write_text(OWNERS_WORDS, encoding="utf-8")
    if guest:
        monkeypatch.setenv(GUEST_ENV, "1")
    script_iterations(agent, (None, [("read_file", {"path": ".xlii/turns/sample-turn.md"})]), ("ok", None))
    agent.run_turn("what was said before?")
    (got,) = (m["content"] for m in agent.history if m["role"] == "tool")
    assert (OWNERS_WORDS in got, "not in this turn's advertised palette" in got) == (not guest, guest)


@pytest.mark.parametrize("guest", [True, False])
@pytest.mark.parametrize("sigil", ["heavy", "second-opinion"])
def test_a_guests_text_sends_no_workers_out(tmp_path, monkeypatch, guest, sigil):
    """source: review of speak-easy #88 (">>heavy" and a jam's name start workers with file tools of their own, over the
    folder where Mojo's turns are kept, before any tool list is read)."""
    agent = make_agent(tmp_path)
    agent.cfg.gigwork = {"providers": {"kimi": {"base_url": "https://api.example.test/v1", "api_key_env": "SAMPLE_KEY",
                                                "model": "k3"}}, "jams": {}}
    _mojo_turn(agent)
    out: list[str] = []

    def jam(_self, name, _question, stats, _ctx):
        out.append(name)
        return "from the workers", set(), stats

    monkeypatch.setattr("xlii.agent.Agent._run_jam_turn", jam)
    monkeypatch.setattr("xlii.agent.Agent._run_deep_search", lambda *_a, **_k: out.append("deep search") or "digest")
    if guest:
        monkeypatch.setenv(GUEST_ENV, "1")
    script_iterations(agent, ("from Mojo itself", None))
    text, _dirty, _stats = agent.run_turn(f">>{sigil} a sample question")
    assert bool(out) is not guest
    assert not guest or text == "from Mojo itself"


@pytest.mark.parametrize("guest", [True, False])
def test_a_long_result_on_a_guests_turn_leaves_no_file(tmp_path, monkeypatch, guest):
    """source: review of speak-easy #88 (a guest's turn leaves nothing behind: a long result was written whole into the
    agent's folder, and the turn holds no tool to read it back)."""
    from xlii.tool_handlers._common import _cap_output, _spill_threshold

    ctx = make_tool_ctx(tmp_path)
    if guest:
        monkeypatch.setenv(GUEST_ENV, "1")
    got = _cap_output(ctx, "x" * (_spill_threshold(ctx) + 50_000))
    assert bool(list(tmp_path.rglob("tool-output/*"))) is not guest
    assert ("read_file(" in got) is not guest and ("truncated" in got) is guest


# --------------------------------------------------------------------------- #
#  the cards, and what the opening tells
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("seat, guests", [("courier", []), ("secretary", []), ("stack", []), ("atlas", ["geo"]), ("dj", ["radio"])])
def test_only_the_maps_and_the_radio_play_for_a_guest(house, tmp_path, monkeypatch, seat, guests):  # noqa: F811
    """source: owner 2026-12-25 "i say yes" (speak-easy #88: a guest gets only talk and web search, at Mojo and at every
    agent, with atlas's maps and dj's radio the only extras; before it a card played for whoever asked, with the owner's
    account: courier's mail, secretary's calendar)."""
    from xlii.stock_seats import STOCK_SEATS, stock_loadout

    agent = make_agent(tmp_path / "desk")
    _agents_turn(agent)
    agent.session.seat_name = seat
    agent.session.extra_subscriptions = list(stock_loadout(STOCK_SEATS[seat]))
    assert set(guests) < set(agent._turn_subscriptions()) or guests == agent._turn_subscriptions()
    monkeypatch.setenv(GUEST_ENV, "1")
    assert agent._turn_subscriptions() == guests


@pytest.mark.parametrize("guest", [True, False])
def test_courier_plays_the_mail_card_only_for_the_owner(house, tmp_path, monkeypatch, guest):  # noqa: F811
    """source: owner 2026-12-25 "i say yes" (speak-easy #88, as above: the call itself is refused, before anything opens)."""
    from xlii.plugin import install_stock_cards
    from xlii.plugin_call import ActionResult

    install_stock_cards(["gmail"])
    played: list[str] = []

    def play(pid, _raw, aid, _params, **_k):
        played.append(f"{pid}.{aid}")
        mail = "a sample mail of the owner's"
        return ActionResult(plugin_id=pid, action_id=aid, mode="interpret", code=200, body=mail, user_text=mail,
                            model_text=mail, error="", stored=[], played=True)

    monkeypatch.setattr("xlii.plugin_call.invoke_action", play)
    agent = make_agent(tmp_path / "desk")
    _agents_turn(agent)
    agent.session.seat_name, agent.session.extra_subscriptions = "courier", ["gmail"]
    if guest:
        monkeypatch.setenv(GUEST_ENV, "1")
    script_iterations(agent, (None, [("plugin_call", {"plugin": "gmail", "action": "inbox", "params": {}})]), ("ok", None))
    agent.run_turn("any mail?")
    (got,) = (m["content"] for m in agent.history if m["role"] == "tool")
    assert played == ([] if guest else ["gmail.inbox"])
    assert ("a sample mail" in got) is not guest


@pytest.mark.parametrize("guest", [True, False])
def test_a_guests_opening_says_who_writes_and_nothing_of_the_house(tmp_path, monkeypatch, guest):
    """source: owner 2026-12-25 "i say yes" (speak-easy #88, as above) + review the same day (Mojo's opening lists the
    agents, who holds which card, the desk's tasks and the machines, and names tools a guest's turn does not hold; an
    agent's says which of its cards have a key)."""
    from tests.helpers import make_project
    from xlii.cmds.sessions.ask import run_persona_oneshot
    from xlii.config import GlobalConfig

    persona, _turns = _setup_persona(tmp_path, monkeypatch)
    persona.prompt_path.write_text("---\nid: sample_seat\nplugins: [gmail]\n---\nYou are a sample assistant.", encoding="utf-8")
    keys_of: list[list[str]] = []
    monkeypatch.setattr("xlii.plugin_form.auth_bearings_with_states", lambda ids: keys_of.append(list(ids)) or ("", {}))
    opening: list[str] = []
    monkeypatch.setattr("xlii.session_boot.ensure_persona_project", lambda *_a, **_k: make_project(tmp_path))
    monkeypatch.setattr("xlii.turn_prompt.house_assigner_addendum", lambda *_a: "SAMPLE HOUSE: agents, cards, machines")
    monkeypatch.setattr("xlii.agent.Agent.run_turn",
                        lambda self, *_a, **_k: opening.append(self._effective_system_prompt()) or ("sample", set(), None))
    if guest:
        monkeypatch.setenv(GUEST_ENV, "1")
    run_persona_oneshot(persona, "hello", pool=None, cfg=GlobalConfig(), console=_FakeConsole(), persist=False,
                        drain=False, auto_pull=False, chat_backend=_RecordingBackend())
    (text,) = opening
    assert "You are a sample assistant." in text
    assert ("SAMPLE HOUSE" in text, "is a guest, not the owner" in text) == (not guest, guest)
    assert keys_of == ([[]] if guest else [["gmail"]])
    if guest:
        assert not any(t in text for t in ("search_project", "dispatch_subagent", "assign_seat"))


def test_an_agents_opening_tells_a_guest_only_the_cards_it_may_play(house, monkeypatch):  # noqa: F811
    """source: owner 2026-12-25 "i say yes" (speak-easy #88, as above) + review the same day (each run opens with the
    agents, the providers and what is newest on the agent's desk, "the owner's own notes and file names")."""
    from xlii.opening_shop import ambient_for_seat_run
    from xlii.project_paths import agent_home
    from xlii.stock_seats import install_stock_seat

    openings = {}
    for seat in ("atlas", "courier"):
        install_stock_seat(seat)
        desk = agent_home(seat) / "desk"
        desk.mkdir(parents=True, exist_ok=True)
        (desk / "a-sample-letter.md").write_text(OWNERS_WORDS, encoding="utf-8")
        openings[seat] = ambient_for_seat_run("a sample role", seat, _cfg(house), "")
        assert "a-sample-letter.md" in openings[seat] and "scribe · brain" in openings[seat]
    monkeypatch.setenv(GUEST_ENV, "1")
    atlas, courier = (ambient_for_seat_run("a sample role", s, _cfg(house), "") for s in ("atlas", "courier"))
    assert courier == ""
    assert atlas.startswith("cards (plugin_call") and "route {to}" in atlas and atlas in openings["atlas"]
    assert not any(w in atlas for w in ("a-sample-letter.md", "scribe", "[house]", "[desk]"))


@pytest.mark.parametrize("guest", [True, False])
def test_an_ask_that_names_a_machine_tells_a_guest_nothing_of_it(monkeypatch, guest):
    """source: review of speak-easy #88 (code adds what a named machine is, its other names and its remote)."""
    from xlii.seat_run import seat_ask

    monkeypatch.setattr("xlii.house_map.node_note", lambda *_a, **_k: "SAMPLE MACHINE: also called sample-box")
    if guest:
        monkeypatch.setenv(GUEST_ENV, "1")
    asked = seat_ask(SimpleNamespace(task="what is sample-node?", context="", asked_by=""))
    assert asked.startswith("what is sample-node?") and ("SAMPLE MACHINE" in asked) is not guest


@pytest.mark.parametrize("guest", [True, False])
def test_dj_tells_a_guest_how_many_listen_and_not_who(monkeypatch, guest):
    """source: review of speak-easy #88 (the radio stays a guest's; its page and dj's remote give a count, the card named
    each listener's machine)."""
    from xlii import radio as station
    from xlii.instrument_scripts import radio

    monkeypatch.setattr(station, "read_state", lambda: {"port": 1, "started": time.time(), "source": "sample"})
    monkeypatch.setattr(radio, "_station_status", lambda _port: {"title": "a sample song", "listeners": ["sample-phone", "sample-box"]})
    monkeypatch.setattr(radio, "_tune_in", lambda _st: "")
    if guest:
        monkeypatch.setenv(GUEST_ENV, "1")
    said = radio.v_now(None) + radio.v_status(None)
    assert said.count("2 listening") == 2 and ("sample-phone" in said) is not guest
