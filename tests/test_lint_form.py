"""The lint desk form (L3) — two pointers, Run, findings render."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

from xlii.lint_form import form_spec, lint_result_payload


def test_form_spec_carries_html():
    """source: shape"""
    spec = form_spec()
    assert spec["plugin"] == "lint"
    assert "Lint" in spec["title"]
    assert "xlii-lint-run" in spec["html"]
    assert "xlii-lint-result" in spec["html"]
    # the two pointers are on the glass
    assert 'id="path"' in spec["html"] and 'id="comparison"' in spec["html"]


def test_payload_infers_and_names_the_comparison(tmp_path):
    """source: shape"""
    p = tmp_path / "deploy.sh"
    p.write_text("#!/bin/bash\nrm -rf build\n")
    out = lint_result_payload(str(p))
    assert out["comparison"] == "shell-safety"   # inferred, named honestly
    assert out["count"] >= 1
    assert any(f["rule_id"] == "require.rm" for f in out["findings"])
    row = out["findings"][0]
    assert set(row) == {"kind", "locator", "rule_id", "evidence", "pack_id"}


def test_payload_clean_artifact_is_zero_findings(tmp_path):
    """source: spec proposals/lint.md L3 (the lint desk form)"""
    p = tmp_path / "safe.sh"
    p.write_text("#!/bin/bash\nset -e\nrm stale\n")
    out = lint_result_payload(str(p))
    assert out["count"] == 0 and out["findings"] == []


def test_payload_no_path_errors():
    """source: spec proposals/lint.md L3 (the lint desk form)"""
    assert "error" in lint_result_payload("")


def test_payload_explicit_comparison_overrides_inference(tmp_path):
    """source: spec proposals/lint.md L3 (the lint desk form)"""
    p = tmp_path / "x.txt"
    p.write_text("nothing special")
    out = lint_result_payload(str(p), "shell-safety")
    assert out["comparison"] == "shell-safety"  # honored even though .txt


def test_pane_render_carries_the_form():
    """source: shape"""
    from xlii.panes.lint_pane import LintPane

    pane = LintPane("lint://")
    rendered = pane.render()
    assert rendered.form is not None
    assert rendered.form["plugin"] == "lint"
    assert "lint" in rendered.title
    # the caption lists the live comparison set
    assert any("shell-safety" in r.text for r in rendered.rows)


def test_deck_mounts_lint_and_projects_the_form(tmp_path):
    """source: shape"""
    import tests.test_face_panes as T

    deck, _server, _state = T._deck(tmp_path)
    assert deck.open_pane("lint")
    pane = deck._dock.slots.get("lint")
    assert type(pane).__name__ == "LintPane"
    ps = deck._project("lint", pane)
    assert ps.form is not None
    assert len(ps.form.get("html") or "") > 1000


def test_lint_pane_registered_in_views():
    """source: shape"""
    from xlii.face_panes.views import _HTML_SLOT_PANES, _SCHEME_TO_PANE, FACE_PANE_LABELS

    assert "lint" in _HTML_SLOT_PANES
    assert _SCHEME_TO_PANE.get("lint") == "lint"
    assert FACE_PANE_LABELS.get("lint") == "Lint"


def test_server_lint_run_dispatch(tmp_path):
    """source: shape"""
    from tests.test_serve_face import _fake_state
    from xlii.serve_face import FaceServer

    p = tmp_path / "deploy.sh"
    p.write_text("#!/bin/bash\nrm -rf build\n")
    state = _fake_state(tmp_path)
    sent: list[dict] = []
    lock = threading.Lock()

    def _send(ev):
        with lock:
            sent.append(ev)

    server = FaceServer(boot=SimpleNamespace(state=state))
    server.send = _send  # type: ignore[method-assign]
    server._dispatch_client_message(
        "lint_run", {"type": "lint_run", "path": str(p), "comparison": ""},
        conn_glass=False, mode="code",
    )
    for _ in range(100):
        with lock:
            if any(e.get("type") == "lint_result" for e in sent):
                break
        time.sleep(0.05)
    results = [e for e in sent if e.get("type") == "lint_result"]
    assert results and not results[-1].get("error")
    assert results[-1]["comparison"] == "shell-safety"
    assert results[-1]["count"] >= 1

    sent.clear()
    server._dispatch_client_message(
        "lint_run", {"type": "lint_run", "path": ""},
        conn_glass=False, mode="code",
    )
    assert any("point at a file" in (e.get("error") or "") for e in sent)


def test_lint_run_off_the_glass_allowlists():
    """source: shape"""
    from xlii.serve_face.glass import GLASS_FULL_VERBS, GLASS_PREVIEW_VERBS

    assert "lint_run" not in GLASS_FULL_VERBS   # a lint may hit the evaluator
    assert "lint_run" not in GLASS_PREVIEW_VERBS
