"""Face talk turns made cache-shaped (talk_thread.py, 2026-10-10).

The owner's ledger, 2026-10-10 23:16–23:21, home ``claude-opus-4-8``, face
talk turns to Mojo with P2b-1 merged: ``cached`` stayed at 6,205 (rail +
tools) on every talk turn while each turn wrote 8–10k tokens at 1.25× that
nothing read. A face talk turn was a fresh persona one-shot whose ambient
(recall, bearings, the desk note) was fused into one user message that
changed every turn, so there was no stable history to cache.

Now each talk seat keeps a thread for the sitting on a backend that takes the
rail: seeded once from its persisted turns, append-only, the ambient as named
tail sections, the human message only what the owner typed. Other backends
send today's bytes; memory is persisted exactly as before."""

from __future__ import annotations

import json
import os
from types import SimpleNamespace

import pytest

from tests.helpers import FakeConsole, make_project
from tests.test_anthropic_mid_system import _MARK, _assert_placement, _message_marks, _unmarked
from tests.test_anthropic_rail import _anthropic, _key
from tests.test_anthropic_stream import _Wire, _text_reply, _thinking_tool_reply
from tests.test_seat_turns import face  # noqa: F401 — the shared face fixture
from xlii.talk_thread import TalkThread
from xlii.transcript import load_recent_turns, write_turn
from xlii.turn_prompt import TAIL_HEAD, TurnAmbient

_PERSONA_PROMPT = "I AM NOVA. The persona prompt, frozen for the sitting."


# --------------------------------------------------------------------------- #
#  A persona one-shot on a real Agent, its brain on a MockTransport
# --------------------------------------------------------------------------- #

def _cfg(tmp_path, model="claude-opus-4-8"):
    from xlii import config as C

    os.environ["XLII_CONFIG_DIR"] = str(tmp_path / "cfg")
    cfg = C.GlobalConfig()
    cfg.gigwork = {"providers": {"claude": {
        "kind": "anthropic_native", "base_url": "https://api.anthropic.com/v1",
        "api_key_env": "ANTHROPIC_TALK_TEST_KEY", "model": model}}}
    cfg.home = {"provider": "claude"}
    return cfg


def _persona(tmp_path, name="nova", turns=()):
    turns_dir = tmp_path / "personas" / name / "turns"
    turns_dir.mkdir(parents=True)
    for user, reply in turns:
        write_turn(turns_dir, user, reply)
    return SimpleNamespace(name=name, turns_dir=turns_dir, exists=lambda: True,
                           system_prompt=lambda: _PERSONA_PROMPT, loadout=lambda: {})


@pytest.fixture
def talk(tmp_path, monkeypatch):
    """``talk(persona, prompt, ambient, backend, thread=…)`` runs one face-style
    talk turn through ``run_persona_oneshot`` on a real Agent."""
    from xlii import brain_ledger as BL
    from xlii.cmds.sessions import ask as ask_mod

    monkeypatch.setenv("ANTHROPIC_TALK_TEST_KEY", _key())
    monkeypatch.setattr(BL, "ledger_dir", lambda: tmp_path / "ledger")
    monkeypatch.setattr("xlii.session_boot.try_xai_clients", lambda cfg: None)
    project = make_project(tmp_path / "persona-project")
    (project.xli_dir).mkdir(parents=True)
    monkeypatch.setattr("xlii.session_boot.ensure_persona_project",
                        lambda persona, pool, **kw: project)
    cfg = _cfg(tmp_path)
    agents: list = []

    def run(persona, prompt, ambient, backend, *, thread=None, cancelled=None, persist=True):
        return ask_mod.run_persona_oneshot(
            persona, prompt, pool=None, cfg=cfg, console=FakeConsole(),
            ambient_context=ambient, persist=persist, drain=False, auto_pull=False,
            hire="none", chat_backend=backend, thread=thread, cancelled=cancelled,
            on_agent=agents.append)

    run.agents = agents
    run.cfg = cfg
    return run


def _ambient(n: int) -> str:
    """Mojo's ambient for turn ``n``: bearings with a clock, recall for this
    question, and a desk note — all three change every turn."""
    return (TurnAmbient()
            .add("bearings", f"[bearings]\nnow: 2026-10-10T23:1{n}:00Z\n[/bearings]\n")
            .add("recall", f"## journal recall for question {n}\n- entry {n}", glue="")
            .add("desk note", f"[desk] since last: {n} filings")
            .fused())


def _bodies(wire):
    return [wire.body(i) for i in range(len(wire.requests))]


def _user_texts(body) -> list[str]:
    out = []
    for m in body["messages"]:
        if m["role"] != "user":
            continue
        for b in m["content"]:
            if b.get("type") == "text":
                out.append(b["text"])
    return out


# --------------------------------------------------------------------------- #
#  The gate: three talk turns, a changing ambient, a stable cached history
# --------------------------------------------------------------------------- #

def test_three_talk_turns_on_a_mid_system_model_keep_one_append_only_history(tmp_path, talk):
    """source: live 2026-10-10 owner ledger: face talk turns cached 6,205 every turn, ~8-10k cache writes never read
    The rail is the whole system and never moves; turns 1–2 are a byte-
    identical prefix of turn 3; the human messages carry only what the owner
    typed; the ambient arrives as named tail sections after the human turn;
    the one message mark sits at the end of the history before the tail."""
    persona = _persona(tmp_path, turns=[("earlier ask", "earlier answer")])
    wire = _Wire(_text_reply("one"), _text_reply("two"), _text_reply("three"))
    backend = _anthropic(wire, model="claude-opus-4-8")
    thread = TalkThread("nova")
    asks = ("hello there", "what changed?", "and now?")
    for n, ask in enumerate(asks, 1):
        talk(persona, ask, _ambient(n), backend, thread=thread)

    one, two, three = _bodies(wire)
    assert one["system"] == two["system"] == three["system"]
    assert len(three["system"]) == 1 and three["system"][0]["cache_control"] == _MARK
    assert three["system"][0]["text"].startswith(_PERSONA_PROMPT)
    assert json.dumps(_unmarked(three["messages"][:len(two["messages"])])) == json.dumps(
        _unmarked(two["messages"]))
    assert json.dumps(_unmarked(two["messages"][:len(one["messages"])])) == json.dumps(
        _unmarked(one["messages"]))
    # only what the owner typed (the seeded turn is the persisted one)
    assert _user_texts(three) == ["earlier ask", *asks]
    for n, body in enumerate((one, two, three), 1):
        tail = body["messages"][-1]
        assert tail["role"] == "system" and tail["content"].startswith(TAIL_HEAD)
        assert f"[section: bearings]\n[bearings]\nnow: 2026-10-10T23:1{n}:00Z" in tail["content"]
        assert f"[section: recall]\n## journal recall for question {n}" in tail["content"]
        assert f"[section: desk note]\n[desk] since last: {n} filings" in tail["content"]
        assert _message_marks(body) == [(len(body["messages"]) - 2, 0)]
        assert body["messages"][-2]["content"][-1]["text"] == asks[n - 1]
        _assert_placement(body)
    assert thread.seeds == 1


def test_without_the_mid_system_bit_the_thread_keeps_p1s_layout(tmp_path, talk):
    """source: live 2026-10-10 owner ledger: face talk turns cached 6,205 every turn, ~8-10k cache writes never read
    On a model without the mid-conversation channel the ambient rides as the
    unmarked second system block (P1's layout); the history is still
    append-only and its human message keeps the 5m mark (review 2026-10-10:
    that mark is what a tool round reads)."""
    persona = _persona(tmp_path)
    wire = _Wire(*(_text_reply(t) for t in ("one", "two", "three", "four")))
    backend = _anthropic(wire, model="claude-sonnet-5")
    thread = TalkThread("nova")
    asks = ("hello", "again", "still here", "last")
    ambients = (_ambient(1), _ambient(2), "steady desk line", "steady desk line")
    for ask, amb in zip(asks, ambients):
        talk(persona, ask, amb, backend, thread=thread)

    bodies = _bodies(wire)
    rail = bodies[0]["system"][0]
    for n, body in enumerate(bodies):
        assert body["system"][0] == rail and rail["cache_control"] == _MARK
        assert "cache_control" not in body["system"][1]
        assert all(m["role"] != "system" for m in body["messages"])
        assert _user_texts(body) == list(asks[:n + 1])
    assert "now: 2026-10-10T23:12:00Z" in bodies[1]["system"][1]["text"]
    assert "[section" not in bodies[1]["system"][1]["text"]
    assert bodies[2]["system"][1]["text"].endswith("steady desk line")
    for prev, nxt in zip(bodies, bodies[1:]):
        assert json.dumps(_unmarked(nxt["messages"][:len(prev["messages"])])) == json.dumps(
            _unmarked(prev["messages"]))
    assert [_message_marks(b) for b in bodies] == [[(0, 0)], [(2, 0)], [(4, 0)], [(6, 0)]]


# --------------------------------------------------------------------------- #
#  xAI and compat: today's bytes, thread or not
# --------------------------------------------------------------------------- #

class _Recorder:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def create(self, **kwargs):
        import copy

        from tests.test_anthropic_rail import _openai_stream

        self.calls.append(copy.deepcopy(kwargs))
        return _openai_stream("ok")


def _compat_backend(rec):
    from xlii.chat_backend import OpenAICompatBackend

    backend = OpenAICompatBackend(label="kimi", model="kimi-k2", api_key="x" * 8,
                                  base_url="https://api.moonshot.cn/v1")
    backend._chat = SimpleNamespace(chat=SimpleNamespace(
        completions=SimpleNamespace(create=rec.create)))
    return backend


@pytest.mark.parametrize("home", ["xai", "compat"])
def test_an_xai_or_compat_talk_turn_sends_todays_bytes_with_or_without_a_thread(
        tmp_path, talk, monkeypatch, home):
    """source: invariant a talk thread changes the request only on a backend that takes the rail; xAI and compat send the fused ambient + "---" + prompt over a fresh seed, as before"""
    from xlii import config as C
    from xlii.cmds.sessions import ask as ask_mod

    if home == "xai":
        xai_cfg = C.GlobalConfig()
        assert not xai_cfg.home          # the default home is xAI
        monkeypatch.setattr(talk, "cfg", xai_cfg)

    def two_turns(base, thread):
        rec = _Recorder()
        persona = _persona(base, turns=[("earlier ask", "earlier answer")])
        for n, ask in enumerate(("hello", "and again"), 1):
            if home == "xai":
                ask_mod.run_persona_oneshot(
                    persona, ask, pool=None, cfg=talk.cfg, console=FakeConsole(),
                    ambient_context=_ambient(n), drain=False, auto_pull=False, hire="none",
                    xai_clients=SimpleNamespace(chat=SimpleNamespace(chat=SimpleNamespace(
                        completions=SimpleNamespace(create=rec.create)))),
                    thread=thread)
            else:
                talk(persona, ask, _ambient(n), _compat_backend(rec), thread=thread)
        return [{k: v for k, v in kw.items() if k != "tools"} for kw in rec.calls]

    thread = TalkThread("nova")
    with_thread = two_turns(tmp_path / "a", thread)
    without = two_turns(tmp_path / "b", None)
    assert json.dumps(with_thread) == json.dumps(without)
    assert not thread.seeded and thread.messages == []
    one, two = (c["messages"] for c in with_thread)
    fused = [f"{_ambient(n)}\n\n---\n\n{ask}" for n, ask in ((1, "hello"), (2, "and again"))]
    assert one[1:] == [{"role": "user", "content": "earlier ask"},
                       {"role": "assistant", "content": "earlier answer"},
                       {"role": "user", "content": fused[0]}]
    # turn two is a fresh seed from the store again: the raw prompt was persisted
    assert two[1:] == [{"role": "user", "content": "earlier ask"},
                       {"role": "assistant", "content": "earlier answer"},
                       {"role": "user", "content": "hello"},
                       {"role": "assistant", "content": "ok"},
                       {"role": "user", "content": fused[1]}]
    assert one[0] == two[0] and one[0]["role"] == "system"
    assert "[section" not in one[0]["content"] and "now: 2026" not in one[0]["content"]
    assert all("system_rail" not in c and "system_tails" not in c for c in with_thread)


# --------------------------------------------------------------------------- #
#  Seeded once; turns written elsewhere fold in; one rewrite when needed
# --------------------------------------------------------------------------- #

def test_the_seed_happens_once_and_a_fourth_turn_does_not_rewindow(tmp_path, talk, monkeypatch):
    """source: live 2026-10-10 owner ledger: face talk turns cached 6,205 every turn, ~8-10k cache writes never read
    A window rebuilt per turn slides its front and caches nothing. With a
    two-turn window, turn 4 still opens on the turns the thread was seeded
    with, though the store's newest two are now this sitting's own."""
    monkeypatch.setattr("xlii.turn_store.CHAT_RECENT_TURNS", 2)
    persona = _persona(tmp_path, turns=[("old one", "reply one"), ("old two", "reply two"),
                                        ("old three", "reply three")])
    wire = _Wire(*(_text_reply(f"r{n}") for n in range(1, 5)))
    backend = _anthropic(wire, model="claude-opus-5")
    thread = TalkThread("nova")
    for n in range(1, 5):
        talk(persona, f"ask {n}", _ambient(n), backend, thread=thread)

    two, four = wire.body(1)["messages"], wire.body(3)["messages"]
    assert _user_texts(wire.body(0)) == ["old two", "old three", "ask 1"]
    assert json.dumps(_unmarked(four[:len(two)])) == json.dumps(_unmarked(two))
    assert _user_texts(wire.body(3)) == ["old two", "old three", "ask 1", "ask 2", "ask 3", "ask 4"]
    stored = [t.user for t in load_recent_turns(persona.turns_dir, 0)]
    assert stored[-3:-1] == ["ask 2", "ask 3"]   # the window a re-seed at turn 4 opens on
    assert thread.seeds == 1


def test_a_turn_written_elsewhere_folds_in_at_the_end_and_the_prefix_holds(tmp_path, talk):
    """source: invariant a turn persisted outside the thread (a CC report Mojo reads, a watch update, the phone) reaches the next talk turn as the seeded history did, appended so the cached prefix holds"""
    persona = _persona(tmp_path)
    wire = _Wire(_text_reply("one"), _text_reply("two"))
    backend = _anthropic(wire, model="claude-opus-4-8")
    thread = TalkThread("nova")
    talk(persona, "hello", _ambient(1), backend, thread=thread)
    write_turn(persona.turns_dir, "check the logs", "(I handed this to @sarah. Their report:)\n\nall clear")
    talk(persona, "what did sarah say?", _ambient(2), backend, thread=thread)

    one, two = wire.body(0)["messages"], wire.body(1)["messages"]
    assert json.dumps(_unmarked(two[:len(one)])) == json.dumps(_unmarked(one))
    assert _user_texts(wire.body(1)) == ["hello", "check the logs", "what did sarah say?"]
    assert two[len(one) + 2]["content"][0]["text"].endswith("all clear")
    assert thread.seeds == 1


def test_a_cleared_store_or_an_outgrown_thread_reseeds_once_then_appends(tmp_path):
    """source: invariant /forget or /reset empties what the thread holds, so it re-seeds; past its budget it is rewritten once from the store, then append-only again"""
    from xlii import talk_thread as TT

    turns_dir = tmp_path / "turns"
    write_turn(turns_dir, "a", "b")
    thread = TalkThread("nova")
    seed = [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}]
    assert thread.prepare(seed, turns_dir) == seed and thread.seeds == 1
    thread.keep([{"role": "system"}, *seed, {"role": "user", "content": "c"},
                 {"role": "assistant", "content": "d"}])
    before = TT.turn_names(turns_dir)
    write_turn(turns_dir, "c", "d")
    thread.note_written(turns_dir, before)
    assert len(thread.prepare(seed, turns_dir)) == 4 and thread.seeds == 1   # its own turn: not again

    for f in turns_dir.glob("*.md"):                                           # /forget
        f.unlink()
    assert thread.prepare([], turns_dir) == [] and thread.seeds == 2

    big = [{"role": "user", "content": "x" * (4 * TT.THREAD_BUDGET_TOKENS + 8)},
           {"role": "assistant", "content": "y"}]
    thread.keep([{"role": "system"}, *big])
    assert thread.prepare(seed, turns_dir) == seed and thread.seeds == 3      # the one rewrite
    thread.keep([{"role": "system"}, *seed, {"role": "user", "content": "e"}])
    assert len(thread.prepare(seed, turns_dir)) == 3 and thread.seeds == 3   # append-only again


# --------------------------------------------------------------------------- #
#  Seats, stop, the no-mark rule, memory
# --------------------------------------------------------------------------- #

def test_two_seats_keep_separate_threads_across_a_switch_and_back(tmp_path, talk):
    """source: owner 2026-10-10 "to not be able to switch agents while one works is bad"
    Each seat's thread is its own: mojo, sarah, mojo, sarah on one brain —
    each seat's second turn opens on its first, byte for byte, and never
    carries the other seat's words."""
    mojo, sarah = _persona(tmp_path, name="mojo-like"), _persona(tmp_path, name="sarah")
    wire = _Wire(*(_text_reply(t) for t in ("m1", "s1", "m2", "s2")))
    backend = _anthropic(wire, model="claude-opus-4-8")
    threads = {"mojo-like": TalkThread("mojo-like"), "sarah": TalkThread("sarah")}
    for persona, ask in ((mojo, "hi mojo"), (sarah, "hi sarah"), (mojo, "back to mojo"),
                         (sarah, "back to sarah")):
        talk(persona, ask, _ambient(len(wire.requests) + 1), backend, thread=threads[persona.name])

    m1, s1, m2, s2 = (wire.body(i)["messages"] for i in range(4))
    assert json.dumps(_unmarked(m2[:len(m1)])) == json.dumps(_unmarked(m1))
    assert json.dumps(_unmarked(s2[:len(s1)])) == json.dumps(_unmarked(s1))
    assert _user_texts(wire.body(2)) == ["hi mojo", "back to mojo"]
    assert _user_texts(wire.body(3)) == ["hi sarah", "back to sarah"]


def test_the_face_hands_each_seat_its_own_thread_and_keeps_it_across_chat(face):  # noqa: F811
    """source: owner 2026-10-10 "to not be able to switch agents while one works is bad"
    The face keeps one thread per talk seat for the sitting: the same object
    for a seat after a /chat round trip, another for another seat."""
    seats, got = face.seats, []
    for line, seat in (("hello", "mojo"), ("/chat sarah", None), ("hello sarah", "sarah"),
                       ("/chat", None), ("hello again", "mojo"), ("/chat sarah", None),
                       ("and you", "sarah")):
        face.run(line)
        if seat:
            face.wait_landed(seat)
            got.append(seats.calls[seat]["thread"])
    mojo1, sarah1, mojo2, sarah2 = got
    assert mojo1 is mojo2 and sarah1 is sarah2 and mojo1 is not sarah1
    assert (mojo1.seat, sarah1.seat) == ("mojo", "sarah")


def test_a_stop_mid_turn_leaves_the_thread_whole_and_the_next_turn_extends_it(tmp_path, talk):
    """source: invariant a stop at a tool boundary keeps the turn whole and API-valid, as the REPL does; the next talk turn's request extends the stopped one byte for byte and the open round goes back with its thinking"""
    persona = _persona(tmp_path)
    wire = _Wire(_thinking_tool_reply("toolu_1"), _text_reply("after"))
    # the face resolves a new backend each turn: the thread keeps its own
    # instance, whose replay store holds the open round's thinking
    first, second = (_anthropic(wire, model="claude-fable-5-1") for _ in range(2))
    thread = TalkThread("nova")
    text = talk(persona, "read a.py", _ambient(1), first, thread=thread,
                cancelled=lambda: len(wire.requests) >= 1)
    assert "cancelled" in text
    assert [m["role"] for m in thread.messages] == ["user", "assistant", "tool"]
    talk(persona, "go on", _ambient(2), second, thread=thread)

    stopped, after = wire.body(0)["messages"], wire.body(1)["messages"]
    assert json.dumps(_unmarked(after[:len(stopped)])) == json.dumps(_unmarked(stopped))
    assert [m["role"] for m in after] == ["user", "system", "assistant", "user", "user", "system"]
    assert after[2]["content"][0] == {"type": "thinking", "thinking": "", "signature": "SIG-toolu_1"}
    assert after[3]["content"][0]["is_error"] is True
    assert thread.backend is first
    _assert_placement(wire.body(1))


class _CacheWire(_Wire):
    """A MockTransport with a simulated prompt cache: each request's marks
    store its prefix up to them, and the request reads the longest stored
    prefix it starts with (sizes in characters of the rendered blocks). The
    usage goes out on the scripted reply's ``message_start``."""

    def __init__(self, *responses):
        super().__init__(*responses)
        self.store: set[str] = set()
        self.reads: list[int] = []

    @staticmethod
    def _blocks(body) -> list[tuple[str, bool]]:
        out = [(json.dumps(_unmarked(t), sort_keys=True), "cache_control" in t)
               for t in body.get("tools") or []]
        system = body.get("system") or []
        for b in ([{"type": "text", "text": system}] if isinstance(system, str) else system):
            out.append((json.dumps(_unmarked(b), sort_keys=True), "cache_control" in b))
        for m in body["messages"]:
            content = m["content"]
            for b in ([{"type": "text", "text": content}] if isinstance(content, str) else content):
                out.append((m["role"] + json.dumps(_unmarked(b), sort_keys=True),
                            isinstance(b, dict) and "cache_control" in b))
        return out

    def __call__(self, request):
        import hashlib

        blocks = self._blocks(json.loads(request.content))
        keys, sizes, h, total = [], [], hashlib.sha256(), 0
        for text, _marked in blocks:
            h.update(text.encode())
            keys.append(h.hexdigest())
            total += len(text)
            sizes.append(total)
        read = max((sizes[i] for i, k in enumerate(keys) if k in self.store), default=0)
        marks = [i for i, (_t, marked) in enumerate(blocks) if marked]
        write = max(0, sizes[marks[-1]] - read) if marks else 0
        self.store.update(keys[i] for i in marks)
        self.reads.append(read)
        events = self.responses[0]
        events[0][1]["message"]["usage"] = {
            "input_tokens": total - read - write, "output_tokens": 1,
            "cache_creation_input_tokens": write, "cache_read_input_tokens": read}
        return super().__call__(request)


def test_a_tool_round_reads_the_prefix_its_first_round_wrote(tmp_path, talk):
    """source: invariant the human message's 5m mark is what lets tool round 2 read round 1's prefix (review 2026-10-10: without it a tool-using turn paid the whole prefix twice)
    A one-shot with no thread (a fallback, /mojo, a watch update) keeps the
    mark on its human message, as on main; round 2 of its tool loop reads
    past the rail and tools, through that message."""
    persona = _persona(tmp_path, turns=[("earlier ask", "earlier answer " * 40)])
    (tmp_path / "persona-project" / "a.py").write_text("print(1)\n")
    wire = _CacheWire(_thinking_tool_reply("toolu_1"), _text_reply("done"))
    talk(persona, "read a.py", _ambient(1), _anthropic(wire, model="claude-opus-4-8"))

    one, two = wire.body(0), wire.body(1)
    assert _message_marks(one) == [(len(one["messages"]) - 1, 0)]       # the human message
    assert _message_marks(two) == [(len(one["messages"]) - 1, 0),         # still there in round 2,
                                   (len(two["messages"]) - 1, 0)]         # + the newest tool_result
    assert _user_texts(one)[-1] == f"{_ambient(1)}\n\n---\n\nread a.py"   # today's fused message
    rail_and_tools = sum(len(t) for t, _m in _CacheWire._blocks(one)[:len(one["tools"]) + 1])
    human_end = sum(len(t) for t, _m in _CacheWire._blocks(one))
    assert wire.reads[0] == 0
    assert wire.reads[1] == human_end > rail_and_tools                 # round 2 read round 1's prefix
    orch = [ln for ln in _ledger(tmp_path) if ln["role"] == "orch"]
    assert orch[-1]["cached"] == human_end


def test_memory_is_persisted_as_before_on_a_thread(tmp_path, talk):
    """source: invariant the talk thread is a view, not a second memory: each turn still lands in the persona's turn files as the raw prompt and the reply"""
    turns = [("earlier ask", "earlier answer")]
    stored = {}
    for name, use_thread in (("threaded", True), ("fresh", False)):
        persona = _persona(tmp_path / name, turns=turns)
        wire = _Wire(_text_reply("one"), _text_reply("two"))
        backend = _anthropic(wire, model="claude-opus-4-8")
        thread = TalkThread("nova") if use_thread else None
        for n, ask in enumerate(("hello", "and again"), 1):
            talk(persona, ask, _ambient(n), backend, thread=thread)
        stored[name] = [(t.user, t.assistant) for t in load_recent_turns(persona.turns_dir, 0)]
    assert stored["threaded"] == stored["fresh"] == [
        ("earlier ask", "earlier answer"), ("hello", "one"), ("and again", "two")]


# --------------------------------------------------------------------------- #
#  Bounded growth, the row's TTL, an edited turn file
# --------------------------------------------------------------------------- #

def _ledger(tmp_path):
    from tests.test_anthropic_stream import _ledger_lines

    return _ledger_lines(tmp_path)


def _big_recall(n: int) -> str:
    """~2k tokens of recall that differs every turn."""
    return (TurnAmbient()
            .add("bearings", f"[bearings]\nnow: 2026-10-10T23:{n:02d}:00Z\n[/bearings]\n")
            .add("recall", "".join(f"- turn {n} journal line {k}: " + "w" * 70 + "\n"
                                   for k in range(110)), glue="")
            .fused())


def test_the_recall_section_is_capped_with_a_marker_line():
    """source: invariant every turn's tail stays in the thread, so the per-turn recall section is capped at RECALL_SECTION_TOKENS (review 2026-10-10)"""
    from xlii import talk_thread as TT

    sections = TurnAmbient.of(_big_recall(1)).sections()
    capped = dict(TT.cap_sections(sections))
    recall = capped["recall"]
    assert len(dict(sections)["recall"]) > 4 * TT.RECALL_SECTION_TOKENS
    assert len(recall) <= 4 * TT.RECALL_SECTION_TOKENS + 60
    assert recall.splitlines()[-1].startswith("[recall cut: ")
    assert capped["bearings"] == dict(sections)["bearings"]
    assert TT.cap_sections([("recall", "short")]) == [("recall", "short")]


def test_twelve_turns_with_big_recall_stay_under_the_ceiling_and_reseed_at_most_once(
        tmp_path, talk):
    """source: invariant a talk thread is bounded: twelve turns with ~2k tokens of recall each stay under max(30k, 1.5 x seed) and re-seed at most once (review 2026-10-10)"""
    from xlii import talk_thread as TT

    persona = _persona(tmp_path, turns=[(f"old {k}", "reply " * 300) for k in range(20)])
    wire = _Wire(*(_text_reply("ok " * 200) for _ in range(12)))
    backend = _anthropic(wire, model="claude-opus-4-8")
    thread = TalkThread("nova")
    sizes = []
    for n in range(1, 13):
        talk(persona, f"question {n}", _big_recall(n), backend, thread=thread)
        sizes.append(TT.estimate_tokens(thread.messages))
        assert TT.estimate_tokens(thread.messages) <= max(
            TT.THREAD_BUDGET_TOKENS, TT.THREAD_SEED_FACTOR * thread.base_tokens) + 4_000
    assert thread.seeds <= 2
    for body in _bodies(wire):
        for m in body["messages"]:
            if m["role"] == "system":
                assert len(m["content"]) < 4 * TT.RECALL_SECTION_TOKENS + 1_000


def test_a_1h_row_puts_the_talk_threads_history_mark_at_1h_in_a_valid_order(tmp_path, talk):
    """source: invariant the talk thread's history mark follows the provider row's cache_ttl; tools, rail and history at one TTL keep the longer-before-shorter order (review 2026-10-10)"""
    from xlii.anthropic_native import check_breakpoints

    persona = _persona(tmp_path)
    (tmp_path / "persona-project" / "a.py").write_text("print(1)\n")
    wire = _Wire(_text_reply("one"), _thinking_tool_reply("toolu_1"), _text_reply("two"))
    backend = _anthropic(wire, model="claude-opus-4-8", cache_ttl="1h")
    thread = TalkThread("nova")
    talk(persona, "hello", _ambient(1), backend, thread=thread)
    talk(persona, "read a.py", _ambient(2), backend, thread=thread)

    hour = {"type": "ephemeral", "ttl": "1h"}
    for body in _bodies(wire):
        assert body["tools"][-1]["cache_control"] == hour
        assert body["system"][0]["cache_control"] == hour
        human = body["messages"][[k for k, _j in _message_marks(body)][0]]
        assert human["content"][-1]["cache_control"] == hour
        check_breakpoints(body)
    loop = wire.body(2)
    assert loop["messages"][-1]["content"][-1]["cache_control"] == _MARK    # the tool_result, 5m, last
    # with no thread the human mark stays 5m on a 1h row (as on main)
    wire2 = _Wire(_text_reply("x"))
    talk(persona, "hi", _ambient(3), _anthropic(wire2, model="claude-opus-4-8", cache_ttl="1h"))
    assert _message_marks(wire2.body(0)) and wire2.body(0)["messages"][-1]["content"][-1][
        "cache_control"] == _MARK


def test_an_edited_turn_file_reseeds_so_a_redacted_line_never_rides_again(tmp_path, talk):
    """source: invariant a turn file the owner edits on disk (a redacted secret) reaches the next talk request: the thread re-seeds on any change to a file it holds (review 2026-10-10)"""
    secret = "my pass" + "word is " + "hunter" + "2"
    persona = _persona(tmp_path, turns=[(secret, "noted")])
    wire = _Wire(_text_reply("one"), _text_reply("two"))
    backend = _anthropic(wire, model="claude-opus-4-8")
    thread = TalkThread("nova")
    talk(persona, "hello", _ambient(1), backend, thread=thread)
    assert secret in json.dumps(wire.body(0))

    f = sorted(persona.turns_dir.glob("*.md"))[0]
    f.write_text(f.read_text().replace(secret, "[redacted]"))
    os.utime(f, ns=(f.stat().st_atime_ns, f.stat().st_mtime_ns + 1_000_000))
    talk(persona, "again", _ambient(2), backend, thread=thread)
    sent = json.dumps(wire.body(1))
    assert secret not in sent and "[redacted]" in sent
    assert thread.seeds == 2


# --------------------------------------------------------------------------- #
#  Live (opt-in): three face-style talk turns on claude-opus-4-8
# --------------------------------------------------------------------------- #

_LIVE_KEYED = bool(os.environ.get("ANTHROPIC_API_KEY")) and os.environ.get(
    "XLII_LIVE_ANTHROPIC", "").strip() == "1"


@pytest.mark.skipif(not _LIVE_KEYED,
                    reason="set ANTHROPIC_API_KEY and XLII_LIVE_ANTHROPIC=1 for three live talk turns")
def test_live_talk_turn_three_reads_past_the_rail_and_tools(tmp_path, talk):
    """source: live api.anthropic.com claude-opus-4-8 three face-style talk turns on a thread, the ambient changed each turn (opt-in; owner approves spend)"""
    import copy

    from tests.test_anthropic_stream import _ledger_lines
    from xlii.anthropic_native import AnthropicNativeBackend

    backend = AnthropicNativeBackend(
        label="live", model="claude-opus-4-8", api_key=os.environ["ANTHROPIC_API_KEY"],
        base_url="https://api.anthropic.com/v1",
    )
    sent: list[dict] = []
    real_create = backend.create

    def spy(**kw):
        sent.append(copy.deepcopy(kw))
        return real_create(**kw)

    backend.create = spy
    persona = _persona(tmp_path, turns=[("What do you keep for me?", "Your notes and your desk."),
                                        ("Keep answers short.", "Understood.")])
    thread = TalkThread("nova")
    for n in (1, 2, 3):
        talk(persona, "Reply with the single word: ok", _ambient(n), backend, thread=thread)

    first = sent[0]
    body = _unmarked(backend._payload({
        "messages": [first["messages"][0], {"role": "user", "content": "x"}],
        "tools": first["tools"], "system_rail": first["system_rail"]}, stream=False))

    def count(**kw):
        return backend.client.messages.count_tokens(model="claude-opus-4-8", **kw).input_tokens

    rail_and_tools = count(system=body["system"][:1], tools=body["tools"],
                           messages=body["messages"]) - count(messages=body["messages"])
    third = [ln for ln in _ledger_lines(tmp_path) if ln["role"] == "orch"][2]
    assert third["cached"] > rail_and_tools, (third, rail_and_tools)
