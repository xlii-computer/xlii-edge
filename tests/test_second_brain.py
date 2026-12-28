"""A second brain on a node (proposals/mojo-knows-its-house.md K6): a one-off
turn the first brain refuses is answered by the next on ``home.then``."""

from __future__ import annotations

import argparse
from types import SimpleNamespace

import pytest

from xlii import brain_test as B
from xlii import home_brain as HB
from xlii import refusal as R
from xlii.chat_backend import GigError, GigQuota, GigThrottled
from xlii.cmds.sessions import ask as A

QUOTA = GigQuota("primary/grok-4.7: quota spent (402) — the team has used all available credits")


def _gig(key_set=True, key_optional=False):
    return SimpleNamespace(key_set=key_set, key_optional=key_optional, api_key_env="X_KEY", kind="anthropic_native",
                           model="claude", base_url="")


@pytest.fixture
def providers(monkeypatch):
    rows = {"anthropic": _gig(), "kimi": _gig(), "nokey": _gig(key_set=False), "ollama": _gig(False, True)}
    monkeypatch.setattr(HB, "gig_providers", lambda cfg: rows)
    monkeypatch.setattr(HB, "_xai_keys", lambda cfg: True)
    monkeypatch.setattr(HB, "brain_label", lambda cfg: str((cfg.home or {}).get("provider") or "xai"))
    return rows


def _cfg(**home):
    return SimpleNamespace(home=dict(home), gigwork={})


def test_the_owner_names_the_brains_after_the_first(providers):
    """source: spec proposals/mojo-knows-its-house.md K6 (a node's home becomes a short ordered list)"""
    cfg = _cfg()
    assert HB.home_then(cfg) == []
    assert HB.set_then(cfg, ["anthropic", "anthropic", "ollama"]) == ["anthropic", "ollama"]
    assert cfg.home == {"then": ["anthropic", "ollama"]} and HB.home_then(cfg) == ["anthropic", "ollama"]
    assert HB.set_then(cfg, []) == [] and "then" not in cfg.home
    for bad, why in ((["xai"], "is the home brain already"), (["ghost"], "no gigwork provider 'ghost'"),
                     (["nokey"], "$X_KEY is not set for nokey")):
        with pytest.raises(GigError, match=why.replace("$", r"\$")):
            HB.set_then(cfg, bad)
        assert "then" not in cfg.home                           # a refusal changes nothing
    foreign = _cfg(provider="anthropic")
    assert HB.set_then(foreign, ["xai"]) == ["xai"]
    # a hand-edited block is read, never trusted: names only, never the home, each once
    assert HB.home_then(_cfg(then=["anthropic", "xai", "", 7, "Anthropic", "kimi"])) == ["anthropic", "7", "kimi"]
    assert HB.home_then(_cfg(then="anthropic")) == []


def test_home_then_is_a_flag_of_the_home_command(providers):
    """source: spec proposals/mojo-knows-its-house.md K6 (the owner lists the second brain)"""
    req = HB.parse_home_args("--then anthropic,kimi")
    assert req.then == ["anthropic", "kimi"] and not req.provider and not req.show
    assert HB.parse_home_args("--then none").then == []
    assert HB.parse_home_args("brain").then is None and HB.parse_home_args("").show
    assert HB.is_brain_request("--then anthropic")
    with pytest.raises(GigError):
        HB.parse_home_args("--then")
    cfg = _cfg(then=["anthropic"])
    assert any(ln.startswith("then:     anthropic (answers a one-off turn") for ln in _status(cfg))
    assert any(ln == "then:     none (/home --then <provider>)" for ln in _status(_cfg()))


def _status(cfg):
    import xlii.chat_backend as CB

    orig = CB.home_workers_mode
    try:
        CB.home_workers_mode = lambda c: "pool"
        return HB.brain_status(cfg)
    finally:
        CB.home_workers_mode = orig


def _boot(monkeypatch):
    booted: list = []

    def boot(cfg, **kw):
        booted.append(cfg)
        return SimpleNamespace(pool=None, chat_backend=f"backend:{cfg.home.get('provider', 'xai')}", xai_clients=None)

    monkeypatch.setattr("xlii.session_boot.boot_session_pool", boot)
    return booted


def test_a_402_from_the_first_brain_is_answered_by_the_second_and_says_so(providers, monkeypatch):
    """source: spec proposals/mojo-knows-its-house.md K6 gate (with two brains listed and the first answering 402, "hey" is answered by the second, and the reply says which and why)"""
    _boot(monkeypatch)
    cfg = _cfg(then=["anthropic"])
    seen: list = []

    def turn(c, boot, prompt, attachments):
        seen.append((c.home.get("provider", "xai"), c.home.get("workers"), boot.chat_backend, prompt))
        return "hello there"

    reply, why = A._next_brain(QUOTA, cfg, turn, "hey", None)
    assert reply == "[answered by Anthropic · xAI refused: out of credit or at limit]\nhello there"
    assert why == B.OUT_OF_CREDIT
    assert seen == [("anthropic", "home", "backend:anthropic", "hey")]      # the whole turn, on the second brain
    assert cfg.home == {"then": ["anthropic"]}                              # the house's home brain is unchanged
    assert A.answered_by_line("xai", B.KEY_REFUSED, "kimi") == "[answered by Kimi · xAI refused the key]"
    assert A.answered_by_line("anthropic", B.NO_KEY, "xai") == "[answered by xAI · Anthropic has no key on this node]"


def test_with_one_brain_listed_the_refusal_is_reported_as_before(providers, monkeypatch):
    """source: spec proposals/mojo-knows-its-house.md K6 gate (with one brain listed, K5's sentence is the reply)"""
    _boot(monkeypatch)
    assert A._next_brain(QUOTA, _cfg(), lambda *a: pytest.fail("no second brain is listed"), "hey", None) == (None, "")
    assert R.sentence(*R.parse_marker(R.marker_line(QUOTA, _cfg()))).startswith("xAI refused: the account is out")


def test_a_failure_that_is_not_a_refusal_is_never_handed_to_another_brain(providers, monkeypatch):
    """source: invariant a second brain answers a refusal (out of credit, key refused, no key), never a bug or an unreachable provider — it would hide the failure"""
    _boot(monkeypatch)
    cfg = _cfg(then=["anthropic"])
    for exc in (ValueError("a bug"), ConnectionError("down"), RuntimeError("tool failed")):
        assert A._next_brain(exc, cfg, lambda *a: pytest.fail("retried a non-refusal"), "hey", None) == (None, "")


def test_a_throttled_brain_is_asked_once_more_after_its_wait(providers, monkeypatch):
    """source: spec proposals/mojo-knows-its-house.md K6 (a throttled refusal waits and retries the same brain)"""
    _boot(monkeypatch)
    cfg = _cfg(then=["anthropic"])
    same = SimpleNamespace(pool=None, chat_backend="backend:xai", xai_clients=None)
    slept: list = []
    calls: list = []

    def turn(c, boot, prompt, attachments):
        calls.append(boot.chat_backend)
        return "after the wait"

    throttled = GigThrottled("primary: rate limited (429)", retry_after=3.0)
    assert A._next_brain(throttled, cfg, turn, "hey", None, same=same, sleep=slept.append) == ("after the wait", "retried")
    assert slept == [3.0] and calls == ["backend:xai"]                      # the same brain, no note: nothing changed hands
    long_wait = GigThrottled("x (429)", retry_after=600.0)
    A._next_brain(long_wait, cfg, turn, "hey", None, same=same, sleep=slept.append)
    assert slept[-1] == A.THROTTLE_WAIT_MAX_S
    # still throttled after the wait: reported, not handed on; out of credit after the wait: the next brain
    def still(c, boot, prompt, attachments):
        raise GigThrottled("x (429)")

    assert A._next_brain(throttled, cfg, still, "hey", None, same=same, sleep=slept.append) == (None, "")
    answers = iter([QUOTA, "from the second"])

    def then_quota(c, boot, prompt, attachments):
        got = next(answers)
        if isinstance(got, Exception):
            raise got
        return got

    reply, why = A._next_brain(throttled, cfg, then_quota, "hey", None, same=same, sleep=slept.append)
    assert reply.endswith("from the second") and why == B.OUT_OF_CREDIT


def test_when_no_brain_can_answer_the_first_refusal_is_what_is_reported(providers, monkeypatch):
    """source: invariant the owner is told why the FIRST brain did not answer; a second brain's failure never replaces it"""
    _boot(monkeypatch)
    cfg = _cfg(then=["anthropic", "kimi"])
    tried: list = []

    def turn(c, boot, prompt, attachments):
        tried.append(c.home["provider"])
        if c.home["provider"] == "anthropic":
            raise GigQuota("anthropic too (402)")
        return "third time"

    reply, _ = A._next_brain(QUOTA, cfg, turn, "hey", None)
    assert tried == ["anthropic", "kimi"] and reply.startswith("[answered by Kimi · xAI refused: out of credit")
    assert A._next_brain(QUOTA, _cfg(then=["anthropic"]), turn, "hey", None) == (None, "")


def _run_ask(monkeypatch, capsys, cfg, oneshot):
    monkeypatch.setattr("xlii.cmds.sessions.resolve._lookup_persona", lambda name: SimpleNamespace(name=name))
    monkeypatch.setattr(A.GlobalConfig, "load", classmethod(lambda cls: cfg))
    monkeypatch.setattr(A, "_resolve_voice", lambda prompt, attach, **kw: (prompt, None))
    monkeypatch.setattr(A, "run_persona_oneshot", oneshot)
    monkeypatch.setattr("xlii.chat_backend.home_provider_name", lambda c: (c.home or {}).get("provider") or "xai")
    rc = A._cmd_ask_persona(argparse.Namespace(prompt="hey", attach=None, outbox=None), "mojo")
    out = capsys.readouterr()
    return rc, out.out, out.err


def test_hey_from_the_phone_is_answered_by_the_second_brain(providers, monkeypatch, capsys):
    """source: spec proposals/mojo-knows-its-house.md K6 — when the home brain refuses with 402, the next configured brain answers so one vendor's billing is not a single point of failure"""
    _boot(monkeypatch)

    def oneshot(persona, prompt, *, cfg, chat_backend, **kw):
        if chat_backend == "backend:xai":
            raise QUOTA
        return f"hello from {chat_backend}"

    rc, out, err = _run_ask(monkeypatch, capsys, _cfg(then=["anthropic"]), oneshot)
    assert rc == 0
    assert out == "[answered by Anthropic · xAI refused: out of credit or at limit]\nhello from backend:anthropic\n"
    assert R.MARKER not in err                                # the turn was answered: nothing is reported as failed
    rc, out, err = _run_ask(monkeypatch, capsys, _cfg(), oneshot)        # one brain: K5's road
    assert rc == 1 and out == ""
    assert R.parse_marker(err) == (B.OUT_OF_CREDIT, "xai", 402)
    assert R.phone_reply("cloudbox", rc, err)[0].endswith("spending limit (402). The key was accepted.")


def test_a_node_with_no_key_for_its_first_brain_boots_on_the_second(providers, monkeypatch, capsys):
    """source: spec proposals/mojo-knows-its-house.md K6 (no key is one of the refusals the next brain answers)"""
    from xlii.pool import MissingCredentials

    def boot(cfg, **kw):
        if not cfg.home.get("provider"):
            raise MissingCredentials("no API keys configured")
        return SimpleNamespace(pool=None, chat_backend="backend:anthropic", xai_clients=None)

    monkeypatch.setattr("xlii.session_boot.boot_session_pool", boot)
    rc, out, err = _run_ask(monkeypatch, capsys, _cfg(then=["anthropic"]),
                            lambda persona, prompt, *, chat_backend, **kw: f"hi from {chat_backend}")
    assert rc == 0 and out == "[answered by Anthropic · xAI has no key on this node]\nhi from backend:anthropic\n"
    rc, out, err = _run_ask(monkeypatch, capsys, _cfg(), lambda *a, **k: pytest.fail("ran with no key"))
    assert rc == 1 and "no API keys configured" in err
    assert R.parse_marker(err) == (B.NO_KEY, "xai", None)
