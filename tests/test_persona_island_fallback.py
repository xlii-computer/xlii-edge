"""A persona island degrades to LOCAL when cloud provisioning fails.

Live-fire 2026-09-23: `/chat mason` (a freshly installed stock seat) aborted
with `could not init persona project: UNAUTHENTICATED … bearer token` because
the management key was rejected. An island is memory, not a synced corpus —
a failed Collection provision must not refuse the room.
"""

from __future__ import annotations

import pytest

from xlii import sync
from xlii.session_boot import init_persona_project


def _fake_init(calls, *, cloud_error=None):
    def init_project(clients, root, *, name=None, local_only=False, **_):
        calls.append(local_only)
        if not local_only and cloud_error is not None:
            raise cloud_error
        return {"root": root, "name": name, "local_only": local_only}
    return init_project


def test_cloud_ok_is_the_normal_path(monkeypatch, tmp_path):
    """source: shape"""
    calls = []
    monkeypatch.setattr(sync, "init_project", _fake_init(calls))
    proj, note = init_persona_project(object, tmp_path,
                                      name="chat/mason", local_only=False)
    assert proj["local_only"] is False and note == "" and calls == [False]


def test_rejected_key_falls_back_to_a_local_island(monkeypatch, tmp_path):
    """source: shape"""
    calls = []
    err = RuntimeError('status = StatusCode.UNAUTHENTICATED\n'
                       'details = "Invalid bearer token."')
    monkeypatch.setattr(sync, "init_project", _fake_init(calls, cloud_error=err))
    proj, note = init_persona_project(object, tmp_path,
                                      name="chat/mason", local_only=False)
    assert proj["local_only"] is True
    assert calls == [False, True]
    assert "management key rejected" in note and "island is local" in note
    assert "\n" not in note   # one dry line, not a grpc dump


def test_pool_failure_also_falls_back(monkeypatch, tmp_path):
    """source: shape"""
    calls = []
    monkeypatch.setattr(sync, "init_project", _fake_init(calls))

    def boom():
        raise RuntimeError("no clients")
    proj, note = init_persona_project(boom, tmp_path, name="chat/x", local_only=False)
    assert proj["local_only"] is True and "no clients" in note


def test_local_home_never_touches_cloud(monkeypatch, tmp_path):
    """source: shape"""
    calls = []
    monkeypatch.setattr(sync, "init_project", _fake_init(calls))
    proj, note = init_persona_project(None, tmp_path, name="chat/x", local_only=True)
    assert calls == [True] and note == ""


def test_local_failure_still_raises(monkeypatch, tmp_path):
    """source: shape"""
    def init_project(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(sync, "init_project", init_project)
    with pytest.raises(OSError):
        init_persona_project(None, tmp_path, name="chat/x", local_only=True)


def test_lint_tool_description_names_project_packs():
    # Mojo answered "current packs: pack-check, plugin-md" off a stale L1
    # description — the schema must name the stock set AND the pack/promote loop.
    """source: shape"""
    from xlii.tool_schemas import tool_schemas

    desc = next(s["function"]["description"] for s in tool_schemas()
                if s["function"]["name"] == "lint")
    for word in ("shell-safety", "procedure-order", "turn-honesty",
                 ".xlii/packs/", "/promote"):
        assert word in desc
