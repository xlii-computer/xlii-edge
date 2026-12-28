"""dispatch_subagent advertises jam= as the multi-brain pin (see
tests/test_jam_crews.py). jam= is a schema field and fans out a crew.
"""
from __future__ import annotations
from types import SimpleNamespace
import xlii.agent as A
from tests.helpers import make_agent, make_msg


def _dispatch(agent, args):
    return A.Agent._run_worker(agent, args)


def _resp(msg):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=msg)],
        usage=SimpleNamespace(prompt_tokens=0, completion_tokens=0),
    )


def _fake_clients(scripted):
    it = iter(scripted)
    return SimpleNamespace(
        chat=SimpleNamespace(chat=SimpleNamespace(
            completions=SimpleNamespace(create=lambda **kw: next(it)))),
        label="primary",
    )


class _FakeGigBackend:
    def __init__(self, text, *, label="kimi"):
        self._text = text
        self.label = label
        self.model = "fake-gig-model"
        self.capabilities = frozenset({"chat", "tools", "memory"})

    def allows_tool(self, name):
        from xlii.chat_backend import ChatBackend
        return ChatBackend.allows_tool(self, name)

    def create(self, **kwargs):
        return _resp(make_msg(self._text, None))


def test_dispatch_schema_has_jam():
    """source: spec proposals/house-team.md (dispatch_subagent advertises jam= as the multi-brain pin)"""
    from xlii.tools import dispatch_subagent_schema
    props = dispatch_subagent_schema()["function"]["parameters"]["properties"]
    assert "jam" in props
    assert "gig" in props


def test_dispatch_subagent_jam_fans_out(tmp_path, monkeypatch):
    """source: shape"""
    agent = make_agent(tmp_path)
    agent.cfg.max_worker_iterations = 1
    agent.cfg.gigwork = {
        "providers": {
            "kimi": {"kind": "openai_compat", "base_url": "https://x.test/v1",
                     "api_key_env": "KIMI_TEST_KEY", "model": "kimi-model"},
        },
        "defaults": {"allow": ["kimi"]},
    }
    monkeypatch.setattr(
        "xlii.jam.resolve_gig_backend",
        lambda cfg, name: _FakeGigBackend("gig view", label=name),
    )
    agent.pool = SimpleNamespace(
        primary=lambda: None,
        acquire=lambda: _fake_clients([_resp(make_msg("home view", None))]),
        report_success=lambda c: None,
    )
    synth = _fake_clients([_resp(make_msg(
        "## Agreements\na\n## Conflicts\nb\n## Verdict\nc", None))])
    monkeypatch.setattr(type(agent), "clients", property(lambda self: synth))
    text, call = _dispatch(agent, {"task": "q?", "jam": "second-opinion"})
    assert text.startswith("--- jam[second-opinion]")
    assert call.iterations >= 1
