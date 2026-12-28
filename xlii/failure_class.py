"""Failure classes — one vocabulary for "try later", across fetches, providers and scripts.

``quota`` (the allowance is spent: done for a while), ``throttled`` (too fast:
back off), ``transient`` (network, timeout: try again soon) and ``auth`` (the key
was refused: wait for a new one). The watch engine's ``Fetched`` flags, the
gig providers' typed errors (``chat_backend.GigQuota`` / ``GigThrottled`` /
``GigAuth``) and a task step's exit signal all name their failure with these.

A shell step says "try later" one of two ways (proposals/durable-jobs.md
decision 4): exit ``75`` (``EX_TEMPFAIL``, class ``transient``), or a last
output line ``xlii: retry <seconds> <class>`` (``<seconds>`` may be ``0`` or
``-`` for "no minimum"). Anything else is a hard failure.
"""

from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from typing import Any, Mapping, Optional

QUOTA = "quota"
THROTTLED = "throttled"
TRANSIENT = "transient"
AUTH = "auth"
RETRY_CLASSES = (QUOTA, THROTTLED, TRANSIENT, AUTH)

EX_TEMPFAIL = 75

# The longest wait any signal or header can ask for; a step's own ``for`` caps
# it further. A number past this is a typo or a hostile header, not a plan.
MAX_WAIT_S = 7 * 86400.0
# x-ratelimit-reset values this large are epoch times (seconds, or ms past 1e12),
# not durations (OpenRouter sends epoch-ms).
_EPOCH_S = 1e9
_EPOCH_MS = 1e12

_SIGNAL_RE = re.compile(r"^xlii: retry (\d+(?:\.\d+)?|-) (" + "|".join(RETRY_CLASSES) + r")$")
_DURATION_RE = re.compile(r"^(\d+(?:\.\d+)?)([smhd])$")
_UNIT_S = {"s": 1, "m": 60, "h": 3600, "d": 86400}
# OpenAI's x-ratelimit-reset-* values: "1s", "6m0s", "20ms", "1h2m3.5s"
_RESET_PART_RE = re.compile(r"(\d+(?:\.\d+)?)(ms|h|m|s)")
_RESET_PART_S = {"ms": 0.001, "s": 1, "m": 60, "h": 3600}


@dataclass(frozen=True)
class RetrySignal:
    """A step's "try later": its class, and the least wait it asked for (None = none)."""

    cls: str
    after: Optional[float] = None


def fetch_class(*, auth: bool = False, quota: bool = False,
                throttled: bool = False, transient: bool = False) -> str:
    """A fetch's flags as one class name ("" = a hard failure), in the order the
    watch tick acts on them: a refused key, a spent quota, a throttle, a blip."""
    if auth:
        return AUTH
    if quota:
        return QUOTA
    if throttled:
        return THROTTLED
    if transient:
        return TRANSIENT
    return ""


def parse_duration(text: Any) -> float:
    """``"90s"`` · ``"20m"`` · ``"24h"`` · ``"2d"`` in seconds; ValueError otherwise."""
    m = _DURATION_RE.match(str(text or "").strip())
    if not m:
        raise ValueError(f"{text!r} is not a duration like 90s, 20m, 24h or 2d")
    return float(m.group(1)) * _UNIT_S[m.group(2)]


def _bounded(seconds: float) -> Optional[float]:
    """A wait in [0, MAX_WAIT_S]; None when it is not a finite, non-negative number."""
    if not math.isfinite(seconds) or seconds < 0:
        return None
    return min(seconds, MAX_WAIT_S)


def _last_line(text: str) -> str:
    for line in reversed((text or "").splitlines()):
        if line.strip():
            return line.strip()
    return ""


def shell_signal(rc: int, stdout: str, stderr: str = "") -> Optional[RetrySignal]:
    """A failed shell step's "try later", or None for success or a hard failure.

    The last non-empty line of stdout, and if that is not a signal the last of
    stderr, may be ``xlii: retry <s> <class>``; exit 75 alone is ``transient``.
    The seconds are capped at :data:`MAX_WAIT_S`; a number too large to be one
    counts as no minimum."""
    if rc == 0:
        return None
    for line in (_last_line(stdout), _last_line(stderr)):
        m = _SIGNAL_RE.match(line)
        if m:
            after = None if m.group(1) == "-" else _bounded(float(m.group(1)))
            return RetrySignal(m.group(2), after or None)
    if rc == EX_TEMPFAIL:
        return RetrySignal(TRANSIENT)
    return None


def _header(headers: Any, name: str) -> str:
    if headers is None:
        return ""
    try:
        value = headers.get(name)
    except Exception:  # noqa: BLE001 — an odd header object is no header
        return ""
    return str(value).strip() if value is not None else ""


def _reset_seconds(value: str, now: float) -> Optional[float]:
    """An ``x-ratelimit-reset-*`` value: plain seconds, an epoch time in seconds or
    milliseconds (a delta from now; a past time is 0), or OpenAI's ``6m0s`` form."""
    try:
        n = float(value)
    except ValueError:
        n = None
    if n is not None:
        if not math.isfinite(n) or n < 0:
            return None
        if n >= _EPOCH_MS:
            n = n / 1000.0
        if n >= _EPOCH_S:
            n = max(0.0, n - now)
        return _bounded(n)
    parts = _RESET_PART_RE.findall(value)
    if not parts or "".join(n + u for n, u in parts) != value:
        return None
    return _bounded(sum(float(n) * _RESET_PART_S[u] for n, u in parts))


def retry_after(headers: Optional[Mapping[str, str]], now: Optional[float] = None) -> Optional[float]:
    """Seconds a provider asked us to wait: ``Retry-After`` (seconds or an HTTP
    date), else ``retry-after-ms``, else the largest ``x-ratelimit-reset*``.
    Never negative, never past :data:`MAX_WAIT_S`; a non-finite value is None."""
    t = time.time() if now is None else now
    raw = _header(headers, "retry-after")
    if raw:
        try:
            return _bounded(float(raw))
        except ValueError:
            try:
                return _bounded(max(0.0, parsedate_to_datetime(raw).timestamp() - t))
            except (TypeError, ValueError, IndexError, OverflowError):
                pass
    raw = _header(headers, "retry-after-ms")
    if raw:
        try:
            return _bounded(float(raw) / 1000)
        except ValueError:
            pass
    resets = []
    for name in ("x-ratelimit-reset", "x-ratelimit-reset-requests", "x-ratelimit-reset-tokens"):
        raw = _header(headers, name)
        if raw:
            secs = _reset_seconds(raw, t)
            if secs is not None:
                resets.append(secs)
    return max(resets) if resets else None


# The provider's own code or type first; the phrases only when there is none. A
# bare "billing" is not one: OpenAI's throttle text links …/account/billing.
_QUOTA_CODES = frozenset({"insufficient_quota", "quota_exceeded", "billing_error",
                          "billing_hard_limit_reached"})
_QUOTA_PHRASES = ("insufficient_quota", "quota exceeded", "quota_exceeded",
                  "exceeded your current quota", "out of quota", "credit balance is too low")


def looks_like_quota(text: str, code: str = "") -> bool:
    """A 429 that says the allowance is spent, not that we went too fast: a quota
    error ``code`` / type from the provider, else an explicit phrase in its text."""
    if code and str(code).strip().lower() in _QUOTA_CODES:
        return True
    low = (text or "").lower()
    return any(p in low for p in _QUOTA_PHRASES)
