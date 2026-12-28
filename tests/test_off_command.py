"""/off — leave every overlay/mode at once, incl. a locked seat room."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from tests.helpers import FakeConsole, make_agent
from xlii.mode_controller import OpsController
from xlii.repl_cmds import register_all
from xlii.repl_cmds.off import _off_handler
from xlii.roster import save_roster, validate

register_all()


@pytest.fixture
def cfg_env(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    return cfg_dir


def _ctx(tmp_path, persona=None):
    agent = make_agent(tmp_path)
    console = FakeConsole()
    state = SimpleNamespace(agent=agent, howto_mode=False, attached_docs=[],
                            cursor_sessions=None, persona=persona, console=console)
    return {"console": console, "agent": agent, "state": state}, agent, console


def test_off_clears_ops_and_howto(tmp_path, cfg_env):
    """source: shape"""
    ctx, agent, console = _ctx(tmp_path)
    agent.set_mode(OpsController())
    agent.session.howto_mode = True
    ctx["state"].howto_mode = True
    _off_handler("/off", ctx)
    assert agent.active_mode is None
    out = "\n".join(console.lines)
    assert "ops" in out and "howto" in out


def test_off_walks_out_of_a_seat_room(tmp_path, cfg_env, monkeypatch):
    """source: shape"""
    save_roster(validate({"v": 1, "seats": {
        "sarah": {"cap": "worker", "hire": "read", "brain": "pool"}}}))
    left = {"n": 0}
    monkeypatch.setattr("xlii.repl_cmds.switch.h_code",
                        lambda line, ctx: left.__setitem__("n", left["n"] + 1) or True)
    ctx, agent, console = _ctx(tmp_path, persona=SimpleNamespace(name="sarah"))
    agent.set_mode(OpsController())
    _off_handler("/off", ctx)
    assert left["n"] == 1, "/off exits the seat room through the /code door"
    assert agent.active_mode is None, "modes clear BEFORE the surface switch"
    out = "\n".join(console.lines)
    assert "sarah's room" in out and "ops" in out


def test_off_stays_put_in_default_persona_chat(tmp_path, cfg_env, monkeypatch):
    """source: invariant off stays put in default persona chat"""
    save_roster(validate({"v": 1, "seats": {
        "sarah": {"cap": "worker", "hire": "read", "brain": "pool"}}}))
    left = {"n": 0}
    monkeypatch.setattr("xlii.repl_cmds.switch.h_code",
                        lambda line, ctx: left.__setitem__("n", left["n"] + 1) or True)
    # the desk's mouth is not a seat — /off must not eject the chat
    ctx, _agent, console = _ctx(tmp_path, persona=SimpleNamespace(name="Nova"))
    _off_handler("/off", ctx)
    assert left["n"] == 0
    assert "nothing to leave" in "\n".join(console.lines)
