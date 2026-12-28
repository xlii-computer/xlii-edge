"""Track A — ModeController protocol, set_mode(), and mutual exclusion."""

from __future__ import annotations

import inspect
import io
from pathlib import Path

from rich.console import Console

from xlii.agent import Agent
from xlii.commands import dispatch_repl_command
from xlii.debug_mode import DebugController, LAST_PHASE, DebugPhase
from xlii.mode_controller import ModeController, PlanController
from xlii.rail import LAST_STAGE, RailController, RailStage
from xlii.repl import REPLState
from xlii.repl_cmds import register_all
from xlii.tools import (
    dispatch_subagent_schema,
    plan_mode_schemas,
    plan_write_schemas,
    tool_schemas,
)
from tests.test_rail import _bare_agent

register_all()


def test_rail_controller_satisfies_protocol():
    """source: spec proposals/done/overnight-slam.md (Track A, the ModeController)"""
    rail = RailController()
    assert isinstance(rail, ModeController)


def test_debug_controller_satisfies_protocol():
    """source: spec proposals/done/overnight-slam.md (Track A, the ModeController)"""
    dbg = DebugController()
    assert isinstance(dbg, ModeController)


def test_plan_controller_satisfies_protocol():
    """source: spec proposals/done/overnight-slam.md (Track A, the ModeController)"""
    plan = PlanController()
    assert isinstance(plan, ModeController)
    # plan-write-domain P0: the plan palette is the read-only set PLUS the two
    # writers (path-gated to plans/ at the handler layer).
    assert plan.tool_schemas() == plan_write_schemas()
    names = {s["function"]["name"] for s in plan.tool_schemas()}
    assert {"write_file", "edit_file"} <= names
    assert "bash" not in names and "dispatch_subagent" not in names
    assert plan.status_tag() == ("PLAN", "PLAN")
    assert plan.advance() is False
    assert plan.back() is False


def test_agent_active_mode_defaults_none():
    """source: shape"""
    agent = Agent.__new__(Agent)
    assert getattr(agent, "active_mode", "missing") is None


def test_rail_tool_schemas_read_only_matches_agent_ladder():
    """source: invariant rail tool schemas read only matches agent ladder"""
    rail = RailController()
    assert rail.current_stage in (
        RailStage.REQUIREMENTS_LOCK,
        RailStage.ARCHITECTURE_PLAN,
        RailStage.EDGE_CASES,
        RailStage.PSEUDOCODE,
    )
    assert rail.tool_schemas() == plan_mode_schemas()
    rail.current_stage = RailStage.IMPLEMENTATION
    assert rail.tool_schemas() == tool_schemas() + [dispatch_subagent_schema()]


def test_rail_suppresses_claim_check_on_read_only_stages():
    """source: shape"""
    rail = RailController()
    assert rail.suppresses_claim_check is True
    rail.current_stage = RailStage.IMPLEMENTATION
    assert rail.suppresses_claim_check is False


def test_rail_status_tag():
    """source: shape"""
    rail = RailController()
    assert rail.status_tag() == (
        f"RAIL {rail.current_stage.value}/{LAST_STAGE.value}",
        "RAIL",
    )


def test_debug_tool_schemas_per_phase():
    """source: shape"""
    dbg = DebugController()
    dbg.current_phase = DebugPhase.HYPOTHESIZE
    assert dbg.tool_schemas() == plan_mode_schemas()
    dbg.current_phase = DebugPhase.INSTRUMENT
    from xlii.tools import debug_instrument_schemas

    assert dbg.tool_schemas() == debug_instrument_schemas()
    dbg.current_phase = DebugPhase.REPRODUCE
    from xlii.tools import debug_reproduce_schemas

    assert dbg.tool_schemas() == debug_reproduce_schemas()
    dbg.current_phase = DebugPhase.FIX
    assert dbg.tool_schemas() == tool_schemas() + [dispatch_subagent_schema()]


def test_debug_suppresses_claim_check_on_read_only_phases():
    """source: shape"""
    dbg = DebugController()
    assert dbg.suppresses_claim_check is True
    dbg.current_phase = DebugPhase.INSTRUMENT
    assert dbg.suppresses_claim_check is False


def test_debug_status_tag():
    """source: shape"""
    dbg = DebugController()
    assert dbg.status_tag() == (
        f"DEBUG {dbg.current_phase.value}/{LAST_PHASE.value}",
        "DEBUG",
    )


def test_agent_py_mode_ladders_removed():
    """source: shape
    A4 exit gate: run_turn and the system prompt's composition route via
    active_mode (P2b-1 moved the composition into _system_prompt_layers)."""

    prompt_src = inspect.getsource(Agent._system_prompt_layers)
    turn_src = inspect.getsource(Agent._run_turn_body)
    for src in (prompt_src, turn_src):
        assert "elif self.debug" not in src
        assert "elif self.plan_mode" not in src
        assert "self.rail is not None" not in src
    assert "active_mode" in turn_src
    assert "active_mode" in prompt_src


def test_effective_system_prompt_uses_active_mode_directive():
    """source: shape"""
    rail = RailController()
    agent = _bare_agent(rail=rail)
    assert rail.get_system_directive() in agent._effective_system_prompt()

    agent.set_mode(DebugController())
    assert "DEBUG MODE — ACTIVE" in agent._effective_system_prompt()
    assert "CODING RAIL" not in agent._effective_system_prompt()

    agent.set_mode(PlanController())
    assert PlanController().get_system_directive() in agent._effective_system_prompt()


# What each mode and phase may EXECUTE, recorded on main 561390fa by running
# Agent._assemble_turn_schemas over every sitting below (the reviewer's
# test_cmp_sets harness on a `git archive origin/main` copy) and frozen here.
# A controller's set did not depend on the sitting on main; a turn with no
# controller did, so it has one row per sitting.
_MAIN_MODE_SETS = {
    'plan': frozenset({
        'codex_run_task', 'edit_file', 'evaluate', 'glob', 'grep', 'help_topic', 'lint',
        'list_dir', 'map', 'read_file', 'search_project', 'web_search', 'write_file',
        'x_search', 'provider_docs'
    }),
    'ops': frozenset({
        'bash', 'codex_run_task', 'evaluate', 'glob', 'grep', 'help_topic', 'lint',
        'list_dir', 'map', 'read_file', 'search_project', 'web_search', 'x_search',
        'provider_docs'
    }),
    'discovery': frozenset({
        'codex_run_task', 'evaluate', 'glob', 'grep', 'help_topic', 'lint', 'list_dir',
        'map', 'read_file', 'search_project', 'web_search', 'x_search', 'provider_docs'
    }),
    'rail0': frozenset({
        'codex_run_task', 'evaluate', 'glob', 'grep', 'help_topic', 'lint', 'list_dir',
        'map', 'read_file', 'search_project', 'web_search', 'x_search', 'provider_docs'
    }),
    'rail1': frozenset({
        'codex_run_task', 'evaluate', 'glob', 'grep', 'help_topic', 'lint', 'list_dir',
        'map', 'read_file', 'search_project', 'web_search', 'x_search', 'provider_docs'
    }),
    'rail2': frozenset({
        'codex_run_task', 'evaluate', 'glob', 'grep', 'help_topic', 'lint', 'list_dir',
        'map', 'read_file', 'search_project', 'web_search', 'x_search', 'provider_docs'
    }),
    'rail3': frozenset({
        'codex_run_task', 'evaluate', 'glob', 'grep', 'help_topic', 'lint', 'list_dir',
        'map', 'read_file', 'search_project', 'web_search', 'x_search', 'provider_docs'
    }),
    'rail4': frozenset({
        'bash', 'browser', 'code_execute', 'codex_run_task', 'command_help', 'create_pdf',
        'dispatch_subagent', 'edit_file', 'edit_image', 'evaluate', 'generate_image',
        'glob', 'grep', 'help_topic', 'lint', 'list_dir', 'map', 'plan_amend', 'plan_check',
        'plugin_call', 'read_file', 'search_project', 'web_search', 'write_file',
        'x_search', 'provider_docs'
    }),
    'rail5': frozenset({
        'bash', 'browser', 'code_execute', 'codex_run_task', 'command_help', 'create_pdf',
        'dispatch_subagent', 'edit_file', 'edit_image', 'evaluate', 'generate_image',
        'glob', 'grep', 'help_topic', 'lint', 'list_dir', 'map', 'plan_amend', 'plan_check',
        'plugin_call', 'read_file', 'search_project', 'web_search', 'write_file',
        'x_search', 'provider_docs'
    }),
    'debug0_HYPOTHESIZE': frozenset({
        'codex_run_task', 'evaluate', 'glob', 'grep', 'help_topic', 'lint', 'list_dir',
        'map', 'read_file', 'search_project', 'web_search', 'x_search', 'provider_docs'
    }),
    'debug1_INSTRUMENT': frozenset({
        'codex_run_task', 'edit_file', 'evaluate', 'glob', 'grep', 'help_topic', 'lint',
        'list_dir', 'map', 'read_file', 'search_project', 'web_search', 'x_search',
        'provider_docs'
    }),
    'debug2_REPRODUCE': frozenset({
        'bash', 'codex_run_task', 'evaluate', 'glob', 'grep', 'help_topic', 'lint',
        'list_dir', 'map', 'read_file', 'search_project', 'web_search', 'x_search',
        'provider_docs'
    }),
    'debug3_ANALYZE': frozenset({
        'codex_run_task', 'evaluate', 'glob', 'grep', 'help_topic', 'lint', 'list_dir',
        'map', 'read_file', 'search_project', 'web_search', 'x_search', 'provider_docs'
    }),
    'debug4_FIX': frozenset({
        'bash', 'browser', 'code_execute', 'codex_run_task', 'command_help', 'create_pdf',
        'dispatch_subagent', 'edit_file', 'edit_image', 'evaluate', 'generate_image',
        'glob', 'grep', 'help_topic', 'lint', 'list_dir', 'map', 'plan_amend', 'plan_check',
        'plugin_call', 'read_file', 'search_project', 'web_search', 'write_file',
        'x_search', 'provider_docs'
    }),
    'debug5_VERIFY': frozenset({
        'codex_run_task', 'evaluate', 'glob', 'grep', 'help_topic', 'lint', 'list_dir',
        'map', 'read_file', 'search_project', 'web_search', 'x_search', 'provider_docs'
    }),
}
_MAIN_NO_MODE_SETS = {
    'conv=False outbox=False howto=False': frozenset({
        'bash', 'browser', 'code_execute', 'codex_run_task', 'command_help', 'create_pdf',
        'dispatch_subagent', 'edit_file', 'edit_image', 'evaluate', 'generate_image',
        'glob', 'grep', 'help_topic', 'lint', 'list_dir', 'map', 'plan_amend', 'plan_check',
        'plugin_call', 'read_file', 'search_project', 'web_search', 'write_file',
        'x_search', 'provider_docs'
    }),
    'conv=False outbox=False howto=True': frozenset({
        'command_help', 'evaluate', 'explain_xlii', 'glob', 'grep', 'help_topic', 'lint',
        'list_dir', 'map', 'read_file', 'search_project', 'provider_docs'
    }),
    'conv=False outbox=True howto=False': frozenset({
        'bash', 'browser', 'code_execute', 'codex_run_task', 'command_help', 'create_pdf',
        'dispatch_subagent', 'edit_file', 'edit_image', 'evaluate', 'generate_image',
        'glob', 'grep', 'help_topic', 'lint', 'list_dir', 'map', 'plan_amend', 'plan_check',
        'plugin_call', 'read_file', 'search_project', 'send_file', 'web_search',
        'write_file', 'x_search', 'provider_docs'
    }),
    'conv=False outbox=True howto=True': frozenset({
        'command_help', 'edit_image', 'evaluate', 'explain_xlii', 'generate_image', 'glob',
        'grep', 'help_topic', 'lint', 'list_dir', 'map', 'read_file', 'search_project',
        'send_file', 'provider_docs'
    }),
    'conv=True outbox=False howto=False': frozenset({
        'browser', 'desk_new', 'desk_switch', 'desk_where', 'explain_xlii', 'memory_set',
        'pane_open', 'plugin_call', 'post_job', 'search_project', 'web_search', 'x_search',
        'provider_docs'
    }),
    'conv=True outbox=False howto=True': frozenset({
        'command_help', 'evaluate', 'explain_xlii', 'glob', 'grep', 'help_topic', 'lint',
        'list_dir', 'map', 'read_file', 'search_project', 'provider_docs'
    }),
    'conv=True outbox=True howto=False': frozenset({
        'browser', 'desk_new', 'desk_switch', 'desk_where', 'edit_image', 'explain_xlii',
        'generate_image', 'memory_set', 'pane_open', 'plugin_call', 'post_job',
        'search_project', 'send_file', 'web_search', 'x_search', 'provider_docs'
    }),
    'conv=True outbox=True howto=True': frozenset({
        'command_help', 'edit_image', 'evaluate', 'explain_xlii', 'generate_image', 'glob',
        'grep', 'help_topic', 'lint', 'list_dir', 'map', 'read_file', 'search_project',
        'send_file', 'provider_docs'
    }),
}

# Added after the recording, on purpose: ``house_map`` (proposals/house-map.md
# M1, 2026-11-03) is a read of xlii's own house, allowed in every mode and
# sitting above; nothing else moved (checked row by row when it landed).
_MAIN_MODE_SETS = {k: v | {"house_map"} for k, v in _MAIN_MODE_SETS.items()}
_MAIN_NO_MODE_SETS = {k: v | {"house_map"} for k, v in _MAIN_NO_MODE_SETS.items()}


def _table_modes():
    from xlii.mode_controller import DiscoveryController, OpsController

    out = [("none", None), ("plan", PlanController()), ("ops", OpsController()),
           ("discovery", DiscoveryController())]
    for stage in RailStage:
        rail = RailController()
        rail.current_stage = stage
        out.append((f"rail{stage.value}", rail))
    for phase in DebugPhase:
        dbg = DebugController()
        dbg.current_phase = phase
        out.append((f"debug{phase.value}_{phase.name}", dbg))
    return out


def test_every_mode_executes_exactly_what_it_did_on_main(tmp_path):
    """source: invariant P2a changes what the model sees, never what a mode may do — sets recorded from main 561390fa
    Every controller, rail stage and debug phase, plus the controllerless
    turn, in eight sittings: conversational on/off x outbox on/off x howto
    on/off (128 rows)."""
    from tests.helpers import make_agent
    from xlii.door_tools import register

    register()          # the recording's state: K6 doors registered, as talk turns do
    rows = 0
    for conversational in (False, True):
        for outbox in (False, True):
            for howto in (False, True):
                sitting = f"conv={conversational} outbox={outbox} howto={howto}"
                for name, mode in _table_modes():
                    agent = make_agent(tmp_path)
                    agent.session.conversational = conversational
                    agent.session.howto_mode = howto
                    agent.session.outbox_dir = (tmp_path / "ob") if outbox else None
                    agent.active_mode = mode
                    _schemas, allowed, _a, _d = agent._assemble_turn_schemas(None)
                    want = (_MAIN_NO_MODE_SETS[sitting] if mode is None
                            else _MAIN_MODE_SETS[name])
                    assert allowed == want, f"{sitting} {name}"
                    rows += 1
    assert rows == 128


def test_set_mode_entering_rail_clears_debug_and_plan():
    """source: shape"""
    agent = _bare_agent()
    agent.plan_mode = True
    agent.set_mode(DebugController())
    assert agent.debug is not None

    agent.set_mode(RailController())
    assert agent.rail is not None
    assert agent.debug is None
    assert agent.plan_mode is False
    assert agent.active_mode is agent.rail


def test_set_mode_entering_debug_clears_rail():
    """source: shape"""
    agent = _bare_agent()
    agent.set_mode(RailController())

    agent.set_mode(DebugController())
    assert agent.debug is not None
    assert agent.rail is None
    assert agent.active_mode is agent.debug


def test_set_mode_entering_debug_clears_plan():
    """source: shape"""
    agent = _bare_agent()
    agent.plan_mode = True

    agent.set_mode(DebugController())
    assert agent.plan_mode is False
    assert agent.debug is not None


def test_set_mode_none_clears_plan_mode():
    """source: shape"""
    agent = _bare_agent()
    agent.plan_mode = True

    agent.set_mode(None)
    assert agent.active_mode is None
    assert agent.plan_mode is False
    assert agent.session.plan_mode is False


def test_plan_mode_setter_activates_plan_controller():
    """source: spec proposals/done/overnight-slam.md (Track A, the ModeController)"""
    agent = _bare_agent()
    agent.plan_mode = True
    assert isinstance(agent.active_mode, PlanController)
    assert agent.session.plan_mode is True

    agent.plan_mode = False
    assert agent.active_mode is None


def test_rail_debug_setters_sync_active_mode():
    """source: spec proposals/done/overnight-slam.md (Track A, the ModeController)"""
    agent = _bare_agent()
    rail = RailController()
    agent.rail = rail
    assert agent.active_mode is rail

    agent.rail = None
    assert agent.active_mode is None

    dbg = DebugController()
    agent.debug = dbg
    assert agent.active_mode is dbg


def test_plan_command_clears_controller_modes(tmp_path):
    """source: shape"""
    agent = _bare_agent()
    agent.set_mode(RailController())
    state = REPLState(
        console=Console(file=io.StringIO()),
        agent=agent,
        project=type("P", (), {"project_root": tmp_path, "xli_dir": tmp_path / ".xlii"})(),
        cfg=type("C", (), {"orchestrator_temp": lambda: 0.7})(),
        pool=[],
    )
    (tmp_path / ".xlii").mkdir()

    dispatch_repl_command("/plan", state.as_context_dict())
    assert state.plan_mode is True
    assert agent.rail is None
    assert agent.debug is None
    assert isinstance(agent.active_mode, PlanController)


def test_execute_clears_plan_mode_on_agent_and_state(tmp_path):
    """source: shape
    Regression: /execute must not leave plan_mode True on either view."""
    agent = _bare_agent()
    agent.history = [{"role": "assistant", "content": "1. do thing"}]
    xli = tmp_path / ".xlii"
    xli.mkdir()
    state = REPLState(
        console=Console(file=io.StringIO()),
        agent=agent,
        project=type(
            "P",
            (),
            {"project_root": tmp_path, "xli_dir": xli, "local_only": True},
        )(),
        cfg=type("C", (), {"orchestrator_temp": lambda: 0.7})(),
        pool=[],
    )
    dispatch_repl_command("/plan", state.as_context_dict())
    assert state.plan_mode is True

    dispatch_repl_command("/execute", state.as_context_dict())
    assert agent.plan_mode is False
    assert state.plan_mode is False


def test_clear_conflicts_clears_all_modes():
    """source: spec proposals/done/overnight-slam.md (Track A, the ModeController)"""
    from xlii.repl_cmds.loop import _clear_conflicts

    agent = _bare_agent()
    agent.set_mode(RailController())
    ctx = {"agent": agent, "console": Console(file=io.StringIO())}
    _clear_conflicts(ctx)
    assert agent.rail is None
    assert agent.active_mode is None

    agent.plan_mode = True
    _clear_conflicts(ctx)
    assert agent.plan_mode is False
    assert agent.active_mode is None


def test_status_display_ladders_removed():
    """source: shape
    A5 exit gate: status/profile render via active_mode.status_tag()."""
    from pathlib import Path

    import xlii.profile as profile_mod
    from xlii.tui import status as status_mod

    status_text = Path(status_mod.__file__).read_text()
    profile_text = Path(profile_mod.__file__).read_text()
    for label, src in (("status.py", status_text), ("profile.py", profile_text)):
        assert "elif state.plan_mode" not in src, label
        assert "agent.rail is not None" not in src, label


def test_mode_handlers_do_not_assign_rail_or_debug_directly():
    """source: shape
    A2 exit gate: controller fields are cleared only via set_mode."""
    from xlii import repl_cmds

    mode_src = (Path(repl_cmds.__file__).parent / "mode.py").read_text()
    loop_src = (Path(repl_cmds.__file__).parent / "loop.py").read_text()
    for label, src in (("mode.py", mode_src), ("loop.py", loop_src)):
        assert "agent.rail = None" not in src, label
        assert "agent.debug = None" not in src, label
