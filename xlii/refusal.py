"""A provider's refusal in one sentence (proposals/mojo-knows-its-house.md K5).

Without a refusal marker, a failed turn relays raw stderr (Python tracebacks,
provider error payloads, and account or team IDs) to the phone and leaves no
audit line, making a credit or spending-limit refusal (HTTP 402) easy to
mistake for a bad API key.

Here the failed turn is said in one sentence and recorded in full:

* the turn (``xlii ask``) names its failure's class on one stderr line
  (:func:`marker_line`: the brain test's classes, the provider, the status),
  beside the raw error it always printed;
* the daemon reads that line (:func:`parse_marker`; only a known class, a
  name-shaped provider and a status make one) and replies with
  :func:`sentence` — "xAI refused: the account is out of credit or at its
  spending limit (402). The key was accepted.";
* a failure with no class is still relayed, cut and with ids removed
  (:func:`scrub`): a team id or a key-shaped word never goes to the phone;
* the raw text goes to the node's own audit log, which is where an id belongs.
"""

from __future__ import annotations

import json
import re
from typing import Any, Optional

__all__ = ["MARKER", "exception_reply", "marker_line", "parse_marker", "phone_reply", "scrub", "sentence"]

MARKER = "xlii-failure: "
RAW_KEPT = 800                    # of the raw error, in the audit line
RELAYED = 400                     # of an unclassed failure, to the phone

_PROVIDER = re.compile(r"^[A-Za-z0-9._-]{1,40}$")
_IDS = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F-]{20,}|[0-9a-fA-F]{24,}|(?:sk|xai|key|ghp|gsk)[-_][A-Za-z0-9_-]{8,}")
_NAMES = {"xai": "xAI", "anthropic": "Anthropic", "openai": "OpenAI", "google": "Google", "gemini": "Google",
          "kimi": "Kimi", "meta": "Meta", "ollama": "Ollama"}


def scrub(text: Any, cap: int = RELAYED) -> str:
    """Text fit for the phone: ids and key-shaped words replaced, cut to *cap*."""
    return _IDS.sub("<id>", str(text or ""))[:cap]


def _display(provider: str) -> str:
    p = (provider or "").strip()
    return _NAMES.get(p.lower(), p) or "The provider"


def sentence(cls: str, provider: str = "", status: Optional[int] = None) -> str:
    """The refusal in words the owner can act on; '' for a class with none."""
    from xlii import brain_test as B

    who = _display(provider)
    code = f" ({status})" if status else ""
    if cls == B.OUT_OF_CREDIT:
        return (f"{who} refused: the account is out of credit or at its spending limit{code}. "
                "The key was accepted.")
    if cls == B.KEY_REFUSED:
        return f"{who} refused the key{code}: it is wrong, revoked or lacks permission."
    if cls == B.NO_KEY:
        return f"This node holds no key for {who}. Nothing was sent."
    if cls == B.THROTTLED:
        return f"{who} is rate limiting this node{code}. Try again in a moment."
    if cls == B.UNREACHABLE:
        return f"{who} did not answer: this node could not reach it."
    return ""


def _status_of(exc: BaseException) -> Optional[int]:
    seen: set[int] = set()
    cur: Optional[BaseException] = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        status = getattr(cur, "status_code", None)
        if isinstance(status, int) and 100 <= status <= 599:
            return status
        m = re.search(r"\((4\d\d|5\d\d)\)", str(cur))          # a typed GigError's "(402)"
        if m and getattr(cur, "failure_class", ""):
            return int(m.group(1))
        cur = cur.__cause__ or cur.__context__
    return None


def marker_line(exc: BaseException, cfg: Any = None) -> str:
    """The one stderr line a failed turn prints for its caller: the class,
    the home provider and the HTTP status. '' when the failure has no class
    (the raw line is all there is). Never raises."""
    try:
        from xlii import brain_test as B

        cls = B.classify(exc)[0]
        if cls == B.FAILED:
            return ""
        provider = ""
        try:
            from xlii.chat_backend import home_provider_name

            provider = home_provider_name(cfg) if cfg is not None else ""
        except Exception:  # noqa: BLE001 — the sentence says "The provider"
            provider = ""
        return MARKER + json.dumps({"class": cls, "provider": provider, "status": _status_of(exc)},
                                   sort_keys=True)
    except Exception:  # noqa: BLE001
        return ""


def parse_marker(stderr: str) -> Optional[tuple[str, str, Optional[int]]]:
    """``(class, provider, status)`` from a turn's stderr, or None. The last
    marker line wins; anything not shaped like one is no marker."""
    from xlii import brain_test as B

    for line in reversed((stderr or "").splitlines()):
        if not line.startswith(MARKER):
            continue
        try:
            data = json.loads(line[len(MARKER):])
        except ValueError:
            return None
        if not isinstance(data, dict) or data.get("class") not in B.CLASSES:
            return None
        provider = str(data.get("provider") or "")
        status = data.get("status")
        return (str(data["class"]), provider if _PROVIDER.match(provider) else "",
                status if isinstance(status, int) and 100 <= status <= 599 else None)
    return None


def _raw(stderr: str, stdout: str) -> str:
    text = "\n".join(ln for ln in (stderr or "").splitlines() if not ln.startswith(MARKER)).strip()
    return text or (stdout or "").strip()


def phone_reply(node: str, returncode: int, stderr: str, stdout: str = "") -> tuple[str, str]:
    """``(what the phone is told, what the audit log keeps)`` for a turn that
    exited non-zero."""
    raw = _raw(stderr, stdout)
    kept = f"agent exit {returncode}: {raw[:RAW_KEPT]}"
    who = (node or "").strip() or "(unnamed node)"
    found = parse_marker(stderr)
    said = sentence(*found) if found else ""
    if said:
        return f"[node] {who} · {said}", kept
    return f"[agent exit {returncode}] {scrub(raw)}", kept


def exception_reply(node: str, exc: BaseException, cfg: Any = None) -> tuple[str, str]:
    """The same pair for a turn that raised in this process (the face's
    handler)."""
    raw = f"{type(exc).__name__}: {exc}"
    kept = f"turn failed: {raw[:RAW_KEPT]}"
    who = (node or "").strip() or "(unnamed node)"
    found = parse_marker(marker_line(exc, cfg))
    said = sentence(*found) if found else ""
    if said:
        return f"[node] {who} · {said}", kept
    return f"[daemon] face turn failed: {scrub(raw)}", kept
