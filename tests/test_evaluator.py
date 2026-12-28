"""The evaluator seam — calibrated judgment as a kernel primitive.

Open by construction: named backends behind one question/verdict contract
(jev/TypeSafe is backend #1, not the contract)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from xlii import evaluator as ev


@pytest.fixture
def fake_vault(monkeypatch, tmp_path):
    from cryptography.fernet import Fernet

    import xlii.vault as vault_mod

    monkeypatch.setattr(vault_mod, "VAULT_FILE", tmp_path / "vault.enc")
    monkeypatch.setattr(vault_mod, "KEY_FILE", tmp_path / ".vault-key")
    monkeypatch.setenv(vault_mod.ENV_VAR, Fernet.generate_key().decode())
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    return vault_mod


def _respond(monkeypatch, payload, capture=None):
    class _Resp:
        def __init__(self, body):
            self._body = body

        def read(self):
            return json.dumps(self._body).encode()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout=30):
        if capture is not None:
            capture["url"] = req.full_url
            capture["body"] = json.loads(req.data.decode())
            capture["auth"] = req.headers.get("Authorization", "")
        return _Resp(payload)

    monkeypatch.setattr(ev.urllib.request, "urlopen", fake_urlopen)


# --------------------------------------------------------------------------- #
#  key honesty
# --------------------------------------------------------------------------- #


def test_no_key_names_its_cause(fake_vault):
    """source: invariant no key names its cause"""
    with pytest.raises(ev.EvaluatorError, match="key not stored"):
        ev.evaluate("x", {"q": {"type": "noul", "instructions": "i",
                               "criteria": {}}})


def test_unreadable_vault_names_itself(monkeypatch):
    """source: shape"""
    import xlii.vault as vault_mod

    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    monkeypatch.setattr(vault_mod.Vault, "unlock", classmethod(
        lambda cls, **kw: (_ for _ in ()).throw(vault_mod.VaultError("decrypt failed"))))
    with pytest.raises(ev.EvaluatorError, match="vault unreadable"):
        ev.evaluate("x", {"q": {"type": "noul", "instructions": "i",
                               "criteria": {}}})


def test_env_key_fallback(fake_vault, monkeypatch):
    """source: spec proposals/jev.md (the evaluator seam, calibrated judgment as a kernel primitive)"""
    monkeypatch.setenv("TYPESAFE_API_KEY", "sk-env")
    cap = {}
    _respond(monkeypatch, {"model": "jev-1", "answers": {"q": {}}}, cap)
    out = ev.evaluate("x", {"q": {"type": "noul", "instructions": "i",
                                  "criteria": {}}})
    assert out["answers"] == {"q": {}}
    assert cap["auth"] == "Bearer sk-env"


# --------------------------------------------------------------------------- #
#  the rank workhorse
# --------------------------------------------------------------------------- #


def test_rank_builds_one_question_per_item(fake_vault, monkeypatch):
    """source: spec proposals/jev.md (the evaluator seam, calibrated judgment as a kernel primitive)"""
    monkeypatch.setenv("TYPESAFE_API_KEY", "sk")
    cap = {}
    _respond(monkeypatch, {"answers": {"a": {"score": 1.0}}}, cap)
    ev.rank('["endmill", "a banana"]', "usefulness in a shop")
    body = cap["body"]
    assert body["state"] == ["endmill", "a banana"]
    assert set(body["questions"]) == {"endmill", "a_banana"}
    for q in body["questions"].values():
        assert q["type"] == "score"
        assert q["criteria"] == list(ev.DEFAULT_LEVELS)


def test_rank_input_errors():
    """source: spec proposals/jev.md (the evaluator seam, calibrated judgment as a kernel primitive)"""
    with pytest.raises(ev.EvaluatorError, match="empty"):
        ev.parse_items("[]")
    with pytest.raises(ev.EvaluatorError, match="cap"):
        ev.parse_items(json.dumps(["x"] * (ev.MAX_RANK_ITEMS + 1)))
    with pytest.raises(ev.EvaluatorError, match="axis"):
        ev.build_rank_questions(["a"], "")


# --------------------------------------------------------------------------- #
#  the open seam
# --------------------------------------------------------------------------- #


def test_register_backend_and_resolve(monkeypatch):
    """source: spec proposals/jev.md (the evaluator seam, calibrated judgment as a kernel primitive)"""
    seen = {}

    class Fake:
        def evaluate(self, state, questions, *, model="", timeout=30):
            seen["state"] = state
            return {"answers": {"q": {"noul": 0.5}}}

    ev.register_backend("sample-eval", Fake())
    try:
        out = ev.evaluate("s", {"q": {"type": "noul", "instructions": "i",
                                      "criteria": {}}}, backend="sample-eval")
        assert out["answers"]["q"]["noul"] == 0.5
        assert seen["state"] == "s"
        # cfg knob resolves too
        cfg = SimpleNamespace(evaluator_backend="sample-eval")
        assert ev.get_backend(cfg=cfg) is ev.get_backend("sample-eval")
    finally:
        ev._BACKENDS.pop("sample-eval", None)


def test_unknown_backend_names_the_registry():
    """source: shape"""
    with pytest.raises(ev.EvaluatorError, match="typesafe"):
        ev.get_backend("nope")


def test_second_vendor_is_a_registration(fake_vault, monkeypatch):
    """source: shape
    The owner's openness requirement, as an equation: a System-One
    compatible vendor = TypeSafeBackend with its own url/ns/env."""
    monkeypatch.setenv("SAMPLE_EVAL_API_KEY", "sk-sample-eval")
    cap = {}
    _respond(monkeypatch, {"answers": {"q": {}}}, cap)
    ev.register_backend("sample-eval", ev.TypeSafeBackend(
        base_url="https://api.sample-eval.dev/v1/systemone",
        vault_ns="sample-eval", key_env="SAMPLE_EVAL_API_KEY"))
    try:
        ev.evaluate("x", {"q": {"type": "noul", "instructions": "i",
                               "criteria": {}}}, backend="sample-eval")
        assert cap["url"] == "https://api.sample-eval.dev/v1/systemone"
        assert cap["auth"] == "Bearer sk-sample-eval"
    finally:
        ev._BACKENDS.pop("sample-eval", None)
    monkeypatch.delenv("SAMPLE_EVAL_API_KEY", raising=False)


# --------------------------------------------------------------------------- #
#  the builtin tool
# --------------------------------------------------------------------------- #


def test_evaluate_tool_rank_shape(fake_vault, monkeypatch, tmp_path):
    """source: shape"""
    from tests.helpers import make_tool_ctx
    from xlii.tool_handlers import t_evaluate

    monkeypatch.setenv("TYPESAFE_API_KEY", "sk")
    _respond(monkeypatch, {"answers": {"a": {"score": 8.0, "confidence": 0.9}}})
    ctx = make_tool_ctx(tmp_path)
    res = t_evaluate(ctx, {"items": "a, b", "axis": "x"})
    assert not res.is_error
    assert '"score": 8.0' in res.content


def test_evaluate_tool_full_shape_and_errors(fake_vault, monkeypatch, tmp_path):
    """source: shape"""
    from tests.helpers import make_tool_ctx
    from xlii.tool_handlers import t_evaluate

    ctx = make_tool_ctx(tmp_path)
    res = t_evaluate(ctx, {})
    assert res.is_error and "items+axis" in res.content
    res = t_evaluate(ctx, {"state": "s", "questions": "[not json"})
    assert res.is_error and "not JSON" in res.content
    # no key -> honest tool error, never a crash
    res = t_evaluate(ctx, {"items": "a", "axis": "x"})
    assert res.is_error and "key not stored" in res.content


def test_evaluate_in_the_palettes():
    """source: shape"""
    from xlii import tools

    assert "evaluate" in {t.name for t in tools.BUILTIN_TOOLS}
    assert "evaluate" in tools.WORKER_REGISTRY
    assert "evaluate" in tools.PLAN_MODE_TOOLS
    assert "evaluate" in tools.PARALLEL_SAFE
    # the seat ROOM gets it via the house builder (worker-safe)
    session = SimpleNamespace(seat_room="sarah", seat_room_hire="read",
                              seat_room_conductor=False,
                              seat_room_plugins=False)
    from xlii.seat_room import seat_room_schemas

    assert "evaluate" in {s["function"]["name"]
                          for s in seat_room_schemas(session)}
