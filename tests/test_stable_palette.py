"""anthropic-parity P2a — one stable tool palette across every mode.

Owner, 2026-10-10: "one stable tool list for every mode is fine". Every turn
advertises the same palette whatever the mode, so a mode switch keeps the
cached tools (and the rail behind them) on xAI and Anthropic alike. Each mode
gates at dispatch instead: a call outside its allowed set comes back as a
tool_result naming the mode and the tool, and never runs."""

from __future__ import annotations

import json
import os
from types import SimpleNamespace

import httpx2
import pytest

from tests.helpers import make_agent, script_iterations


def _tool_results(agent) -> list[str]:
    return [h["content"] for h in agent.history if h.get("role") == "tool"]


def _tree(root) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes()
            for p in sorted(root.rglob("*")) if p.is_file()}


def _modes():
    """chat → plan → ops → discovery → rail → debug → chat (None = no controller)."""
    from xlii.debug_mode import DebugController
    from xlii.mode_controller import DiscoveryController, OpsController, PlanController
    from xlii.rail import RailController

    return [None, PlanController(), OpsController(), DiscoveryController(),
            RailController(), DebugController(), None]


# --------------------------------------------------------------------------- #
#  The tools bytes do not move with the mode
# --------------------------------------------------------------------------- #

def test_xai_tools_bytes_are_identical_across_every_mode_switch(tmp_path, monkeypatch):
    """source: owner 2026-10-10 "one stable tool list for every mode is fine" """
    from tests.test_anthropic_rail import _Recorder, _staged_agent

    agent = _staged_agent(tmp_path, monkeypatch)
    rec = _Recorder()
    agent.xai_clients = SimpleNamespace(chat=SimpleNamespace(chat=SimpleNamespace(
        completions=SimpleNamespace(create=rec.create))))
    for i, mode in enumerate(_modes()):
        agent.set_mode(mode)
        agent.run_turn(f"turn {i}")
    tools = [json.dumps(kw["tools"]) for kw in rec.calls]
    assert len(tools) == 7 and len(set(tools)) == 1
    names = [t["function"]["name"] for t in rec.calls[0]["tools"]]
    assert names == sorted(names)
    # plan mode's turn advertised the writers and the shell it refuses
    assert {"write_file", "edit_file", "bash", "dispatch_subagent"} <= set(names)


def _key() -> str:
    return "-".join(("sk", "ant", "unit", "palette"))   # never a literal credential


def _anthropic(wire):
    from xlii.anthropic_native import AnthropicNativeBackend

    return AnthropicNativeBackend(
        label="claude", model="claude-opus-5", api_key=_key(),
        base_url="https://api.anthropic.com/v1",
        http_client=httpx2.Client(transport=httpx2.MockTransport(wire)),
    )


def test_anthropic_tools_bytes_are_identical_across_every_mode_switch(tmp_path, monkeypatch):
    """source: owner 2026-10-10 "one stable tool list for every mode is fine" """
    from tests.test_anthropic_rail import _staged_agent
    from tests.test_anthropic_stream import _text_reply, _Wire

    agent = _staged_agent(tmp_path, monkeypatch)
    modes = _modes()
    wire = _Wire(*[_text_reply(f"r{i}") for i in range(len(modes))])
    agent.chat_backend = _anthropic(wire)
    for i, mode in enumerate(modes):
        agent.set_mode(mode)
        agent.run_turn(f"turn {i}")
    tools = [json.dumps(wire.body(i)["tools"]) for i in range(len(modes))]
    assert len(set(tools)) == 1
    names = [t["name"] for t in wire.body(0)["tools"]]
    assert names == sorted(names)


def test_anthropic_turn_two_after_a_mode_switch_reads_the_same_marked_tools_and_rail(
        tmp_path, monkeypatch):
    """source: owner 2026-10-10 "one stable tool list for every mode is fine"
    Turn one runs with no mode, turn two in plan mode: the tools bytes and the
    rail block are identical and marked on both, so turn two can read both from
    cache (the usage below is the server's report, scripted)."""
    from tests.test_anthropic_rail import _staged_agent
    from tests.test_anthropic_stream import _ledger_lines, _text_reply, _Wire
    from xlii.mode_controller import PlanController

    agent = _staged_agent(tmp_path, monkeypatch)
    _prompt, rail = agent._system_prompt_parts()
    cached = 4321
    wire = _Wire(
        _text_reply("one", start_usage={"input_tokens": 40, "output_tokens": 1,
                                        "cache_creation_input_tokens": cached,
                                        "cache_read_input_tokens": 0}),
        _text_reply("two", start_usage={"input_tokens": 60, "output_tokens": 1,
                                        "cache_creation_input_tokens": 0,
                                        "cache_read_input_tokens": cached}),
    )
    agent.chat_backend = _anthropic(wire)
    agent.run_turn("first")
    agent.set_mode(PlanController())
    agent.run_turn("second")

    one, two = wire.body(0), wire.body(1)
    assert json.dumps(one["tools"]) == json.dumps(two["tools"])
    assert two["tools"][-1]["cache_control"] == {"type": "ephemeral"}
    assert one["system"][0] == two["system"][0] == {
        "type": "text", "text": rail, "cache_control": {"type": "ephemeral"}}
    # P2b-1: claude-opus-5 takes mid-conversation system messages, so the tail
    # (the [MODE TOOLS] line with it) rides as one after the human turn.
    assert two["system"] == [one["system"][0]]
    assert two["messages"][-1]["role"] == "system"
    assert "[MODE TOOLS] plan mode may call:" in two["messages"][-1]["content"]
    lines = [ln for ln in _ledger_lines(tmp_path) if ln["role"] == "orch"]
    assert [ln["cached"] for ln in lines] == [0, cached]


# --------------------------------------------------------------------------- #
#  The gate at dispatch
# --------------------------------------------------------------------------- #

def test_plan_mode_never_writes_whatever_the_model_calls(tmp_path, monkeypatch):
    """source: owner 2026-10-10 "one stable tool list for every mode is fine"
    The owner's line under the decision: plan mode must NEVER write. Writers
    aimed at the repo, the shell, and a writing worker in one parallel batch:
    each comes back refused and the tree is byte-identical."""
    import xlii.agent_dispatch as AD
    from xlii.mode_controller import PlanController

    (tmp_path / "app.py").write_text("x = 1\n")
    before = _tree(tmp_path)

    def no_worker(*a, **kw):
        raise AssertionError("plan mode hired a worker")

    monkeypatch.setattr(AD, "WorkerAgent", no_worker)
    agent = make_agent(tmp_path)
    agent.set_mode(PlanController())
    script_iterations(
        agent,
        ("trying everything", [
            ("read_file", {"path": "app.py"}),
            ("write_file", {"path": "app.py", "content": "x = 2\n"}),
            ("edit_file", {"path": "app.py", "old_string": "x = 1", "new_string": "x = 3"}),
            ("bash", {"command": "echo pwned > pwned.txt", "intent": "write"}),
            ("dispatch_subagent", {"task": "write pwned.txt", "role": "lab"}),
            ("read_file", {"path": "app.py"}),
        ]),
        ("done", None),
    )
    agent.run_turn("go")
    results = _tool_results(agent)
    assert "x = 1" in results[0] and "x = 1" in results[5]
    assert results[1].startswith("refused: plan mode writes are limited to .xlii/plans/")
    assert results[2].startswith("refused: plan mode writes are limited to .xlii/plans/")
    assert results[3] == ("plan mode: bash is not available — plan mode reads only; "
                          "write_file and edit_file write under .xlii/plans/ alone")
    assert results[4].startswith("plan mode: dispatch_subagent is not available")
    assert _tree(tmp_path) == before


@pytest.mark.parametrize("mode_name", ["plan", "discovery", "ops"])
def test_a_read_mode_refuses_every_tool_outside_its_set_by_name(tmp_path, mode_name):
    """source: owner 2026-10-10 "one stable tool list for every mode is fine"
    Each controller's allowed set is its palette function; the palette lists
    the rest, and every one of the rest is refused at dispatch."""
    from xlii.mode_controller import (
        DiscoveryController,
        OpsController,
        PlanController,
        mode_allowed_tools,
    )

    mode = {"plan": PlanController, "discovery": DiscoveryController,
            "ops": OpsController}[mode_name]()
    agent = make_agent(tmp_path)
    agent.set_mode(mode)
    schemas, allowed, _a, _d = agent._assemble_turn_schemas(None)
    palette = {s["function"]["name"] for s in schemas}
    assert allowed == palette & mode_allowed_tools(mode, agent.project.xli_dir)
    refused = sorted(palette - allowed)
    assert {"write_file", "edit_file"} & set(refused) == (
        set() if mode_name == "plan" else {"write_file", "edit_file"})
    script_iterations(agent, ("x", [(n, {}) for n in refused]), ("done", None))
    agent.run_turn("go")
    for name, text in zip(refused, _tool_results(agent)):
        assert text.startswith(f"{mode_name} mode: {name} is not available — ")


@pytest.mark.parametrize("outbox", [False, True])
def test_debug_phase_rules_hold_through_the_gate(tmp_path, outbox):
    """source: owner 2026-10-10 "one stable tool list for every mode is fine"
    Hypothesize and analyze read only; instrument may edit_file only, and only
    with xlii-debug lines; reproduce runs bash but writes no file; fix allows
    the whole palette — except, with an outbox on, send_file: the grant never
    reaches a mode turn, in any phase."""
    from xlii.debug_mode import DebugController, DebugPhase

    target = tmp_path / "bug.py"
    target.write_text("def f():\n    return 1\n")
    agent = make_agent(tmp_path)
    box = tmp_path / "outbox"
    if outbox:
        box.mkdir()
        agent.session.outbox_dir = box
    dbg = DebugController()
    agent.set_mode(dbg)

    def call(*calls):
        start = len(_tool_results(agent))
        script_iterations(agent, ("step", list(calls)), ("done", None))
        agent.run_turn("go")
        return _tool_results(agent)[start:]

    edit = ("edit_file", {"path": "bug.py", "old_string": "    return 1",
                          "new_string": "    print('here')\n    return 1"})
    marked = ("edit_file", {"path": "bug.py", "old_string": "    return 1",
                            "new_string": "    print('here')  # xlii-debug\n    return 1"})
    write = ("write_file", {"path": "new.py", "content": "x"})
    shell = ("bash", {"command": "echo hi > shell.txt", "intent": "write"})

    for phase in (DebugPhase.HYPOTHESIZE, DebugPhase.ANALYZE):
        dbg.current_phase = phase
        out = call(edit, write, shell)
        label = f"debug phase {phase.value} ({phase.name.lower()})"
        assert all(t.startswith(f"{label}: ") and t.endswith("this phase reads only")
                   for t in out)

    dbg.current_phase = DebugPhase.INSTRUMENT
    out = call(write, shell, edit)
    assert out[0].startswith("debug phase 1 (instrument): write_file is not available")
    assert out[1].startswith("debug phase 1 (instrument): bash is not available")
    assert "xlii-debug" in out[2] and target.read_text() == "def f():\n    return 1\n"
    call(marked)
    assert "# xlii-debug" in target.read_text()

    dbg.current_phase = DebugPhase.REPRODUCE
    out = call(write, edit)
    assert out[0] == ("debug phase 2 (reproduce): write_file is not available — "
                      "this phase runs bash only; file writes are locked")
    assert out[1].startswith("debug phase 2 (reproduce): edit_file is not available")
    _s, allowed, _a, _d = agent._assemble_turn_schemas(None)
    assert "bash" in allowed

    dbg.current_phase = DebugPhase.FIX
    schemas, allowed, _a, _d = agent._assemble_turn_schemas(None)
    listed = {s["function"]["name"] for s in schemas}
    assert allowed == listed - {"send_file"}
    assert ("send_file" in listed) is outbox
    assert not (tmp_path / "new.py").exists() and not (tmp_path / "shell.txt").exists()
    if outbox:
        for phase in DebugPhase:
            dbg.current_phase = phase
            out = call(("send_file", {"path": "bug.py"}))
            assert out[0].startswith(f"debug phase {phase.value} ({phase.name.lower()}): "
                                     "send_file is not available")
        assert list(box.iterdir()) == []


def test_a_refused_call_costs_one_round_and_the_loop_goes_on(tmp_path):
    """source: owner 2026-10-10 "one stable tool list for every mode is fine"
    The accepted cost: a model that tries a refused tool spends a round, reads
    the refusal, and carries on — nothing raises out of the loop."""
    from xlii.mode_controller import DiscoveryController

    (tmp_path / "a.py").write_text("A = 1\n")
    agent = make_agent(tmp_path)
    agent.set_mode(DiscoveryController())
    rounds: list[int] = []
    steps = iter([
        ("let me fix it", [("write_file", {"path": "a.py", "content": "A = 2\n"})]),
        ("reading instead", [("read_file", {"path": "a.py"})]),
        ("A is 1.", None),
    ])

    def fake(*args, **kwargs):
        from tests.helpers import make_msg

        rounds.append(1)
        content, calls = next(steps)
        return (make_msg(content, calls), None, False)

    agent._stream_orchestrator_iteration = fake
    text, _dirty, stats = agent.run_turn("what is A?")
    assert text == "A is 1."
    assert len(rounds) == 3 and stats.tool_calls == 2
    refusal, read = _tool_results(agent)
    assert refusal == ("discovery mode: write_file is not available — "
                       "discovery mode reads only")
    assert "A = 1" in read
    assert (tmp_path / "a.py").read_text() == "A = 1\n"


# --------------------------------------------------------------------------- #
#  The mode directive names the set; the rail never sees it
# --------------------------------------------------------------------------- #

def test_the_mode_directive_names_the_allowed_tools_and_the_rail_is_unchanged(tmp_path):
    """source: owner 2026-10-10 "one stable tool list for every mode is fine"
    One generated line in the tail lists what the mode may call — sorted, and
    only tools this sitting's palette carries (no plugins subscribed here, so
    plugin_search is not named). The rail is byte-identical with and without
    a mode."""
    from xlii.mode_controller import PlanController
    from xlii.rail import RailController

    agent = make_agent(tmp_path)
    agent.base_system_prompt = "BASE RAIL."
    _p, rail_before = agent._system_prompt_parts()
    agent.set_mode(PlanController())
    prompt, rail = agent._system_prompt_parts()
    assert rail == rail_before == "BASE RAIL."
    tail = prompt[len(rail):]
    line = next(ln for ln in tail.splitlines() if ln.startswith("[MODE TOOLS]"))
    named = line.split("may call: ", 1)[1].split(". ", 1)[0].split(", ")
    assert named == sorted(named)
    assert {"read_file", "grep", "write_file", "edit_file"} <= set(named)
    assert not {"bash", "dispatch_subagent", "plugin_search"} & set(named)
    assert "[MODE TOOLS]" not in rail
    assert tail.index("[MODE TOOLS]") < tail.index("[PLAN MODE ACTIVE]")

    agent.set_mode(RailController())
    agent.active_mode.current_stage = agent.active_mode.current_stage.__class__(4)
    prompt, rail = agent._system_prompt_parts()
    assert rail == rail_before
    assert ("[MODE TOOLS] rail stage 4 (implementation) may call every tool in "
            "the palette.") in prompt
    # with an outbox on, the line names the one tool the grant lists but the
    # stage may not call (the generated line follows the true allowed set)
    agent.session.outbox_dir = tmp_path
    prompt, _rail = agent._system_prompt_parts()
    assert ("[MODE TOOLS] rail stage 4 (implementation) may call every tool in "
            "the palette except send_file.") in prompt


# --------------------------------------------------------------------------- #
#  Live (keyed, opt-in, never in CI)
# --------------------------------------------------------------------------- #

_LIVE = bool(os.environ.get("ANTHROPIC_API_KEY")) and os.environ.get(
    "XLII_LIVE_ANTHROPIC", "").strip() == "1"


@pytest.mark.skipif(not _LIVE, reason="set ANTHROPIC_API_KEY and XLII_LIVE_ANTHROPIC=1 for two live turns")
def test_live_turn_two_after_a_mode_switch_reads_tools_and_rail_from_cache(tmp_path):
    """source: live api.anthropic.com claude-opus-5 two turns with a real mode switch between them (opt-in; owner approves spend)"""
    from xlii.anthropic_native import AnthropicNativeBackend
    from xlii.mode_controller import PlanController
    from xlii.turn_prompt import build_code_system_prompt

    agent = make_agent(tmp_path)
    agent.base_system_prompt = build_code_system_prompt(agent.project)
    agent.history = [{"role": "system", "content": agent.base_system_prompt}]
    backend = AnthropicNativeBackend(
        label="live", model="claude-opus-5", api_key=os.environ["ANTHROPIC_API_KEY"],
        base_url="https://api.anthropic.com/v1",
    )
    usages: list = []
    sent: list[dict] = []
    real_create = backend.create

    def create(**kw):
        sent.append(kw)
        for chunk in real_create(**kw):
            if getattr(chunk, "usage", None) is not None:
                usages.append(chunk.usage)
            yield chunk

    backend.create = create
    agent.chat_backend = backend
    agent.run_turn("Reply with the single word: ok. Call no tools.")
    agent.set_mode(PlanController())
    agent.run_turn("Reply with the single word: ok. Call no tools.")

    first_turn_tools = json.dumps(sent[0]["tools"])
    assert json.dumps(sent[-1]["tools"]) == first_turn_tools
    from xlii.anthropic_native import openai_tools_to_anthropic

    rail = agent._system_prompt_parts()[1]
    tools = openai_tools_to_anthropic(sent[0]["tools"])

    def count(**kw):
        return backend.client.messages.count_tokens(
            model="claude-opus-5", messages=[{"role": "user", "content": "x"}], **kw
        ).input_tokens

    prefix = count(system=rail, tools=tools) - count()
    assert usages[-1].cache_read_input_tokens >= prefix


# --------------------------------------------------------------------------- #
#  Scope: the orchestrator's palette only — workers, gigs and seats keep theirs
# --------------------------------------------------------------------------- #

_WORKER_PALETTES = {      # recorded on main 561390fa; P2a leaves them as they were
    "explore": ["read_file", "list_dir", "glob", "grep", "search_project", "map",
                "provider_docs", "evaluate", "help_topic", "lint"],
    "general": ["read_file", "list_dir", "glob", "grep", "bash", "search_project", "map",
                "web_search", "provider_docs", "x_search", "code_execute", "evaluate",
                "help_topic", "lint"],
    "bash": ["read_file", "bash"],
    "lab": ["read_file", "write_file", "edit_file", "list_dir", "glob", "grep", "bash",
            "search_project", "map", "web_search", "provider_docs", "x_search", "code_execute",
            "evaluate", "help_topic", "lint"],
}


@pytest.mark.parametrize("role", sorted(_WORKER_PALETTES))
def test_a_worker_pass_sends_the_same_narrow_palette_as_before(tmp_path, role):
    """source: invariant the stable palette is the orchestrator's alone; a worker never switches mode, so its narrow role palette stays as it was on main"""
    from tests.helpers import make_msg
    from tests.test_gigwork import _resp
    from xlii.tool_schemas import worker_tool_schemas
    from xlii.worker_agent import WorkerAgent

    agent = make_agent(tmp_path)
    agent.cfg.max_worker_iterations = 1
    sent: list[dict] = []

    def create(**kw):
        sent.append(kw)
        return _resp(make_msg("ok", None))

    clients = SimpleNamespace(label="p", chat=SimpleNamespace(chat=SimpleNamespace(
        completions=SimpleNamespace(create=create))))
    WorkerAgent(clients=clients, project=agent.project, cfg=agent.cfg, role=role,
                worker_writes=role == "lab").run("t")
    names = [t["function"]["name"] for t in sent[0]["tools"]]
    assert names == _WORKER_PALETTES[role]
    full = {s["function"]["name"]: s for s in worker_tool_schemas(writer=role == "lab", role=role)}
    assert json.dumps(sent[0]["tools"]) == json.dumps([full[n] for n in names])


def test_a_gig_worker_pass_keeps_its_stripped_palette(tmp_path):
    """source: invariant the stable palette is the orchestrator's alone; a gig worker sends its role palette minus what the brain cannot call, as on main"""
    from tests.helpers import make_msg
    from tests.test_gigwork import FakeBackend, _fake_clients, _resp
    from xlii.worker_agent import WorkerAgent

    agent = make_agent(tmp_path)
    agent.cfg.max_worker_iterations = 1
    gig = FakeBackend([_resp(make_msg("ok", None))])
    WorkerAgent(clients=_fake_clients([]), project=agent.project, cfg=agent.cfg,
                role="general", chat_backend=gig).run("t")
    names = [t["function"]["name"] for t in gig.calls[0]["tools"]]
    assert names == [n for n in _WORKER_PALETTES["general"]
                     if n not in {"web_search", "x_search", "code_execute"}]


def test_a_hired_planner_keeps_plan_modes_own_palette(tmp_path):
    """source: invariant a hired planner (/plan --with) lives and dies with plan mode on a foreign brain; a stable list buys it no cache, so it keeps plan mode's palette, stripped to that brain"""
    from tests.helpers import make_msg
    from tests.test_gigwork import FakeBackend, _resp
    from xlii.mode_controller import PlanController
    from xlii.tool_schemas import plan_write_schemas

    agent = make_agent(tmp_path)
    gig = FakeBackend([_resp(make_msg("ok", None))])
    agent.set_mode(PlanController(chat_backend=gig))
    schemas, allowed, _a, _d = agent._assemble_turn_schemas(None)
    names = [s["function"]["name"] for s in schemas]
    want = [s["function"]["name"] for s in plan_write_schemas()
            if gig.allows_tool(s["function"]["name"])
            and s["function"]["name"] not in {"plugin_search", "plugin_get",
                                              "read_email", "search_email"}]
    assert names == want                     # plan mode's order, not sorted
    assert allowed == set(names)
    assert "bash" not in names and "dispatch_subagent" not in names


def test_a_seat_ticket_keeps_its_own_palette_order(tmp_path):
    """source: invariant the stable palette is the orchestrator's alone; a house seat run sends its seat palette as it did on main"""
    from xlii.seat_run import seat_run_schemas

    agent = make_agent(tmp_path)
    agent.session.conversational = True
    agent.session.seat_star = True
    agent.session.hire = "read"
    schemas, _allowed, _a, _d = agent._assemble_turn_schemas(None)
    names = [s["function"]["name"] for s in schemas]
    built = [s["function"]["name"] for s in seat_run_schemas("read")]
    assert names == [n for n in built if n in set(names)]
    assert names != sorted(names)


def test_plan_mode_reaches_no_worker_through_any_door(tmp_path, monkeypatch):
    """source: owner 2026-10-10 "one stable tool list for every mode is fine"
    A worker inherits nothing from plan mode: the only door to one is
    dispatch_subagent, and plan mode's gate refuses it whatever the role, gig,
    jam or pool. codex_run_task stays callable in plan mode, and its own
    guard refuses agent (workspace-write) mode: plan mode's writes are limited
    (refusal text since owner 2026-10-10 "fix the codex gap after p2a")."""
    import xlii.agent_dispatch as AD

    def no_worker(*a, **kw):
        raise AssertionError("plan mode reached a worker")

    monkeypatch.setattr(AD, "WorkerAgent", no_worker)
    monkeypatch.setattr(AD._ToolDispatchMixin, "_run_jam", no_worker)
    monkeypatch.setattr(AD._ToolDispatchMixin, "_post_farm_ad", no_worker)
    from xlii.mode_controller import PlanController

    before = _tree(tmp_path)
    agent = make_agent(tmp_path)
    agent.set_mode(PlanController())
    doors = [{"task": "write x", "role": r} for r in ("explore", "bash", "general", "lab")]
    doors += [{"task": "write x", "gig": "kimi"}, {"task": "write x", "jam": "second-opinion"},
              {"task": "write x", "where": "pool"}]
    script_iterations(
        agent,
        ("hiring", [("dispatch_subagent", d) for d in doors]
         + [("codex_run_task", {"task": "write x", "mode": "agent"})]),
        ("done", None),
    )
    agent.run_turn("go")
    results = _tool_results(agent)
    assert all(t.startswith("plan mode: dispatch_subagent is not available")
               for t in results[:7])
    # source: owner 2026-10-10 "fix the codex gap after p2a" — the refusal now
    # names the mode, as every other mode refusal does (tests/test_codex_agent_gate.py)
    assert results[7].startswith("plan mode: codex agent mode is not available — ")
    assert _tree(tmp_path) == before


@pytest.mark.parametrize("kind", ["room", "ticket"])
def test_a_seat_palette_ignores_the_mode_as_before(tmp_path, kind):
    """source: invariant P2a changes what the model sees, never what a mode may do — a seat palette ignored the mode on main 561390fa"""
    from xlii.mode_controller import OpsController, PlanController
    from xlii.rail import RailController

    def sets(mode):
        agent = make_agent(tmp_path)
        agent.session.conversational = True
        if kind == "room":
            agent.session.seat_room = "sarah"
            agent.session.seat_room_hire = "write"
        else:
            agent.session.seat_star = True
            agent.session.hire = "write"
        agent.active_mode = mode
        schemas, allowed, _a, _d = agent._assemble_turn_schemas(None)
        return [s["function"]["name"] for s in schemas], allowed

    names, allowed = sets(None)
    assert allowed == set(names)
    for mode in (PlanController(), OpsController(), RailController()):
        assert sets(mode) == (names, allowed)
