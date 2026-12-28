"""antigravity A0 (gemini_caps) + A1 (pricing, explicit context caching).

* gemini_caps knows the ``gemini-3.8-flash`` and ``gemini-4-argon`` families
  the ``agy`` bridge lists (xlii/agy_acp.py), so ``gemini_native``'s effort and
  thinking checks resolve them; the families it knew are unchanged.
* A prompt past 200k tokens on Gemini 2.5 Pro / 3 Pro bills the long-context
  tier (cost.py), and the 3.8 Flash / 4 Argon list prices step on their dates.
* Opt-in ``cachedContents`` (xlii/gemini_cache.py): off by default; a prefix
  over the threshold is cached once and reused while unchanged; any cache
  error sends the plain request.

Prices and limits are Google's pages as read on 2026-10-28 (gemini_caps
READ_LIVE). No network: every wire is a MockTransport."""

from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest

from tests.test_gemini_native import _ENV, _USAGE, _event, _key, _sse
from xlii import chat_backend as CB
from xlii import gemini_cache as GC
from xlii.agent_stats import CallStats
from xlii.agy_acp import AGY_AVAILABLE_MODELS
from xlii.chat_backend import GigError, gig_providers, resolve_gig_backend
from xlii.cost import clean_rates, estimate_cost, format_rates
from xlii.gemini_caps import known_id, knob_problem, list_rates, model_caps, thinking_config
from xlii.gemini_native import GeminiNativeBackend, usage_to_openai


@pytest.fixture(autouse=True)
def _lit(monkeypatch):
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    monkeypatch.setattr(CB, "_gig_vault_keys", lambda: {})
    CB.forget_gig_vault_cache()
    GC.clear()
    yield
    GC.clear()
    CB.forget_gig_vault_cache()


# --------------------------------------------------------------------------- #
#  A0: the 3.8 and 4 families
# --------------------------------------------------------------------------- #

def test_every_gemini_model_agy_lists_resolves_to_a_caps_row():
    """source: spec proposals/antigravity-google-parity.md §1.5.1 + Gate A0 (gemini_caps resolves gemini-4-* and gemini-3.8-* without refusal)"""
    # agy's orchestrators are agy's own, not Gemini API models (they run on the CLI).
    ids = [m["modelId"] for m in AGY_AVAILABLE_MODELS
           if m["modelId"].startswith("gemini-") and not m["modelId"].startswith("gemini-pro-orchestrator")]
    families = ("gemini-4-argon", "gemini-3.8-flash", "gemini-4-carbon", "gemini-4-neon", "gemini-4-hydrogen")
    assert ids and all(known_id(i) in families for i in ids)
    for model in ids + ["gemini-4-argon", "gemini-3.8-flash", "models/gemini-3.8-flash"]:
        for effort in ("low", "medium", "high"):
            assert knob_problem(model, effort=effort) is None
            assert thinking_config(model, effort=effort) == {"thinkingLevel": effort}
        assert knob_problem(model, thinking="adaptive", thinking_display="summarized") is None
        assert thinking_config(model, thinking="adaptive", thinking_display="summarized") == {
            "includeThoughts": True}


def test_the_new_families_refuse_what_google_refuses_by_name():
    """source: spec ai.google.dev/gemini-api/docs/generate-content/thinking (read 2026-10-28: 4 Argon and 3.8 Flash take thinkingLevel low/medium/high and cannot turn thinking off)"""
    assert "it takes low, medium, high" in knob_problem("gemini-4-argon", effort="max")
    assert "thinking: off is refused by gemini-3.8-flash" in knob_problem("gemini-3.8-flash", thinking="off")
    assert "over gemini-4-argon's output cap" in knob_problem("gemini-4-argon", max_tokens=70_000)
    for model in ("gemini-4-argon", "gemini-3.8-flash"):
        caps = model_caps(model)
        assert caps.signatures_required and caps.input_limit == 1_048_576 and caps.output_limit == 65_536


@pytest.mark.parametrize("model,row", [
    ("gemini-4-argon-low", "gemini-4-argon"),
    ("gemini-3.8-flash-medium", "gemini-3.8-flash"),
    ("gemini-4-experimental", None),           # another gemini-4 tier is not guessed at
    ("gemini-3.8-flash-tts", None),
    ("gemini-3.8-flash-lite-tts", None),
    ("gemini-3.8-live", None),
    ("gemini-3.5-pro", None),
    ("gemini-2.5-flash", "gemini-2.5-flash"),
    ("gemini-3-pro", "gemini-3-pro-preview"),
    ("gemini-3-flash-preview-12-2025", "gemini-3-flash-preview"),
])
def test_ids_map_by_family_and_the_old_families_are_unchanged(model, row):
    """source: spec G4 review M2 (an id maps to its family's row whatever the suffix; flash never stands for flash-lite; an unknown family is not guessed), extended to 3.8 and 4"""
    assert known_id(model) == row


def test_a_gemini_4_row_on_the_native_kind_sends_its_level():
    """source: spec proposals/antigravity-google-parity.md §1.5.1 (effort → thinkingLevel like 3.x on the 4 family)"""
    wire = _Routes(stream=[_sse(_event([{"text": "ok"}], finish="STOP", usage=_USAGE))])
    b = _backend(wire, model="gemini-4-argon", effort="high")
    list(b.create(messages=[{"role": "user", "content": "hi"}], stream=True))
    assert wire.generate()[0]["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "high"}


# --------------------------------------------------------------------------- #
#  A1: the long-context tier and the dated list price
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("model,base,long", [
    ("gemini-2.5-pro", (1.25, 10.00, 0.125), (2.50, 15.00, 0.25)),
    ("gemini-3-pro-preview", (2.00, 12.00, 0.20), (4.00, 18.00, 0.40)),
])
def test_a_prompt_past_200k_bills_every_token_at_the_long_context_tier(model, base, long):
    """source: spec ai.google.dev/gemini-api/docs/pricing (read 2026-10-28: 2.5 Pro $1.25→$2.50 in, $10→$15 out, $0.125→$0.25 cached for prompts > 200k; 3.1 Pro Preview $2→$4, $12→$18, $0.20→$0.40)"""
    table = {model: list_rates(model)}
    at = estimate_cost(table, model, 200_000, 1_000, cached_tokens=50_000)
    assert at == pytest.approx((150_000 * base[0] + 50_000 * base[2] + 1_000 * base[1]) / 1e6)
    past = estimate_cost(table, model, 250_000, 1_000, cached_tokens=50_000)
    assert past == pytest.approx((200_000 * long[0] + 50_000 * long[2] + 1_000 * long[1]) / 1e6)
    flash = {"gemini-2.5-flash": list_rates("gemini-2.5-flash")}
    assert estimate_cost(flash, "gemini-2.5-flash", 900_000, 0) == pytest.approx(900_000 * 0.30 / 1e6)


def test_a_long_gemini_turn_on_the_home_brain_bills_the_long_tier_in_the_ledger(tmp_path, monkeypatch):
    """source: spec proposals/antigravity-google-parity.md Gate A1 (a >200k-token turn bills the long-context tier in cost.py)"""
    from tests.test_anthropic_stream import _ledger_lines, _turn_agent

    monkeypatch.setenv(_ENV, _key())
    cfg = SimpleNamespace(home={"provider": "gemini"}, gigwork={"providers": {"gemini": _row("gemini-2.5-pro")}})
    backend = CB.resolve_home_backend(cfg)
    wire = _Routes(stream=[_sse(_event([{"text": "long read."}], finish="STOP", usage={
        "promptTokenCount": 240_000, "candidatesTokenCount": 2_000,
        "cachedContentTokenCount": 40_000, "thoughtsTokenCount": 1_000}))])
    backend.http_client = wire.client()
    agent, _out, _tape = _turn_agent(tmp_path, monkeypatch)
    agent.chat_backend = backend
    agent.run_turn("summarise the corpus")
    [line] = [x for x in _ledger_lines(tmp_path) if x["role"] == "orch"]
    assert (line["in"], line["cached"], line["out"]) == (240_000, 40_000, 3_000)
    assert line["usd"] == pytest.approx((200_000 * 2.50 + 40_000 * 0.25 + 3_000 * 15.00) / 1e6, abs=1e-6)


def test_an_owner_pricing_block_may_carry_a_long_tier_and_shows_it():
    """source: invariant a provider's own pricing block takes the same long-context keys the list price uses; an entry without them bills and reads as before"""
    rates = clean_rates({"input_per_million": 1, "output_per_million": 4, "long_context_tokens": 100_000,
                         "long_input_per_million": 2, "long_output_per_million": 8})
    assert estimate_cost({"m": rates}, "m", 100_001, 10) == pytest.approx((100_001 * 2 + 10 * 8) / 1e6)
    assert format_rates(rates) == "$1/$4 per M (past 100k: $2/$8)"
    assert format_rates(clean_rates({"input_per_million": 1, "output_per_million": 4})) == "$1/$4 per M"
    assert clean_rates({"input_per_million": 1, "output_per_million": 4, "long_context_tokens": -1}) is None


def test_the_3_8_and_4_list_prices_step_on_their_dates():
    """source: spec ai.google.dev/gemini-api/docs/pricing (read 2026-10-28: 4 Argon $2/$10/$0.10 through 2026-11-30, $4/$20/$0.20 from 2026-12-01; 3.8 Flash $0.75/$3.75/$0.075 through 2026-12-31, $1.50/$7.50/$0.15 from 2027-01-01)"""
    def three(rates):
        return (rates["input_per_million"], rates["output_per_million"], rates["cached_input_per_million"])

    assert three(list_rates("gemini-4-argon", "2026-11-30")) == (2.00, 10.00, 0.10)
    assert three(list_rates("gemini-4-argon", "2026-12-01")) == (4.00, 20.00, 0.20)
    assert three(list_rates("gemini-3.8-flash", "2026-12-31")) == (0.75, 3.75, 0.075)
    assert three(list_rates("gemini-3.8-flash", "2027-01-01")) == (1.50, 7.50, 0.15)
    assert list_rates("gemini-3.8-flash", "2027-01-01")["cache_storage_per_million_hour"] == 1.00
    assert "cache_storage_per_million_hour" not in list_rates("gemini-4-argon")   # implicit caching only


# --------------------------------------------------------------------------- #
#  A1: explicit context caching
# --------------------------------------------------------------------------- #

class _Routes:
    """A fake Gemini host by route: ``POST …/cachedContents`` answers the next
    create reply, ``DELETE …/cachedContents/*`` answers {}, and each
    generate call the next stream reply (a ``(status, body)`` tuple for an
    error; an httpx exception class for a transport failure)."""

    def __init__(self, *, stream=(), create=()) -> None:
        self.stream = list(stream)
        self.create = list(create)
        self.requests: list = []

    def __call__(self, request):
        self.requests.append(request)
        path = request.url.path
        if request.method == "DELETE":
            return httpx.Response(200, json={})
        if path.endswith("/cachedContents"):
            reply = self.create.pop(0)
        else:
            reply = self.stream.pop(0)
        if isinstance(reply, type) and issubclass(reply, httpx.TransportError):
            raise reply("injected", request=request)
        status, body = reply if isinstance(reply, tuple) else (200, reply)
        if isinstance(body, (dict, list)):
            return httpx.Response(status, json=body)
        return httpx.Response(status, text=body, headers={"content-type": "text/event-stream"})

    def client(self):
        return httpx.Client(transport=httpx.MockTransport(self))

    def sent(self, kind: str) -> list:
        out = []
        for r in self.requests:
            path = r.url.path
            is_kind = {"create": r.method == "POST" and path.endswith("/cachedContents"),
                       "delete": r.method == "DELETE",
                       "generate": ":streamGenerateContent" in path or ":generateContent" in path}[kind]
            if is_kind:
                out.append(json.loads(r.content) if r.content else path)
        return out

    def generate(self) -> list:
        return self.sent("generate")


def _backend(wire: _Routes, model: str = "gemini-2.5-flash", **kw) -> GeminiNativeBackend:
    b = GeminiNativeBackend(label="gemini", model=model, api_key=_key(), http_client=wire.client(), **kw)
    b._sleep = lambda s: None
    return b


def _row(model="gemini-2.5-flash", **kw) -> dict:
    return {"kind": "gemini_native", "base_url": "https://generativelanguage.googleapis.com/v1beta",
            "api_key_env": _ENV, "model": model, **kw}


_BIG = "S" * 12_000            # ~3,000 tokens: over 2.5 Flash's 2,048 minimum
_OK = _sse(_event([{"text": "ok"}], finish="STOP", usage=_USAGE))
_TOOLS = [{"type": "function", "function": {"name": "read_file", "description": "Read.",
                                            "parameters": {"type": "object"}}}]


def _made(name="cachedContents/abc123", tokens=3_100) -> dict:
    return {"name": name, "model": "models/gemini-2.5-flash",
            "expireTime": "2099-01-01T00:00:00.123456789Z", "usageMetadata": {"totalTokenCount": tokens}}


def _turns(*extra) -> list:
    return [{"role": "system", "content": _BIG}, {"role": "user", "content": "first"},
            {"role": "assistant", "content": "one"}, {"role": "user", "content": "second"}, *extra]


def _on(**kw):
    return GC.CacheSettings(min_tokens=kw.pop("min_tokens", 0), ttl_s=kw.pop("ttl_s", 600))


def test_caching_is_off_unless_the_row_asks(monkeypatch):
    """source: spec proposals/antigravity-google-parity.md §2.2 (explicit caching is opt-in; default off sends what it always sent)"""
    monkeypatch.setenv(_ENV, _key())
    wire = _Routes(stream=[_OK])
    b = resolve_gig_backend(SimpleNamespace(gigwork={"providers": {"gemini": _row()}}), "gemini")
    b.http_client = wire.client()
    assert b.context_cache is None
    list(b.create(messages=_turns(), tools=_TOOLS, stream=True))
    assert wire.sent("create") == []
    [body] = wire.generate()
    assert "cachedContent" not in body and body["systemInstruction"]["parts"][0]["text"] == _BIG


@pytest.mark.parametrize("model,why", [
    ("gemini-4-argon", "Google caches 4 Argon implicitly only"),
    ("gemini-2.5-flash-lite", "Google's caching page does not name it for explicit caching"),
    ("gemini-3-pro-preview", "Google's caching page does not name it for explicit caching"),
    ("gemini-3.6-flash", "no caps row for this model id"),
])
def test_a_row_asking_for_a_cache_on_a_model_with_none_is_refused_by_name(monkeypatch, model, why):
    """source: invariant a knob the brain cannot honor is refused by name where the row is read, never ignored (G4 knob checks; context_cache on a model with no explicit caching would send every request plain)"""
    monkeypatch.setenv(_ENV, _key())
    cfg = SimpleNamespace(gigwork={"providers": {"g": _row(model, context_cache=True)}})
    with pytest.raises(GigError, match="gigwork.providers.g: context_cache is refused") as err:
        gig_providers(cfg)
    assert why in str(err.value)
    assert "explicit caching is offered on gemini-2.5-pro, gemini-2.5-flash, gemini-3.8-flash" in str(err.value)
    off = SimpleNamespace(gigwork={"providers": {"g": _row(model, context_cache=False)}})
    assert gig_providers(off)["g"].context_cache is None          # off on that model: as before


def test_doctor_names_a_rows_cache_and_each_model_says_whether_it_takes_one(monkeypatch):
    """source: spec proposals/antigravity-google-parity.md §2.2 (opt-in caching the owner can see is on) + ai.google.dev/gemini-api/docs/generate-content/caching (read 2026-10-28: minimums 2,048 on 2.5 Flash / Pro, 4,096 on 3.8 Flash)"""
    from xlii.doctor import _native_caps_note
    from xlii.gemini_caps import caps_line

    monkeypatch.setenv(_ENV, _key())
    on = gig_providers(SimpleNamespace(gigwork={"providers": {"g": _row(
        "gemini-3.8-flash", context_cache={"min_tokens": 1_000, "ttl_s": 300})}}))["g"]
    note = _native_caps_note(on)
    assert "explicit cache from 4,096 tokens" in note
    assert note.endswith(" · context cache on (from 4,096 tokens, 300s)")   # never under the model's own minimum
    plain = gig_providers(SimpleNamespace(gigwork={"providers": {"g": _row()}}))["g"]
    assert "context cache on" not in _native_caps_note(plain)
    assert " · no explicit cache, verify against live docs" in caps_line("gemini-4-argon")


def test_a_row_turns_it_on_and_its_settings_are_checked(monkeypatch):
    """source: spec proposals/antigravity-google-parity.md §2.2 (a config knob, bounded TTL, gemini_native only)"""
    monkeypatch.setenv(_ENV, _key())

    def cfg(**row):
        return SimpleNamespace(gigwork={"providers": {"gemini": row}})

    assert gig_providers(cfg(**_row(context_cache=True)))["gemini"].context_cache == GC.CacheSettings()
    on = gig_providers(cfg(**_row(context_cache={"min_tokens": 50_000, "ttl_s": 300})))["gemini"]
    assert on.context_cache == GC.CacheSettings(50_000, 300)
    assert resolve_gig_backend(cfg(**_row(context_cache=True)), "gemini").context_cache == GC.CacheSettings()
    assert gig_providers(cfg(**_row(context_cache=False)))["gemini"].context_cache is None
    with pytest.raises(GigError, match="ttl_s must be a whole number of seconds, 60–3600"):
        gig_providers(cfg(**_row(context_cache={"ttl_s": 86_400})))
    with pytest.raises(GigError, match="unknown key"):
        gig_providers(cfg(**_row(context_cache={"ttl": "1h"})))
    with pytest.raises(GigError, match="context_cache is honored by kind gemini_native only"):
        gig_providers(cfg(kind="anthropic_native", base_url="https://api.anthropic.com/v1",
                          api_key_env="X", model="claude-opus-5", context_cache=True))


def test_a_prefix_over_the_threshold_is_cached_once_and_named_by_each_request():
    """source: spec proposals/antigravity-google-parity.md §2.2 (POST /v1beta/cachedContents for a stable prefix; reuse while the prefix is unchanged) + ai.google.dev/api/caching (request shape)"""
    wire = _Routes(create=[_made()], stream=[_OK, _OK, _OK])
    b = _backend(wire, context_cache=_on())
    list(b.create(messages=_turns(), tools=_TOOLS, stream=True))
    [create] = wire.sent("create")
    assert create["model"] == "models/gemini-2.5-flash" and create["ttl"] == "600s"
    assert create["systemInstruction"] == {"parts": [{"text": _BIG}]}
    assert create["tools"] == [{"functionDeclarations": [
        {"name": "read_file", "description": "Read.", "parametersJsonSchema": {"type": "object"}}]}]
    assert [c["role"] for c in create["contents"]] == ["user", "model"]      # up to the newest human turn
    first = wire.generate()[0]
    assert first["cachedContent"] == "cachedContents/abc123"
    assert not {"systemInstruction", "tools", "toolConfig"} & set(first)     # the cache holds them
    assert first["contents"] == [{"role": "user", "parts": [{"text": "second"}]}]
    # the next turn appends: same cache, no second create
    list(b.create(messages=_turns({"role": "assistant", "content": "two"},
                                  {"role": "user", "content": "third"}), tools=_TOOLS, stream=True))
    assert len(wire.sent("create")) == 1
    second = wire.generate()[1]
    assert second["cachedContent"] == "cachedContents/abc123"
    assert [c["role"] for c in second["contents"]] == ["user", "model", "user"]
    # a changed system instruction is another prefix: plain until it is cached anew
    wire.create.append((400, {"error": {"code": 400, "status": "INVALID_ARGUMENT", "message": "too small"}}))
    list(b.create(messages=[{"role": "system", "content": "short"}, {"role": "user", "content": "hi"}],
                  stream=True))
    assert "cachedContent" not in wire.generate()[2]


def test_the_call_that_made_a_cache_bills_its_storage_for_the_ttl():
    """source: spec ai.google.dev/gemini-api/docs/generate-content/caching (storage is billed for the cached tokens over the TTL) + pricing (2.5 Flash storage $1.00 per million tokens per hour)"""
    wire = _Routes(create=[_made(tokens=3_600)], stream=[_OK, _OK])
    b = _backend(wire, context_cache=_on(ttl_s=1_800))
    chunks = list(b.create(messages=_turns(), stream=True))
    usage = chunks[-1].usage
    assert usage.xlii_cache_storage_token_hours == pytest.approx(3_600 * 0.5)
    call = CallStats(model="gemini-2.5-flash")
    call.absorb_usage(usage, "gemini-2.5-flash", {"gemini-2.5-flash": list_rates("gemini-2.5-flash")})
    assert call.cost_usd == pytest.approx((120 * 0.30 + 8 * 2.50 + 1_800 * 1.00) / 1e6)
    again = list(b.create(messages=_turns(), stream=True))
    assert not hasattr(again[-1].usage, "xlii_cache_storage_token_hours")   # reused: no new storage
    assert not hasattr(usage_to_openai(_USAGE), "xlii_cache_storage_token_hours")


def test_a_refused_create_sends_the_plain_request_and_is_not_tried_again():
    """source: spec proposals/antigravity-google-parity.md §2.2 (any cache error falls back to the plain request)"""
    refused = (400, {"error": {"code": 400, "status": "INVALID_ARGUMENT", "message": "Cached content is too small"}})
    wire = _Routes(create=[refused], stream=[_OK, _OK])
    b = _backend(wire, context_cache=_on())
    list(b.create(messages=_turns(), stream=True))
    assert b.cache_note == "context cache: create refused (400) — sent plain"
    list(b.create(messages=_turns(), stream=True))
    assert b.cache_note == "context cache: this prefix was refused before — not used"
    assert len(wire.sent("create")) == 1                       # the same prefix is not tried twice
    assert all("cachedContent" not in g and g["systemInstruction"] for g in wire.generate())


def test_a_request_naming_a_gone_cache_is_sent_plain_once_and_the_cache_forgotten():
    """source: spec proposals/antigravity-google-parity.md §2.2 (delete/expire safely; any cache error falls back to the plain request)"""
    gone = (404, {"error": {"code": 404, "status": "NOT_FOUND", "message": "CachedContent not found"}})
    wire = _Routes(create=[_made()], stream=[gone, _OK, _OK])
    b = _backend(wire, context_cache=_on())
    chunks = list(b.create(messages=_turns(), stream=True))
    assert [c.choices[0].delta.content for c in chunks if c.choices and c.choices[0].delta.content] == ["ok"]
    first, plain = wire.generate()
    assert first["cachedContent"] == "cachedContents/abc123"
    assert "cachedContent" not in plain and plain["systemInstruction"] == {"parts": [{"text": _BIG}]}
    assert wire.sent("delete") == ["/v1beta/cachedContents/abc123"]
    assert GC.live_caches(b, "gemini-2.5-flash") == []
    list(b.create(messages=_turns(), stream=True))              # forgotten, and the prefix not retried
    assert "cachedContent" not in wire.generate()[2] and len(wire.sent("create")) == 1


def test_a_quota_answer_on_a_cached_request_is_not_resent():
    """source: invariant only a refusal of the cache (400/403/404) resends plain; any other error raises as it would without caching (a paid request is sent once, #866)"""
    throttled = (429, {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "slow down"}})
    wire = _Routes(create=[_made()], stream=[throttled])
    b = _backend(wire, context_cache=_on())
    with pytest.raises(CB.GigThrottled):
        list(b.create(messages=_turns(), stream=True))
    assert len(wire.generate()) == 1


@pytest.mark.parametrize("model,settings,why", [
    ("gemini-4-argon", _on(), "implicit caching only"),
    ("gemini-2.5-flash-lite", _on(), "not named for explicit caching"),
    ("gemini-2.5-flash", _on(min_tokens=1_000_000), "under the row's threshold"),
])
def test_no_cache_where_the_model_or_the_size_does_not_call_for_one(model, settings, why):
    """source: spec ai.google.dev/gemini-api/docs/generate-content/caching (read 2026-10-28: explicit caching on 3.8 Flash, 3.6 Flash, 3.1 Pro Preview, 2.5 Flash, 2.5 Pro, not 4 Argon; the table enables it on its 3.8 Flash, 2.5 Flash and 2.5 Pro rows, not on 2.5 Flash-Lite, which the page does not name) + proposals/antigravity-google-parity.md §2.2 (threshold-triggered)"""
    wire = _Routes(stream=[_OK])
    b = _backend(wire, model=model, context_cache=settings)
    list(b.create(messages=_turns(), stream=True))
    assert wire.sent("create") == [], why
    assert "cachedContent" not in wire.generate()[0]


def test_a_cache_near_its_end_is_not_reused():
    """source: spec proposals/antigravity-google-parity.md §2.2 (bounded TTL; expire safely: a cache with under 30 s left is never named)"""
    wire = _Routes(create=[_made("cachedContents/old"), _made("cachedContents/new")])
    b = _backend(wire, context_cache=_on(ttl_s=60))
    body = {"systemInstruction": {"parts": [{"text": _BIG}]},
            "contents": [{"role": "user", "parts": [{"text": "hi"}]}]}
    made = GC.prepare(b, "gemini-2.5-flash", body, b.context_cache, now=1_000.0)
    assert made.cache.name == "cachedContents/old" and made.cache.expires == 1_060.0   # bounded by the TTL asked
    reused = GC.prepare(b, "gemini-2.5-flash", body, b.context_cache, now=1_020.0)
    assert reused.cache is made.cache and reused.storage_token_hours == 0.0
    late = GC.prepare(b, "gemini-2.5-flash", body, b.context_cache, now=1_040.0)       # 20 s left
    assert late.cache.name == "cachedContents/new"
    assert [c.name for c in GC.live_caches(b, "gemini-2.5-flash")] == ["cachedContents/new"]


def test_a_tool_round_never_straddles_the_cache_boundary():
    """source: invariant a functionCall and its functionResponse stay in one request: the boundary is the newest human turn, so a tool loop's rounds ride the request"""
    wire = _Routes(create=[_made()], stream=[_OK])
    b = _backend(wire, context_cache=_on())
    history = _turns(
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]},
        CB.tool_message("c1", "R"))
    list(b.create(messages=history, tools=_TOOLS, stream=True))
    [create] = wire.sent("create")
    assert [c["role"] for c in create["contents"]] == ["user", "model"]
    sent = wire.generate()[0]["contents"]
    assert [c["role"] for c in sent] == ["user", "model", "user"]
    assert "functionCall" in sent[1]["parts"][0] and "functionResponse" in sent[2]["parts"][0]


def test_a_larger_cache_is_made_once_the_history_past_it_is_over_the_threshold_and_the_old_one_deleted():
    """source: spec proposals/antigravity-google-parity.md §2.2 (delete safely: a superseded cache is deleted; at most a few live per brain)"""
    wire = _Routes(create=[_made("cachedContents/first"), _made("cachedContents/second")], stream=[_OK] * 3)
    b = _backend(wire, context_cache=_on())
    list(b.create(messages=_turns(), stream=True))
    grown = _turns({"role": "assistant", "content": "W" * 9_000}, {"role": "user", "content": "third"})
    list(b.create(messages=grown, stream=True))
    assert len(wire.sent("create")) == 2
    assert wire.sent("delete") == ["/v1beta/cachedContents/first"]
    assert wire.generate()[1]["cachedContent"] == "cachedContents/second"
    assert wire.generate()[1]["contents"] == [{"role": "user", "parts": [{"text": "third"}]}]
    assert [c.name for c in GC.live_caches(b, "gemini-2.5-flash")] == ["cachedContents/second"]
    # a short step past it reuses the larger one
    list(b.create(messages=grown + [{"role": "assistant", "content": "x"},
                                    {"role": "user", "content": "fourth"}], stream=True))
    assert len(wire.sent("create")) == 2 and wire.generate()[2]["cachedContent"] == "cachedContents/second"


def test_a_failed_larger_cache_leaves_the_smaller_one_named_on_the_next_round_at_that_boundary():
    """source: spec proposals/antigravity-google-parity.md §2.2 (any cache error falls back; a live cache still covering the request's head is reused, as on the call whose create failed)"""
    refused = (500, {"error": {"code": 500, "status": "INTERNAL", "message": "try later"}})
    wire = _Routes(create=[_made("cachedContents/first"), refused], stream=[_OK] * 3)
    b = _backend(wire, context_cache=_on())
    list(b.create(messages=_turns(), tools=_TOOLS, stream=True))
    grown = _turns({"role": "assistant", "content": "W" * 9_000}, {"role": "user", "content": "third"})
    list(b.create(messages=grown, tools=_TOOLS, stream=True))
    assert b.cache_note == "context cache: create refused (500); reused cachedContents/first"
    # the same turn's next tool round: the boundary has not moved
    round_two = grown + [
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]},
        CB.tool_message("c1", "R")]
    list(b.create(messages=round_two, tools=_TOOLS, stream=True))
    assert b.cache_note.startswith("context cache: reused cachedContents/first (2 contents)")
    assert len(wire.sent("create")) == 2                       # the refused prefix is not tried again
    third = wire.generate()[2]
    assert third["cachedContent"] == "cachedContents/first"
    assert not {"systemInstruction", "tools"} & set(third)
    assert [c["role"] for c in third["contents"]] == ["user", "model", "user", "model", "user"]
    assert [c.name for c in GC.live_caches(b, "gemini-2.5-flash")] == ["cachedContents/first"]


def test_a_caches_storage_is_billed_by_the_next_call_that_completes_when_its_maker_failed():
    """source: invariant a cache Google made is billed once: when the call that made it fails (a 429), the next call on that brain to complete carries its storage, and never a second time"""
    throttled = (429, {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "slow down"}})
    wire = _Routes(create=[_made(tokens=500_000)], stream=[throttled, _OK, _OK])
    b = _backend(wire, context_cache=_on(ttl_s=3_600))
    with pytest.raises(CB.GigThrottled):
        list(b.create(messages=_turns(), stream=True))
    # a fresh backend of the next turn finds the brain's cache and its bill
    again = _backend(wire, context_cache=_on(ttl_s=3_600))
    usage = list(again.create(messages=_turns(), stream=True))[-1].usage
    assert again.cache_note.startswith("context cache: reused cachedContents/abc123")
    assert usage.xlii_cache_storage_token_hours == pytest.approx(500_000.0)
    call = CallStats(model="gemini-2.5-flash")
    call.absorb_usage(usage, "gemini-2.5-flash", {"gemini-2.5-flash": list_rates("gemini-2.5-flash")})
    assert call.cost_usd == pytest.approx((120 * 0.30 + 8 * 2.50 + 500_000 * 1.00) / 1e6)
    later = list(again.create(messages=_turns(), stream=True))[-1].usage
    assert not hasattr(later, "xlii_cache_storage_token_hours")      # billed once
    assert len(wire.sent("create")) == 1


def test_a_stream_left_before_its_usage_leaves_the_storage_for_the_next_call():
    """source: invariant the storage is claimed only by a call whose usage is read; a stream the caller stops early bills nothing, so the next call carries it"""
    wire = _Routes(create=[_made(tokens=3_600)], stream=[_OK, _OK])
    b = _backend(wire, context_cache=_on(ttl_s=600))
    stream = b.create(messages=_turns(), stream=True)
    next(stream)
    stream.close()
    usage = list(b.create(messages=_turns(), stream=True))[-1].usage
    assert usage.xlii_cache_storage_token_hours == pytest.approx(3_600 * 600 / 3_600)


@pytest.mark.parametrize("failure,billed", [
    (httpx.ReadTimeout, True),          # the create may have reached Google
    (httpx.RemoteProtocolError, True),
    (httpx.ConnectError, False),        # nothing reached Google
    (httpx.ConnectTimeout, False),
])
def test_a_create_whose_answer_is_lost_bills_its_storage_as_made(failure, billed):
    """source: invariant the ledger never understates a cache's storage: a create that may have reached Google and made a cache xlii cannot name bills the prefix's estimated tokens over the TTL; one that never connected bills nothing"""
    wire = _Routes(create=[failure], stream=[_OK, _OK])
    b = _backend(wire, context_cache=_on(ttl_s=600))
    usage = list(b.create(messages=_turns(), stream=True))[-1].usage
    plain = wire.generate()[0]
    assert "cachedContent" not in plain and plain["systemInstruction"] == {"parts": [{"text": _BIG}]}
    name = failure.__name__
    if billed:
        assert b.cache_note == (f"context cache: create unanswered ({name}); "
                                "its storage is billed as made — sent plain")
        # _BIG alone is ~3,000 tokens; the estimate holds the whole prefix
        assert usage.xlii_cache_storage_token_hours > 3_000 * 600 / 3_600
    else:
        assert b.cache_note == f"context cache: create failed ({name}) — sent plain"
        assert not hasattr(usage, "xlii_cache_storage_token_hours")
    list(b.create(messages=_turns(), stream=True))
    assert len(wire.sent("create")) == 1                       # not tried again: no second cache


def test_a_turn_says_when_a_cache_is_made_or_its_step_fails_and_is_quiet_when_reused(tmp_path, monkeypatch):
    """source: spec proposals/antigravity-google-parity.md §2.2 (no silent fail: what the opt-in cache did reaches the owner as a note, never the history)"""
    from tests.test_anthropic_stream import _turn_agent

    monkeypatch.setenv(_ENV, _key())
    cfg = SimpleNamespace(home={"provider": "gemini"}, gigwork={"providers": {
        "gemini": _row(context_cache={"min_tokens": 0, "ttl_s": 600})}})
    backend = CB.resolve_home_backend(cfg)
    refused = (400, {"error": {"code": 400, "status": "INVALID_ARGUMENT", "message": "too small"}})
    wire = _Routes(create=[_made(), refused], stream=[_OK] * 4)
    backend.http_client = wire.client()
    agent, _out, _tape = _turn_agent(tmp_path, monkeypatch)
    agent.chat_backend = backend
    notes: list[str] = []
    agent.turn_note_sink = notes.append
    agent.run_turn("hi")                    # the rail and the tools alone: over 2.5 Flash's minimum
    assert len(wire.sent("create")) == 1, backend.cache_note
    agent.run_turn("again")                 # the history before this turn is short: reused
    agent.run_turn("R" * 12_000)            # a long message in flight rides the request: reused
    agent.run_turn("more")                  # the history past the cache is now over: a create, refused
    assert len(wire.sent("create")) == 2
    assert [g.get("cachedContent") for g in wire.generate()] == ["cachedContents/abc123"] * 4
    assert [n for n in notes if n.startswith("context cache:")] == [
        "context cache: made cachedContents/abc123 (3,100 tokens, 600s)",
        "context cache: create refused (400); reused cachedContents/abc123"]
    assert not any("context cache" in str(m.get("content")) for m in agent.history)
