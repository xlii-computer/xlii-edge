"""Input builders — the INPUT twin of output_transforms (first: jev-rank).

Probed live 2026-09-20: an array state under ONE jev question returns a single
aggregate (confidence 0.0, flat probabilities) — per-item verdicts require one
named question per item, which a static task template cannot expand. The
builder does that loop; the task stays bind-not-compute.
"""

from __future__ import annotations

import json

import pytest

from xlii import plugin_call as pc
from xlii.plugin_builders import (
    DEFAULT_LEVELS,
    MAX_RANK_ITEMS,
    build_params,
)

# --------------------------------------------------------------------------- #
#  jev-rank unit
# --------------------------------------------------------------------------- #


def test_jev_rank_expands_one_question_per_item():
    """source: shape"""
    out = build_params("jev-rank", {
        "items": '["endmill", "a banana", "4140 steel"]',
        "axis": "usefulness in a machine shop",
    })
    assert out["state"] == ["endmill", "a banana", "4140 steel"]
    qs = out["questions"]
    assert set(qs) == {"endmill", "a_banana", "4140_steel"}
    for key, q in qs.items():
        assert q["type"] == "score"
        assert "usefulness in a machine shop" in q["instructions"]
        assert q["criteria"] == list(DEFAULT_LEVELS)


def test_jev_rank_comma_list_and_model_passthrough():
    """source: shape"""
    out = build_params("jev-rank", {
        "items": "endmill, drill , vise", "axis": "x", "model": "jev-2",
    })
    assert out["state"] == ["endmill", "drill", "vise"]
    assert out["model"] == "jev-2"


def test_jev_rank_object_items_get_index_keys():
    """source: shape"""
    items = [{"title": "A"}, {"title": "B"}]
    out = build_params("jev-rank", {"items": json.dumps(items), "axis": "x"})
    assert set(out["questions"]) == {"i1", "i2"}
    assert out["state"] == items


def test_jev_rank_duplicate_items_get_distinct_keys():
    """source: shape"""
    out = build_params("jev-rank", {"items": '["drill", "drill"]', "axis": "x"})
    assert set(out["questions"]) == {"drill", "drill_2"}


def test_jev_rank_custom_levels():
    """source: shape"""
    levels = ["1 - scrap", "2 - rework", "3 - ship"]
    out = build_params("jev-rank", {
        "items": '["a"]', "axis": "x", "levels": json.dumps(levels),
    })
    assert out["questions"]["a"]["criteria"] == levels


@pytest.mark.parametrize("params, needle", [
    ({"axis": "x"}, "items"),
    ({"items": "", "axis": "x"}, "items"),
    ({"items": "[]", "axis": "x"}, "empty"),
    ({"items": "[not json", "axis": "x"}, "bad JSON"),
    ({"items": '["a"]'}, "axis"),
    ({"items": '["a"]', "axis": "x", "levels": "[1, 2]"}, "levels"),
    ({"items": json.dumps(["x"] * (MAX_RANK_ITEMS + 1)), "axis": "x"}, "cap"),
])
def test_jev_rank_input_errors(params, needle):
    """source: shape"""
    with pytest.raises(ValueError, match=needle):
        build_params("jev-rank", params)


def test_unknown_builder_names_the_vocabulary():
    """source: shape"""
    with pytest.raises(ValueError, match="jev-rank"):
        build_params("nope", {})


# --------------------------------------------------------------------------- #
#  invoke_action wiring — declared params validate, built body goes to the wire
# --------------------------------------------------------------------------- #

_RANK_MD = """---
id: jev
name: Jev
effect: read-only
trust: subscription
auth_env_vars:
  - TYPESAFE_API_KEY
actions:
  - id: rank
    description: rank items
    method: POST
    url: https://api.typesafe.ai/v1/systemone
    headers:
      Authorization: "Bearer ${TYPESAFE_API_KEY}"
    input_builder: jev-rank
    params:
      items: {required: true, description: things}
      axis: {required: true, description: dimension}
      levels: {description: legend}
      model: {default: "jev-latest", description: tag}
    output: raw
---
x
"""


def test_invoke_action_sends_the_built_body(monkeypatch):
    """source: spec proposals/decision-plugins.md (the input builders, jev-rank)"""
    sent = {}

    def fake_http(action, params, **kw):
        sent["params"] = params
        return 200, '{"answers": {}}', ""

    monkeypatch.setattr(pc, "execute_http_action", fake_http)
    result = pc.invoke_action("jev", _RANK_MD, "rank",
                              {"items": '["endmill","drill"]', "axis": "sharpness"})
    assert result.ok
    assert sent["params"]["state"] == ["endmill", "drill"]
    assert set(sent["params"]["questions"]) == {"endmill", "drill"}
    # declared default rides through the builder
    assert sent["params"]["model"] == "jev-latest"


def test_invoke_action_reports_builder_error_not_crash(monkeypatch):
    """source: spec proposals/decision-plugins.md (the input builders, jev-rank)"""
    called = {"n": 0}

    def fake_http(action, params, **kw):
        called["n"] += 1
        return 200, "{}", ""

    monkeypatch.setattr(pc, "execute_http_action", fake_http)
    result = pc.invoke_action("jev", _RANK_MD, "rank",
                              {"items": "[broken", "axis": "x"})
    assert not result.ok
    assert "bad JSON" in result.error
    assert called["n"] == 0, "a builder error must never reach the wire"


def test_invoke_action_missing_declared_param(monkeypatch):
    """source: spec proposals/decision-plugins.md (the input builders, jev-rank)"""
    monkeypatch.setattr(pc, "execute_http_action",
                        lambda *a, **k: (200, "{}", ""))
    result = pc.invoke_action("jev", _RANK_MD, "rank", {"items": '["a"]'})
    assert not result.ok
    assert "axis" in result.error


def test_rank_renders_a_deterministic_table(monkeypatch):
    """source: shape
    The face showed a wrapped JSON blob — rank now renders schema-mode via
    flatten_map + lift + table, no writer model touching the verdict."""
    from pathlib import Path

    stock = Path(__file__).resolve().parent.parent / "xlii" / "stock_plugins" / "jev.md"
    body = json.dumps({
        "model": "jev-1.13.0",
        "answers": {
            "endmill": {"type": "score", "score": 8.95, "confidence": 0.98,
                        "legend": {}, "probabilities": {}},
            "a_banana": {"type": "score", "score": 0.14, "confidence": 0.94,
                         "legend": {}, "probabilities": {}},
        },
        "usage": {"input_tokens": 699, "output_tokens": 47},
    })
    monkeypatch.setattr(pc, "execute_http_action", lambda *a, **k: (200, body, ""))
    result = pc.invoke_action("jev", stock.read_text(), "rank",
                              {"items": '["endmill","a banana"]', "axis": "x"})
    assert result.ok
    text = result.user_text
    assert "endmill" in text and "a_banana" in text
    assert "8.95" in text and "0.14" in text
    assert "0.98" in text
    # rendered, not the raw blob
    assert '"answers"' not in text
