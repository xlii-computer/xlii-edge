"""One ``generateContent`` call on the owner's Gemini key — the door the
kernel's small Gemini clients share: speech-to-text (:mod:`xlii.stt`),
text-to-speech (:mod:`xlii.voices`) and the evaluator's ``gemini`` judge
(:mod:`xlii.evaluator`), proposals/antigravity-google-parity.md §3.

The key is the gig slot's ``GEMINI_API_KEY`` — the vault first, the
environment second (:func:`xlii.chat_backend.resolve_gig_key`: the key the
gemini brain, the embedder and the Google cards read). It is sent only as
the ``x-goog-api-key`` header, never in the URL, and scrubbed from every
message this module raises (:mod:`xlii.key_scrub`). The host is Google's, or
a loopback ``XLII_GEMINI_BASE`` (:func:`xlii.gemini_native.api_base` — the
test suite's dead port). No redirect is followed, and a request is sent
once: a paid call is never retried here. The house DARK meter refuses
before anything is sent.

Shapes from the v1beta REST reference (https://ai.google.dev/api/generate-content
and the public discovery document, read 2026-10-28): the request's
``contents[].parts[]`` (``text``, ``inlineData {mimeType, data}``) and
``generationConfig``; the answer's ``candidates[0].content.parts``,
``finishReason``, ``promptFeedback.blockReason`` and ``usageMetadata``.
"""

from __future__ import annotations

import json
import re
import urllib.parse
from typing import Any, Callable, Optional

KEY_ENV = "GEMINI_API_KEY"
KEY_HEADER = "x-goog-api-key"
DEFAULT_BASE = "https://generativelanguage.googleapis.com/v1beta"
ANSWER_MAX = 64 << 20          # bytes of an answer read: speech rides it in base64
ERROR_SHOWN = 300
STORE_HINT = "xlii auth set gig GEMINI_API_KEY"
_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
# finish reasons that mean the model was stopped, not done (gemini_native's list)
REFUSED_STOPS = frozenset({"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII",
                           "IMAGE_SAFETY", "LANGUAGE", "OTHER"})


# transport failures that mean the request never reached Google (httpx's names)
_NOT_SENT = frozenset({"ConnectError", "ConnectTimeout", "PoolTimeout", "UnsupportedProtocol", "InvalidURL"})


class GeminiRestError(RuntimeError):
    """The call failed. ``status`` is Google's HTTP status (None when no
    answer came); ``answered`` is True once Google answered; ``maybe_sent``
    is True when the call may have been billed — a 200 whose answer could
    not be read, or a timeout or a dropped connection after the request
    went. An HTTP error status (or a redirect) is a refused request: False."""

    def __init__(self, message: str, *, status: Optional[int] = None, answered: bool = False,
                 maybe_sent: Optional[bool] = None) -> None:
        super().__init__(message)
        self.status = status
        self.answered = answered
        self.maybe_sent = answered if maybe_sent is None else maybe_sent


def api_key() -> str:
    """The Gemini key: the vault's ``gig`` slot first, the environment
    second; '' when neither has it. Never printed."""
    from xlii.chat_backend import resolve_gig_key

    return resolve_gig_key("", KEY_ENV)


def model_ok(model: Any) -> bool:
    """A model id this door sends: letters, digits, ``.``, ``_`` and ``-``."""
    return isinstance(model, str) and bool(_MODEL_RE.fullmatch(model))


def _post(url: str, *, headers: dict, json: dict, timeout: float) -> Any:
    import httpx

    return httpx.post(url, headers=headers, json=json, timeout=timeout, follow_redirects=False)


def _scrub(text: str, key: str) -> str:
    from xlii.key_scrub import scrub

    return scrub(text, [key]) if key else text


def _error_words(resp: Any) -> str:
    """Google's ``error.status`` and ``error.message``, else the body's start."""
    try:
        raw = resp.text or ""
    except Exception:  # noqa: BLE001 — no body to quote
        raw = ""
    try:
        err = json.loads(raw).get("error") or {}
        said = " ".join(str(x) for x in (err.get("status"), err.get("message")) if x)
    except (ValueError, AttributeError):
        said = raw
    said = " ".join(str(said).split())
    return said[:ERROR_SHOWN] if said else "(no reason given)"


def generate(model: str, body: dict, *, key: str, timeout: float = 60.0, what: str = "a Gemini call",
             post: Optional[Callable[..., Any]] = None) -> dict:
    """POST *body* to ``models/<model>:generateContent`` and answer the parsed
    JSON. Raises :class:`GeminiRestError` (its message scrubbed of the key)
    on a missing key, a bad model id, a transport failure, a redirect, an
    HTTP error, an oversized or non-JSON answer; :class:`xlii.power.HouseDark`
    while the house is DARK."""
    from xlii.power import assert_live

    if not key:
        raise GeminiRestError(f"no {KEY_ENV} here for {what} — store it: {STORE_HINT}")
    if not model_ok(model):
        raise GeminiRestError(f"{what}: {str(model)[:60]!r} is not a Gemini model id")
    assert_live(what=what)
    from xlii.gemini_native import api_base

    url = f"{api_base(DEFAULT_BASE)}/models/{urllib.parse.quote(model, safe='.-_')}:generateContent"
    headers = {KEY_HEADER: key, "Content-Type": "application/json"}
    try:
        resp = (post or _post)(url, headers=headers, json=body, timeout=timeout)
    except Exception as e:  # noqa: BLE001 — httpx transport errors and friends
        raise GeminiRestError(_scrub(f"{what}: the request failed ({type(e).__name__}: {e})", key),
                              maybe_sent=type(e).__name__ not in _NOT_SENT) from None
    status = getattr(resp, "status_code", None)
    if isinstance(status, int) and 300 <= status < 400:
        raise GeminiRestError(f"{what}: Google redirected the request ({status}) — the key follows no redirect",
                              status=status, answered=True, maybe_sent=False)
    if status != 200:
        # an HTTP error status is a refused request: released, not billed
        raise GeminiRestError(_scrub(f"{what}: Gemini answered HTTP {status}: {_error_words(resp)}", key),
                              status=status if isinstance(status, int) else None, answered=True, maybe_sent=False)
    raw = getattr(resp, "content", b"") or b""
    if len(raw) > ANSWER_MAX:
        raise GeminiRestError(f"{what}: the answer is over {ANSWER_MAX >> 20} MiB — not read",
                              status=status, answered=True)
    try:
        out = resp.json()
    except Exception as e:  # noqa: BLE001
        raise GeminiRestError(f"{what}: the answer was not JSON ({type(e).__name__})",
                              status=status, answered=True) from None
    if not isinstance(out, dict):
        raise GeminiRestError(f"{what}: the answer was not a JSON object", status=status, answered=True)
    return out


def answer_parts(answer: Any) -> list[dict]:
    """The first candidate's parts, thoughts left out."""
    cands = answer.get("candidates") if isinstance(answer, dict) else None
    first = cands[0] if isinstance(cands, list) and cands and isinstance(cands[0], dict) else {}
    content = first.get("content") if isinstance(first.get("content"), dict) else {}
    parts = content.get("parts") if isinstance(content.get("parts"), list) else []
    return [p for p in parts if isinstance(p, dict) and not p.get("thought")]


def answer_text(answer: Any) -> str:
    """The first candidate's words (its text parts joined), thoughts left out."""
    return "".join(p["text"] for p in answer_parts(answer) if isinstance(p.get("text"), str))


def stop_reason(answer: Any) -> str:
    """Why nothing (or not all) came: the prompt's block reason, or a finish
    reason that is a refusal; '' for a normal stop."""
    if not isinstance(answer, dict):
        return "no answer"
    fb = answer.get("promptFeedback") if isinstance(answer.get("promptFeedback"), dict) else {}
    if fb.get("blockReason"):
        return f"the prompt was blocked ({fb.get('blockReason')})"
    cands = answer.get("candidates")
    if not isinstance(cands, list) or not cands:
        return "no candidate came back"
    first = cands[0] if isinstance(cands[0], dict) else {}
    finish = str(first.get("finishReason") or "")
    if finish in REFUSED_STOPS:
        return f"the model stopped ({finish})"
    return ""


def usage_of(answer: Any) -> dict:
    """``usageMetadata`` as the evaluator wire spells usage:
    ``{input_tokens, output_tokens}`` (thinking counts as output, as Google
    bills it)."""
    meta = answer.get("usageMetadata") if isinstance(answer, dict) else None
    meta = meta if isinstance(meta, dict) else {}

    def _n(name: str) -> int:
        try:
            return max(0, int(meta.get(name) or 0))
        except (TypeError, ValueError):
            return 0

    return {"input_tokens": _n("promptTokenCount"),
            "output_tokens": _n("candidatesTokenCount") + _n("thoughtsTokenCount")}


__all__ = ["DEFAULT_BASE", "KEY_ENV", "GeminiRestError", "answer_parts", "answer_text", "api_key", "generate",
           "model_ok", "stop_reason", "usage_of"]
