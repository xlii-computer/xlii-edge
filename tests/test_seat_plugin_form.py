"""A seat's plugin_call that needs a secret form (2026-11-08): inside the face
the owner's form opens; outside it the seat is told plainly that none did."""
from __future__ import annotations

from types import SimpleNamespace

from xlii.tool_handlers import plugins as P


def _action():
    return SimpleNamespace(id="login")


def test_without_a_face_the_seat_is_told_no_form_opened(monkeypatch):
    """source: owner 2026-11-08 screenshots — Courier said "a login form should be open on the face now" while none could open"""
    monkeypatch.setattr("xlii.plugin_form.form_spec", lambda pid, action, seed=None: {"plugin": pid})
    r = P._open_plugin_form(SimpleNamespace(), "bluesky_login", _action(), {})
    assert r.is_error and "NO form opened" in r.content
    assert "/plugin call bluesky_login.login" in r.content and "Do not say a form is open" in r.content


def test_inside_the_face_a_seat_turn_opens_the_owners_form(monkeypatch):
    """source: owner 2026-11-08 — "problems": the form must open for Courier's own turns at the desk"""
    monkeypatch.setattr("xlii.plugin_form.form_spec", lambda pid, action, seed=None: {"plugin": pid})
    opened = []
    P.set_process_form_hook(lambda spec: opened.append(spec) or True)
    r = P._open_plugin_form(SimpleNamespace(), "bluesky_login", _action(), {})
    assert not r.is_error and "form opened" in r.content and opened == [{"plugin": "bluesky_login"}]


def test_a_face_with_no_page_connected_does_not_claim_a_form(monkeypatch):
    """source: spec xlii/serve_face/plugins_mixin.py (the process hook answers True only when a page can show it)"""
    monkeypatch.setattr("xlii.plugin_form.form_spec", lambda pid, action, seed=None: {"plugin": pid})
    P.set_process_form_hook(lambda spec: False)
    r = P._open_plugin_form(SimpleNamespace(), "bluesky_login", _action(), {})
    assert r.is_error and "NO form opened" in r.content


def test_the_face_registers_its_opener_for_the_process(tmp_path):
    """source: spec xlii/serve_face/plugins_mixin.py _bind_plugin_form_hook"""
    from tests.test_image_preview import _server

    server, _sent = _server(tmp_path)
    server._bind_plugin_form_hook()
    assert callable(P._PROCESS_FORM_HOOK)
    server._client = None
    assert P._PROCESS_FORM_HOOK({"plugin": "x", "action": "y"}) is False
