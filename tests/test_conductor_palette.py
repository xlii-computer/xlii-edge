"""Conductor palette — a seat that takes charge of the ACP harnesses.

A ``conductor`` seat gets the ``delegate_harness`` tool (drive cursor/claude/grok
over ACP); it is held back from every default/worker palette otherwise. The seat
stays read-only ITSELF — it delegates, it does not edit."""

from __future__ import annotations

from types import SimpleNamespace

from xlii.roster import Seat, validate
from xlii.seat_run import seat_run_schemas
from xlii import tool_schemas as TS


def _names(schemas):
    return {s["function"]["name"] for s in schemas}


def test_conductor_flag_round_trips_through_roster():
    """source: property conductor flag round trips through roster"""
    s = Seat(name="sarah", conductor=True, brain="gig:claude", hire="read")
    d = s.to_dict()
    assert d["conductor"] is True
    r = validate({"v": 1, "seats": {"sarah": d}, "max_open_house_jobs": 4})
    assert r.seats["sarah"].conductor is True


def test_non_conductor_flag_omitted_from_dict():
    """source: shape"""
    s = Seat(name="plain", brain="pool", hire="read")
    assert "conductor" not in s.to_dict()
    r = validate({"v": 1, "seats": {"plain": s.to_dict()}, "max_open_house_jobs": 4})
    assert r.seats["plain"].conductor is False


def test_conductor_palette_includes_delegate_harness():
    """source: shape"""
    names = _names(seat_run_schemas("read", conductor=True))
    assert "delegate_harness" in names


def test_plain_read_palette_excludes_delegate_harness():
    """source: shape"""
    names = _names(seat_run_schemas("read", conductor=False))
    assert "delegate_harness" not in names
    # default: conductor off
    assert "delegate_harness" not in _names(seat_run_schemas("read"))


def test_conductor_stays_read_only_itself():
    # The conductor delegates; it does not edit directly.
    """source: shape"""
    names = _names(seat_run_schemas("read", conductor=True))
    assert "edit_file" not in names
    assert "write_file" not in names
    assert "dispatch_subagent" not in names


def test_delegate_harness_held_back_from_default_and_worker_palettes():
    # Registered (dispatches) but never advertised by default.
    """source: shape"""
    assert TS.get_tool_fn("delegate_harness") is not None
    assert "delegate_harness" not in _names(TS.tool_schemas())
    assert "delegate_harness" not in TS.WORKER_REGISTRY
    assert "delegate_harness" in _names(TS.conductor_tool_schemas())


def test_delegate_harness_rejects_unknown_harness():
    """source: invariant delegate harness rejects unknown harness"""
    from xlii.tool_handlers.delegate import t_delegate_harness
    ctx = SimpleNamespace(project=SimpleNamespace(project_root="/tmp", xli_dir="/tmp/.xlii"))
    res = t_delegate_harness(ctx, {"harness": "not-a-harness", "task": "x"})
    assert res.is_error
    assert "harness must be one of" in res.content


def test_delegate_harness_requires_task():
    """source: invariant delegate harness requires task"""
    from xlii.tool_handlers.delegate import t_delegate_harness
    ctx = SimpleNamespace(project=SimpleNamespace(project_root="/tmp", xli_dir="/tmp/.xlii"))
    res = t_delegate_harness(ctx, {"harness": "cursor", "task": "  "})
    assert res.is_error
    assert "task is required" in res.content


def test_delegate_harness_drives_run_delegate_in_agent_mode(monkeypatch):
    # The key behavior: agent mode is NOT blocked (delegation != direct edit).
    """source: shape"""
    from xlii.tool_handlers import delegate as dh
    captured = {}

    def fake_run_delegate(name, task, **kw):
        captured["name"] = name
        captured["task"] = task
        captured["mode"] = kw.get("mode")
        return SimpleNamespace(error=None, text="did the thing", files_touched=["a.py"])

    monkeypatch.setattr("xlii.harness.delegate.run_delegate", fake_run_delegate)
    ctx = SimpleNamespace(project=SimpleNamespace(project_root="/tmp", xli_dir="/tmp/.xlii"))
    res = dh.t_delegate_harness(ctx, {"harness": "cursor", "task": "fix the bug", "mode": "agent"})
    assert not res.is_error
    assert captured["name"] == "cursor"
    assert captured["mode"] == "agent"  # agent mode allowed
    assert "did the thing" in res.content
    assert "touched 1 file" in res.content


# --- plugins palette (plugin_call opt-in — Newton driving jev) ---------------

def test_plugins_seat_gets_plugin_call():
    """source: shape"""
    names = _names(seat_run_schemas("read", plugins=True))
    assert "plugin_call" in names


def test_plain_seat_has_no_plugin_call():
    # No worker/house seat gets plugin_call unless flagged (worker=False default).
    """source: shape"""
    assert "plugin_call" not in _names(seat_run_schemas("read"))
    assert "plugin_call" not in _names(seat_run_schemas("write"))


def test_plugins_seat_stays_read_only_otherwise():
    """source: shape"""
    names = _names(seat_run_schemas("read", plugins=True))
    assert "plugin_call" in names
    assert "edit_file" not in names
    assert "write_file" not in names
    assert "dispatch_subagent" not in names


def test_plugins_flag_round_trips_through_roster():
    """source: property plugins flag round trips through roster"""
    from xlii.roster import Seat, validate
    s = Seat(name="newton", plugins=True, brain="pool", hire="read")
    d = s.to_dict()
    assert d["plugins"] is True
    r = validate({"v": 1, "seats": {"newton": d}, "max_open_house_jobs": 4})
    assert r.seats["newton"].plugins is True
    # a seat without the flag omits it and reads False
    plain = Seat(name="plain", brain="pool", hire="read")
    assert "plugins" not in plain.to_dict()
    r2 = validate({"v": 1, "seats": {"plain": plain.to_dict()}, "max_open_house_jobs": 4})
    assert r2.seats["plain"].plugins is False


def test_plugin_call_held_back_from_default_worker_palette():
    # plugin_call is registered (dispatches) + on the chat surface, but NOT in
    # the default worker/explore palette — only the plugins-flagged seat adds it.
    """source: shape"""
    import xlii.tool_schemas as TS
    assert TS.get_tool_fn("plugin_call") is not None
    assert "plugin_call" in TS.PLUGIN_SEAT_TOOLS
    assert "plugin_call" in _names(TS.seat_plugin_tool_schemas())
    # chat surface keeps it (not held back like conductor tools)
    assert "plugin_call" in _names(TS.tool_schemas())
