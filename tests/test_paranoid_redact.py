"""Paranoid mode P0–P1 (proposals/paranoid-mode.md): a loopback privacy gig,
and code redaction with the map kept at home."""

from __future__ import annotations

import getpass
import json
import socket
from types import SimpleNamespace

import pytest

from tests.helpers import make_agent, make_cfg
from xlii import redact as R
from xlii.project_paths import user_home

JID = "me@home.example.org"
CODENAME = "Project Bluefin"


def _chunk(content=None, tool=None, finish=None):
    delta = SimpleNamespace(content=content, tool_calls=tool, reasoning_content=None)
    return SimpleNamespace(usage=None, choices=[SimpleNamespace(delta=delta, finish_reason=finish)])


def _tool(i, *, id=None, name=None, args=None):
    return [SimpleNamespace(index=i, id=id, function=SimpleNamespace(name=name, arguments=args))]


class FakeBrain:
    """A gig backend that records exactly what it was sent."""

    label = "paranoid-test"

    def __init__(self, redact=True, chunks=None):
        self.redact = redact
        self.calls: list[dict] = []
        self.chunks = chunks if chunks is not None else [
            _chunk("Your notes are in <ho"), _chunk("me>/proj/notes.md, <user>."),
            _chunk(tool=_tool(0, id="c1", name="read_file", args='{"path": "<home>/pr')),
            _chunk(tool=_tool(0, args='oj/notes.md"}'), finish="tool_calls"),
        ]

    def create(self, **kw):
        self.calls.append(json.loads(json.dumps(kw, default=str)))
        return iter(self.chunks)


def _agent(tmp_path):
    cfg = make_cfg()
    cfg.redact_also = [CODENAME]
    cfg.xmpp = {"accounts": {"me": {"jid": JID}}}                       # where the house's JIDs live
    cfg.jobs = {"muc": "jobs@conference.home.example.org"}
    agent = make_agent(tmp_path, cfg=cfg)
    home = str(user_home())
    agent.history = [
        {"role": "system", "content": f"You work in {home}/proj for {getpass.getuser()} on {socket.gethostname()}."},
        {"role": "user", "content": f"open {home}/proj/notes.md — it's for {CODENAME}, reply to {JID}"},
    ]
    return agent, home


def _call(agent, brain):
    return agent._stream_orchestrator_iteration(model="m", schemas=[], temperature=0.0, cache_hdrs=None,
                                                backend=brain)


def test_a_redacted_brain_is_sent_no_home_user_host_address_or_codename(tmp_path):
    """source: spec proposals/paranoid-mode.md (P1 gate: the payload a fake provider receives holds no home path, username, host or JID — a planted canary for each)"""
    agent, home = _agent(tmp_path)
    brain = FakeBrain()
    msg, _usage, _streamed = _call(agent, brain)
    sent = json.dumps(brain.calls[0]["messages"])
    for canary in (home, getpass.getuser(), socket.gethostname(), JID, CODENAME, CODENAME.lower()):
        assert canary.lower() not in sent.lower(), canary
    assert "<home>/proj/notes.md" in sent and "<user>" in sent
    assert agent.history[1]["content"].startswith(f"open {home}/proj/notes.md")     # local truth unchanged


def test_the_reply_and_its_tool_call_come_back_with_the_real_strings(tmp_path):
    """source: spec proposals/paranoid-mode.md (P1 gate: a tool call naming <home>/… runs against the real path)"""
    agent, home = _agent(tmp_path)
    msg, _u, _s = _call(agent, FakeBrain())
    assert msg.content == f"Your notes are in {home}/proj/notes.md, {getpass.getuser()}."
    assert "<" not in msg.content
    assert json.loads(msg.tool_calls[0].function.arguments) == {"path": f"{home}/proj/notes.md"}


def test_the_system_prefix_is_byte_identical_turn_to_turn(tmp_path):
    """source: spec proposals/paranoid-mode.md (P1 gate: the system prefix is byte-identical across two turns — the cache survives)"""
    agent, _home = _agent(tmp_path)
    first, second = FakeBrain(), FakeBrain()
    _call(agent, first)
    agent.history.append({"role": "user", "content": "and the next thing"})
    _call(agent, second)
    assert first.calls[0]["messages"][0] == second.calls[0]["messages"][0]


def test_a_canary_left_after_redaction_refuses_the_turn_and_sends_nothing(tmp_path, monkeypatch):
    """source: spec proposals/paranoid-mode.md (P1 gate: a canary left after redaction refuses the turn)"""
    agent, _home = _agent(tmp_path)
    brain = FakeBrain()
    monkeypatch.setattr(R.Redactor, "redact", lambda self, text: str(text))      # a swap that misses
    with pytest.raises(R.RedactionError, match="nothing was sent"):
        _call(agent, brain)
    assert brain.calls == []


def test_an_unmarked_brain_gets_the_turn_as_it_is(tmp_path):
    """source: invariant redaction is a property of the brain: an unmarked one is sent what it always was"""
    agent, home = _agent(tmp_path)
    brain = FakeBrain(redact=False, chunks=[_chunk("ok", finish="stop")])
    _call(agent, brain)
    assert home in json.dumps(brain.calls[0]["messages"]) and getattr(agent, "_redacted_last", None) is None


def test_a_placeholder_split_across_stream_chunks_is_restored_whole():
    """source: invariant the owner never sees a placeholder: a split `<ho` + `me>` is held until it closes"""
    r = R.Redactor([("/home/someone", "<home>")])
    sr = R.StreamRestorer(r)
    out = sr.feed("see <ho") + sr.feed("me>/x and a < b") + sr.flush()
    assert out == "see /home/someone/x and a < b"


def test_a_loopback_privacy_daemon_is_an_ordinary_gig_and_redact_is_its_flag(monkeypatch):
    """source: spec proposals/paranoid-mode.md (P0 gate: a loopback openai_compat provider resolves to OpenAICompatBackend with that URL, never a vendor host)"""
    from xlii.chat_backend import GigError, OpenAICompatBackend, gig_providers, resolve_gig_backend

    cfg = SimpleNamespace(gigwork={"providers": {"paranoid": {
        "kind": "openai_compat", "base_url": "http://127.0.0.1:8899/v1", "api_key_env": "PARANOID_KEY",
        "model": "local", "key_optional": True, "redact": True}}})
    monkeypatch.delenv("PARANOID_KEY", raising=False)
    backend = resolve_gig_backend(cfg, "paranoid")
    assert isinstance(backend, OpenAICompatBackend) and backend.redact is True
    assert "127.0.0.1:8899" in str(getattr(backend, "base_url", "") or getattr(backend, "_base_url", "")) or \
        "127.0.0.1:8899" in str(vars(backend))
    cfg.gigwork["providers"]["paranoid"]["redact"] = "yes"
    with pytest.raises(GigError, match="redact must be true or false"):
        gig_providers(cfg)
    cfg.gigwork["providers"]["paranoid"].pop("redact")
    assert resolve_gig_backend(cfg, "paranoid").redact is False


def test_a_redacted_turn_leaves_one_mark_and_an_unredacted_one_none(tmp_path):
    """source: owner 2026-10-17 "the redacted should atleast be shown as a 'button' to see what the redacted version was" """
    agent, _home = _agent(tmp_path)
    rows: list = []
    agent.redacted_sink = lambda by, line: rows.append((by, line))
    agent._redacted_calls = 0
    _call(agent, FakeBrain())
    agent._land_redacted_mark()
    assert len(rows) == 1 and rows[0][1] == "/redacted"
    assert rows[0][0].startswith("redacted · ") and "placeholders" in rows[0][0] and rows[0][0].endswith("paranoid-test")
    rows.clear()
    agent._redacted_calls = 0
    _call(agent, FakeBrain(redact=False, chunks=[_chunk("ok", finish="stop")]))
    agent._land_redacted_mark()
    assert rows == []


def test_the_button_shows_byte_for_byte_what_the_brain_received(tmp_path):
    """source: spec proposals/paranoid-mode.md (P2 gate: the button's body is byte-identical to what the fake provider received)"""
    from tests.helpers import FakeConsole
    from xlii.repl_cmds.redacted import _handler, redacted_text

    agent, home = _agent(tmp_path)
    brain = FakeBrain()
    _call(agent, brain)
    found, body = redacted_text({"agent": agent})
    assert found and json.loads(body)["messages"] == brain.calls[0]["messages"]
    assert home not in body
    con = FakeConsole()
    _handler("/redacted", {"agent": agent, "console": con})
    assert "byte for byte" in con.text and "<home>" in con.text
    assert redacted_text({"agent": make_agent(tmp_path)}) == (
        False, 'no redacted turn yet — a brain marked "redact": true gets one')


def test_the_owner_sees_the_swap_list_and_the_marked_brains_before_a_turn(tmp_path):
    """source: owner 2026-11-03 "the redact sounds good too" — a look at what a redacted brain never sees, before the first turn"""
    from xlii.repl_cmds.redacted import redact_look

    agent, home = _agent(tmp_path)
    agent.cfg.gigwork = {"providers": {"paranoid": {
        "kind": "openai_compat", "base_url": "http://127.0.0.1:8899/v1", "api_key_env": "PARANOID_KEY",
        "model": "local", "key_optional": True, "redact": True}}}
    text = redact_look({"agent": agent})
    rows = {line.split()[0]: line for line in text.splitlines() if line.startswith("  <")}
    assert "  <home>" in text and home in rows["<home>"] and "(this box)" in rows["<home>"]
    assert any(JID in r and "(the house's addresses)" in r for r in rows.values())
    assert any(r.split()[1] == "home.example.org" for r in rows.values())             # the house server
    assert any("jobs@conference.home.example.org" in r for r in rows.values())        # the job room
    assert any(CODENAME in r and "(redact_also)" in r for r in rows.values())
    assert "marked brains: paranoid" in text
    agent.cfg.gigwork = {}
    assert 'marked brains: none — add "redact": true' in redact_look({"agent": agent})


def test_the_house_domain_and_the_job_room_never_leave_either(tmp_path):
    """source: invariant the house server's domain names the owner as surely as a JID: the payload holds neither"""
    agent, _home = _agent(tmp_path)
    agent.history.append({"role": "user", "content": "post it to jobs@conference.home.example.org on home.example.org"})
    brain = FakeBrain()
    _call(agent, brain)
    sent = json.dumps(brain.calls[0]["messages"]).lower()
    assert "home.example.org" not in sent and "conference" not in sent
