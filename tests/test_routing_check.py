"""The routing check (proposals/house-map.md M2–M3): a judge beside Mojo's turn
that leaves a dismissable hint, never a handoff, chosen on the Config page."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from tests.helpers import make_agent, script_iterations
from tests.test_seat_run import _roster
from xlii import evaluator as EV
from xlii import routing_check as RC
from xlii.house_map import HouseMap, SeatEntry, TaskEntry


@pytest.fixture
def house(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("HOME", str(tmp_path))
    _roster({"iris": {"cap": "worker", "hire": "read", "brain": "pool"},
             "dj": {"cap": "worker", "hire": "read", "brain": "pool"}})
    return tmp_path


def _map() -> HouseMap:
    return HouseMap(seats=[SeatEntry("dj", "the DJ", "pool", "read", cards=["mpv", "radio"]),
                           SeatEntry("iris", "image and art director", "pool", "read",
                                     cards=["grok-video", "gemini-image"]),
                           SeatEntry("scribe", "the house writer", "pool", "read")],
                    tasks=[TaskEntry("yt-study", "stock", "A YouTube video turned into a study", "/tasks …")])


def _mojo(house, cfg_value: str, sink: list):
    agent = make_agent(house)
    agent.session.conversational = True
    agent.cfg.routing_evaluator = cfg_value
    agent.routing_hint_sink = lambda by, line: sink.append((by, line))
    return agent


def test_off_asks_no_judge_and_leaves_no_row(house, monkeypatch):
    """source: spec proposals/house-map.md (M2 gate: off = no call and no row)"""
    def boom(*a, **k):
        raise AssertionError("the check ran while off")

    monkeypatch.setattr(RC, "check", boom)
    rows: list = []
    agent = _mojo(house, "", rows)
    script_iterations(agent, ("hi there", None))
    agent.run_turn("make me a short video of a cat")
    assert rows == []


def test_a_disagreeing_pick_leaves_one_hint_and_hands_nothing_off(house, monkeypatch):
    """source: owner 2026-11-03 "the hint" — the check disagrees with Mojo: a dismissable row asks the seat; it never moves the conversation"""
    monkeypatch.setattr(RC, "check", lambda ask, m, judge, cfg=None: RC.Pick("iris", 0.9, "clef"))
    rows: list = []
    agent = _mojo(house, "clef", rows)
    script_iterations(agent, ("I can describe one for you.", None))
    reply, _dirty, _stats = agent.run_turn("make me a short video of a cat")
    assert rows == [("Clef (Cloudflare) would hand this to iris", "@iris make me a short video of a cat")]
    assert RC.handed_this_turn(agent.history) == []          # Mojo's turn is Mojo's: nothing was posted


def test_no_hint_when_mojo_handed_it_to_the_same_seat_or_the_pick_is_unsure():
    """source: spec proposals/house-map.md (design 4: a hint only when the pick differs from what Mojo did and clears the floor)"""
    pick = RC.Pick("iris", 0.9, "typesafe")
    assert RC.hint(pick, ["iris"], "a video") is None
    assert RC.hint(RC.Pick("iris", 0.4, "typesafe"), [], "a video") is None
    assert RC.hint(RC.Pick("mojo", 0.95, "typesafe"), ["iris"], "a video") is None
    assert RC.hint(pick, ["dj"], "a  video\nplease") == ("Jev (TypeSafe) would hand this to iris", "@iris a video please")
    history = [{"role": "user", "content": "old"},
               {"role": "assistant", "tool_calls": [{"function": {"name": "assign_seat", "arguments": '{"seat": "dj"}'}}]},
               {"role": "user", "content": "now"},
               {"role": "assistant", "tool_calls": [{"function": {"name": "assign_seat", "arguments": '{"seat": "Iris"}'}}]}]
    assert RC.handed_this_turn(history) == ["iris"]          # this turn's handoffs only


class _Judge:
    key_env = ""

    def __init__(self, blob=None, err=None):
        self.blob, self.err, self.asked = blob, err, []

    def evaluate(self, state, questions, *, model="", timeout=30):
        self.asked.append((state, questions))
        if self.err:
            raise self.err
        return self.blob


def test_a_failing_judge_says_nothing_and_the_turn_is_unchanged(house, monkeypatch):
    """source: spec proposals/house-map.md (M2 gate: an evaluator error = no row and the turn unchanged)"""
    monkeypatch.setitem(EV._BACKENDS, "boom", _Judge(err=EV.EvaluatorError("no key")))
    rows: list = []
    agent = _mojo(house, "boom", rows)
    script_iterations(agent, ("Here is what I know.", None))
    reply, _dirty, _stats = agent.run_turn("make me a short video of a cat")
    assert rows == [] and "Here is what I know." in (reply or agent.history[-1]["content"])


def test_a_vendor_judge_gets_one_choice_over_mojo_and_the_seats(house, monkeypatch):
    """source: owner 2026-11-03 "a jev/clef/cloudflare evaluation toggle is agent routing" """
    judge = _Judge(blob={"answers": {"route": {"type": "choice", "choice": "dj", "confidence": 0.82}},
                         "usage": {"input_tokens": 900, "output_tokens": 4}})
    monkeypatch.setitem(EV._BACKENDS, "fakejudge", judge)
    lines: list = []
    monkeypatch.setattr("xlii.brain_ledger.append_lines", lambda rows, **k: lines.extend(rows) or len(rows))
    pick = RC.check("put on some sample artist", _map(), "fakejudge")
    assert pick == RC.Pick("dj", 0.82, "fakejudge")
    state, questions = judge.asked[0]
    q = questions["route"]
    assert q["type"] == "choice" and list(q["criteria"]) == ["mojo", "dj", "iris", "scribe"]
    assert "what a task, seat or card is or how to use it" in q["instructions"]
    assert state["ask"] == "put on some sample artist" and "[HOUSE MAP] seats:" in state["house"]
    assert lines and lines[0]["surface"] == "routing" and lines[0]["in"] == 900
    judge.blob = {"answers": {"route": {"choice": "nobody"}}}
    assert RC.check("x", _map(), "fakejudge") is None        # a pick outside the options is no pick


def test_local_needs_no_key_and_leaves_a_question_about_a_task_to_mojo():
    """source: live 2026-11-03 Mojo turn 0142: "can you explain the yt-study task to me?" was sent on to scribe; explaining the house is Mojo's, from the map"""
    m = _map()
    assert RC.check("put on some music on the radio", m, "local").seat == "dj"
    assert RC.check("make a short video with grok", m, "local").seat == "iris"
    assert RC.check("can you explain the yt-study task to me? and how id use it?", m, "local") is None
    assert RC.check("hello how are you", m, "local") is None


def test_the_config_row_lists_local_and_every_vendor_and_writes_the_pick(house, monkeypatch, tmp_path):
    """source: owner 2026-11-03 "the toggle in the config page of it being local vs vender1,2,3,etc." """
    from xlii import active_session
    from xlii.panes.face_config import FaceConfigPane
    from tests.test_face_panes import _state
    from xlii.workbench import BUILTIN_WORKBENCHES

    monkeypatch.setitem(EV._BACKENDS, "sample-eval", _Judge())
    values = [v for v, _ in RC.options()]
    assert values[:2] == ["off", "local"] and {"typesafe", "clef", "gemini", "sample-eval"} <= set(values)
    saves: list = []
    cfg = SimpleNamespace(retrieval_mode="hybrid", fabric_pull_interval_s=900, orchestrator=lambda: "x",
                          chat=lambda: "x", worker=lambda: "x", chat_tier="off", claim_check_confirm=False,
                          routing_evaluator="", save=lambda: saves.append(1))
    state = _state(tmp_path, BUILTIN_WORKBENCHES["code"])
    state.agent = SimpleNamespace(session=SimpleNamespace(chat_tier=None, yolo=False, budget_note=None), cfg=cfg)
    state.cfg = cfg
    active_session.set_active_session(state)
    pane = FaceConfigPane("faceconfig://")
    assert any("routing check · off" in r.text for r in pane.render().rows)
    choices, current = pane._choices_for("cycle:routing")
    assert current == "off" and ("clef", "Clef (Cloudflare)") in [(v, lbl.split(" · ")[0]) for v, lbl in choices]
    assert pane.apply_value("faceconfig://routing", "clef") is True
    assert cfg.routing_evaluator == "clef" and saves
    assert any("routing check · Clef (Cloudflare)" in r.text for r in pane.render().rows)
    pane.apply_value("faceconfig://routing", "off")
    assert cfg.routing_evaluator == ""
    pane.apply_value("faceconfig://routing", "nonsense")
    assert cfg.routing_evaluator == ""


def _desk_map() -> HouseMap:
    return HouseMap(seats=[
        SeatEntry("stack", "stack, the seat that manages other people's stacks — hosting, DNS, data…", "pool", "read",
                  cards=["aws", "supabase", "cloudflare", "github"]),
        SeatEntry("courier", "the house's mail and messages", "pool", "read", cards=["gmail", "login"]),
        SeatEntry("sarah", "the conductor of a codebase sitting", "pool", "read", cards=["sandbox"]),
        SeatEntry("iris", "image and art director", "pool", "read", cards=["grok-video", "gemini-image"])])


def test_local_says_nothing_for_a_word_of_a_seats_description():
    """source: owner 2026-12-06 "typically it has nothing to do with what is going on at the moment" — a 34-word answer about CNC setups was offered to stack at 1.0 for "other", a word of stack's description"""
    m = _desk_map()
    said = ("sometimes jobs move between machines. mostly not though. i do weight them myself, yes. but thats not "
            "necessary really.. i guess weight is associated with setups. cause when you set up a job, you baby sit "
            "it. so it gets the moments between op-stops and other cnc type things that happening while running "
            "multiple machines")
    assert RC.check(said, m, "local") is None
    assert RC.check("take a good look at this codebase", m, "local") is None     # short, and still only a description word
    pick = RC.check("put the dns for the shop site on cloudflare", m, "local")   # a card word; the description adds to it
    assert pick.seat == "stack" and RC.hint(pick, [], "x") is not None


def test_local_one_card_word_does_not_carry_a_long_message():
    """source: live 2026-12-06 replay of 256 recorded asks through the judge: a 77-word app brief was offered to courier for "login"; 38 hints before, 14 after, the 14 each on a seat's own word"""
    m = _desk_map()
    brief = ("lets sketch an app for a busy machinist. it runs on the phone and in the browser. each operator has a "
             "pin login, then picks a machine, starts a timer for the job, pauses it at every stop, and at the end "
             "of the shift the report splits the hours across the jobs by weight")
    pick = RC.check(brief, m, "local")
    assert pick.seat == "courier" and pick.confidence < RC.FLOOR
    assert RC.hint(pick, [], brief) is None
    short = RC.check("check my gmail", m, "local")
    assert short.seat == "courier" and RC.hint(short, [], "check my gmail") is not None
