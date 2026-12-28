"""Brain posture F2 follow-up: the kernel paranoid brake in every process,
points 1-3, and the two small notes (speak-easy #32, posture 2026-12-15 18:40 CST;
owner: "yes to all three")."""
from __future__ import annotations

import argparse
import threading
import time
from types import SimpleNamespace

import pytest

from tests.helpers import make_agent, make_msg
from xlii import brain_posture as bp
from xlii import brain_test as bt
from xlii import config as C


def _cfg(*, home: str = "anthropic_native") -> C.GlobalConfig:
    cfg = C.GlobalConfig()
    cfg.home = {"provider": home, "model": "", "then": []}
    cfg.gigwork = {
        "providers": {
            "anthropic_native": {
                "kind": "anthropic_native",
                "base_url": "https://api.anthropic.com",
                "api_key_env": "ANTHROPIC_API_KEY",
                "model": "claude-sonnet-4-6",
            },
            "openai_compat": {
                "kind": "openai_compat",
                "base_url": "https://api.openai.com/v1",
                "api_key_env": "OPENAI_API_KEY",
                "model": "gpt-5.2",
            },
            "gemini_native": {
                "kind": "gemini_native",
                "base_url": "https://generativelanguage.googleapis.com",
                "api_key_env": "GEMINI_API_KEY",
                "model": "gemini-2.5-pro",
            },
            "ollama": {
                "kind": "openai_compat",
                "base_url": "http://127.0.0.1:11434/v1",
                "api_key_env": "OLLAMA_API_KEY",
                "key_optional": True,
                "model": "llama3:70b",
            },
        },
        "allow": ["anthropic_native", "openai_compat", "gemini_native", "ollama"],
    }
    return cfg


def _designate(cfg: C.GlobalConfig, pos: str, provider: str) -> C.GlobalConfig:
    bp.designate(cfg, pos, provider)
    return cfg


@pytest.fixture
def brake_env(tmp_path, monkeypatch):
    pfile = tmp_path / "brain_posture"
    cfile = tmp_path / "config.json"
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(C, "GLOBAL_CONFIG_DIR", tmp_path)
    monkeypatch.setattr(C, "GLOBAL_CONFIG_FILE", cfile)
    monkeypatch.setattr(bp, "_posture_path", lambda: pfile)
    monkeypatch.setenv("XLII_BRAIN_POSTURE_FILE", str(pfile))
    monkeypatch.delenv("XLII_BRAIN_POSTURE", raising=False)
    monkeypatch.setenv("XLII_POWER_FILE", str(tmp_path / "power"))
    monkeypatch.delenv("XLII_HOUSE_METER", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-oai-test")
    monkeypatch.setenv("GEMINI_API_KEY", "sk-gem-test")
    monkeypatch.setattr("xlii.power.audit", lambda actor, decision: None)
    return pfile, cfile


def _scripted_backend(label: str, model: str, replies: list):
    calls: list[dict] = []
    queue = list(replies)

    class _Backend:
        replays_reasoning_content = False
        pricing = None
        cache_notice = ""
        last_effort = None

        def __init__(self):
            self.label = label
            self.model = model

        def allows_tool(self, name: str) -> bool:
            return True

        def stream(self, **kw):
            calls.append(kw)
            return queue.pop(0) if queue else (make_msg("done", None), None, False)

        def create(self, **kw):
            calls.append(kw)
            msg, _u, _s = queue.pop(0) if queue else (make_msg("done", None), None, False)
            usage = SimpleNamespace(prompt_tokens=10, completion_tokens=5, prompt_tokens_details=None, completion_tokens_details=None)
            if kw.get("stream"):
                delta = SimpleNamespace(content=msg.content, reasoning_content=None, tool_calls=None)
                return iter([
                    SimpleNamespace(
                        choices=[SimpleNamespace(delta=delta, finish_reason="stop", cut_off=None)],
                        usage=usage,
                    )
                ])
            return SimpleNamespace(
                choices=[SimpleNamespace(message=msg, finish_reason="stop")],
                usage=usage,
            )

    b = _Backend()
    b.calls = calls
    return b


def test_kernel_brake_stops_other_provider_turn_between_rounds_and_leaves_paranoid_provider_alone(brake_env, tmp_path, monkeypatch):
    """source: owner 2026-12-15 "yes to all three" + spec speak-easy #32 (posture 2026-12-15 18:40 CST §4: kernel brake stops a turn between rounds and before a second model call when flipped to paranoid on another provider, via posture file or xlii brain paranoid, and never stops a turn already on the paranoid provider)"""
    from xlii.cmds.brain import cmd_brain

    pfile, _cfile = brake_env
    _designate(_designate(_cfg(home="anthropic_native"), bp.ONE, "openai_compat"), bp.PARANOID, "ollama").save()
    live = C.GlobalConfig.load()

    # 1. Turn on provider A (anthropic_native) asks for a tool; flip to paranoid (B = ollama) during call 1.
    #    Tool must NOT run, no 2nd call reaches A, history holds matching tool result, turn ends with brake line.
    agent = make_agent(tmp_path / "p1", cfg=live)
    backend_a = _scripted_backend("anthropic_native", "claude-sonnet-4-6", [])
    agent.chat_backend = backend_a
    model_calls: list[int] = []
    tool_ran: list[str] = []

    def stream_flip_via_file(*a, **k):
        model_calls.append(1)
        if len(model_calls) == 1:
            pfile.write_text("paranoid\n", encoding="utf-8")
            return make_msg("", [("list_files", {})]), None, False
        return make_msg("should never happen", None), None, False

    agent._stream_orchestrator_iteration = stream_flip_via_file
    agent._execute_tool_batch = lambda tcs, *a, **k: tool_ran.append(tcs[0].function.name)

    reply, _dirty, _stats = agent.run_turn("check files")
    assert reply == "(turn stopped — the house was flipped to paranoid; the next turn goes to ollama)"
    assert len(model_calls) == 1 and tool_ran == []
    tool_msgs = [m for m in agent.history if m.get("role") == "tool"]
    assert len(tool_msgs) == 1 and "(stopped: the house was flipped to paranoid)" in tool_msgs[0]["content"]

    # 2. Same flip made by `xlii brain paranoid` (CLI handler), not direct file write; plus flip during tool
    #    execution so the pre-second-call check (_step > 1) stops before a 2nd model call goes out.
    pfile.write_text("multi\n", encoding="utf-8")
    agent2 = make_agent(tmp_path / "p2", cfg=live)
    agent2.chat_backend = _scripted_backend("anthropic_native", "claude-sonnet-4-6", [])
    calls2: list[int] = []

    def stream_two_steps(*a, **k):
        calls2.append(1)
        if len(calls2) == 1:
            return make_msg("", [("list_files", {})]), None, False
        return make_msg("second call should not happen", None), None, False

    def exec_that_flips_via_cli(tcs, *a, **k):
        agent2.history.append({"role": "tool", "tool_call_id": tcs[0].id, "content": "ok"})
        rc = cmd_brain(argparse.Namespace(words=["paranoid"], model="", lenient=False))
        assert rc == 0

    agent2._stream_orchestrator_iteration = stream_two_steps
    agent2._execute_tool_batch = exec_that_flips_via_cli

    reply2, _dirty2, _stats2 = agent2.run_turn("step twice")
    assert reply2 == "(turn stopped — the house was flipped to paranoid; the next turn goes to ollama)"
    assert len(calls2) == 1                                   # stopped before the second model call

    # 3. Same turn with paranoid designated to A (ollama == ollama): NOT stopped; tool runs and turn finishes.
    agent3 = make_agent(tmp_path / "p3", cfg=live)
    agent3.chat_backend = _scripted_backend("ollama", "llama3:70b", [])
    calls3: list[int] = []
    ran3: list[str] = []

    def stream_same_provider(*a, **k):
        calls3.append(1)
        if len(calls3) == 1:
            return make_msg("", [("list_files", {})]), None, False
        return make_msg("all done on ollama", None), None, False

    def exec_ok(tcs, *a, **k):
        ran3.append(tcs[0].function.name)
        agent3.history.append({"role": "tool", "tool_call_id": tcs[0].id, "content": "ok"})

    agent3._stream_orchestrator_iteration = stream_same_provider
    agent3._execute_tool_batch = exec_ok

    reply3, _dirty3, _stats3 = agent3.run_turn("work on paranoid provider")
    assert reply3 == "all done on ollama" and len(calls3) == 2 and ran3 == ["list_files"]

    # 4. xAI plane (chat_backend=None): stopped when paranoid is ollama, NOT stopped when paranoid is xai.
    xai_agent = SimpleNamespace(cfg=live, chat_backend=None)
    assert bp.brake(xai_agent) == "ollama"
    xai_cfg = _cfg(home="anthropic_native")
    xai_cfg.keys = [{"api_key": "xai-test", "label": "k1"}]
    _designate(xai_cfg, bp.PARANOID, "xai").save()
    assert bp.brake(SimpleNamespace(cfg=C.GlobalConfig.load(), chat_backend=None)) is None


def test_kernel_brake_stops_seat_run_and_headless_daemon_turn_in_another_process(brake_env, tmp_path, monkeypatch):
    """source: owner 2026-12-15 "yes to all three" + spec speak-easy #32 (posture 2026-12-15 18:40 CST §4: brake holds through seat_run and run_headless_turn standing in for the daemon)"""
    from tests.helpers import make_project
    from tests.test_seat_run import _roster, _ticket
    from xlii.agent_dispatch import run_headless_turn
    from xlii.turn_store import ask_session_turns_dir
    from xlii.cmds.brain import cmd_brain
    from xlii.job_board import JobBoard
    from xlii.seat_run import run_seat_ticket

    pfile, _cfile = brake_env
    _designate(_designate(_cfg(home="anthropic_native"), bp.ONE, "openai_compat"), bp.PARANOID, "ollama").save()
    live = C.GlobalConfig.load()

    # A. Through run_headless_turn (standing in for the daemon / phone turns)
    proj = make_project(tmp_path / "headless-proj", local_only=True)
    headless_calls: list[int] = []
    headless_tools: list[str] = []

    def fake_headless_stream(self, *a, **k):
        headless_calls.append(1)
        if len(headless_calls) == 1:
            assert cmd_brain(argparse.Namespace(words=["paranoid"], model="", lenient=False)) == 0
            return make_msg("", [("list_files", {})]), None, False
        return make_msg("must not run", None), None, False

    monkeypatch.setattr("xlii.agent.Agent._stream_orchestrator_iteration", fake_headless_stream)
    monkeypatch.setattr("xlii.agent.Agent._execute_tool_batch",
                        lambda self, tcs, *a, **k: headless_tools.append(tcs[0].function.name))
    events: list[dict] = []
    rc = run_headless_turn(
        project=proj,
        session_id="daemon-s1",
        prompt="check something",
        sink=events.append,
        cfg=live,
        chat_backend=_scripted_backend("anthropic_native", "claude-sonnet-4-6", []),
    )
    assert rc == 0 and len(headless_calls) == 1 and headless_tools == []
    turn_files = list(ask_session_turns_dir(proj, "daemon-s1").glob("*.md"))
    assert turn_files and any(
        "(turn stopped — the house was flipped to paranoid; the next turn goes to ollama)" in f.read_text(encoding="utf-8")
        for f in turn_files
    )

    # B. Through seat_run.run_seat_ticket (using real Agent.run_turn inside oneshot)
    pfile.write_text("multi\n", encoding="utf-8")
    _roster({"scribe": {"cap": "worker", "hire": "read", "brain": "gig:anthropic_native"}})
    board = JobBoard(tmp_path / "board")
    board.ensure()
    ticket = _ticket(assignee="scribe", task="summarize notes")
    board.post(ticket)
    seat_calls: list[int] = []
    seat_tools: list[str] = []

    def fake_seat_stream(self, *a, **k):
        seat_calls.append(1)
        if len(seat_calls) == 1:
            pfile.write_text("paranoid\n", encoding="utf-8")
            return make_msg("", [("list_files", {})]), None, False
        return make_msg("must not run", None), None, False

    monkeypatch.setattr("xlii.agent.Agent._stream_orchestrator_iteration", fake_seat_stream)
    monkeypatch.setattr("xlii.agent.Agent._execute_tool_batch",
                        lambda self, tcs, *a, **k: seat_tools.append(tcs[0].function.name))

    def real_agent_oneshot(persona, task, **kw):
        ag = make_agent(tmp_path / "seat-desk", cfg=live)
        ag.chat_backend = _scripted_backend("anthropic_native", "claude-sonnet-4-6", [])
        if kw.get("on_agent") is not None:
            kw["on_agent"](ag)
        reply, _d, _st = ag.run_turn(task)
        return reply

    report: dict = {}
    res = run_seat_ticket(ticket, live, board=board, oneshot=real_agent_oneshot, report=report)
    assert len(seat_calls) == 1 and seat_tools == []
    assert report["reply"] == "(turn stopped — the house was flipped to paranoid; the next turn goes to ollama)"
    assert "(turn stopped — the house was flipped to paranoid; the next turn goes to ollama)" in res.text


def test_point_1_multi_brain_busy_line_names_seats_own_brain_not_home_provider(brake_env, tmp_path):
    """source: spec speak-easy #32 (posture 2026-12-15 18:40 CST point 1: under multi-brain, a single running seat names its own brain resolved without posture, and multiple running seats say "the next turns go back to each seat's own brain", never the home provider)"""
    from tests.test_seat_run import _roster
    from tests.test_serve_face import _fake_state
    from xlii.chat_backend import resolve_gig_backend, resolve_home_backend
    from xlii.serve_face import FaceServer
    from xlii.serve_face.seat_turns import SeatTurn

    pfile, _cfile = brake_env
    _designate(_designate(_cfg(home="anthropic_native"), bp.ONE, "openai_compat"), bp.PARANOID, "ollama").save()
    _roster({
        "clerk": {"cap": "worker", "hire": "read", "brain": "gig:gemini_native"},
        "dj": {"cap": "worker", "hire": "read", "brain": "gig:openai_compat"},
    })
    pfile.write_text("one\n", encoding="utf-8")
    live = C.GlobalConfig.load()
    state = _fake_state(tmp_path)
    state.cfg = live
    state.agent.cfg = live
    state.agent.chat_backend = resolve_home_backend(live)
    server = FaceServer(boot=SimpleNamespace(state=state))
    sent: list[dict] = []
    server.send = sent.append

    # Single seat (clerk on gig:gemini_native, forced onto openai_compat under one-brain), home is anthropic_native.
    clerk = SeatTurn("clerk", "file this")
    clerk.agent = SimpleNamespace(
        session=SimpleNamespace(seat_name="clerk"),
        chat_backend=resolve_gig_backend(live, "gemini_native"),
    )
    server._seat_turns["clerk"] = clerk
    server._agent_running.set()
    server.set_brain_posture("multi")
    msg = [m["text"] for m in sent if m.get("type") == "meta_message"][-1]
    assert "anthropic_native" not in msg
    assert "the next goes to gemini_native." in msg

    # Two seats at work under one-brain -> pill pressed to multi-brain: generic multi-seat line, never home.
    pfile.write_text("one\n", encoding="utf-8")
    dj = SeatTurn("dj", "play a record")
    dj.agent = SimpleNamespace(
        session=SimpleNamespace(seat_name="dj"),
        chat_backend=resolve_gig_backend(live, "openai_compat"),
    )
    server._seat_turns["dj"] = dj
    sent.clear()
    server.set_brain_posture("multi")
    msg2 = [m["text"] for m in sent if m.get("type") == "meta_message"][-1]
    assert "anthropic_native" not in msg2
    assert "the next turns go back to each seat's own brain." in msg2


def test_point_2_paranoid_again_leaves_paranoid_turn_running_and_redesignating_stops_it(brake_env, tmp_path, monkeypatch):
    """source: spec speak-easy #32 (posture 2026-12-15 18:40 CST point 2: with the house in paranoid and a turn running on the paranoid provider, /brain paranoid again leaves the turn running and cancelled unset and says already paranoid; designating another provider for paranoid while it runs stops the turn)"""
    from tests.test_serve_face import _fake_state
    from xlii.chat_backend import resolve_gig_backend
    from xlii.panes.face_config import FaceConfigPane
    from xlii.repl_cmds import brain as brain_cmd
    from xlii.serve_face import FaceServer

    pfile, _cfile = brake_env
    _designate(_designate(_cfg(home="anthropic_native"), bp.ONE, "openai_compat"), bp.PARANOID, "ollama").save()
    pfile.write_text("paranoid\n", encoding="utf-8")
    live = C.GlobalConfig.load()

    state = _fake_state(tmp_path)
    state.cfg = live
    state.agent.cfg = live
    state.agent.chat_backend = resolve_gig_backend(live, "ollama")
    assert state.agent.chat_backend.label == "ollama"
    asked_cancel: list[str] = []
    state.agent.request_cancel = lambda: asked_cancel.append("cancel")
    server = FaceServer(boot=SimpleNamespace(state=state))
    server.send = lambda obj: None
    server._agent_running.set()

    # /brain paranoid again while running on ollama -> NOT stopped, cancelled unset, says already paranoid
    printed: list[str] = []
    ctx = {**server.state.as_context_dict(), "console": SimpleNamespace(print=lambda *a, **k: printed.append(str(a[0])))}
    brain_cmd.h_brain("/brain paranoid", ctx)
    assert asked_cancel == [] and not server._turn_cancelled.is_set()
    assert printed == ["brain posture is already paranoid (ollama)"]

    # Designate another provider (gemini_native) for paranoid in Config while that turn runs -> STOPS the turn
    monkeypatch.setattr("xlii.panes.face_config._state", lambda: server.state)
    pane = FaceConfigPane()
    pane.render()
    pane._set("posture:paranoid", "gemini_native")
    assert asked_cancel == ["cancel"] and server._turn_cancelled.is_set()
    assert bp.designation(C.GlobalConfig.load(), bp.PARANOID).provider == "gemini_native"


def test_point_3_flip_to_paranoid_or_one_leaves_owner_shell_line_alone(brake_env, tmp_path):
    """source: spec speak-easy #32 (posture 2026-12-15 18:40 CST point 3: a shell line the owner typed runs on _busy with no agent turn — pill to paranoid leaves the shell running to completion and says no Stopped; pill to one-brain says no turn running)"""
    from tests.test_serve_face import _fake_state
    from xlii.chat_backend import resolve_home_backend
    from xlii.serve_face import FaceServer
    from xlii.shell_run import capture

    pfile, _cfile = brake_env
    _designate(_designate(_cfg(home="anthropic_native"), bp.ONE, "openai_compat"), bp.PARANOID, "ollama").save()
    live = C.GlobalConfig.load()

    state = _fake_state(tmp_path)
    state.cfg = live
    state.agent.cfg = live
    state.agent.chat_backend = resolve_home_backend(live)
    server = FaceServer(boot=SimpleNamespace(state=state))
    sent: list[dict] = []
    server.send = sent.append

    # Hold a real shell line running via shell_run.capture on the hard-busy worker, with NO agent turn.
    shell_done: list = []
    shell_started = threading.Event()

    def run_shell():
        server._busy.set()
        shell_started.set()
        try:
            shell_done.append(capture("sleep 0.4 && echo still-alive", cwd=str(tmp_path), timeout=5))
        finally:
            server._busy.clear()

    t = threading.Thread(target=run_shell)
    t.start()
    assert shell_started.wait(timeout=5)
    time.sleep(0.08)                                          # let subprocess enter sleep

    # Pill to paranoid while shell runs -> shell finishes, message has NO "Stopped"
    server.set_brain_posture("paranoid")
    msg_p = [m["text"] for m in sent if m.get("type") == "meta_message"][-1]
    assert "Stopped" not in msg_p and "paranoid" in msg_p

    # Pill to one-brain while shell still runs -> message has NO "turn running"
    sent.clear()
    server.set_brain_posture("one")
    msg_o = [m["text"] for m in sent if m.get("type") == "meta_message"][-1]
    assert "turn running" not in msg_o and "one-brain" in msg_o

    t.join(timeout=5)
    assert len(shell_done) == 1 and shell_done[0].returncode == 0 and not shell_done[0].cancelled
    assert "still-alive" in shell_done[0].stdout


def test_small_notes_no_test_under_paranoid_and_failed_save_rolls_back_without_audit_or_test(brake_env, tmp_path, monkeypatch, capsys):
    """source: spec speak-easy #32 (posture 2026-12-15 18:40 CST small notes: designating under paranoid skips the test in both Config picker and xlii brain designate with the exact line; a failed save in the picker rolls back, writes no audit line, starts no test, and puts not saved: <reason> on the note row)"""
    from tests.test_serve_face import _fake_state
    from xlii.cmds.brain import cmd_brain
    from xlii.panes.face_config import FaceConfigPane

    pfile, _cfile = brake_env
    _designate(_designate(_cfg(home="anthropic_native"), bp.ONE, "openai_compat"), bp.PARANOID, "ollama").save()
    pfile.write_text("paranoid\n", encoding="utf-8")

    # 1. Under paranoid, designating sends NOTHING to any provider in both xlii brain designate and Config picker
    mint_calls: list[str] = []
    monkeypatch.setattr("xlii.chat_backend.mint_gig_backend", lambda cfg, name, **k: mint_calls.append(name))
    expected = "not tested: the house is paranoid; the daily brain test asks it once paranoid is off"

    assert bt.test_designation(C.GlobalConfig.load(), "gemini_native") == expected
    assert mint_calls == []

    rc = cmd_brain(argparse.Namespace(words=["designate", "one", "gemini_native"], model="", lenient=False))
    out = " ".join(capsys.readouterr().out.split())
    assert rc == 0 and expected in out and mint_calls == []

    state = _fake_state(tmp_path)
    state.cfg = C.GlobalConfig.load()
    monkeypatch.setattr("xlii.panes.face_config._state", lambda: state)
    pane = FaceConfigPane()
    pane.render()
    pane._set("posture:one", "openai_compat")
    assert pane._posture_test_thread is None
    assert expected in pane._posture_notice and "openai_compat" not in mint_calls

    # 2. Failed save in the picker: rolls back session copy, writes NO audit line, starts NO test, sets not saved: <reason>
    pfile.write_text("multi\n", encoding="utf-8")
    audits: list[tuple] = []
    tests_started: list[str] = []
    monkeypatch.setattr("xlii.power.audit", lambda actor, decision: audits.append((actor, decision)))
    monkeypatch.setattr("xlii.brain_test.test_designation", lambda c, p: (tests_started.append(p), "tested: answered")[1])
    monkeypatch.setattr(C.GlobalConfig, "save", lambda self: (_ for _ in ()).throw(OSError("disk full")))

    before_one = bp.designation(state.cfg, bp.ONE).provider
    pane2 = FaceConfigPane()
    pane2.render()
    pane2._set("posture:one", "gemini_native")
    assert bp.designation(state.cfg, bp.ONE).provider == before_one     # rolled back / untouched
    assert audits == []                                                 # no audit line written
    assert tests_started == [] and pane2._posture_test_thread is None   # no test started
    assert pane2._posture_notice == "not saved: disk full"
    pane2.render()
    note_rows = [r[1] for r in pane2._rows if r[0] == "posture_note"]
    assert note_rows and "not saved: disk full" in note_rows[0]


def test_a_failed_save_in_the_picker_puts_the_sessions_own_copy_back_when_that_copy_is_the_one_it_edited(brake_env, tmp_path, monkeypatch):
    """source: spec speak-easy #32 (posture 2026-12-15 18:40 CST, small notes: a failed save in the picker rolls the session's copy back, writes no audit line and starts no test). The picker edits a copy read fresh from the config file whenever that file is there, so the roll-back is at work only where the session's own copy is the one edited: a house whose config file is not there."""
    import copy

    from tests.test_serve_face import _fake_state
    from xlii.panes.face_config import FaceConfigPane

    pfile, cfile = brake_env
    pfile.write_text("multi\n", encoding="utf-8")
    state = _fake_state(tmp_path)
    state.cfg = _designate(_designate(_cfg(home="anthropic_native"), bp.ONE, "openai_compat"), bp.PARANOID, "ollama")
    assert not cfile.exists()                               # no config file: the picker edits the session's own copy
    monkeypatch.setattr("xlii.panes.face_config._state", lambda: state)
    audits: list[tuple] = []
    tests_started: list[str] = []
    monkeypatch.setattr("xlii.power.audit", lambda actor, decision: audits.append((actor, decision)))
    monkeypatch.setattr("xlii.brain_test.test_designation", lambda c, p: (tests_started.append(p), "tested: answered")[1])
    monkeypatch.setattr(C.GlobalConfig, "save", lambda self: (_ for _ in ()).throw(OSError("disk full")))
    before = copy.deepcopy(state.cfg.brain_posture)

    pane = FaceConfigPane()
    pane.render()
    pane._set("posture:one", "gemini_native")

    assert pane._posture_notice == "not saved: disk full"
    assert state.cfg.brain_posture == before                # the session's own copy is as it was before the pick
    assert bp.designation(state.cfg, bp.ONE).provider == "openai_compat"
    assert audits == [] and tests_started == [] and pane._posture_test_thread is None


def test_a_seat_run_the_brake_stops_is_filed_as_stopped_and_no_reader_takes_the_stop_line_for_its_answer(brake_env, tmp_path, monkeypatch):
    """source: invariant a seat run whose turn the brake stopped is never filed done, and its stop line is never handed on as the seat's reply"""
    import json

    from tests.test_seat_run import _roster, _ticket
    from xlii import radio
    from xlii import radio_interlude as ri
    from xlii.job_board import JobBoard
    from xlii.job_steps import parse_seat_answer
    from xlii.seat_run import run_seat_json, run_seat_ticket

    pfile, _cfile = brake_env
    _designate(_designate(_cfg(home="anthropic_native"), bp.ONE, "openai_compat"), bp.PARANOID, "ollama").save()
    live = C.GlobalConfig.load()
    line = "(turn stopped — the house was flipped to paranoid; the next turn goes to ollama)"
    _roster({"scribe": {"cap": "worker", "hire": "read", "brain": "gig:anthropic_native"},
             "dj": {"cap": "worker", "hire": "read", "brain": "gig:anthropic_native"}})
    board = JobBoard(tmp_path / "board")
    board.ensure()
    calls: list[int] = []

    def stream_that_flips(self, *a, **k):
        calls.append(1)
        pfile.write_text("paranoid\n", encoding="utf-8")     # the house is flipped while the seat's first call is out
        return make_msg("", [("list_files", {})]), None, False

    monkeypatch.setattr("xlii.agent.Agent._stream_orchestrator_iteration", stream_that_flips)
    monkeypatch.setattr("xlii.agent.Agent._execute_tool_batch", lambda self, tcs, *a, **k: None)

    def real_agent_oneshot(persona, task, **kw):
        ag = make_agent(tmp_path / "seat-desk", cfg=live)
        ag.chat_backend = _scripted_backend("anthropic_native", "claude-sonnet-4-6", [])
        if kw.get("on_agent") is not None:
            kw["on_agent"](ag)
        reply, _d, _st = ag.run_turn(task)
        return reply

    # The ticket: stopped, with why, and the kernel's line kept on its tape.
    ticket = _ticket(assignee="scribe", task="summarize notes")
    board.post(ticket)
    res = run_seat_ticket(ticket, live, board=board, oneshot=real_agent_oneshot, report={})
    assert len(calls) == 1
    assert (res.status, res.reason) == ("cancelled", "stopped: the house was flipped to paranoid")
    assert line in res.text

    # `xlii seat run --json`, the door every other process reads a seat through: no reply, and
    # the class that says try again.
    pfile.write_text("multi\n", encoding="utf-8")
    calls.clear()
    out = run_seat_json("dj", "give a break", live, oneshot=real_agent_oneshot, board=board)
    assert len(calls) == 1
    assert (out["status"], out["reply"], out["class"]) == ("cancelled", "", "transient")
    assert out["reason"] == "stopped: the house was flipped to paranoid"

    # A durable job's seat step waits and tries again; it does not go on with the line as the answer.
    ans = parse_seat_answer("dj", json.dumps(out) + "\n", "", 0)
    assert (ans.ok, ans.reply, ans.cls) == (False, "", "transient")

    # The radio's break is skipped; the line is never the copy to speak.
    monkeypatch.setattr(radio, "state_dir", lambda: tmp_path / "radio")
    cue = ri.InterludeCue(
        prev_track="/music/a.mp3", prev_artist="Sample Artist", prev_title="First Song",
        next_track="/music/b.mp3", next_artist="Sample Artist", next_title="Second Song",
        target_s=8, target_words_min=16, target_words_max=23, angle="band-oddity", vibe="mixed",
        source="folder Sample",
    )
    with pytest.raises(RuntimeError, match="dj interlude failed: seat dj cancelled: stopped: the house was flipped to paranoid"):
        ri.interlude_dj_process(
            cue, desk=str(tmp_path),
            runner=lambda argv, **kw: SimpleNamespace(returncode=0, stdout=json.dumps(out), stderr=""))


def test_the_brake_stops_a_turn_when_paranoid_has_no_provider_designated(brake_env, tmp_path):
    """source: invariant under paranoid no call goes to a provider that is not the paranoid one; with none designated, no provider is"""
    pfile, _cfile = brake_env
    _designate(_cfg(home="anthropic_native"), bp.ONE, "openai_compat").save()      # nothing designated for paranoid
    live = C.GlobalConfig.load()
    assert bp.current(live, bp.PARANOID) is None
    agent = make_agent(tmp_path / "desk", cfg=live)
    agent.chat_backend = _scripted_backend("anthropic_native", "claude-sonnet-4-6", [])
    calls: list[int] = []
    tools: list[str] = []

    def stream_that_flips(*a, **k):
        calls.append(1)
        pfile.write_text("paranoid\n", encoding="utf-8")       # the posture file alone says paranoid
        return make_msg("", [("list_files", {})]), None, False

    agent._stream_orchestrator_iteration = stream_that_flips
    agent._execute_tool_batch = lambda tcs, *a, **k: tools.append(tcs[0].function.name)
    reply, _dirty, _stats = agent.run_turn("look around")
    assert len(calls) == 1 and tools == []                        # no second call, and the tool did not run
    assert reply.startswith("(turn stopped — the house was flipped to paranoid")
    assert bp.brake(agent) == "undesignated"


def test_a_turn_through_the_home_backend_is_on_xai_whatever_its_keys_label_says(brake_env, tmp_path):
    """source: spec speak-easy #32 (posture 2026-12-15 18:40 CST: an agent on xAI's own plane is on the paranoid provider only if paranoid is designated to xai; a turn already on the paranoid provider is never stopped). The home backend wraps xAI's clients and carries the key's label, not a provider's name."""
    from xlii.chat_backend import HomeBackend

    pfile, _cfile = brake_env
    home = HomeBackend(SimpleNamespace(label="k1"))
    assert home.label == "k1"
    cfg = _cfg(home="anthropic_native")
    cfg.keys = [{"api_key": "xai-test", "label": "k1"}]
    _designate(_designate(cfg, bp.ONE, "openai_compat"), bp.PARANOID, "xai").save()
    agent = make_agent(tmp_path / "desk", cfg=C.GlobalConfig.load())
    pfile.write_text("paranoid\n", encoding="utf-8")
    assert bp.brake(agent, backend=home) is None                  # paranoid is xai, the turn is on xai: left alone
    agent.chat_backend = home
    assert bp.brake(agent) is None                                # the same when the kernel names no backend

    _designate(agent.cfg, bp.PARANOID, "ollama")
    assert bp.brake(agent, backend=home) == "ollama"              # paranoid is another provider: stopped


def test_worker_loop_brakes_within_one_round_and_parent_is_told_plainly(brake_env, tmp_path, monkeypatch):
    """source: owner 2026-12-16 "yes to both on the brake" (speak-easy #32: worker loop checks paranoid brake before every call and before tool execution; stopped worker never returns brake line as a completed worker answer)"""
    from tests.helpers import make_project
    from tests.test_seat_run import _roster, _ticket
    from xlii import agent_dispatch as ad
    from xlii import coding_router as cr
    from xlii import job_run, loop_verdict, seat_run, worker_agent
    from xlii.farm import Budget, Ticket
    from xlii.job_board import JobBoard

    pfile, _cfile = brake_env
    _designate(_designate(_cfg(home="anthropic_native"), bp.ONE, "openai_compat"), bp.PARANOID, "ollama").save()
    live = C.GlobalConfig.load()
    proj = make_project(tmp_path / "wproj", local_only=True)

    # 1. Worker on another provider, house flipped to paranoid during call 1:
    #    must NOT run tool or make a 2nd call; returns brake sentinel (not "worker done").
    pfile.write_text("multi\n", encoding="utf-8")
    tool_ran: list[str] = []
    w_calls: list[int] = []

    class _FlipOnCall1Backend:
        label = "anthropic_native"
        model = "claude-sonnet-4-6"
        replays_reasoning_content = False
        pricing = None

        def allows_tool(self, name: str) -> bool:
            return True

        def create(self, **kw):
            w_calls.append(1)
            usage = SimpleNamespace(prompt_tokens=10, completion_tokens=5)
            if len(w_calls) == 1:
                pfile.write_text("paranoid\n", encoding="utf-8")
                return SimpleNamespace(
                    choices=[SimpleNamespace(message=make_msg("", [("list_files", {})]), finish_reason="tool_calls")],
                    usage=usage,
                )
            return SimpleNamespace(
                choices=[SimpleNamespace(message=make_msg("worker done", None), finish_reason="stop")],
                usage=usage,
            )

    monkeypatch.setitem(worker_agent.WORKER_REGISTRY, "list_files", lambda ctx, args: (tool_ran.append("list_files"), SimpleNamespace(content="ok", is_error=False))[1])
    w1 = worker_agent.WorkerAgent(
        clients=SimpleNamespace(label="k1"),
        project=proj,
        cfg=live,
        chat_backend=_FlipOnCall1Backend(),
    )
    text1, stats1 = w1.run("inspect repo")
    assert len(w_calls) == 1 and stats1.iterations == 1
    assert tool_ran == []
    assert worker_agent.is_brake_stopped(text1)
    assert "ollama" in text1

    # 2. Worker already in paranoid before call 1 -> sends 0 calls at all.
    w_calls_pre: list[int] = []
    pre_backend = _scripted_backend("anthropic_native", "claude-sonnet-4-6", [(make_msg("must not run", None), None, False)])
    w2 = worker_agent.WorkerAgent(
        clients=SimpleNamespace(label="k1"),
        project=proj,
        cfg=live,
        chat_backend=pre_backend,
    )
    text2, stats2 = w2.run("inspect repo")
    assert len(pre_backend.calls) == 0 and stats2.iterations == 0
    assert worker_agent.is_brake_stopped(text2)
    assert len(w_calls_pre) == 0

    # 3. Worker already on the paranoid provider (ollama) -> runs to completion untouched.
    ok_backend = _scripted_backend("ollama", "llama3:70b", [(make_msg("all clear on ollama", None), None, False)])
    w3 = worker_agent.WorkerAgent(
        clients=SimpleNamespace(label="k1"),
        project=proj,
        cfg=live,
        chat_backend=ok_backend,
    )
    text3, stats3 = w3.run("inspect repo")
    assert text3 == "all clear on ollama" and stats3.iterations == 1 and len(ok_backend.calls) == 1

    # 4. Parent turn calling dispatch_subagent (parent on paranoid provider ollama, hired gig worker on anthropic_native):
    #    parent is told plainly that the worker was stopped and why (error result, never a completed worker answer).
    live.gigwork.setdefault("defaults", {})["allow"] = ["anthropic_native", "ollama"]
    parent = make_agent(tmp_path / "parent-proj", cfg=live)
    parent.chat_backend = _scripted_backend("ollama", "llama3:70b", [])
    gig_b = _scripted_backend("anthropic_native", "claude-sonnet-4-6", [(make_msg("must not run", None), None, False)])
    monkeypatch.setattr("xlii.chat_backend.resolve_gig_backend", lambda cfg, name: gig_b)
    out_text, wcall = parent._run_worker({"task": "check files", "gig": "anthropic_native"})
    assert len(gig_b.calls) == 0 and wcall.iterations == 0
    assert ad.worker_result_is_error(out_text) is True
    assert "stopped" in out_text.lower() and "paranoid" in out_text.lower() and "ollama" in out_text
    assert not out_text.startswith("---")

    # 5. Downstream worker callers never file a braked worker as done / PASS:
    #    - jam member records error (not ok, never merged as a completed answer)
    from xlii import jam as jam_mod
    jm = jam_mod._run_member(
        jam_mod.JamMember(backend="anthropic_native", kit="explore"),
        "summarize",
        plane=jam_mod._Plane(brain="gig:anthropic_native", clients=SimpleNamespace(label="k1"), backend=pre_backend, model="claude-sonnet-4-6", pooled=False),
        project=proj,
        cfg=live,
        subscribed_plugins=(),
        pool=None,
        context=None,
    )
    assert jm.ok is False and "paranoid" in jm.error and jm.text == ""

    #    - loop_verdict reads it as inconclusive
    v = loop_verdict.parse_verdict(text2, judge="v", model="m")
    assert v.passed is False and v.signature == "inconclusive|paranoid-brake"

    #    - job_run files JobResult as cancelled with paranoid reason
    from xlii.farm import Workplace
    live.jobs = {"offers": ["explore"]}
    ft = Ticket(id="t-brake", job="explore", task="look around", workplace=Workplace(mode="brief"), budget=Budget(max_iters=3))
    jr = job_run.run_ticket(ft, live, node="sample-node", worker_factory=lambda cfg, proj_root, backend: w2)
    assert jr.status == "cancelled" and "paranoid" in jr.reason

    #    - seat_run borrowed path files ticket as cancelled with paranoid reason
    _roster({"scribe": {"cap": "worker", "hire": "read", "lend": True, "brain": "gig:anthropic_native"}})
    board = JobBoard(tmp_path / "b-board")
    board.ensure()
    bt = _ticket(assignee="scribe", task="summarize")
    bt.borrowed = True
    board.post(bt)
    sr = seat_run.run_seat_ticket(
        bt, live, board=board,
        worker_factory=lambda cfg, wp, backend: w2,
    )
    assert sr.status == "cancelled" and "paranoid" in sr.reason

    #    - coding_router returns an error LaneOutcome (not a text answer)
    monkeypatch.setattr(cr, "_pool", lambda cfg: SimpleNamespace(
        acquire=lambda: SimpleNamespace(label="k1"),
        report_success=lambda c: None,
        report_auth_failure=lambda c: None,
    ))
    monkeypatch.setattr("xlii.worker_agent.WorkerAgent.run", lambda self, *a, **k: (text2, worker_agent.CallStats()))
    lo = cr.run_pool_lane("pool", "check", cfg=live, mode="read", root=tmp_path / "wproj", permission="read", kind="read")
    assert lo.error and "paranoid" in lo.error and lo.text == ""


def test_brake_stands_before_first_call_for_hired_planner_and_keeps_history_valid(brake_env, tmp_path):
    """source: owner 2026-12-16 "yes to both on the brake" (speak-easy #32: brake runs before step 1 so a hired planner or any routing miss sends zero calls under paranoid and keeps history API-valid)"""
    from xlii.mode_controller import PlanController

    pfile, _cfile = brake_env
    _designate(_designate(_cfg(home="anthropic_native"), bp.ONE, "openai_compat"), bp.PARANOID, "ollama").save()
    pfile.write_text("paranoid\n", encoding="utf-8")
    live = C.GlobalConfig.load()

    # 1. Plan session whose hired planner is on anthropic_native while house is in paranoid (ollama):
    #    must send ZERO calls to anthropic_native, return brake line at once, and leave history clean.
    agent = make_agent(tmp_path / "plan-proj", cfg=live)
    agent.chat_backend = _scripted_backend("ollama", "llama3:70b", [])
    hired = _scripted_backend(
        "anthropic_native", "claude-sonnet-4-6",
        [(make_msg("should never be sent", None), None, False)],
    )
    pc = PlanController(chat_backend=hired)
    agent.active_mode = pc
    before_len = len(agent.history)

    reply, _dirty, stats = agent.run_turn("draft the plan")
    assert len(hired.calls) == 0
    assert stats.orch.iterations == 0
    assert reply == "(turn stopped — the house was flipped to paranoid; the next turn goes to ollama)"
    assert len(agent.history) == before_len  # unanswered user message rolled back cleanly

    # 2. Hired planner ALREADY on the paranoid provider (ollama) -> runs normally on step 1.
    hired_ok = _scripted_backend(
        "ollama", "llama3:70b",
        [(make_msg("plan written on ollama", None), None, False)],
    )
    agent.active_mode = PlanController(chat_backend=hired_ok)
    reply_ok, _dirty_ok, stats_ok = agent.run_turn("draft the plan now")
    assert len(hired_ok.calls) == 1
    assert stats_ok.orch.iterations == 1
    assert reply_ok == "plan written on ollama"


def test_deep_search_files_a_braked_investigator_as_a_failed_sub_query(brake_env, tmp_path, monkeypatch):
    """source: owner 2026-12-16 "yes to both on the brake" (speak-easy #32: a stopped worker's line is never taken as its answer; here, never filed as a deep search's finding)"""
    from tests.helpers import make_project
    from xlii import deep_search as ds

    pfile, _cfile = brake_env
    _designate(_designate(_cfg(home="anthropic_native"), bp.ONE, "openai_compat"), bp.PARANOID, "ollama").save()
    pfile.write_text("paranoid\n", encoding="utf-8")
    live = C.GlobalConfig.load()
    proj = make_project(tmp_path / "wproj", local_only=True)
    sq = ds.SubQuery(query="what changed", kind=ds.KIND_INVESTIGATE)

    # the home plane: a worker on xAI's own plane while paranoid is designated elsewhere
    home = ds._make_default_investigate(SimpleNamespace(label="k1", chat=None), live, proj, None)
    f = home(sq)
    assert f.ok is False and f.text == ""
    assert "paranoid" in f.error and "ollama" in f.error

    # a hired investigator on another provider: stopped the same way, with nothing sent
    gig_b = _scripted_backend("anthropic_native", "claude-sonnet-4-6", [(make_msg("must not run", None), None, False)])
    live.gigwork.setdefault("defaults", {})["allow"] = ["anthropic_native", "ollama"]
    monkeypatch.setattr("xlii.chat_backend.resolve_gig_backend", lambda cfg, name: gig_b)
    hired = ds._make_default_investigate(
        SimpleNamespace(label="k1", chat=None), live, proj, None, gig="anthropic_native",
    )
    g = hired(sq)
    assert len(gig_b.calls) == 0
    assert g.ok is False and g.text == ""
    assert "paranoid" in g.error and "ollama" in g.error


def _paranoid_swarm_house(brake_env, tmp_path):
    """Paranoid designated to ollama, a real project, and a key pool whose clients reach nothing."""
    from xlii.config import ProjectConfig

    pfile, _cfile = brake_env
    _designate(_designate(_cfg(home="anthropic_native"), bp.ONE, "openai_compat"), bp.PARANOID, "ollama").save()
    pfile.write_text("paranoid\n", encoding="utf-8")
    root = tmp_path / "wproj"
    (root / ".xlii").mkdir(parents=True)
    proj = ProjectConfig(project_root=root, name="p", collection_id="c", created_at="now")
    reported: list[str] = []
    pool = SimpleNamespace(
        acquire=lambda: SimpleNamespace(label="k1", chat=None),
        report_success=lambda c: reported.append(c.label),
        report_auth_failure=lambda c: None,
    )
    return C.GlobalConfig.load(), proj, pool, reported


def test_swarm_merge_agent_stopped_by_the_brake_resolves_nothing(brake_env, tmp_path):
    """source: owner 2026-12-16 "yes to both on the brake" (speak-easy #32: a stopped worker's line is never taken as its answer; here, never written as a merged file's content)"""
    from xlii import swarm

    live, proj, pool, reported = _paranoid_swarm_house(brake_env, tmp_path)
    wt = tmp_path / "integration"
    wt.mkdir()
    out = swarm._resolve_with_merge_agent(
        integration_wt=wt, relpath="notes.txt", base="HEAD", ours_commit="HEAD", theirs_branch="HEAD",
        intent_ours="one", intent_theirs="two", pool=pool, project=proj, cfg=live,
    )
    assert out is None          # None is "not resolved": integrate_workers aborts the merge
    assert reported == []       # a key that sent nothing has proven nothing


def test_swarm_writer_stopped_by_the_brake_fails_and_is_not_committed(brake_env, tmp_path, monkeypatch):
    """source: owner 2026-12-16 "yes to both on the brake" (speak-easy #32: a stopped worker is never filed as done; here, a swarm writer's half-done tree is never committed)"""
    from xlii import swarm

    live, proj, pool, reported = _paranoid_swarm_house(brake_env, tmp_path)
    wt = tmp_path / "wt0"
    wt.mkdir()
    commits: list[int] = []
    monkeypatch.setattr(swarm, "_worker_commit", lambda worktree, **kw: commits.append(kw["index"]))
    spec = swarm.WorkerSpec(index=0, task="add a line", worktree=wt, branch="swarm/w0")
    errors = swarm.dispatch_writers(
        pool=pool, project=proj, cfg=live, swarm=swarm.SwarmState(workers=[spec]), loop_id="L1",
        tasks=["add a line"], lock_tests=False, yolo=False, commit_mode="each", max_workers=1,
        subscribed_plugins=[],
    )
    assert len(errors) == 1 and "paranoid" in errors[0] and "ollama" in errors[0]
    assert spec.status == "failed"
    assert commits == []        # the stopped writer's tree is not committed
    assert reported == []       # a key that sent nothing has proven nothing
