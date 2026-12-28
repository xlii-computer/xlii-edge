"""Durable jobs J1 — one failure vocabulary for scripts, providers and fetches.

A shell step's "try later" (exit 75, or ``xlii: retry <s> <class>``), the gig
providers' typed errors with ``retry_after`` read from the response headers,
and the watch engine's ``Fetched`` flags all speak quota · throttled ·
transient · auth."""

from __future__ import annotations

from email.utils import format_datetime
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from xlii import failure_class as F
from xlii.chat_backend import (
    GigAuth,
    GigError,
    GigQuota,
    GigThrottled,
    OpenAICompatBackend,
    gig_status_error,
)


# --------------------------------------------------------------------------- #
#  The shell signal
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("rc,out,err,want", [
    (0, "xlii: retry 60 quota\n", "", None),                               # success is never a retry
    (1, "work\nxlii: retry 60 quota\n", "", F.RetrySignal("quota", 60.0)),
    (2, "xlii: retry - throttled", "", F.RetrySignal("throttled", None)),
    (2, "xlii: retry 0 auth", "", F.RetrySignal("auth", None)),
    (75, "", "", F.RetrySignal("transient", None)),                         # EX_TEMPFAIL
    (75, "xlii: retry 30 quota", "", F.RetrySignal("quota", 30.0)),         # the line names the class
    (1, "", "boom\nxlii: retry 5 transient", F.RetrySignal("transient", 5.0)),
    (1, "xlii: retry 60 quota\nthen more", "", None),                       # not the last line
    (1, "xlii: retry soon quota", "", None),
    (1, "xlii: retry 60 weather", "", None),
    (3, "plain failure", "", None),                                         # a hard failure
])
def test_shell_signal(rc, out, err, want):
    """source: spec proposals/durable-jobs.md decision 4"""
    assert F.shell_signal(rc, out, err) == want


@pytest.mark.parametrize("text,secs", [("90s", 90), ("20m", 1200), ("24h", 86400), ("2d", 172800),
                                       ("1.5h", 5400)])
def test_parse_duration(text, secs):
    """source: spec proposals/durable-jobs.md decision 3"""
    assert F.parse_duration(text) == secs


@pytest.mark.parametrize("text", ["", "20", "20 m", "m", "-5m", "1w"])
def test_parse_duration_refuses_anything_else(text):
    """source: spec proposals/durable-jobs.md decision 3"""
    with pytest.raises(ValueError):
        F.parse_duration(text)


# --------------------------------------------------------------------------- #
#  Retry-After
# --------------------------------------------------------------------------- #

def test_retry_after_reads_seconds_an_http_date_ms_and_reset_headers():
    """source: spec proposals/durable-jobs.md decision 4"""
    now = 1_800_000_000.0
    date = format_datetime(datetime.fromtimestamp(now + 120, timezone.utc), usegmt=True)
    assert F.retry_after({"retry-after": "30"}, now) == 30
    assert F.retry_after({"retry-after": date}, now) == pytest.approx(120, abs=1)
    assert F.retry_after({"retry-after-ms": "2500"}, now) == 2.5
    assert F.retry_after({"x-ratelimit-reset-requests": "6m0s",
                          "x-ratelimit-reset-tokens": "20ms"}, now) == 360
    assert F.retry_after({"x-ratelimit-reset": "12"}, now) == 12
    assert F.retry_after({}, now) is None
    assert F.retry_after(None, now) is None


# --------------------------------------------------------------------------- #
#  Typed provider errors
# --------------------------------------------------------------------------- #

def test_gig_status_error_types_and_stays_a_gig_error():
    """source: spec proposals/durable-jobs.md decision 4"""
    quota = gig_status_error("kimi/k2", 429, "insufficient_quota: you exceeded your current quota",
                             {"retry-after": "60"})
    throttled = gig_status_error("kimi/k2", 429, "too many requests", {"retry-after": "7"})
    auth = gig_status_error("kimi/k2", 401, "bad key")
    denied = gig_status_error("kimi/k2", 403, "no access")
    assert isinstance(quota, GigQuota) and quota.retry_after == 60 and quota.failure_class == "quota"
    assert isinstance(throttled, GigThrottled) and throttled.retry_after == 7
    assert isinstance(auth, GigAuth) and isinstance(denied, GigAuth) and auth.retry_after is None
    for e in (quota, throttled, auth, denied):
        assert isinstance(e, GigError)
    assert "429" in str(throttled) and "401" in str(auth)
    assert gig_status_error("kimi/k2", 500, "oops") is None


def _openai_backend(monkeypatch, exc):
    monkeypatch.setattr("xlii.power.assert_live", lambda **_k: None)
    backend = OpenAICompatBackend(label="kimi", model="k2", api_key="sk-test",
                                  base_url="http://127.0.0.1:9/v1")

    def boom(**_kw):
        raise exc

    backend._chat = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=boom)))
    return backend


def _openai_error(cls, status, headers, body):
    import httpx

    resp = httpx.Response(status, headers=headers,
                          request=httpx.Request("POST", "http://127.0.0.1:9/v1/chat/completions"))
    return cls(f"Error code: {status}", response=resp, body=body)


def test_openai_compat_429_with_retry_after_raises_throttled(monkeypatch):
    """source: spec proposals/durable-jobs.md decision 4"""
    import openai

    exc = _openai_error(openai.RateLimitError, 429, {"retry-after": "7"},
                        {"error": {"message": "slow down", "code": "rate_limit_exceeded"}})
    with pytest.raises(GigThrottled) as got:
        _openai_backend(monkeypatch, exc).create(model="k2", messages=[])
    assert got.value.retry_after == 7 and got.value.__cause__ is exc


def test_openai_compat_quota_429_and_auth(monkeypatch):
    """source: spec proposals/durable-jobs.md decision 4"""
    import openai

    exc = _openai_error(openai.RateLimitError, 429, {"x-ratelimit-reset-requests": "1m0s"},
                        {"error": {"message": "You exceeded your current quota", "code": "insufficient_quota"}})
    with pytest.raises(GigQuota) as got:
        _openai_backend(monkeypatch, exc).create(model="k2", messages=[])
    assert got.value.retry_after == 60
    exc = _openai_error(openai.AuthenticationError, 401, {}, {"error": {"message": "bad key"}})
    with pytest.raises(GigAuth):
        _openai_backend(monkeypatch, exc).create(model="k2", messages=[])


def test_openai_compat_other_errors_pass_through_unchanged(monkeypatch):
    """source: invariant only 429, 401 and 403 change type on the OpenAI-compat path"""
    import openai

    exc = _openai_error(openai.InternalServerError, 500, {}, {"error": {"message": "oops"}})
    with pytest.raises(openai.InternalServerError):
        _openai_backend(monkeypatch, exc).create(model="k2", messages=[])
    with pytest.raises(KeyError):
        _openai_backend(monkeypatch, KeyError("x")).create(model="k2", messages=[])


def _anthropic_error(cls, status, headers, kind, message):
    import httpx2

    resp = httpx2.Response(status, headers=headers,
                           request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"))
    return cls(message, response=resp, body={"type": "error", "error": {"type": kind, "message": message}})


def _anthropic_backend():
    from xlii.anthropic_native import AnthropicNativeBackend

    return AnthropicNativeBackend(label="claude", model="claude-opus-5", api_key="sk-ant-test",
                                  base_url="https://api.anthropic.com/v1")


def test_anthropic_sdk_errors_map_to_typed_gig_errors():
    """source: spec proposals/durable-jobs.md decision 4"""
    import anthropic

    b = _anthropic_backend()
    throttled = b._gig_error(_anthropic_error(anthropic.RateLimitError, 429, {"retry-after": "30"},
                                              "rate_limit_error", "Number of requests has exceeded your rate limit"),
                             "claude-opus-5")
    assert isinstance(throttled, GigThrottled) and throttled.retry_after == 30
    assert "rate limited (429)" in str(throttled)
    quota = b._gig_error(_anthropic_error(anthropic.RateLimitError, 429, {},
                                          "rate_limit_error", "Your credit balance is too low"),
                         "claude-opus-5")
    assert isinstance(quota, GigQuota) and quota.retry_after is None
    auth = b._gig_error(_anthropic_error(anthropic.AuthenticationError, 401, {},
                                         "authentication_error", "invalid x-api-key"), "claude-opus-5")
    denied = b._gig_error(_anthropic_error(anthropic.PermissionDeniedError, 403, {},
                                           "permission_error", "no"), "claude-opus-5")
    assert isinstance(auth, GigAuth) and isinstance(denied, GigAuth)
    assert "the key was refused (401)" in str(auth)
    other = b._gig_error(_anthropic_error(anthropic.BadRequestError, 400, {},
                                          "invalid_request_error", "bad"), "claude-opus-5")
    assert type(other) is GigError


def test_a_spent_prepaid_balance_is_quota_not_a_hard_failure():
    """source: live Anthropic API 400 invalid_request_error "Your credit balance is too low", 2026-10-29 credit sitting
    An exhausted balance comes back as a 400, not a 429. It is quota, so a seat
    run's failure class is "quota" (the durable step waits) and not "" (dies)."""
    import anthropic

    from xlii.seat_run import failure_class_of

    spent = _anthropic_backend()._gig_error(
        _anthropic_error(anthropic.BadRequestError, 400, {}, "invalid_request_error",
                         "Your credit balance is too low to access the Anthropic API. "
                         "Please go to Plans & Billing to upgrade or purchase credits."),
        "claude-fable-5-1")
    assert isinstance(spent, GigQuota) and "request refused (400)" in str(spent)
    assert failure_class_of(spent) == ("quota", None)


# --------------------------------------------------------------------------- #
#  The watch engine's classes
# --------------------------------------------------------------------------- #

def test_watch_fetch_flags_map_to_the_shared_names():
    """source: spec proposals/durable-jobs.md decision 4"""
    from xlii.watch_engine import Fetched

    assert Fetched(error="x", auth=True, quota=True).failure_class == F.AUTH
    assert Fetched(error="x", quota=True).failure_class == F.QUOTA
    assert Fetched(error="x", throttled=True, transient=True).failure_class == F.THROTTLED
    assert Fetched(error="x", transient=True).failure_class == F.TRANSIENT
    assert Fetched(error="x").failure_class == ""
    assert Fetched(rows=[1]).failure_class == ""
    assert set(F.RETRY_CLASSES) == {F.QUOTA, F.THROTTLED, F.TRANSIENT, F.AUTH}


# --------------------------------------------------------------------------- #
#  Review fold (2026-10-11)
# --------------------------------------------------------------------------- #

def test_a_signal_on_stderr_counts_when_stdout_has_output():
    """source: spec docs/help/commands/tasks.md (the last line of stdout, else of stderr)"""
    assert F.shell_signal(1, "progress\n", "xlii: retry 5 quota\n") == F.RetrySignal("quota", 5.0)
    assert F.shell_signal(1, "xlii: retry 5 quota\n", "noise\n") == F.RetrySignal("quota", 5.0)


@pytest.mark.parametrize("secs,want", [
    ("99999999999", 7 * 86400),            # clamped to the ceiling (a week)
    ("1" + "0" * 400, None),               # not finite as a float: treated as no minimum
    ("1e12", None),                        # not the signal's number form
    ("604800", 7 * 86400),
    ("30", 30.0),
], ids=["huge", "overflows", "exponent", "a-week", "thirty"])
def test_signal_seconds_are_bounded(secs, want):
    """source: invariant a step's requested wait is finite and at most a week"""
    sig = F.shell_signal(1, f"xlii: retry {secs} quota", "")
    if secs == "1e12":
        assert sig is None
    else:
        assert sig == F.RetrySignal("quota", want)


def test_retry_after_is_bounded_and_reads_epoch_resets():
    """source: invariant a provider's wait is finite, never negative, and at most a week"""
    now = 1_800_000_000.0
    assert F.retry_after({"retry-after": "inf"}, now) is None
    assert F.retry_after({"retry-after": "nan"}, now) is None
    assert F.retry_after({"retry-after": "-5"}, now) is None
    assert F.retry_after({"retry-after": "1e12"}, now) == 7 * 86400
    assert F.retry_after({"x-ratelimit-reset": str(int((now + 90) * 1000))}, now) == pytest.approx(90)
    assert F.retry_after({"x-ratelimit-reset": str(int(now + 45))}, now) == pytest.approx(45)
    assert F.retry_after({"x-ratelimit-reset": str(int(now - 100))}, now) == 0
    assert F.retry_after({"x-ratelimit-reset": "1741305600000"}, now) == 0   # a past epoch-ms


def test_a_billing_link_in_a_throttle_is_not_quota():
    """source: invariant quota is read from the error code or an explicit phrase, not a billing link"""
    text = ("Rate limit reached for requests. Visit https://platform.openai.com/account/billing "
            "to add a payment method.")
    assert not F.looks_like_quota(text)
    assert isinstance(gig_status_error("gpt/4", 429, text), GigThrottled)
    assert F.looks_like_quota("anything", code="insufficient_quota")
    assert isinstance(gig_status_error("gpt/4", 429, "slow", code="insufficient_quota"), GigQuota)
    assert F.looks_like_quota("Quota exceeded for this key")
