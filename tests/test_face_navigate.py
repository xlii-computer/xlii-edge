"""fix-pile 2026-11-09 item 6 — a form's `navigate` reopens the panel, never
an error.

The `↩ <panel>` button (`transcript.js _on_panel_return`) sends
``{type: "navigate", address}`` when the return pointer has an address but no
pane id. ``serve_face/server._dispatch_client_message`` had no branch for it,
so the tape showed ``unknown client message type: navigate`` in red after a
card's secret form submitted. The fix mirrors ``hub_open``: reopen the panel
through ``deck.open_from_hub``; a miss is accepted in silence (the Gate says
"without a word" — no ``error``, no ``meta_message``)."""

from __future__ import annotations

from types import SimpleNamespace

from tests.test_serve_face import _fake_state


def _server(tmp_path):
    from xlii.serve_face import FaceServer

    server = FaceServer(boot=SimpleNamespace(state=_fake_state(tmp_path)))
    sent: list[dict] = []
    server.send = sent.append  # type: ignore[method-assign]
    server._prefer_home_pack = lambda: None
    return server, sent


def test_navigate_with_an_open_address_reaches_the_deck_quietly(tmp_path):
    """source: live 2026-11-09 00:55 "unknown client message type: navigate" after /plugin call aws.set"""
    server, sent = _server(tmp_path)
    calls: list[str] = []
    server._deck = SimpleNamespace(open_from_hub=lambda address: calls.append(address) or True)
    server._dispatch_client_message(
        "navigate", {"type": "navigate", "address": "git://"},
        conn_glass=False, mode="full")
    assert calls == ["git://"]
    assert not [e for e in sent if e.get("type") == "error"]
    assert not any("unknown client message type" in str(e.get("text", "")) for e in sent)


def test_navigate_a_miss_or_a_bare_address_is_accepted_in_silence(tmp_path):
    """source: spec proposals/fix-pile-2026-11-09.md item 6"""
    server, sent = _server(tmp_path)
    calls: list[str] = []
    server._deck = SimpleNamespace(open_from_hub=lambda address: calls.append(address) or False)
    server._dispatch_client_message(
        "navigate", {"type": "navigate", "address": "nope://"},
        conn_glass=False, mode="full")
    server._dispatch_client_message(
        "navigate", {"type": "navigate"},
        conn_glass=False, mode="full")
    assert calls == ["nope://"]   # the bare message never even reaches the deck
    assert not [e for e in sent if e.get("type") == "error"]
    assert not [e for e in sent if e.get("type") == "meta_message"]
    assert not any("unknown client message type" in str(e.get("text", "")) for e in sent)
