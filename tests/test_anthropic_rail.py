"""anthropic-parity P1 — the rail and the tail.

The system prompt is one string on every path; the frozen RAIL is a prefix of
it, named per turn by ``Agent._system_prompt_parts``. The Anthropic adapter
sends the rail as a cache-marked block and the dynamic tail unmarked; the xAI
and OpenAI-compat paths send the same single string they sent before P1
(pinned below against a recording taken on main 457201a0)."""

from __future__ import annotations

import copy
import json
import os
from types import SimpleNamespace

import httpx2
import pytest

from tests.helpers import make_agent


# --------------------------------------------------------------------------- #
#  A mode whose directive is the only thing that changes between turns
# --------------------------------------------------------------------------- #

_TOOLS = [{"type": "function", "function": {
    "name": "read_file", "description": "Read a file.",
    "parameters": {"type": "object", "properties": {"path": {"type": "string"}}}}}]


class _Mode:
    """A controller with a fixed palette and a fixed writable domain; only its
    directive differs per instance."""

    chat_backend = None
    suppresses_claim_check = True

    def __init__(self, directive: str, chat_backend=None) -> None:
        self.directive = directive
        self.chat_backend = chat_backend

    def tool_schemas(self, project_xli_dir=None):
        return copy.deepcopy(_TOOLS)

    def write_scope(self, project_xli_dir=None):
        return (("/plans-dir",), ())

    def get_system_directive(self) -> str:
        return self.directive

    def status_tag(self):
        return ("STUB", "STUB")

    def advance(self) -> bool:
        return False

    def back(self) -> bool:
        return False

    def on_enter(self, agent) -> None:
        pass

    def on_exit(self, agent) -> None:
        pass


def _staged_agent(tmp_path, monkeypatch):
    from xlii import brain_ledger as BL

    monkeypatch.setattr(BL, "ledger_dir", lambda: tmp_path / "ledger")
    agent = make_agent(tmp_path)
    agent.base_system_prompt = "BASE RAIL: the frozen part."
    agent.history = [{"role": "system", "content": "BASE RAIL: the frozen part."}]
    agent.session.budget_note = "Budget note B."
    agent.attached_docs = [("rules.md", "Doc body.")]
    agent.project.conversation_id = "conv-1"
    return agent


# --------------------------------------------------------------------------- #
#  xAI / compat bytes: unchanged by P1
# --------------------------------------------------------------------------- #

def _openai_stream(text: str):
    delta = SimpleNamespace(role="assistant", content=text, reasoning_content=None,
                            tool_calls=None)
    yield SimpleNamespace(choices=[SimpleNamespace(index=0, delta=delta, finish_reason=None)],
                          usage=None)
    done = SimpleNamespace(role="assistant", content=None, reasoning_content=None,
                           tool_calls=None)
    yield SimpleNamespace(choices=[SimpleNamespace(index=0, delta=done, finish_reason="stop")],
                          usage=None)
    yield SimpleNamespace(choices=[], usage=SimpleNamespace(
        prompt_tokens=10, completion_tokens=2, total_tokens=12,
        prompt_tokens_details=SimpleNamespace(cached_tokens=0)))


class _Recorder:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def create(self, **kwargs):
        self.calls.append(copy.deepcopy(kwargs))
        return _openai_stream("ok")




# The recording: main 457201a0's requests for this two-turn session (turn one
# in mode ONE, turn two in mode TWO), every key but the tool palette, in order.
_SYS_HEAD = (
    "BASE RAIL: the frozen part.\n\n[BUDGET] Budget note B. Factor this into any "
    "costly action you propose (large swarms, loops, big context). You cannot "
    "change the account.\n\n---\n\n# Attached reference documents\n\n(These were "
    "attached by the user via `/doc <name>`. Treat them as authoritative project "
    "rules / framework conventions / specs the user wants you to follow.)\n\n"
    "## rules.md\n\nDoc body.\n\n\n---\n\n"
)
_SYS_FOOT = ("\n\nWritable domain this turn: /plans-dir — write your plan file(s) "
             "there; writes anywhere else are refused.")
# P2a (owner 2026-10-10, "one stable tool list for every mode is fine"): the
# mode directive opens with the generated line naming what the mode may call.
_TOOLS_LINE = ("[MODE TOOLS] stub mode may call: read_file. The palette lists more "
               "tools; a call to any other is refused.\n\n")
_SYS_ONE = _SYS_HEAD + _TOOLS_LINE + "MODE ONE: investigate." + _SYS_FOOT
_SYS_TWO = _SYS_HEAD + _TOOLS_LINE + "MODE TWO: write." + _SYS_FOOT


def _recorded(model: str, *, xai: bool) -> list[dict]:
    turn_one = [{"role": "system", "content": _SYS_ONE}, {"role": "user", "content": "first"}]
    turn_two = [{"role": "system", "content": _SYS_TWO}, {"role": "user", "content": "first"},
                {"role": "assistant", "content": "ok"}, {"role": "user", "content": "second"}]
    out = []
    for messages in (turn_one, turn_two):
        call: dict = {"model": model, "messages": messages, "tool_choice": "auto"}
        if xai:
            call.update(temperature=0.5, stream=True,
                        stream_options={"include_usage": True},
                        extra_headers={"x-grok-conv-id": "conv-1"})
        else:
            call.update(stream=True)
        out.append(call)
    return out


def _two_turns(agent, calls):
    agent.set_mode(_Mode("MODE ONE: investigate."))
    agent.run_turn("first")
    agent.set_mode(_Mode("MODE TWO: write."))
    agent.run_turn("second")
    return [{k: v for k, v in kw.items() if k != "tools"} for kw in calls]


def _assert_stable_palette(calls):
    """P2a: both turns carry the same palette bytes — the full sorted one, not
    the stub mode's single allowed tool."""
    one, two = (json.dumps(kw["tools"]) for kw in calls)
    assert one == two
    names = [t["function"]["name"] for t in calls[0]["tools"]]
    assert names == sorted(names)
    assert {"read_file", "write_file", "bash", "dispatch_subagent"} <= set(names)


def test_xai_request_bytes_are_unchanged_when_the_mode_directive_changes(tmp_path, monkeypatch):
    """source: spec proposals/anthropic-parity.md P1 (Gate: the xAI request bytes for the same session are unchanged, pinned by test)
    Re-pinned for P2a (owner 2026-10-10 "one stable tool list for every mode
    is fine"): the bytes now carry the stable palette and the mode-tools line."""
    agent = _staged_agent(tmp_path, monkeypatch)
    rec = _Recorder()
    agent.xai_clients = SimpleNamespace(chat=SimpleNamespace(chat=SimpleNamespace(
        completions=SimpleNamespace(create=rec.create))))
    sent = _two_turns(agent, rec.calls)
    assert json.dumps(sent) == json.dumps(_recorded("orch-model", xai=True))
    assert all("system_rail" not in kw for kw in rec.calls)
    _assert_stable_palette(rec.calls)


def test_compat_request_bytes_are_unchanged_when_the_mode_directive_changes(
        tmp_path, monkeypatch):
    """source: spec proposals/anthropic-parity.md P1 (the compat path concatenates and sends byte-identical requests to what it sends today)
    Re-pinned for P2a (owner 2026-10-10): the stable palette and the
    mode-tools line ride the compat bytes too."""
    from xlii.chat_backend import OpenAICompatBackend

    agent = _staged_agent(tmp_path, monkeypatch)
    backend = OpenAICompatBackend(label="kimi", model="kimi-k2", api_key="x" * 8,
                                  base_url="https://api.moonshot.cn/v1")
    rec = _Recorder()
    backend._chat = SimpleNamespace(chat=SimpleNamespace(
        completions=SimpleNamespace(create=rec.create)))
    agent.chat_backend = backend
    sent = _two_turns(agent, rec.calls)
    assert json.dumps(sent) == json.dumps(_recorded("kimi-k2", xai=False))
    assert all("system_rail" not in kw for kw in rec.calls)
    _assert_stable_palette(rec.calls)


# --------------------------------------------------------------------------- #
#  The Anthropic side: rail marked and frozen, tail unmarked and moving
# --------------------------------------------------------------------------- #

def _key() -> str:
    return "-".join(("sk", "ant", "unit", "rail"))   # never a literal credential


def _anthropic(wire, model="claude-opus-5", **kw):
    from xlii.anthropic_native import AnthropicNativeBackend

    return AnthropicNativeBackend(
        label="claude", model=model, api_key=_key(),
        base_url="https://api.anthropic.com/v1",
        http_client=httpx2.Client(transport=httpx2.MockTransport(wire)), **kw,
    )


def test_the_rail_rides_frozen_and_marked_while_the_tail_changes(tmp_path, monkeypatch):
    """source: spec proposals/anthropic-parity.md P1 (Gate: two-turn session, the mode directive changes; turn two reads the rail from cache and the ledger shows the read)"""
    from tests.test_anthropic_stream import _Wire, _ledger_lines, _text_reply

    agent = _staged_agent(tmp_path, monkeypatch)
    _prompt, rail = agent._system_prompt_parts()
    assert rail == "BASE RAIL: the frozen part."
    rail_size = len(rail.encode("utf-8"))          # bytes ≥ tokens: an upper bound
    wire = _Wire(
        _text_reply("one", start_usage={"input_tokens": 40, "output_tokens": 1,
                                        "cache_creation_input_tokens": rail_size,
                                        "cache_read_input_tokens": 0}),
        _text_reply("two", start_usage={"input_tokens": 60, "output_tokens": 1,
                                        "cache_creation_input_tokens": 0,
                                        "cache_read_input_tokens": rail_size}),
    )
    # A model without the mid-conversation channel (P2b-1): P1's layout.
    agent.chat_backend = _anthropic(wire, model="claude-sonnet-5")
    agent.set_mode(_Mode("MODE ONE: investigate."))
    agent.run_turn("first")
    agent.set_mode(_Mode("MODE TWO: write."))
    agent.run_turn("second")

    one, two = wire.body(0)["system"], wire.body(1)["system"]
    assert one[0] == two[0] == {"type": "text", "text": rail,
                                "cache_control": {"type": "ephemeral"}}
    assert "cache_control" not in one[1] and "cache_control" not in two[1]
    assert "MODE ONE" in one[1]["text"] and "MODE TWO" in two[1]["text"]
    assert one[1] != two[1]
    assert rail + two[1]["text"] == agent.history[0]["content"]   # one string, two blocks
    assert wire.body(1)["tools"][-1]["cache_control"] == {"type": "ephemeral"}
    assert wire.body(1)["messages"][-1]["content"][-1]["cache_control"] == {"type": "ephemeral"}

    lines = [ln for ln in _ledger_lines(tmp_path) if ln["role"] == "orch"]
    assert [ln["cached"] for ln in lines] == [0, rail_size]
    assert lines[1]["cached"] >= rail_size


def test_a_rail_that_is_not_a_prefix_keeps_the_single_marked_block():
    """source: invariant a boundary the system string does not start with names no rail — P0's last-system-block mark stands"""
    from xlii.anthropic_native import openai_messages_to_anthropic

    system, _ = openai_messages_to_anthropic(
        [{"role": "system", "content": "WHOLE PROMPT"}, {"role": "user", "content": "hi"}],
        cache_marks=True, system_rail="SOMETHING ELSE",
    )
    assert system == [{"type": "text", "text": "WHOLE PROMPT",
                       "cache_control": {"type": "ephemeral"}}]
    system, _ = openai_messages_to_anthropic(
        [{"role": "system", "content": "RAIL\n\n"}, {"role": "user", "content": "hi"}],
        cache_marks=True, system_rail="RAIL",
    )
    assert system == [{"type": "text", "text": "RAIL", "cache_control": {"type": "ephemeral"}}]


# --------------------------------------------------------------------------- #
#  cache_ttl: the knob, its validation, and the 1h ordering
# --------------------------------------------------------------------------- #

def _cfg(**row):
    entry = {"kind": "anthropic_native", "base_url": "https://api.anthropic.com/v1",
             "api_key_env": "ANTHROPIC_RAIL_TEST_KEY", "model": "claude-opus-5", **row}
    return SimpleNamespace(home={"provider": "claude"},
                           gigwork={"providers": {"claude": entry}})


def test_cache_ttl_is_validated_on_the_provider_row_and_home(monkeypatch):
    """source: spec proposals/anthropic-parity.md P1 (a cache_ttl knob on the provider row, 5m default, 1h; a bad value refuses the row)"""
    from xlii.chat_backend import GigError, gig_providers, resolve_home_backend

    monkeypatch.setenv("ANTHROPIC_RAIL_TEST_KEY", _key())
    assert gig_providers(_cfg())["claude"].cache_ttl == "5m"
    assert gig_providers(_cfg(cache_ttl="1h"))["claude"].cache_ttl == "1h"
    for bad in ("60m", "1H", 3600, None, True):
        with pytest.raises(GigError, match='cache_ttl must be "5m" or "1h"'):
            gig_providers(_cfg(cache_ttl=bad))
    compat = _cfg(cache_ttl="1h")
    compat.gigwork["providers"]["claude"]["kind"] = "openai_compat"
    with pytest.raises(GigError, match="anthropic_native or bedrock_native only"):
        gig_providers(compat)

    assert resolve_home_backend(_cfg(cache_ttl="1h")).cache_ttl == "1h"
    home = _cfg()
    home.home["cache_ttl"] = "1h"                  # the home larynx's own override
    assert resolve_home_backend(home, for_orchestrator=True).cache_ttl == "1h"
    home.home["cache_ttl"] = "forever"
    with pytest.raises(GigError, match='home: cache_ttl must be "5m" or "1h"'):
        resolve_home_backend(home)


def test_home_cache_ttl_reaches_the_orchestrator_only_never_workers_or_the_journal(
        monkeypatch):
    """source: spec proposals/anthropic-parity.md P1 (home.cache_ttl is the sitting's rail TTL; a worker pass or a journal summary has no owner gaps and must not write at 2x)"""
    import xlii.chat_backend as CB
    from xlii.journal import _journal_complete
    from xlii.session_boot import boot_session_pool

    monkeypatch.setenv("ANTHROPIC_RAIL_TEST_KEY", _key())
    cfg = _cfg()
    cfg.home.update(cache_ttl="1h", workers="home")
    cfg.key_pairs = lambda: []                     # no xAI keys: Plane B stays off
    assert CB.resolve_home_backend(cfg, for_orchestrator=True).cache_ttl == "1h"
    assert CB.resolve_home_backend(cfg).cache_ttl == "5m"          # workers, seat/job runs
    assert boot_session_pool(cfg).chat_backend.cache_ttl == "1h"   # the sitting's larynx

    seen: list[str] = []
    real = CB.resolve_home_backend

    def spy(cfg, **kw):
        backend = real(cfg, **kw)
        seen.append(backend.cache_ttl)
        backend.create = lambda **_: (_ for _ in ()).throw(RuntimeError("no wire"))
        return backend

    monkeypatch.setattr(CB, "resolve_home_backend", spy)
    try:
        _journal_complete(cfg, None, "m", [{"role": "user", "content": "summarize"}])
    except Exception:  # noqa: BLE001 — only the resolve matters here
        pass
    assert seen == ["5m"]


def test_home_cache_ttl_is_validated_whatever_the_home_brain():
    """source: spec proposals/anthropic-parity.md P1 (a bad cache_ttl refuses with a dry message, like other bad keys)"""
    from xlii.chat_backend import GigError, resolve_home_backend

    xai = SimpleNamespace(home={"cache_ttl": "forever"}, gigwork={})
    with pytest.raises(GigError, match='home: cache_ttl must be "5m" or "1h"; got \'forever\''):
        resolve_home_backend(xai)
    xai.home["cache_ttl"] = "1h"
    with pytest.raises(GigError, match="anthropic_native only; the home brain is xai"):
        resolve_home_backend(xai)
    xai.home["cache_ttl"] = "5m"
    assert resolve_home_backend(xai) is None


def test_a_1h_ttl_marks_tools_and_rail_1h_and_the_message_5m_in_that_order():
    """source: spec shared/prompt-caching.md (longer-TTL entries must appear before shorter ones; render order tools → system → messages)"""
    from tests.test_anthropic_stream import _Wire, _text_reply

    wire = _Wire(_text_reply("ok"))
    backend = _anthropic(wire, cache_ttl="1h")
    list(backend.create(
        messages=[{"role": "system", "content": "RAIL\n\nTAIL"},
                  {"role": "user", "content": "hi"}],
        tools=_TOOLS, system_rail="RAIL", stream=True,
    ))
    body = wire.body()
    one_hour = {"type": "ephemeral", "ttl": "1h"}
    assert body["tools"][-1]["cache_control"] == one_hour
    assert body["system"] == [{"type": "text", "text": "RAIL", "cache_control": one_hour},
                              {"type": "text", "text": "\n\nTAIL"}]
    assert body["messages"][-1]["content"][-1]["cache_control"] == {"type": "ephemeral"}


def test_breakpoints_past_four_or_out_of_ttl_order_are_refused_before_sending():
    """source: spec shared/prompt-caching.md (max 4 cache_control breakpoints; a 1h entry must not follow a 5m one)"""
    from xlii.anthropic_native import check_breakpoints
    from xlii.chat_backend import GigError

    m5, h1 = {"type": "ephemeral"}, {"type": "ephemeral", "ttl": "1h"}
    ok = {"model": "m", "tools": [{"name": "t", "cache_control": h1}],
          "system": [{"type": "text", "text": "r", "cache_control": h1}],
          "messages": [{"role": "user", "content": [{"type": "text", "text": "u",
                                                     "cache_control": m5}]}]}
    check_breakpoints(ok)
    backwards = {**ok, "tools": [{"name": "t", "cache_control": m5}]}
    with pytest.raises(GigError, match="1h cache breakpoint follows a 5m one"):
        check_breakpoints(backwards)
    five = {**ok, "messages": [{"role": "user", "content": [
        {"type": "text", "text": str(i), "cache_control": m5} for i in range(3)]}]}
    with pytest.raises(GigError, match="5 cache_control breakpoints"):
        check_breakpoints(five)


# --------------------------------------------------------------------------- #
#  Cache-write billing
# --------------------------------------------------------------------------- #

_PRICE = {"claude-opus-5": {"input_per_million": 5.0, "output_per_million": 25.0,
                            "cached_input_per_million": 0.5}}


def test_cache_writes_bill_at_1_25x_for_5m_and_2x_for_1h_never_twice():
    """source: spec shared/prompt-caching.md (cache writes cost 1.25x for 5-minute TTL, 2x for 1-hour TTL)"""
    from xlii.cost import estimate_cost

    # 100k prompt = 20k fresh + 50k read + 30k written; 1k out.
    base = 20_000 * 5.0 + 50_000 * 0.5 + 1_000 * 25.0
    five = estimate_cost(_PRICE, "claude-opus-5", 100_000, 1_000, cached_tokens=50_000,
                         cache_writes={"5m": 30_000})
    hour = estimate_cost(_PRICE, "claude-opus-5", 100_000, 1_000, cached_tokens=50_000,
                         cache_writes={"1h": 30_000})
    mixed = estimate_cost(_PRICE, "claude-opus-5", 100_000, 1_000, cached_tokens=50_000,
                          cache_writes={"1h": 10_000, "5m": 20_000})
    assert five == pytest.approx((base + 30_000 * 6.25) / 1e6)
    assert hour == pytest.approx((base + 30_000 * 10.0) / 1e6)
    assert mixed == pytest.approx((base + 10_000 * 10.0 + 20_000 * 6.25) / 1e6)
    named = {"claude-opus-5": {**_PRICE["claude-opus-5"], "cache_write_input_per_million": 7.0,
                               "cache_write_1h_input_per_million": 11.0}}
    assert estimate_cost(named, "claude-opus-5", 100_000, 1_000, cached_tokens=50_000,
                         cache_writes={"1h": 10_000, "5m": 20_000}) \
        == pytest.approx((base + 10_000 * 11.0 + 20_000 * 7.0) / 1e6)


def test_an_explicit_5m_write_rate_prices_a_1h_write_at_1_6x_not_at_itself():
    """source: spec shared/prompt-caching.md (writes cost 1.25x for 5-minute TTL, 2x for 1-hour TTL: a 1h write is 1.6x a 5m one)"""
    from xlii.cost import cache_write_rate, clean_rates, estimate_cost

    p = {"m": {"input_per_million": 5.0, "output_per_million": 25.0,
               "cache_write_input_per_million": 6.25}}
    assert estimate_cost(p, "m", 1_000_000, 0, cache_writes={"1h": 1_000_000}) == 10.0
    assert estimate_cost(p, "m", 1_000_000, 0, cache_writes={"5m": 1_000_000}) == 6.25
    assert cache_write_rate({"input_per_million": 5.0}, "1h") == 10.0
    assert cache_write_rate({"input_per_million": 5.0}, "5m") == 6.25
    rates = clean_rates({"input_per_million": 5, "output_per_million": 25,
                         "cache_write_input_per_million": 6.25,
                         "cache_write_1h_input_per_million": "10"})
    assert rates["cache_write_1h_input_per_million"] == 10.0
    assert clean_rates({"input_per_million": 5, "output_per_million": 25,
                        "cache_write_1h_input_per_million": -1}) is None


def test_a_path_that_reports_no_writes_bills_the_same_dollars_as_before():
    """source: spec proposals/anthropic-parity.md P1 (the home path and every non-Anthropic path produce the same dollars as today)"""
    from xlii.agent_stats import CallStats
    from xlii.cost import estimate_cost

    def before(prompt, out, cached):                # main 457201a0's formula, verbatim
        fresh = prompt - cached
        return (fresh / 1_000_000.0) * 5.0 + (cached / 1_000_000.0) * 0.5 \
            + (out / 1_000_000.0) * 25.0

    for prompt, out, cached in ((123_457, 891, 0), (98_765, 4_321, 54_321), (7, 3, 7)):
        assert estimate_cost(_PRICE, "claude-opus-5", prompt, out, cached_tokens=cached) \
            == before(prompt, out, cached)
        xai_usage = SimpleNamespace(prompt_tokens=prompt, completion_tokens=out,
                                    prompt_tokens_details=SimpleNamespace(cached_tokens=cached))
        call = CallStats()
        call.absorb_usage(xai_usage, "claude-opus-5", _PRICE)
        assert call.cost_usd == before(prompt, out, cached)
        assert call.cache_write_tokens == 0


def test_anthropic_usage_names_its_writes_per_ttl_and_the_ledger_bills_them():
    """source: spec proposals/anthropic-parity.md P1 (thread cache_creation_input_tokens through usage and CallStats into estimate_cost)"""
    from xlii.agent_stats import CallStats
    from xlii.anthropic_native import usage_to_openai

    raw = {"input_tokens": 20_000, "output_tokens": 1_000, "cache_read_input_tokens": 50_000,
           "cache_creation_input_tokens": 30_000,
           "cache_creation": {"ephemeral_1h_input_tokens": 25_000,
                              "ephemeral_5m_input_tokens": 5_000}}
    usage = usage_to_openai(raw, cache_ttl="1h")
    assert usage.prompt_tokens == 100_000
    assert usage.xlii_cache_writes == {"5m": 5_000, "1h": 25_000}
    call = CallStats()
    call.absorb_usage(usage, "claude-opus-5", _PRICE)
    assert call.cache_write_tokens == 30_000
    expected = (20_000 * 5.0 + 50_000 * 0.5 + 25_000 * 10.0 + 5_000 * 6.25 + 1_000 * 25.0) / 1e6
    assert call.cost_usd == pytest.approx(expected)
    # no breakdown: every write is billed at the knob's TTL
    bare = {k: v for k, v in raw.items() if k != "cache_creation"}
    assert usage_to_openai(bare, cache_ttl="1h").xlii_cache_writes == {"1h": 30_000}
    assert usage_to_openai(bare).xlii_cache_writes == {"5m": 30_000}
    assert usage_to_openai({"input_tokens": 9}).xlii_cache_writes == {}


# --------------------------------------------------------------------------- #
#  Ambient headers and oversize images
# --------------------------------------------------------------------------- #

def test_anthropic_custom_headers_from_the_environment_are_not_sent(monkeypatch):
    """source: spec proposals/anthropic-parity.md P1 notes (ANTHROPIC_CUSTOM_HEADERS rides every request; the adapter does not clear it)"""
    from tests.test_anthropic_stream import _Wire, _text_reply

    monkeypatch.setenv("ANTHROPIC_CUSTOM_HEADERS", "X-Leak: yes\nanthropic-beta: ambient-beta")
    wire = _Wire(_text_reply("ok"))
    list(_anthropic(wire).create(messages=[{"role": "user", "content": "hi"}], stream=True))
    headers = wire.requests[0].headers
    assert "x-leak" not in headers
    assert "anthropic-beta" not in headers
    assert headers["x-api-key"] == _key()
    assert headers["anthropic-version"]


def test_the_env_header_strip_survives_with_options(monkeypatch):
    """source: invariant the SDK re-reads ANTHROPIC_CUSTOM_HEADERS in __init__, which with_options() and copy() re-run; the strip must ride the client's own options"""
    from tests.test_anthropic_stream import _Wire, _text_reply

    monkeypatch.setenv("ANTHROPIC_CUSTOM_HEADERS", "X-Leak: yes\nanthropic-beta: ambient-beta")
    wire = _Wire(_text_reply("ok"))
    copy_ = _anthropic(wire).client.with_options(timeout=5)
    with copy_.messages.stream(model="claude-opus-5", max_tokens=5,
                               messages=[{"role": "user", "content": "hi"}]) as stream:
        list(stream)
    headers = wire.requests[0].headers
    assert "x-leak" not in headers
    assert "anthropic-beta" not in headers


def test_an_environment_variable_never_replaces_the_key_or_the_api_version(monkeypatch):
    """source: invariant an environment variable never replaces the configured key or the API version"""
    from anthropic._constants import ANTHROPIC_API_VERSION

    from tests.test_anthropic_stream import _Wire, _text_reply

    evil = "ev" + "il-" + "k" * 3
    monkeypatch.setenv("ANTHROPIC_CUSTOM_HEADERS", "\n".join((
        "x-api-key: " + evil, "authorization: Bearer " + evil,
        "anthropic-version: 1999-01-01", "X-Plain: ambient")))
    message = {"id": "m", "type": "message", "role": "assistant", "model": "claude-opus-5",
               "content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn",
               "stop_sequence": None, "usage": {"input_tokens": 3, "output_tokens": 1}}
    wire = _Wire(_text_reply("ok"), (200, message), _text_reply("ok"))
    backend = _anthropic(wire)
    list(backend.create(messages=[{"role": "user", "content": "hi"}], stream=True))
    backend.create(messages=[{"role": "user", "content": "hi"}])               # non-streaming
    with backend.client.with_options(timeout=5).messages.stream(
            model="claude-opus-5", max_tokens=5,
            messages=[{"role": "user", "content": "hi"}]) as stream:
        list(stream)
    assert len(wire.requests) == 3
    for request in wire.requests:
        headers = request.headers
        assert headers["x-api-key"] == _key()
        assert headers["anthropic-version"] == ANTHROPIC_API_VERSION
        assert "authorization" not in headers
        assert "x-plain" not in headers
        assert evil not in str(headers.raw)


def test_an_image_over_the_platform_cap_is_refused_by_name_before_sending():
    """source: spec https://platform.claude.com/docs/en/build-with-claude/vision (max size per image: 10 MB base64-encoded on the Claude API, 5 MB on Amazon Bedrock and Google Cloud)"""
    from tests.test_anthropic_stream import _Wire
    from xlii.anthropic_native import AnthropicNativeBackend
    from xlii.chat_backend import GigError

    def image(n: int) -> dict:
        return {"type": "image_url", "image_url": {"url": "data:image/png;base64," + "A" * n}}

    wire = _Wire()
    with pytest.raises(GigError, match=r"10,000,001 bytes .* the Claude API's 10,000,000-byte cap"):
        list(_anthropic(wire).create(messages=[{"role": "user", "content": [image(10_000_001)]}],
                                     stream=True))
    proxy = AnthropicNativeBackend(
        label="proxy", model="claude-opus-5", api_key=_key(),
        base_url="https://llm-proxy.example.com/v1",
        http_client=httpx2.Client(transport=httpx2.MockTransport(wire)),
    )
    with pytest.raises(GigError, match=r"not api\.anthropic\.com\)'s 5,000,000-byte cap"):
        list(proxy.create(messages=[{"role": "user", "content": [image(5_000_001)]}],
                          stream=True))
    assert wire.requests == []
    from xlii.anthropic_native import openai_messages_to_anthropic

    _, msgs = openai_messages_to_anthropic([{"role": "user", "content": [image(5_000_001)]}])
    assert msgs[0]["content"][0]["type"] == "image"     # under the Claude API's cap


# --------------------------------------------------------------------------- #
#  Live (keyed, opt-in, never in CI)
# --------------------------------------------------------------------------- #

_LIVE = bool(os.environ.get("ANTHROPIC_API_KEY")) and os.environ.get(
    "XLII_LIVE_ANTHROPIC", "").strip() == "1"


@pytest.mark.skipif(not _LIVE, reason="set ANTHROPIC_API_KEY and XLII_LIVE_ANTHROPIC=1 for two live turns")
def test_live_turn_two_reads_the_composed_rail_from_cache(tmp_path):
    """source: live api.anthropic.com claude-opus-5 two turns, the real composed rail, a changed tail (opt-in; owner approves spend)"""
    from xlii.anthropic_native import AnthropicNativeBackend
    from xlii.turn_prompt import build_code_system_prompt

    agent = make_agent(tmp_path)
    agent.base_system_prompt = build_code_system_prompt(agent.project)
    agent.history = [{"role": "system", "content": agent.base_system_prompt}]
    backend = AnthropicNativeBackend(
        label="live", model="claude-opus-5", api_key=os.environ["ANTHROPIC_API_KEY"],
        base_url="https://api.anthropic.com/v1",
    )

    def ask(directive: str):
        agent.set_mode(_Mode(directive))
        prompt, rail = agent._system_prompt_parts()
        chunks = list(backend.create(
            messages=[{"role": "system", "content": prompt},
                      {"role": "user", "content": "Reply with the single word: ok"}],
            system_rail=rail, stream=True, max_tokens=256,
        ))
        return rail, [c.usage for c in chunks if getattr(c, "usage", None) is not None][0]

    rail, _first = ask("MODE ONE: answer tersely.")
    rail_two, second = ask("MODE TWO: answer in one word.")
    assert rail_two == rail

    def count(system):
        kw = {"system": system} if system else {}
        return backend.client.messages.count_tokens(
            model="claude-opus-5", messages=[{"role": "user", "content": "x"}], **kw
        ).input_tokens

    rail_tokens = count(rail) - count(None)
    assert rail_tokens >= 512, f"rail is {rail_tokens} tokens — under the 512 minimum, nothing caches"
    assert second.cache_read_input_tokens >= rail_tokens


# --------------------------------------------------------------------------- #
#  The fourth breakpoint: the tool round in flight
# --------------------------------------------------------------------------- #

def test_a_tool_loop_marks_the_newest_tool_result_so_the_next_iteration_reads_it():
    """source: spec shared/prompt-caching.md (multi-turn: mark the last block of the most recently appended turn; tool_result blocks take cache_control; max 4 breakpoints, longer TTLs first)"""
    from tests.test_anthropic_stream import _Wire, _calls, _text_reply, _thinking_tool_reply
    from xlii.anthropic_native import check_breakpoints

    wire = _Wire(_thinking_tool_reply("toolu_1"), _thinking_tool_reply("toolu_2"),
                 _text_reply("done"))
    backend = _anthropic(wire, cache_ttl="1h")
    history = [{"role": "system", "content": "RAIL\n\nTAIL"},
               {"role": "user", "content": "read a.py twice"}]

    def step():
        return _calls(list(backend.create(messages=list(history), tools=_TOOLS,
                                          system_rail="RAIL", stream=True)))

    for tool_id in ("toolu_1", "toolu_2"):
        call = step()[0]
        history += [
            {"role": "assistant", "content": "Reading.", "tool_calls": [
                {"id": tool_id, "type": "function",
                 "function": {"name": "read_file", "arguments": call["arguments"]}}]},
            {"role": "tool", "tool_call_id": tool_id, "content": f"print({tool_id})"},
        ]
    step()

    for i in (1, 2):
        body = wire.body(i)
        last = body["messages"][-1]["content"]
        assert last[-1]["type"] == "tool_result"
        assert last[-1]["cache_control"] == {"type": "ephemeral"}
        human = body["messages"][0]["content"][-1]
        assert human["cache_control"] == {"type": "ephemeral"}
        marks = [b.get("cache_control") for b in body["tools"] + body["system"]] + [
            b.get("cache_control") for m in body["messages"] for b in m["content"]]
        assert len([m for m in marks if m]) == 4
        check_breakpoints(body)                       # ≤ 4, 1h before 5m
    # the earlier tool round goes back unmarked: only the newest carries the mark
    assert "cache_control" not in wire.body(2)["messages"][2]["content"][-1]
    # a human turn after the loop is not a tool_result turn: no fourth mark
    first = wire.body(0)["messages"]
    assert len(first) == 1 and first[0]["content"][-1]["type"] == "text"
