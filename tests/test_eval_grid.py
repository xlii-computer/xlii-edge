"""The evaluate grid — a spreadsheet whose formula engine is the evaluator."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from xlii import evaluator as ev
from xlii.grid_form import form_spec, grid_result_payload, render_form_html


@pytest.fixture
def fake_backend():
    calls = []

    class Fake:
        def evaluate(self, state, questions, *, model="", timeout=30):
            calls.append({"state": state, "questions": questions})
            return {"answers": {k: {"score": 5.0 + i, "confidence": 0.8}
                                for i, k in enumerate(questions)},
                    "usage": {"input_tokens": 10, "output_tokens": 2}}

    ev.register_backend("fake-grid", Fake())
    prev = ev._BACKENDS.get(ev.DEFAULT_BACKEND)
    ev._BACKENDS[ev.DEFAULT_BACKEND] = ev._BACKENDS["fake-grid"]
    yield calls
    ev._BACKENDS[ev.DEFAULT_BACKEND] = prev
    ev._BACKENDS.pop("fake-grid", None)


def test_grid_payload_one_call_per_axis(fake_backend):
    """source: shape"""
    out = grid_result_payload(["endmill", "a banana"], ["sharpness", "sweetness"])
    assert len(fake_backend) == 2, "one evaluator call per axis"
    assert out["columns"] == ["sharpness", "sweetness"]
    assert [r["item"] for r in out["rows"]] == ["endmill", "a banana"]
    for row in out["rows"]:
        assert len(row["cells"]) == 2
        for cell in row["cells"]:
            assert isinstance(cell["score"], float)
            assert cell["conf"] == 0.8
    assert "2 item(s) x 2 axis(es)" in out["note"]


def test_grid_payload_axis_failure_lands_in_cells(fake_backend, monkeypatch):
    """source: shape"""
    real = ev._BACKENDS[ev.DEFAULT_BACKEND].evaluate
    state = {"n": 0}

    def flaky(s, q, *, model="", timeout=30):
        state["n"] += 1
        if state["n"] == 2:
            raise ev.EvaluatorError("HTTP 500: boom")
        return real(s, q, model=model, timeout=timeout)

    monkeypatch.setattr(ev._BACKENDS[ev.DEFAULT_BACKEND], "evaluate", flaky)
    out = grid_result_payload(["a"], ["good axis", "bad axis"])
    cells = out["rows"][0]["cells"]
    assert isinstance(cells[0]["score"], float)
    assert "boom" in cells[1]["error"], "a dead axis is a marked column, not a dead grid"


def test_form_spec_carries_html():
    """source: shape"""
    spec = form_spec()
    assert spec["plugin"] == "grid"
    assert "Evaluate grid" in spec["title"]
    assert "xlii-grid-run" in spec["html"]
    assert "xlii-grid-result" in spec["html"]
    # the law rides the form copy
    assert "threshold" in render_form_html(spec)


def test_pane_render_carries_the_form():
    """source: shape"""
    from xlii.panes.eval_grid import EvalGridPane

    pane = EvalGridPane("evalgrid://")
    rendered = pane.render()
    assert rendered.form is not None
    assert rendered.form["plugin"] == "grid"
    assert "evalgrid" in rendered.title


def test_registrations():
    """source: shape"""
    from xlii.face_panes.views import _HTML_SLOT_PANES, _SCHEME_TO_PANE, FACE_PANE_LABELS

    assert "evalgrid" in _HTML_SLOT_PANES
    assert _SCHEME_TO_PANE["grid"] == "evalgrid"
    assert "evalgrid" in FACE_PANE_LABELS
    from xlii.serve_face.glass import GLASS_FULL_VERBS, GLASS_PREVIEW_VERBS

    assert "grid_run" not in GLASS_FULL_VERBS, "paid grid stays off the phone glass"
    assert "grid_run" not in GLASS_PREVIEW_VERBS


def test_server_grid_run_dispatch(fake_backend, tmp_path):
    """source: shape"""
    from tests.test_serve_face import _fake_state
    from xlii.serve_face import FaceServer

    state = _fake_state(tmp_path)
    sent: list[dict] = []
    server = FaceServer(boot=SimpleNamespace(state=state))
    lock = threading.Lock()

    def _send(ev_):
        with lock:
            sent.append(ev_)

    server.send = _send  # type: ignore[method-assign]

    server._dispatch_client_message(
        "grid_run",
        {"type": "grid_run", "items": ["a", "b"], "axes": ["x"], "levels": ""},
        conn_glass=False, mode="code",
    )
    for _ in range(100):
        with lock:
            if any(e.get("type") == "grid_result" for e in sent):
                break
        time.sleep(0.05)
    results = [e for e in sent if e.get("type") == "grid_result"]
    assert results, "grid_result must arrive"
    r = results[-1]
    assert not r.get("error")
    assert r["columns"] == ["x"]
    assert [row["item"] for row in r["rows"]] == ["a", "b"]

    # missing input -> immediate honest error, no thread
    sent.clear()
    server._dispatch_client_message(
        "grid_run", {"type": "grid_run", "items": [], "axes": []},
        conn_glass=False, mode="code",
    )
    assert any("needs items" in (e.get("error") or "") for e in sent)


def test_open_pane_wire_verb_aliases_product_words(tmp_path):
    """source: shape
    '/panel grid' rides the client fast-path as a raw open_pane word — the
    server door must alias product words to pane ids (grid → evalgrid). The
    wire verb now rides deck.open_panel (panel-hub H6: every road is the
    takeover), so it takes over the tape's slot rather than calling open_pane
    directly — assert the aliased pane actually lands."""
    from tests.test_serve_face import _fake_state
    from xlii.serve_face import FaceServer

    state = _fake_state(tmp_path)
    sent: list[dict] = []
    server = FaceServer(boot=SimpleNamespace(state=state))
    server.send = sent.append  # type: ignore[method-assign]
    opened = []
    server.deck.open_panel = lambda pid, **kw: opened.append(pid) or True  # type: ignore[method-assign]
    server._dispatch_client_message(
        "open_pane", {"type": "open_pane", "pane": "grid"},
        conn_glass=False, mode="code",
    )
    assert opened == ["evalgrid"]


def test_deck_mounts_evalgrid_and_projects_the_form(tmp_path):
    """source: shape
    The path the face actually takes: /panel grid → deck.open_pane →
    addressing resolves evalgrid:// → EvalGridPane → form html on the wire.
    (Round 1 shipped without the provider: the deck mounted _FailedPane and
    the slot painted blank while the pane title smiled.)"""
    import tests.test_face_panes as T

    deck, _server, _state = T._deck(tmp_path)
    assert deck.open_pane("evalgrid")
    pane = deck._dock.slots.get("evalgrid")
    assert type(pane).__name__ == "EvalGridPane"
    ps = deck._project("evalgrid", pane)
    assert ps.form is not None
    assert len(ps.form.get("html") or "") > 1000


def test_grid_save_markdown_is_a_research_card():
    """source: shape"""
    from xlii.grid_form import grid_save_markdown

    name, md = grid_save_markdown({
        "columns": ["sharpness"], "note": "1 item(s) x 1 axis(es)",
        "rows": [{"item": "endmill", "cells": [{"score": 8.9, "conf": 0.95}]}],
        "inputs": {"levels": ""},
    })
    assert name.startswith("grid-") and name.endswith(".md")
    assert '"kind": "research-card"' in md
    assert '"source": "evalgrid"' in md
    assert "| endmill | 8.90 (0.95) |" in md
    assert "generic 1-10" in md


def test_grid_save_writes_artifact_and_emits_focusable_card(tmp_path):
    """source: shape"""
    from tests.test_serve_face import _fake_state
    from xlii.serve_face import FaceServer

    state = _fake_state(tmp_path)
    sent: list[dict] = []
    server = FaceServer(boot=SimpleNamespace(state=state))
    server.send = sent.append  # type: ignore[method-assign]
    server._dispatch_client_message(
        "grid_save",
        {"type": "grid_save", "columns": ["x"], "note": "",
         "rows": [{"item": "a", "cells": [{"score": 5.0, "conf": 0.5}]}],
         "inputs": {}},
        conn_glass=False, mode="code",
    )
    saved = [e for e in sent if e.get("type") == "grid_saved"]
    assert saved and not saved[-1].get("error")
    address = saved[-1]["address"]
    assert address.startswith("artifacts://grid-")
    files = list((tmp_path / ".xlii" / "artifacts").glob("grid-*.md"))
    assert len(files) == 1
    assert '"kind": "research-card"' in files[0].read_text()
    cards = [e for e in sent if e.get("type") == "file_out"]
    assert cards and cards[-1]["address"] == address, "the tape card carries focus"
