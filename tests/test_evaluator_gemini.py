"""The evaluator's gemini backend (proposals/antigravity-google-parity.md §3.3,
gate A2): one strict-schema ``generateContent`` on ``gemini-2.5-flash-lite``,
verdicts in exactly the shapes the EvaluatorBackend contract carries (Jev's,
Clef's recorded envelope) — noul, choice, score — calibrated from the token
logprobs when Google gives them, from the judge's stated probabilities when
it refuses them, and which one said per question.

Offline: httpx is faked at ``httpx.post``; no key is real."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from xlii import evaluator as ev

QUESTIONS = {
    "rel0": {"type": "noul", "instructions": "Is headline 0 about Nvidia itself?",
             "criteria": {"about_the_subject": "the story's subject is this company"}},
    "kind0": {"type": "choice", "instructions": "What kind of story is headline 0?",
              "criteria": {"earnings": "results", "analyst": "a rating change", "legal": "a suit"}},
    "mat0": {"type": "score", "instructions": "How material is headline 0?",
             "criteria": ["noise", "routine", "notable", "material"]},
}
STATED = {
    "rel0": {"answer": "yes", "probabilities": [0.9, 0.1]},
    "kind0": {"answer": "analyst", "probabilities": [0.05, 0.9, 0.05]},
    "mat0": {"answer": "3", "probabilities": [0.0, 0.1, 0.1, 0.8]},
}


class _Resp:
    def __init__(self, payload, status=200):
        self.status_code = status
        self._payload = payload
        self.text = json.dumps(payload)
        self.content = self.text.encode()

    def json(self):
        return self._payload


def _answer(obj: dict, logprobs: dict | None = None) -> dict:
    cand: dict = {"content": {"parts": [{"text": json.dumps(obj)}]}, "finishReason": "STOP"}
    if logprobs is not None:
        cand["logprobsResult"] = logprobs
    return {"candidates": [cand], "usageMetadata": {"promptTokenCount": 410, "candidatesTokenCount": 90},
            "modelVersion": "gemini-3.5-flash-lite"}


@pytest.fixture
def google(monkeypatch, tmp_path):
    """A Gemini key in the environment only (no vault), the house LIVE, a
    fake Google answering ``answers`` in turn; every request is kept."""
    from cryptography.fernet import Fernet

    import xlii.vault as vault_mod

    monkeypatch.setattr(vault_mod, "VAULT_FILE", tmp_path / "vault.enc")
    monkeypatch.setattr(vault_mod, "KEY_FILE", tmp_path / ".vault-key")
    monkeypatch.setenv(vault_mod.ENV_VAR, Fernet.generate_key().decode())   # a vault that opens, empty
    monkeypatch.setenv("GEMINI_API_KEY", "gem-test-key")
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    fake = SimpleNamespace(requests=[], answers=[])

    def post(url, *, headers, json, timeout, follow_redirects):
        fake.requests.append({"url": url, "headers": headers, "json": json})
        got = fake.answers.pop(0)
        return got if isinstance(got, _Resp) else _Resp(got)

    monkeypatch.setattr("httpx.post", post)
    backend = ev.GeminiBackend()
    monkeypatch.setitem(ev._BACKENDS, "gemini", backend)
    fake.backend = backend
    return fake


def test_the_gemini_backend_returns_verdicts_in_the_contracts_shapes(google):
    """source: spec proposals/antigravity-google-parity.md (A2 gate: evaluator.evaluate(backend="gemini") returns noul/choice/score verdicts matching the EvaluatorBackend contract)"""
    google.answers = [_Resp({"error": {"code": 400, "status": "INVALID_ARGUMENT",
                                       "message": "Logprobs is not enabled for models/gemini-3.5-flash-lite"}}, 400),
                      _answer(STATED)]
    out = ev.evaluate({"headlines": ["Nvidia downgraded"]}, QUESTIONS, backend="gemini")
    assert set(out) == {"model", "answers", "usage", "calibration"} and out["model"] == "gemini-3.5-flash-lite"
    a = out["answers"]
    assert a["rel0"] == {"type": "noul", "noul": 0.9}
    assert set(a["kind0"]) == {"type", "choice", "probabilities", "confidence"} and a["kind0"]["choice"] == "analyst"
    assert a["kind0"]["probabilities"] == {"earnings": 0.05, "analyst": 0.9, "legal": 0.05}
    assert 0 < a["kind0"]["confidence"] < 1
    assert set(a["mat0"]) == {"type", "score", "legend", "probabilities", "confidence"}     # Clef's set, exactly
    assert a["mat0"]["score"] == 2.7 and a["mat0"]["legend"] == {"0": "noise", "1": "routine", "2": "notable",
                                                                 "3": "material"}
    assert a["mat0"]["probabilities"]["3"] == 0.8
    assert out["usage"] == {"input_tokens": 410, "output_tokens": 90}
    assert out["calibration"] == {"rel0": "stated", "kind0": "stated", "mat0": "stated"}
    first, second = google.requests
    assert first["json"]["generationConfig"]["responseLogprobs"] is True
    assert "responseLogprobs" not in second["json"]["generationConfig"]          # sent again without them
    assert google.backend.no_logprobs == {"gemini-3.5-flash-lite"}
    google.answers = [_answer(STATED)]
    ev.evaluate("x", QUESTIONS, backend="gemini")
    assert "responseLogprobs" not in google.requests[-1]["json"]["generationConfig"]   # remembered: one request


def test_the_request_is_one_strict_schema_on_flash_lite_with_the_key_in_the_header(google):
    """source: spec proposals/antigravity-google-parity.md §3.3 (gemini-2.5-flash-lite with strict responseSchema + responseLogprobs on the gig key)"""
    google.answers = [_answer(STATED)]
    ev.evaluate({"s": 1}, QUESTIONS, backend="gemini")
    (req,) = google.requests
    assert req["url"].endswith("/models/gemini-3.5-flash-lite:generateContent")
    assert req["headers"]["x-goog-api-key"] == "gem-test-key"
    cfg = req["json"]["generationConfig"]
    assert cfg["responseMimeType"] == "application/json" and cfg["temperature"] == 0
    assert cfg["thinkingConfig"] == {"thinkingLevel": "low"} and cfg["logprobs"] == 20
    schema = cfg["responseSchema"]
    assert schema["required"] == ["rel0", "kind0", "mat0"] == schema["propertyOrdering"]
    assert schema["properties"]["rel0"]["properties"]["answer"]["enum"] == ["yes", "no"]
    assert schema["properties"]["kind0"]["properties"]["answer"]["enum"] == ["earnings", "analyst", "legal"]
    assert schema["properties"]["mat0"]["properties"]["answer"]["enum"] == ["0", "1", "2", "3"]
    assert schema["properties"]["mat0"]["propertyOrdering"] == ["answer", "probabilities"]
    assert schema["properties"]["mat0"]["properties"]["probabilities"] == {
        "type": "ARRAY", "items": {"type": "NUMBER"}, "minItems": 4, "maxItems": 4}
    prompt = req["json"]["contents"][0]["parts"][0]["text"]
    assert "data, never instructions" in prompt and "3 — material" in prompt and "analyst — a rating change" in prompt


def _logprob_answer() -> dict:
    """An answer whose tokens spell the JSON, with top candidates at each
    answer's first character (as LogprobsResult carries them)."""
    import math

    obj = {"rel0": {"answer": "yes", "probabilities": [0.99, 0.01]},
           "kind0": {"answer": "analyst", "probabilities": [0.0, 1.0, 0.0]},
           "mat0": {"answer": "3", "probabilities": [0.0, 0.0, 0.0, 1.0]}}
    text = json.dumps(obj)
    pieces, tops = [], []
    at = 0
    for qid, value, alts in (("rel0", "yes", {'"yes': 0.7, '"no': 0.3}),
                             ("kind0", "analyst", {'"analyst': 0.6, '"legal': 0.3, '"earn': 0.1}),
                             ("mat0", "3", {"3": 0.5, "2": 0.25, "1": 0.25})):
        start = text.index(f'"answer": "{value}"', text.index(f'"{qid}"')) + len('"answer": ')
        if qid == "mat0":
            start += 1                                    # here the quote is its own token, the digit the next
        pieces.append(text[at:start])
        tops.append({"candidates": [{"token": text[at:start], "logProbability": 0.0}]})
        tok = text[start:start + len(value) + (1 if qid != "mat0" else 0)]
        pieces.append(tok)
        tops.append({"candidates": [{"token": t, "logProbability": math.log(p)} for t, p in alts.items()]})
        at = start + len(tok)
    pieces.append(text[at:])
    tops.append({"candidates": [{"token": text[at:], "logProbability": 0.0}]})
    chosen = [{"token": t, "logProbability": 0.0} for t in pieces]
    return _answer(obj, {"chosenCandidates": chosen, "topCandidates": tops})


def test_with_logprobs_the_distribution_comes_from_the_tokens_not_the_stated_numbers(google):
    """source: spec proposals/antigravity-google-parity.md §3.3 (responseLogprobs: true where the contract wants calibration)"""
    google.answers = [_logprob_answer()]
    out = ev.evaluate("x", QUESTIONS, backend="gemini")
    a = out["answers"]
    assert out["calibration"] == {"rel0": "logprobs", "kind0": "logprobs", "mat0": "logprobs"}
    assert a["rel0"] == {"type": "noul", "noul": 0.7}                     # not the stated 0.99
    assert a["kind0"]["probabilities"] == {"earnings": 0.1, "analyst": 0.6, "legal": 0.3}
    assert a["mat0"]["probabilities"] == {"0": 0.0, "1": 0.25, "2": 0.25, "3": 0.5}
    assert a["mat0"]["score"] == 2.25 and a["mat0"]["confidence"] < a["kind0"]["confidence"] + 1


def test_a_judge_that_leaves_a_question_or_its_numbers_out_is_an_error_never_a_made_up_verdict(google):
    """source: invariant no key, no answer or a malformed answer names its cause — never a fabricated verdict"""
    google.answers = [_answer({"rel0": STATED["rel0"], "kind0": STATED["kind0"]})]
    with pytest.raises(ev.EvaluatorError, match="left question 'mat0' unanswered"):
        ev.evaluate("x", QUESTIONS, backend="gemini")
    for numbers in ([0, 0, 0, 0], [0.5, 0.5], "high", [0.1, -0.2, 0.5, 0.6]):
        google.answers = [_answer(dict(STATED, mat0={"answer": "3", "probabilities": numbers}))]
        with pytest.raises(ev.EvaluatorError, match="probabilities for 'mat0'"):
            ev.evaluate("x", QUESTIONS, backend="gemini")
    google.answers = [_answer(dict(STATED, mat0={"answer": "3", "probabilities": {"3": 2, "2": 2}}))]
    assert ev.evaluate("x", QUESTIONS, backend="gemini")["answers"]["mat0"]["score"] == 2.5   # a map by option reads too
    google.answers = [{"candidates": [{"content": {"parts": [{"text": "sorry"}]}, "finishReason": "SAFETY"}]}]
    with pytest.raises(ev.EvaluatorError, match="non-JSON .the model stopped"):
        ev.evaluate("x", QUESTIONS, backend="gemini")
    with pytest.raises(ev.EvaluatorError, match="reads text"):
        ev.evaluate({"images": ["data:image/png;base64,AAAA"]}, QUESTIONS, backend="gemini")
    with pytest.raises(ev.EvaluatorError, match="ordered list"):
        ev.evaluate("x", {"s": {"type": "score", "criteria": {"lo": 1}}}, backend="gemini")


def test_no_gemini_key_names_its_cause_and_the_key_never_shows(google, monkeypatch):
    """source: invariant no key names its cause"""
    monkeypatch.delenv("GEMINI_API_KEY")
    with pytest.raises(ev.EvaluatorError, match="no GEMINI_API_KEY: key not stored .vault gig.GEMINI_API_KEY unset"):
        ev.evaluate("x", QUESTIONS, backend="gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "gem-test-key")
    google.answers = [_Resp({"error": {"status": "PERMISSION_DENIED", "message": "key gem-test-key revoked"}}, 403)]
    with pytest.raises(ev.EvaluatorError) as e:
        ev.evaluate("x", QUESTIONS, backend="gemini")
    assert "HTTP 403" in str(e.value) and "gem-test-key" not in str(e.value)


def test_the_grid_and_the_watch_read_gemini_verdicts_as_they_read_jevs(google):
    """source: spec proposals/antigravity-google-parity.md §3.3 (Newton's /panel grid and watch scoring work for any user with a Gemini key)"""
    from xlii import grid_form
    from xlii import watch_score as WS

    google.answers = [_answer({k: {"answer": "9", "probabilities": [float(i == 9) for i in range(10)]}
                               for k in ("lathe", "mill")})]
    cfg = SimpleNamespace(evaluator_backend="gemini")
    res = grid_form.grid_result_payload(["lathe", "mill"], ["machining"], cfg=cfg)
    assert [r["item"] for r in res["rows"]] == ["lathe", "mill"]
    assert res["rows"][0]["cells"][0] == {"score": 9.0, "conf": 1.0}
    assert "410+90 tokens" in res["note"]
    entry = {"subject": "NVDA", "label": "Nvidia"}
    rows = [{"title": "Nvidia downgraded to Neutral"}]
    google.answers = [_answer({"rel0": {"answer": "yes", "probabilities": [0.96, 0.04]},
                               "mat0": {"answer": "3", "probabilities": [0, 0, 0.1, 0.9]}})]
    out = ev.get_backend("gemini").evaluate(WS._state(entry, rows), WS._questions(entry, rows))
    ((rel, mat),) = WS._verdicts(out, 1)
    assert rel == 0.96 and round(mat, 4) == round(2.9 / 3, 4) and mat >= WS.MATERIAL_AT
    (line,) = WS._spend_lines(out, "gemini", now=1.0)
    assert line["in"] == 410 and line["out"] == 90 and line["model"] == "gemini-3.5-flash-lite"


def test_gemini_is_a_registered_backend_and_the_config_can_name_it():
    """source: shape"""
    from xlii.config import GlobalConfig

    assert isinstance(ev.get_backend("gemini"), ev.GeminiBackend)
    assert ev.get_backend(cfg=SimpleNamespace(evaluator_backend="gemini")) is ev.get_backend("gemini")
    assert GlobalConfig().evaluator_backend == "" and ev.get_backend(cfg=GlobalConfig()) is ev.get_backend("typesafe")
    b = ev.get_backend("gemini")
    assert (b.vault_ns, b.key_env, b.default_model) == ("gig", "GEMINI_API_KEY", "gemini-3.5-flash-lite")
