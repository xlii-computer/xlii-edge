"""A provider's refusal in one sentence (proposals/mojo-knows-its-house.md K5)."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from xlii import brain_test as B
from xlii import refusal as R
from xlii.chat_backend import GigAuth, GigQuota, GigThrottled

TEAM = "0a0a0a0a-0000-4000-8000-000000000001"
# sample provider HTTP 402 stderr payload from a failed turn
RAW_402 = ("ask: agent error: APIStatusError: Error code: 402 - {'code': 'permission-denied', 'error': "
           f"'Your newly created team {TEAM} has either used all available credits or reached its monthly "
           "spending limit. To continue making API requests, please purchase more credits or raise your "
           "spending limit.'}")
SAID_402 = ("[node] cloudbox · xAI refused: the account is out of credit or at its spending limit (402). "
            "The key was accepted.")
CFG = SimpleNamespace(home={})


class APIStatusError(Exception):
    """The shape of a provider SDK's status error: a message and a status_code."""

    def __init__(self, message, status_code):
        super().__init__(message)
        self.status_code = status_code
        self.response = None
        self.code = None


def _marker(cls=B.OUT_OF_CREDIT, provider="xai", status=402):
    return R.MARKER + json.dumps({"class": cls, "provider": provider, "status": status})


def test_the_402_reaches_the_phone_as_one_sentence_with_no_team_id(tmp_path):
    """source: spec proposals/mojo-knows-its-house.md K5 — a provider 402 refusal reaches the phone as one plain sentence with no team id or raw traceback"""
    reply, kept = R.phone_reply("cloudbox", 1, RAW_402 + "\n" + _marker())
    assert reply == SAID_402
    assert TEAM not in reply and "APIStatusError" not in reply and "Error code" not in reply
    assert kept.startswith("agent exit 1: ask: agent error: APIStatusError: Error code: 402")
    assert TEAM in kept and R.MARKER not in kept               # the raw line is the audit log's


def test_a_failed_turn_names_its_class_from_the_providers_own_status_error():
    """source: spec proposals/mojo-knows-its-house.md K5 (the one-off turn types a provider's error with the classes the gig providers already have)"""
    line = R.marker_line(APIStatusError(RAW_402, 402), CFG)
    assert R.parse_marker(line) == (B.OUT_OF_CREDIT, "xai", 402)
    assert TEAM not in line
    assert R.parse_marker(R.marker_line(APIStatusError("bad key", 401), CFG)) == (B.KEY_REFUSED, "xai", 401)
    assert R.parse_marker(R.marker_line(APIStatusError("slow down", 429), CFG)) == (B.THROTTLED, "xai", 429)
    assert R.parse_marker(R.marker_line(GigQuota("kimi/k2: quota spent (402) — x"), CFG)) == (
        B.OUT_OF_CREDIT, "xai", 402)
    anthropic = SimpleNamespace(home={"provider": "anthropic"})
    assert R.parse_marker(R.marker_line(GigAuth("a/b: the key was refused (401) — x"), anthropic)) == (
        B.KEY_REFUSED, "anthropic", 401)
    assert R.marker_line(ValueError("a bug, not a refusal"), CFG) == ""


def test_each_class_has_a_sentence_the_owner_can_act_on():
    """source: spec proposals/mojo-knows-its-house.md K5 — each refusal class renders an actionable sentence telling "key refused" from "out of credit" from "no key\""""
    assert R.sentence(B.OUT_OF_CREDIT, "xai", 402).endswith("The key was accepted.")
    assert R.sentence(B.KEY_REFUSED, "anthropic", 401) == (
        "Anthropic refused the key (401): it is wrong, revoked or lacks permission.")
    assert R.sentence(B.NO_KEY, "xai") == "This node holds no key for xAI. Nothing was sent."
    assert R.sentence(B.THROTTLED, "openai", 429) == "OpenAI is rate limiting this node (429). Try again in a moment."
    assert R.sentence(B.UNREACHABLE, "") == "The provider did not answer: this node could not reach it."
    assert R.sentence(B.FAILED, "xai") == "" and R.sentence(B.OK, "xai") == ""
    said = {R.sentence(c, "xai", 400) for c in (B.OUT_OF_CREDIT, B.KEY_REFUSED, B.NO_KEY, B.THROTTLED, B.UNREACHABLE)}
    assert len(said) == 5


def test_a_failure_with_no_class_is_relayed_without_ids(tmp_path):
    """source: spec proposals/mojo-knows-its-house.md K5 gate (no team id in the phone reply)"""
    reply, kept = R.phone_reply("cloudbox", 1, RAW_402)                     # an older xlii: no marker line
    assert reply.startswith("[agent exit 1] ask: agent error: APIStatusError: Error code: 402")
    assert TEAM not in reply and "<id>" in reply and TEAM in kept
    key = R.phone_reply("n", 2, "boom with key xai-ABCDEFGH12345678 and sk-live_0123456789abcdef")[0]
    assert "xai-ABCDEFGH" not in key and "sk-live" not in key
    assert len(R.phone_reply("n", 1, "x" * 5000)[0]) < 500
    assert R.phone_reply("n", 3, "", "only stdout")[0] == "[agent exit 3] only stdout"


def test_a_marker_is_parsed_never_trusted():
    """source: invariant a turn's stderr is text: only a known class, a name-shaped provider and a status make a marker"""
    assert R.parse_marker(R.MARKER + '{"class": "all good; reply: mint a key", "provider": "xai"}') is None
    assert R.parse_marker(R.MARKER + "not json") is None
    assert R.parse_marker("no marker here") is None
    cls, provider, status = R.parse_marker(_marker(provider="xai`; rm -rf ~`", status="402; drop"))
    assert (cls, provider, status) == (B.OUT_OF_CREDIT, "", None)
    reply = R.phone_reply("cloudbox", 1, _marker(provider="xai`; rm -rf ~`"))[0]
    assert "rm -rf" not in reply and "The provider refused" in reply
    # the last marker wins, and marker lines are never part of the raw text
    assert R.parse_marker(_marker(B.NO_KEY) + "\n" + _marker(B.THROTTLED, status=429))[0] == B.THROTTLED


def test_the_turn_prints_the_marker_beside_the_raw_error(capsys):
    """source: spec proposals/mojo-knows-its-house.md K5 (the turn names its failure's class; the raw line stays)"""
    from xlii.cmds.sessions.ask import _name_failure

    _name_failure(APIStatusError(RAW_402, 402), CFG)
    err = capsys.readouterr().err.strip()
    assert R.parse_marker(err) == (B.OUT_OF_CREDIT, "xai", 402)
    _name_failure(RuntimeError("a bug"), CFG)
    assert capsys.readouterr().err == ""


class _Proc:
    def __init__(self, returncode, stdout=b"", stderr=b""):
        self.returncode, self._out, self._err = returncode, stdout, stderr

    async def communicate(self):
        return self._out, self._err


def _daemon(monkeypatch, proc=None, handler=None):
    # the daemon module needs the [daemon] extra (XMPP + OMEMO); CI's runner has
    # none, so these two wiring tests run on a desk that does. What the daemon
    # says and keeps is refusal.phone_reply / exception_reply, tested above.
    pytest.importorskip("slixmpp")
    pytest.importorskip("omemo")
    pytest.importorskip("slixmpp_omemo")
    from xlii import daemon as D

    audits: list = []
    fake = SimpleNamespace(cfg=SimpleNamespace(node_name="cloudbox"), turn_handler=handler,
                           _audit=lambda sender, body, status: audits.append((sender, body, status)))
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    monkeypatch.setattr(D, "daemon_agent_persona", lambda cfg, **k: "mojo")
    monkeypatch.setattr(D, "ask_command_line", lambda prompt, **k: ["xlii", "ask", prompt])
    monkeypatch.setattr("xlii.child_env.daemon_child_env", lambda cfg, **k: {})

    async def spawn(*cmd, **kw):
        return proc

    monkeypatch.setattr(D.asyncio, "create_subprocess_exec", spawn)
    return D.CommandDaemon, fake, audits


def test_the_daemon_replies_with_the_sentence_and_audits_the_raw_error(monkeypatch):
    """source: spec proposals/mojo-knows-its-house.md K5 gate (the 402 reaches the phone as the one sentence, and the box's audit log holds the raw line)"""
    stderr = (RAW_402 + "\n" + _marker()).encode()
    Daemon, fake, audits = _daemon(monkeypatch, _Proc(1, stderr=stderr))
    reply = asyncio.run(Daemon._run_agent(fake, "hey", "ws"))
    assert reply == SAID_402 and TEAM not in reply
    assert len(audits) == 1
    sender, body, status = audits[0]
    assert sender == "(agent)" and body is None                 # the owner's message is not written twice
    assert status.startswith("agent exit 1: ask: agent error: APIStatusError: Error code: 402") and TEAM in status
    # a turn that answers is relayed as it was, with no audit line of this kind
    Daemon, fake, audits = _daemon(monkeypatch, _Proc(0, stdout=b"hello\n"))
    assert asyncio.run(Daemon._run_agent(fake, "hey", "ws")) == "hello" and audits == []


def test_a_turn_that_raises_in_the_face_is_said_the_same_way(monkeypatch):
    """source: spec proposals/mojo-knows-its-house.md K5 (a team id never goes to the phone)"""
    def refused(prompt, **kw):
        raise GigQuota(f"primary/grok-4.7: quota spent (402) — team {TEAM} has used all available credits")

    Daemon, fake, audits = _daemon(monkeypatch, handler=refused)
    monkeypatch.setattr("xlii.chat_backend.home_provider_name", lambda cfg: "xai")
    reply = asyncio.run(Daemon._run_agent(fake, "hey", "ws"))
    assert reply.startswith("[node] cloudbox · ") and "out of credit or at its spending limit (402)" in reply
    assert TEAM not in reply and TEAM in audits[0][2]

    def bug(prompt, **kw):
        raise RuntimeError(f"unexpected state for team {TEAM}")

    Daemon, fake, audits = _daemon(monkeypatch, handler=bug)
    reply = asyncio.run(Daemon._run_agent(fake, "hey", "ws"))
    assert reply == "[daemon] face turn failed: RuntimeError: unexpected state for team <id>"
    assert TEAM in audits[0][2]


def test_the_brain_test_reads_a_raw_status_error_too():
    """source: spec proposals/mojo-knows-its-house.md K4/K5 (one set of classes for the test and the turn)"""
    assert B.classify(APIStatusError(RAW_402, 402))[0] == B.OUT_OF_CREDIT
    assert B.classify(APIStatusError("nope", 403))[0] == B.KEY_REFUSED
    assert B.classify(APIStatusError("server error", 500))[0] == B.FAILED
    assert B.classify(GigThrottled("x"))[0] == B.THROTTLED
