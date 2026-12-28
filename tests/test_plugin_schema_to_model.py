"""output: schema returns the typed body to the MODEL; output: raw does not.

The 2026-09-20 jev bug: jev.score computed the nouls but output:raw sent them to
the face only — the driving agent (Newton) got a receipt, couldn't threshold its
own scores. Schema is a typed, author-declared result, so it reaches the model;
raw (arbitrary/untrusted body) stays receipt-only (prompt-injection guard)."""

from __future__ import annotations

from types import SimpleNamespace

import xlii.plugin as P
import xlii.plugin_call as pc
from xlii.tool_handlers.plugins import t_plugin_call


_VERDICT = '{"model":"jev-1.13.0","answers":{"haas":{"type":"noul","noul":0.98}},"usage":{}}'


def _use_stock_jev(monkeypatch, *, output="schema"):
    """Serve the packaged stock jev.md (with the given output mode) regardless of
    whether jev is installed in this test env's config dir."""
    raw = P.stock_markdown("jev")
    if output != "schema":
        raw = raw.replace("output: schema", f"output: {output}")
    monkeypatch.setattr(P.Plugin, "exists", lambda self: True)
    monkeypatch.setattr(P.Plugin, "read_raw", lambda self: raw)
    # Pretend auth is satisfied (vault has the key) so the call reaches the HTTP
    # path instead of the jev.set face-form gate. t_plugin_call imports these from
    # xlii.plugin_form at call time, so patch them there. This test is about the
    # verdict-to-model routing, not auth.
    import xlii.plugin_form as PF
    monkeypatch.setattr(PF, "auth_form_target", lambda p: None)
    monkeypatch.setattr(PF, "action_needs_form", lambda action, params: False)


def _ctx():
    return SimpleNamespace(
        subscribed_plugins=["jev"],
        plan_mode=False,
        open_plugin_form=None,
        project=SimpleNamespace(project_root="/tmp", xli_dir="/tmp/.xlii"),
        cfg=SimpleNamespace(),
    )


def _score_args():
    return {"plugin": "jev", "action": "score", "params": {
        "state": "x",
        "questions": {"haas": {"type": "noul", "instructions": "cnc?",
                               "criteria": {"y": "cnc", "n": "no"}}},
    }}


def test_schema_verdict_reaches_the_model(monkeypatch):
    """source: spec proposals/done/plugin-deterministic-output.md (output: schema vs raw)"""
    _use_stock_jev(monkeypatch, output="schema")
    monkeypatch.setattr(pc, "execute_http_action",
                        lambda a, p, env=None, timeout=30: (200, _VERDICT, ""))
    res = t_plugin_call(_ctx(), _score_args())
    assert not res.is_error
    # The agent's tool result now carries the actual noul it needs to threshold.
    assert "0.98" in res.content
    assert "haas" in res.content


def test_raw_stays_receipt_only(monkeypatch):
    # Same call but jev.score forced to raw → body does NOT reach the model.
    """source: invariant raw stays receipt only"""
    _use_stock_jev(monkeypatch, output="raw")
    monkeypatch.setattr(pc, "execute_http_action",
                        lambda a, p, env=None, timeout=30: (200, _VERDICT, ""))
    res = t_plugin_call(_ctx(), _score_args())
    assert not res.is_error
    assert "0.98" not in res.content   # raw body withheld from the model
    assert "raw mode" in res.content   # just the receipt
