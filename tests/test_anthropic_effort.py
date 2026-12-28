"""anthropic-parity P2b-2 — effort and thinking as knobs, no forced tool
choice, the loop reads why a reply stopped, and cross-turn thinking replay.

Every API rule pinned here comes from the claude-api skill (SKILL.md § Thinking
& Effort, the per-model table; § Common Pitfalls; shared/model-migration.md),
mirrored in one table (``xlii/anthropic_caps.py``). Requests go through the
official SDK over an httpx2 MockTransport, so each test pins the wire bytes.
The one live test is skipped unless ``ANTHROPIC_API_KEY`` and
``XLII_LIVE_ANTHROPIC=1`` are both set."""

from __future__ import annotations

import json
import os
from types import SimpleNamespace

import httpx2
import pytest

from tests.helpers import make_agent, make_cfg, make_project
from tests.test_anthropic_mid_system import _unmarked
from tests.test_anthropic_rail import _anthropic, _key, _staged_agent
from tests.test_anthropic_stream import (
    _Wire,
    _block_start,
    _block_stop,
    _delta,
    _end,
    _json,
    _ledger_lines,
    _start,
    _text,
    _text_reply,
)
from xlii import chat_tiers as CT
from xlii.anthropic_caps import MODEL_CAPS, knob_problem, model_caps, thinking_param
from xlii.chat_backend import GigError, ThinkingReplay, gig_providers

_ENV = "ANTHROPIC_EFFORT_TEST_KEY"


def _row(**kw) -> dict:
    return {"kind": "anthropic_native", "base_url": "https://api.anthropic.com/v1",
            "api_key_env": _ENV, "model": "claude-opus-4-8", **kw}


def _providers_cfg(**rows) -> SimpleNamespace:
    return SimpleNamespace(gigwork={"providers": rows})


def _one_stream(backend, **kw):
    msgs = kw.pop("messages", [{"role": "system", "content": "SYS"},
                               {"role": "user", "content": "hi"}])
    return list(backend.create(messages=msgs, stream=True, **kw))


# --------------------------------------------------------------------------- #
#  The one table: defaults
# --------------------------------------------------------------------------- #

def test_opus_4_8_with_defaults_sends_adaptive_thinking_explicitly():
    """source: spec claude-api skill Thinking & Effort table: Opus 4.8 omitting thinking runs without it"""
    wire = _Wire(_text_reply("ok"))
    b = _anthropic(wire, model="claude-opus-4-8")
    _one_stream(b, model="claude-opus-4-8")
    body = wire.body()
    assert body["thinking"] == {"type": "adaptive"}
    assert "output_config" not in body             # effort unset: the model's default applies
    assert "temperature" not in body
    assert b.last_effort is None


@pytest.mark.parametrize("caps", MODEL_CAPS, ids=lambda c: c.family)
def test_every_model_with_adaptive_thinking_is_sent_it_and_the_rest_are_sent_none(caps):
    """source: spec claude-api skill SKILL.md § Thinking & Effort (adaptive on every current model; Haiku 4.5 and older take budget_tokens only)"""
    sent = thinking_param(caps.family, None)
    if "adaptive" in caps.thinking:
        assert sent == {"type": "adaptive"}
    else:
        assert sent is None
    assert model_caps(caps.family) is caps
    assert model_caps("anthropic." + caps.family) is caps     # a platform prefix
    assert knob_problem(caps.family) is None                  # the defaults are always valid


def test_only_known_ids_match_a_row_and_a_guessed_future_id_is_unknown():
    """source: invariant the table names only ids the skill lists: an exact id, or that id with a dated snapshot / version / [1m] suffix; a guessed future id passes its knobs through like any unknown model"""
    from xlii.chat_backend import model_takes_mid_system

    assert model_caps("claude-opus-5-5").family == "claude-opus-5-5"
    assert model_caps("claude-opus-5-20260401").family == "claude-opus-5"
    assert model_caps("claude-fable-5-1").family == "claude-fable-5-1"
    assert model_caps("claude-haiku-4-5-20251001").family == "claude-haiku-4-5"
    assert model_caps("claude-opus-4-5-20251101").family == "claude-opus-4-5"
    assert model_caps("claude-opus-4-8[1m]").family == "claude-opus-4-8"
    assert model_caps("claude-opus-4-8@20260101").family == "claude-opus-4-8"
    for guessed in ("claude-opus-5-8", "claude-sonnet-5-8", "claude-opus-4-9",
                    "claude-fable-5-2", "claude-opus-5-5-preview"):
        assert model_caps(guessed) is None, guessed
        assert not model_takes_mid_system(guessed), guessed
        assert knob_problem(guessed, thinking="off", effort="xhigh") is None   # passed through
    assert model_takes_mid_system("claude-opus-5-5")
    assert model_caps("my-proxy-model") is None
    assert thinking_param("my-proxy-model", None) is None      # never guessed at
    assert thinking_param("my-proxy-model", "adaptive") == {"type": "adaptive"}


# --------------------------------------------------------------------------- #
#  Refusals, by name, at the row and again in the adapter
# --------------------------------------------------------------------------- #

def test_opus_5_5_with_thinking_off_is_refused_by_name_at_the_row_and_the_adapter():
    """source: spec claude-api skill SKILL.md § Thinking & Effort (Claude Opus 5.5: {type: "disabled"} returns 400 at every effort level)"""
    with pytest.raises(GigError, match=r"gigwork.providers.claude: thinking: off is refused "
                                       r"by claude-opus-5-5 — thinking is always on"):
        gig_providers(_providers_cfg(claude=_row(model="claude-opus-5-5", thinking="off")))
    wire = _Wire()
    b = _anthropic(wire, model="claude-opus-5-5", thinking="off")
    with pytest.raises(GigError, match=r"claude/claude-opus-5-5: thinking: off is refused"):
        _one_stream(b, model="claude-opus-5-5")
    assert wire.requests == []                     # refused before sending


def test_temperature_on_opus_4_8_is_refused_by_name_never_dropped():
    """source: spec claude-api skill SKILL.md § Thinking & Effort (sampling parameters removed, 400 on Opus 4.7/4.8/5/5.5, Fable and Sonnet 5)"""
    with pytest.raises(GigError, match="temperature is refused by claude-opus-4-8"):
        gig_providers(_providers_cfg(claude=_row(temperature=0.2)))
    wire = _Wire()
    b = _anthropic(wire, model="claude-opus-4-8", temperature=0.2)
    with pytest.raises(GigError, match="temperature is refused by claude-opus-4-8"):
        _one_stream(b, model="claude-opus-4-8")
    assert wire.requests == []


def test_the_row_temperature_rides_the_body_on_a_model_that_takes_sampling():
    """source: spec claude-api skill python/claude-api/sdk-upgrade.md (the 1.x SDK takes no sampling keywords; a model that still honours them gets them through extra_body)"""
    wire = _Wire(_text_reply("ok"), _text_reply("ok"))
    b = _anthropic(wire, model="claude-haiku-4-5", temperature=0.2)
    _one_stream(b, model="claude-haiku-4-5", temperature=0.9)      # the caller's is dropped
    assert wire.body()["temperature"] == 0.2
    assert "thinking" not in wire.body()                           # budget-only: none sent
    plain = _anthropic(wire, model="claude-haiku-4-5")
    _one_stream(plain, model="claude-haiku-4-5", temperature=0.9)
    assert "temperature" not in wire.body()


@pytest.mark.parametrize("model,knobs,refusal", [
    ("claude-opus-4-6", {"effort": "xhigh"}, "effort: xhigh is refused by claude-opus-4-6"),
    ("claude-haiku-4-5", {"effort": "low"}, "effort is refused by claude-haiku-4-5"),
    ("claude-haiku-4-5", {"thinking": "adaptive"},
     "thinking: adaptive is refused by claude-haiku-4-5"),
    ("claude-fable-5-1", {"thinking": "off"}, "thinking: off is refused by claude-fable-5-1"),
    ("claude-opus-5", {"thinking": "off", "effort": "xhigh"},
     "thinking: off with effort: xhigh is refused by claude-opus-5"),
    ("claude-opus-4-6", {"thinking_display": "summarized"},
     "thinking_display is refused by claude-opus-4-6"),
    ("claude-opus-4-8", {"thinking": "off", "thinking_display": "summarized"},
     "thinking_display needs thinking on"),
    ("claude-sonnet-5", {"max_tokens": 200_000}, "max_tokens: 200000 is over"),
    ("claude-opus-5", {"effort": "extreme"}, "effort must be one of"),
    ("claude-opus-5", {"thinking": "enabled"}, 'thinking must be "adaptive" or "off"'),
    ("claude-opus-5", {"max_tokens": 0}, "max_tokens must be a positive whole number"),
])
def test_a_combination_the_model_refuses_is_named_at_the_row(model, knobs, refusal):
    """source: spec claude-api skill SKILL.md § Thinking & Effort (per-model thinking modes, effort levels, display, the Opus 5 disabled-above-high rule) + shared/models.md (128K max output)"""
    with pytest.raises(GigError, match=refusal.replace("(", r"\(")):
        gig_providers(_providers_cfg(claude=_row(model=model, **knobs)))


def test_opus_5_thinking_off_at_high_effort_is_sent_as_disabled():
    """source: spec claude-api skill SKILL.md § Thinking & Effort (Claude Opus 5: {type: "disabled"} accepted only at effort high or below)"""
    wire = _Wire(_text_reply("ok"))
    _one_stream(_anthropic(wire, model="claude-opus-5", thinking="off", effort="high"),
                model="claude-opus-5")
    assert wire.body()["thinking"] == {"type": "disabled"}
    assert wire.body()["output_config"] == {"effort": "high"}


def test_effort_and_display_ride_output_config_and_thinking():
    """source: spec claude-api skill SKILL.md § Thinking & Effort (effort is output_config.effort; display "summarized" | "omitted")"""
    p = gig_providers(_providers_cfg(claude=_row(
        model="claude-opus-5", effort="max", thinking_display="summarized")))["claude"]
    assert (p.effort, p.thinking_display, p.thinking) == ("max", "summarized", None)
    wire = _Wire(_text_reply("ok"))
    b = _anthropic(wire, model="claude-opus-5", effort="max", thinking_display="summarized")
    _one_stream(b, model="claude-opus-5")
    assert wire.body()["output_config"] == {"effort": "max"}
    assert wire.body()["thinking"] == {"type": "adaptive", "display": "summarized"}
    assert b.last_effort == "max"


def test_the_knobs_are_refused_on_a_compat_row():
    """source: invariant a knob a brain cannot honour is refused by name, never dropped"""
    compat = _row(effort="high")
    compat["kind"] = "openai_compat"
    with pytest.raises(GigError, match="effort is honored by kind anthropic_native or gemini_native or openai_native or bedrock_native only"):
        gig_providers(_providers_cfg(claude=compat))


def test_max_tokens_is_a_row_knob_with_the_existing_defaults(monkeypatch):
    """source: spec claude-api skill SKILL.md § Common Pitfalls (max_tokens defaults: ~16000 non-streaming to stay under SDK HTTP timeouts, more when streaming) + proposals/anthropic-parity.md P0 finding (streamed turns 32,000)"""
    from xlii.chat_backend import resolve_gig_backend

    monkeypatch.setenv(_ENV, _key())
    plain = resolve_gig_backend(_providers_cfg(claude=_row()), "claude")
    assert (plain._max_tokens(None, stream=True), plain._max_tokens(None, stream=False)) == (
        32_000, 16_000)
    low = resolve_gig_backend(_providers_cfg(claude=_row(max_tokens=4_000)), "claude")
    assert (low._max_tokens(None, stream=True), low._max_tokens(None, stream=False)) == (4_000, 4_000)
    big = resolve_gig_backend(_providers_cfg(claude=_row(max_tokens=64_000)), "claude")
    assert big._max_tokens(None, stream=True) == 64_000
    assert big._max_tokens(1_000, stream=False) == 1_000        # an explicit caller wins
    with pytest.raises(GigError, match=r"max_tokens: 64000 is over the SDK's non-streaming "
                                       r"limit of 21,333 for a non-streamed pass"):
        big._max_tokens(None, stream=False)                   # refused, never clamped
    old = resolve_gig_backend(_providers_cfg(claude=_row(model="claude-opus-4-0")), "claude")
    assert old._max_tokens(None, stream=False) == 8_192       # the SDK's per-model limit


def test_the_non_streaming_cap_is_the_installed_sdks_own_guard():
    """source: invariant the non-streaming cap is the installed SDK's guard (anthropic _calculate_nonstreaming_timeout), so a knob under it is never refused by the SDK and one over it is refused by xlii first"""
    import anthropic
    from anthropic._constants import MODEL_NONSTREAMING_TOKENS

    from xlii.anthropic_native import nonstreaming_cap

    client = anthropic.Anthropic(api_key=_key())
    for model in ("claude-opus-4-8", "claude-opus-4-0"):
        cap = nonstreaming_cap(model)
        client._calculate_nonstreaming_timeout(cap, MODEL_NONSTREAMING_TOKENS.get(model))
        with pytest.raises(ValueError, match="Streaming is required"):
            client._calculate_nonstreaming_timeout(cap + 1, MODEL_NONSTREAMING_TOKENS.get(model))
    assert nonstreaming_cap("claude-opus-4-8") == 21_333


def test_a_row_temperature_turns_the_default_thinking_off_and_refuses_explicit_thinking():
    """source: spec claude-api skill SKILL.md § Thinking & Effort (Opus 4.6 / Sonnet 4.6 accept sampling; thinking is not compatible with a sampling parameter) — a Sonnet 4.6 row with temperature 0.3 keeps working"""
    p = gig_providers(_providers_cfg(claude=_row(model="claude-sonnet-4-6", temperature=0.3)))
    assert p["claude"].temperature == 0.3
    wire = _Wire(_text_reply("ok"))
    _one_stream(_anthropic(wire, model="claude-sonnet-4-6", temperature=0.3),
                model="claude-sonnet-4-6")
    assert wire.body()["thinking"] == {"type": "disabled"}
    assert wire.body()["temperature"] == 0.3
    with pytest.raises(GigError, match="temperature with thinking: adaptive is refused"):
        gig_providers(_providers_cfg(claude=_row(
            model="claude-sonnet-4-6", temperature=0.3, thinking="adaptive")))


# --------------------------------------------------------------------------- #
#  Forced tool choice is never sent
# --------------------------------------------------------------------------- #

_TOOLS = [{"type": "function", "function": {"name": n, "description": n,
                                            "parameters": {"type": "object", "properties": {}}}}
          for n in ("read_file", "grep")]


@pytest.mark.filterwarnings("ignore::DeprecationWarning")  # the SDK warns on retiring ids
@pytest.mark.parametrize("model", [c.family for c in MODEL_CAPS] + ["my-proxy-model"])
def test_forced_tool_choice_is_never_sent_on_any_model(model):
    """source: spec claude-api skill SKILL.md § Common Pitfalls (forced tool use removed on Fable 5.1 / Mythos 5.1 / Opus 5.5: any and tool return 400; use auto plus an instruction naming the tool)"""
    wire = _Wire(_text_reply("a"), _text_reply("b"), _text_reply("c"))
    b = _anthropic(wire, model=model)
    for choice in ("required", {"type": "function", "function": {"name": "grep"}}, "none"):
        _one_stream(b, model=model, tools=_TOOLS, tool_choice=choice)
    sent = [wire.body(i) for i in range(3)]
    assert [body["tool_choice"] for body in sent] == [
        {"type": "auto"}, {"type": "auto"}, {"type": "none"}]
    assert all(body["tool_choice"]["type"] not in ("any", "tool") for body in sent)
    assert sent[0]["messages"][-1]["content"][-1] == {
        "type": "text", "text": "Answer this with a tool call (one of: read_file, grep)."}
    assert sent[1]["messages"][-1]["content"][-1] == {
        "type": "text", "text": "Answer this with a call to the grep tool."}
    assert sent[1]["messages"][-1]["content"][0]["cache_control"] == {"type": "ephemeral"}
    assert len(sent[2]["messages"][-1]["content"]) == 1      # none: no instruction


# --------------------------------------------------------------------------- #
#  Tier rows
# --------------------------------------------------------------------------- #

def _tier_cfg(monkeypatch, tmp_path, **tiers):
    from xlii import brain_ledger as BL
    from xlii.config import GlobalConfig

    monkeypatch.setenv(_ENV, _key())
    monkeypatch.setattr(BL, "ledger_dir", lambda: tmp_path / "ledger")
    cfg = GlobalConfig(model="grok-4.7", chat_model="grok-4.7")
    cfg.gigwork = {"providers": {
        "claude": _row(),
        "claude55": _row(model="claude-opus-5-5"),
        "claude46": _row(model="claude-opus-4-6"),
        "kimi": {"kind": "openai_compat", "base_url": "https://api.kimi.com/v1",
                 "api_key_env": _ENV, "model": "k3"},
    }}
    cfg.brain_tiers = tiers
    return cfg


def test_tier_row_knobs_are_checked_against_the_brain_and_the_model(monkeypatch, tmp_path):
    """source: spec proposals/anthropic-parity.md P2b-2 (effort and thinking are tier-row knobs, refused by name the way a provider row's are)"""
    cfg = _tier_cfg(
        monkeypatch, tmp_path,
        coding={"brain": "gig:claude", "effort": "xhigh", "max_tokens": 64_000},
        grok={"brain": "model:grok-4.7", "effort": "high"},
        kimi={"brain": "gig:kimi", "effort": "high"},
        nothink={"brain": "gig:claude55", "thinking": "off"},
        old={"brain": "gig:claude46", "effort": "xhigh"},
    )
    problems = CT.lint_tiers(cfg)
    assert "tier grok: effort is honored on a anthropic_native / gemini_native / openai_native / bedrock_native brain only; model:grok-4.7 is not one" in problems
    assert "tier kimi: effort is honored by kind anthropic_native or gemini_native or openai_native or bedrock_native only; this brain is openai_compat" in problems
    assert any(p.startswith("tier nothink: thinking: off is refused by claude-opus-5-5") for p in problems)
    assert any(p.startswith("tier old: effort: xhigh is refused by claude-opus-4-6") for p in problems)
    tiers = CT.effective_tiers(cfg)
    assert {"grok", "kimi", "nothink", "old"}.isdisjoint(tiers)
    assert tiers["coding"].knobs() == {"effort": "xhigh", "max_tokens": 64_000}


def _thinking_reply(tool_id: str, thought: str) -> list[tuple[str, dict]]:
    """A tool round whose thinking block carries text (display summarized)."""
    return [_start(),
            _block_start(0, {"type": "thinking", "thinking": "", "signature": ""}),
            _delta(0, {"type": "thinking_delta", "thinking": thought}),
            _delta(0, {"type": "signature_delta", "signature": "SIG-" + tool_id}),
            _block_stop(0),
            _block_start(1, {"type": "text", "text": ""}), _text(1, "Reading."), _block_stop(1),
            _block_start(2, {"type": "tool_use", "id": tool_id, "name": "read_file", "input": {}}),
            _json(2, '{"path": "a.py"}'), _block_stop(2)] + _end("tool_use")


def _returned_blocks(tool_id: str, thought: str) -> list[dict]:
    return [{"type": "thinking", "thinking": thought, "signature": "SIG-" + tool_id},
            {"type": "text", "text": "Reading."},
            {"type": "tool_use", "id": tool_id, "name": "read_file", "input": {"path": "a.py"}}]


def test_a_tier_row_with_effort_sends_it_and_the_ledger_names_tier_and_effort(
        tmp_path, monkeypatch):
    """source: spec proposals/anthropic-parity.md P2b-2 (Gate: a tier row with effort sends it and the ledger tier field names it)

    The row mints a backend per turn; the thread's replay store is the
    agent's, so turn two still carries turn one's tool round with its
    thinking (claude-opus-4-8 has the mid-conversation channel)."""
    import xlii.chat_backend as CB

    (tmp_path / "a.py").write_text("print(1)\n")
    cfg = _tier_cfg(monkeypatch, tmp_path, coding={"brain": "gig:claude", "effort": "xhigh"})
    wire = _Wire(_thinking_reply("toolu_1", "Read it first."), _text_reply("one"),
                 _text_reply("two"))
    minted: list = []
    real = CB.resolve_gig_backend

    def resolve(c, name):
        backend = real(c, name)
        backend.http_client = httpx2.Client(transport=httpx2.MockTransport(wire))
        minted.append(backend)
        return backend

    monkeypatch.setattr(CB, "resolve_gig_backend", resolve)
    agent = make_agent(tmp_path, cfg=cfg)
    agent.chat_backend = None
    agent.session.conversational = True
    agent.session.chat_tier = "coding"
    agent.run_turn("read a.py")
    agent.run_turn("and again")

    assert len(minted) == 2 and minted[0] is not minted[1]      # a backend per turn
    for i in range(3):
        body = wire.body(i)
        assert body["model"] == "claude-opus-4-8"
        assert body["output_config"] == {"effort": "xhigh"}
        assert body["thinking"] == {"type": "adaptive"}
    rounds = [m for m in wire.body(2)["messages"] if m["role"] == "assistant"
              and any(b["type"] == "tool_use" for b in m["content"])]
    assert rounds[0]["content"] == _returned_blocks("toolu_1", "Read it first.")
    orch = [ln for ln in _ledger_lines(tmp_path) if ln["role"] == "orch"]
    assert [(ln["tier"], ln["effort"]) for ln in orch] == [("coding", "xhigh")] * 2


def test_old_ledger_lines_without_tier_or_effort_still_read(tmp_path):
    """source: invariant lines written before a field was added still read"""
    from xlii import brain_ledger as BL

    old = {"ts": 1.0, "surface": "repl", "agent": "code", "brain": "gig:claude",
           "model": "claude-opus-4-8", "role": "orch", "in": 10, "cached": 0, "out": 2,
           "usd": None}
    new = {**old, "tier": "coding", "effort": "xhigh", "cache_write": 4}
    BL.append_lines([old, new], base=tmp_path)
    rows = BL.read_lines(base=tmp_path)
    assert [r.get("effort") for r in rows] == [None, "xhigh"]
    assert BL.totals(rows, "brain")["gig:claude"]["turns"] == 2


# --------------------------------------------------------------------------- #
#  Cross-turn thinking replay
# --------------------------------------------------------------------------- #

def _rounds(body) -> list[dict]:
    return [m for m in body["messages"] if m["role"] == "assistant"
            and any(b["type"] == "tool_use" for b in m["content"])]


def _three_turns(tmp_path, monkeypatch, model="claude-opus-4-8", between=None):
    (tmp_path / "a.py").write_text("print(1)\n")
    agent = _staged_agent(tmp_path, monkeypatch)
    wire = _Wire(_thinking_reply("toolu_1", "Turn one thinks."), _text_reply("one"),
                 _thinking_reply("toolu_2", "Turn two thinks."), _text_reply("two"),
                 _thinking_reply("toolu_3", "Turn three thinks."), _text_reply("three"))
    agent.chat_backend = _anthropic(wire, model=model)
    for n, prompt in enumerate(("read a.py", "read it again", "once more")):
        if between is not None and n == 2:
            between(agent)
        agent.run_turn(prompt)
    return agent, wire


def test_three_turns_of_tool_rounds_replay_every_round_byte_for_byte(tmp_path, monkeypatch):
    """source: spec claude-api skill shared/model-migration.md § Breaking change 3 (append-only histories keep later thinking blocks valid; pass every thinking block back exactly as received)

    Gate: on a model with the mid-conversation channel, turn 3's request
    carries turns 1–2's tool rounds with their thinking byte-identical to
    what came back, and every request extends the one before it."""
    _agent, wire = _three_turns(tmp_path, monkeypatch)
    bodies = [wire.body(i) for i in range(6)]
    turn3 = bodies[4]
    assert [r["content"] for r in _rounds(turn3)] == [
        _returned_blocks("toolu_1", "Turn one thinks."),
        _returned_blocks("toolu_2", "Turn two thinks.")]
    for earlier, later in zip(bodies, bodies[1:]):
        assert later["system"] == earlier["system"]
        assert later["tools"] == earlier["tools"]
        n = len(earlier["messages"])
        assert json.dumps(_unmarked(later["messages"][:n])) == json.dumps(
            _unmarked(earlier["messages"]))


def test_without_the_channel_a_closed_round_goes_back_plain(tmp_path, monkeypatch):
    """source: spec proposals/anthropic-parity.md P2b-2 (every kept round replays on models with the mid-system bit; elsewhere P0's rule: the turn in flight and the open round)"""
    _agent, wire = _three_turns(tmp_path, monkeypatch, model="claude-sonnet-5")
    turn3 = wire.body(4)
    assert all(r["content"][0]["type"] == "text" for r in _rounds(turn3))
    assert _rounds(wire.body(5))[-1]["content"][0]["type"] == "thinking"   # in flight


def test_a_history_edit_sends_the_rounds_from_the_edit_onward_plain(tmp_path, monkeypatch):
    """source: spec claude-api skill shared/model-migration.md § Breaking change 3 (editing an earlier turn invalidates every later thinking block; strip them rather than replay)"""
    def edit_turn_two(agent):                       # e.g. an image placeholder rewrite
        idx = [i for i, m in enumerate(agent.history) if m.get("role") == "user"
               and m.get("content") == "read it again"][0]
        agent.history[idx]["content"] = "read it again [image omitted]"

    _agent, wire = _three_turns(tmp_path, monkeypatch, between=edit_turn_two)
    one, two = _rounds(wire.body(4))
    assert one["content"] == _returned_blocks("toolu_1", "Turn one thinks.")   # before the edit
    assert [b["type"] for b in two["content"]] == ["text", "tool_use"]       # after it: plain


def test_an_image_turn_stopped_at_a_tool_boundary_sends_its_open_round_plain(
        tmp_path, monkeypatch):
    """source: spec claude-api skill shared/model-migration.md § Breaking change 3 (an edit before a thinking block invalidates it — on an enforced account a 400 on every later request; strip the blocks rather than replay) — review 2026-10-11: the image placeholder rewrite after a stopped turn"""
    import base64

    (tmp_path / "a.py").write_text("print(1)\n")
    png = tmp_path / "shot.png"
    png.write_bytes(base64.b64decode("iVBORw0KGgo="))
    agent = _staged_agent(tmp_path, monkeypatch)
    wire = _Wire(_thinking_reply("toolu_1", "Look first."), _text_reply("next"))
    agent.chat_backend = _anthropic(wire, model="claude-opus-5-5")
    text, _d, _s = agent.run_turn("what is this", attachments=[png],
                                  cancelled=lambda: len(wire.requests) >= 1)
    assert "cancelled" in text and agent.history[-1]["role"] == "tool"   # the round is open
    assert isinstance(agent.history[1]["content"], str)                 # the placeholder rewrite
    agent.run_turn("go on")
    (round_,) = _rounds(wire.body(1))
    assert [b["type"] for b in round_["content"]] == ["text", "tool_use"]


def test_keep_tail_compaction_after_a_stopped_turn_sends_the_open_round_plain(
        tmp_path, monkeypatch):
    """source: spec claude-api skill shared/model-migration.md § Breaking change 3 (keep-tail compaction fails on the retained turns: strip their thinking blocks)"""
    (tmp_path / "a.py").write_text("print(1)\n")
    agent = _staged_agent(tmp_path, monkeypatch)
    wire = _Wire(_thinking_reply("toolu_1", "Look first."), _text_reply("next"))
    agent.chat_backend = _anthropic(wire, model="claude-fable-5-1")
    agent.run_turn("read a.py", cancelled=lambda: len(wire.requests) >= 1)
    open_round = agent.history[-2:]                    # assistant tool call + its result
    agent.history[1:] = [{"role": "user", "content": "[summary] the owner asked to read a.py"},
                         *open_round]
    agent.run_turn("go on")
    (round_,) = _rounds(wire.body(1))
    assert [b["type"] for b in round_["content"]] == ["text", "tool_use"]


def test_an_unchanged_prefix_still_replays_the_open_round(tmp_path, monkeypatch):
    """source: spec claude-api skill shared/model-migration.md (a tool_use awaiting its result goes back with its thinking intact)"""
    (tmp_path / "a.py").write_text("print(1)\n")
    agent = _staged_agent(tmp_path, monkeypatch)
    wire = _Wire(_thinking_reply("toolu_1", "Look first."), _text_reply("next"))
    agent.chat_backend = _anthropic(wire, model="claude-opus-5-5")
    agent.run_turn("read a.py", cancelled=lambda: len(wire.requests) >= 1)
    agent.run_turn("go on")
    (round_,) = _rounds(wire.body(1))
    assert round_["content"] == _returned_blocks("toolu_1", "Look first.")


def test_a_brain_change_drops_the_store(tmp_path, monkeypatch):
    """source: spec claude-api skill shared/model-migration.md § Breaking change 2 (thinking blocks are bound to the model that produced them)"""
    (tmp_path / "a.py").write_text("print(1)\n")
    agent = _staged_agent(tmp_path, monkeypatch)
    wire = _Wire(_thinking_reply("toolu_1", "Opus 4.8 thinks."), _text_reply("one"),
                 _text_reply("two"))
    agent.chat_backend = _anthropic(wire, model="claude-opus-4-8")
    agent.run_turn("read a.py")
    assert len(agent.thinking_replay) == 1
    agent.chat_backend = _anthropic(wire, model="claude-opus-5")
    agent.run_turn("go on")
    (round_,) = _rounds(wire.body(2))
    assert wire.body(2)["model"] == "claude-opus-5"
    assert [b["type"] for b in round_["content"]] == ["text", "tool_use"]
    assert agent.thinking_replay.brain == ("claude-opus-5", "https://api.anthropic.com/v1")
    assert len(agent.thinking_replay) == 0


def test_the_store_is_bounded_and_evicts_half_at_a_time():
    """source: invariant the replay store is bounded; it drops the oldest half in one go, so a long sitting rewrites its cache once per batch rather than on every new round (a leading run of thinking is the one removal the history check allows)"""
    store = ThinkingReplay(keep=4)
    store.bind(("claude-opus-5", "u"))
    for k in "abcde":
        store.put((k,), [{"type": "thinking"}], "d" + k)
    assert store.evictions == 1 and len(store) == 2            # a-c dropped at once
    assert store.get(("c",)) is None and store.get(("e",)) == ([{"type": "thinking"}], "de")
    big = ThinkingReplay()                                     # the default bound, 256
    big.bind(("claude-opus-5", "u"))
    for n in range(300):
        big.put((f"t{n}",), [], "d")
    assert big.evictions <= 2 and len(big) <= 256
    big.bind(("claude-opus-5", "u"))                           # same brain: kept
    assert len(big) > 0
    big.bind(("claude-opus-5-5", "u"))                         # another: dropped
    assert len(big) == 0


def test_a_talk_thread_keeps_its_replay_store_across_talk_turns(tmp_path, monkeypatch):
    """source: spec proposals/anthropic-parity.md P2b-2 (key the store per conversation thread — the agent's history or the talk thread — so it outlives a backend instance)"""
    from xlii import brain_ledger as BL
    from xlii.cmds.sessions import ask as ask_mod
    from xlii.talk_thread import TalkThread
    from tests.helpers import FakeConsole
    from tests.test_face_talk_thread import _cfg, _persona

    monkeypatch.setenv("ANTHROPIC_TALK_TEST_KEY", _key())
    monkeypatch.setattr(BL, "ledger_dir", lambda: tmp_path / "ledger")
    monkeypatch.setattr("xlii.session_boot.try_xai_clients", lambda cfg: None)
    project = make_project(tmp_path / "persona-project")
    project.xli_dir.mkdir(parents=True)
    monkeypatch.setattr("xlii.session_boot.ensure_persona_project",
                        lambda persona, pool, **kw: project)
    cfg = _cfg(tmp_path)
    persona = _persona(tmp_path)
    wire = _Wire(_thinking_reply("toolu_1", "Nova thinks."), _text_reply("one"),
                 _text_reply("two"))
    backend = _anthropic(wire, model="claude-opus-4-8")
    thread = TalkThread("nova")
    for prompt in ("read a.py", "and now?"):
        ask_mod.run_persona_oneshot(
            persona, prompt, pool=None, cfg=cfg, console=FakeConsole(), ambient_context="",
            persist=True, drain=False, auto_pull=False, hire="none", chat_backend=backend,
            thread=thread)
    (round_,) = _rounds(wire.body(2))
    assert round_["content"] == _returned_blocks("toolu_1", "Nova thinks.")
    assert len(thread.replay) == 1 and len(backend._replay) == 0   # the thread's store
    thread.reset()
    assert len(thread.replay) == 0


def test_a_talk_thread_takes_knob_edits_on_its_kept_backend_without_a_reseed():
    """source: invariant an owner's edit to a request knob takes effect on the next talk turn; the knobs are not the brain, so the thread is not re-seeded"""
    from xlii.talk_thread import TalkThread

    wire = _Wire()
    thread = TalkThread("nova")
    kept = _anthropic(wire, model="claude-opus-4-8")
    assert thread.adopt_backend(kept) is kept
    thread.messages, thread.seeded = [{"role": "user", "content": "held"}], True
    edited = _anthropic(wire, model="claude-opus-4-8", thinking="off", effort="high",
                        thinking_display=None, max_tokens=4_000)
    assert thread.adopt_backend(edited) is kept                 # same brain: same instance
    assert (kept.thinking, kept.effort, kept.max_tokens) == ("off", "high", 4_000)
    assert thread.messages == [{"role": "user", "content": "held"}] and thread.seeded


# --------------------------------------------------------------------------- #
#  Why a reply stopped
# --------------------------------------------------------------------------- #

def _length_stream(text: str):
    delta = SimpleNamespace(role="assistant", content=text, reasoning_content=None,
                            tool_calls=None)
    yield SimpleNamespace(choices=[SimpleNamespace(index=0, delta=delta, finish_reason=None)],
                          usage=None)
    done = SimpleNamespace(role="assistant", content=None, reasoning_content=None,
                           tool_calls=None)
    yield SimpleNamespace(choices=[SimpleNamespace(index=0, delta=done, finish_reason="length")],
                          usage=None)
    yield SimpleNamespace(choices=[], usage=SimpleNamespace(
        prompt_tokens=10, completion_tokens=2, total_tokens=12,
        prompt_tokens_details=SimpleNamespace(cached_tokens=0)))


@pytest.mark.parametrize("path", ["xai", "compat"])
def test_a_length_finish_shows_the_cut_off_line_on_every_provider(tmp_path, monkeypatch, path):
    """source: spec proposals/anthropic-parity.md P0 finding (the loop reads no finish_reason; on xAI the same truncation is still silent) + P2b-2 (no silent fail: a visible cut-off line on every provider)"""
    from xlii.chat_backend import OpenAICompatBackend

    agent = _staged_agent(tmp_path, monkeypatch)
    calls: list[dict] = []

    def create(**kwargs):
        calls.append(dict(kwargs))
        return _length_stream("a long answ")

    completions = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    if path == "xai":
        agent.xai_clients = SimpleNamespace(chat=completions)
    else:
        backend = OpenAICompatBackend(label="kimi", model="kimi-k2", api_key="x" * 8,
                                      base_url="https://api.moonshot.cn/v1")
        backend._chat = completions
        agent.chat_backend = backend
    text, _d, stats = agent.run_turn("explain")
    assert stats.finish_reason == "length"
    # shown to the owner, kept out of the history and the returned text (the
    # persisted turn): the model never reads the note back as its own words
    assert agent.history[-1]["content"] == "a long answ"
    assert "cut off" not in text
    assert agent.console.text.count("(cut off: max_tokens reached)") == 1
    # text only: the request carried nothing new (no max_tokens, no knob)
    assert "max_tokens" not in calls[0] and "thinking_replay" not in calls[0]


def test_the_anthropic_cut_off_line_is_shown_once_and_never_kept(tmp_path, monkeypatch):
    """source: invariant a reply cut off by max_tokens says so to the owner exactly once, and the note never joins the history the model reads back"""
    agent = _staged_agent(tmp_path, monkeypatch)
    ev = [_start(), _block_start(0, {"type": "text", "text": ""}), _text(0, "long answ"),
          _block_stop(0)] + _end("max_tokens")
    agent.chat_backend = _anthropic(_Wire(ev), model="claude-opus-4-8")
    text, _d, stats = agent.run_turn("explain")
    assert stats.finish_reason == "length"
    assert agent.history[-1]["content"] == "long answ"          # not in the history
    assert "cut off" not in text
    assert agent.console.text.count("(cut off:") == 1           # once, naming the cap
    assert "(cut off: max_tokens 32000 reached)" in agent.console.text
    assert stats.cut_off == "(cut off: max_tokens 32000 reached)"


def test_a_worker_pass_cut_off_says_so(tmp_path):
    """source: invariant a reply cut off by max_tokens is never silently truncated, on any provider"""
    from xlii.worker_agent import WorkerAgent

    resp = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="partial", tool_calls=None),
                                 finish_reason="length")],
        usage=SimpleNamespace(prompt_tokens=5, completion_tokens=2, total_tokens=7,
                              prompt_tokens_details=SimpleNamespace(cached_tokens=0)))
    backend = SimpleNamespace(create=lambda **kw: resp, model="kimi-k2", pricing=None,
                              allows_tool=lambda name: True, label="kimi")
    w = WorkerAgent(clients=None, project=make_project(tmp_path), cfg=make_cfg(),
                    role="explore", chat_backend=backend)
    text, _call = w.run("look", max_iterations=2)
    assert text == "partial\n\n(cut off: max_tokens reached)"


# --------------------------------------------------------------------------- #
#  Live (keyed, opt-in, never in CI)
# --------------------------------------------------------------------------- #

_LIVE = bool(os.environ.get("ANTHROPIC_API_KEY")) and os.environ.get(
    "XLII_LIVE_ANTHROPIC", "").strip() == "1"


@pytest.mark.skipif(not _LIVE, reason="set ANTHROPIC_API_KEY and XLII_LIVE_ANTHROPIC=1 for one live turn")
def test_live_opus_4_8_with_defaults_returns_a_thinking_block():
    """source: live api.anthropic.com claude-opus-4-8 one turn with default knobs (opt-in; owner approves spend)"""
    from xlii.anthropic_native import AnthropicNativeBackend

    b = AnthropicNativeBackend(
        label="live", model="claude-opus-4-8", api_key=os.environ["ANTHROPIC_API_KEY"],
        base_url="https://api.anthropic.com/v1",
    )
    payload = b._payload({"messages": [{"role": "user", "content": (
        "How many primes lie strictly between 1000 and 1100? Reply with the number only.")}]},
        stream=False)
    assert payload["thinking"] == {"type": "adaptive"}
    message = b.client.messages.create(**payload).to_dict()
    assert any(block.get("type") == "thinking" for block in message["content"])
