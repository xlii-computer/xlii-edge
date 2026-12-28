"""Gig provider rates: ``gigwork.providers.<name>.pricing`` prices a gig's
turns (orchestrator larynx, worker pass, gig-bound judge) before
``cfg.pricing[model]``; ``/gigwork add --price IN/OUT`` writes the block and
``/gigwork ls`` shows it. Offline — backends are faked at the chat seam."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import xlii.config as C
from xlii import brain_ledger as BL
from xlii.chat_backend import (
    ChatBackend,
    GIG_CAPABILITIES,
    add_provider_to_config,
    gig_providers,
    resolve_gig_backend,
)
from xlii.cost import effective_pricing, format_rates, parse_price_arg
from xlii.worker_agent import WorkerAgent
from tests.helpers import make_agent, make_cfg, make_msg
from tests.test_gigwork import _cfg_with_gig, _fake_clients, _global_cfg_sandbox, _run_cmd

RATES = {"input_per_million": 0.6, "output_per_million": 2.5}
MTOK = 1_000_000


def _usage(tin=MTOK, tout=MTOK):
    return SimpleNamespace(prompt_tokens=tin, completion_tokens=tout,
                           prompt_tokens_details=None)


class _Backend:
    """A gig brain at the seam: label/model/pricing like a resolved backend."""

    capabilities = GIG_CAPABILITIES

    def __init__(self, *, label="kimi", model="k3", pricing=None, replies=()):
        self.label, self.model, self.pricing = label, model, pricing
        self._it = iter(replies)

    def allows_tool(self, name):
        return ChatBackend.allows_tool(self, name)

    def create(self, **kw):
        return next(self._it)


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    monkeypatch.setattr(BL, "ledger_dir", lambda: tmp_path / "ledger")
    return tmp_path / "ledger"


def _gig_turn(tmp_path, backend, *, pricing=None):
    """One orchestrator turn on ``backend`` (a gig seat's larynx); the ledger rows."""
    agent = make_agent(tmp_path, cfg=make_cfg(pricing=pricing))
    agent.chat_backend = backend
    agent._stream_orchestrator_iteration = lambda **kw: (make_msg("ok", None), _usage(), False)
    _, _, stats = agent.run_turn("hello")
    return stats, BL.read_lines()


def test_a_gig_turn_with_provider_rates_records_dollars(tmp_path, ledger):
    """source: owner 2026-10-10 "token usage rates for other providers"
    A gig turn whose provider carries rates lands a priced ledger line, not usd null."""
    stats, rows = _gig_turn(tmp_path, _Backend(pricing=RATES))
    assert stats.orch.cost_usd == pytest.approx(3.1)
    assert [(r["brain"], r["model"]) for r in rows] == [("gig:kimi", "k3")]
    assert rows[0]["usd"] == pytest.approx(3.1)


def test_an_unpriced_gig_falls_back_to_cfg_pricing(tmp_path, ledger):
    """source: owner 2026-10-10 "token usage rates for other providers"
    No provider rates → cfg.pricing[model]; neither → usd stays null (no invented dollar)."""
    _, rows = _gig_turn(tmp_path, _Backend(), pricing={"k3": {
        "input_per_million": 1.0, "output_per_million": 2.0}})
    assert rows[-1]["usd"] == pytest.approx(3.0)
    _, rows = _gig_turn(tmp_path, _Backend())
    assert rows[-1]["usd"] is None


def test_provider_rates_beat_cfg_pricing_for_the_same_model(tmp_path, ledger):
    """source: owner 2026-10-10 "token usage rates for other providers"
    Rates on the provider win over a cfg.pricing row for the model it runs."""
    _, rows = _gig_turn(tmp_path, _Backend(pricing=RATES), pricing={"k3": {
        "input_per_million": 9.0, "output_per_million": 9.0}})
    assert rows[0]["usd"] == pytest.approx(3.1)


def test_home_path_bills_cfg_pricing_untouched():
    """source: invariant a turn with no gig rates bills against cfg.pricing itself"""
    table = {"grok-4.7": {"input_per_million": 1.0, "output_per_million": 2.0}}
    assert effective_pricing(table, "grok-4.7", None) is table
    assert effective_pricing(table, "grok-4.7", getattr(None, "pricing", None)) is table


def test_a_worker_pass_bills_at_the_resolved_providers_rates(tmp_path, monkeypatch):
    """source: owner 2026-10-10 "token usage rates for other providers"
    Config block → parsed provider → minted backend → worker pass cost."""
    monkeypatch.setattr("xlii.chat_backend._gig_vault_keys", lambda: {})
    monkeypatch.setenv("KIMI_TEST_KEY", "sk-test")
    reply = SimpleNamespace(choices=[SimpleNamespace(message=make_msg("done", None))],
                            usage=_usage())

    class _FakeOpenAI:
        def __init__(self, *, api_key, base_url):
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=lambda **kw: reply))

    monkeypatch.setattr("openai.OpenAI", _FakeOpenAI)
    cfg = _cfg_with_gig()
    cfg.gigwork["providers"]["kimi"]["pricing"] = dict(RATES)
    backend = resolve_gig_backend(cfg, "kimi")
    assert backend.pricing == RATES
    agent = make_agent(tmp_path)
    agent.cfg.max_worker_iterations = 1
    w = WorkerAgent(clients=_fake_clients([]), project=agent.project, cfg=agent.cfg,
                    role="explore", chat_backend=backend)
    _, call = w.run("look")
    assert call.model == "moonshot-v1-128k"
    assert call.cost_usd == pytest.approx(3.1)


def test_a_gig_bound_judge_is_priced_from_its_provider(tmp_path, monkeypatch):
    """source: owner 2026-10-10 "token usage rates for other providers"
    /consult on a gig binding bills at the provider's rates."""
    from tests.test_consult_gig import _fake_urlopen, _sandbox
    from xlii.secondary_ai import query_with_profile

    _sandbox(monkeypatch, tmp_path, providers={"kimi": {
        "kind": "openai_compat", "base_url": "https://api.kimi.test/v1",
        "api_key_env": "KIMI_JUDGE_KEY", "model": "k3", "pricing": dict(RATES)}})
    monkeypatch.setenv("KIMI_JUDGE_KEY", "sk-judge")
    _fake_urlopen(monkeypatch)
    resp = query_with_profile(None, "safe?", profile={"kind": "cross_vendor", "gig": "kimi"},
                              pricing={})
    # 7 in, 3 out at $0.6/$2.5 per M
    assert resp.cost_usd == pytest.approx((7 * 0.6 + 3 * 2.5) / MTOK)


@pytest.mark.parametrize("bad", [
    "cheap",
    {"input_per_million": 0.6},
    {"input_per_million": -1, "output_per_million": 2.5},
    {"input_per_million": "x", "output_per_million": 2.5},
    {"input_per_million": True, "output_per_million": 2.5},
    {"input_per_million": 0.6, "output_per_million": 2.5, "cached_input_per_million": -0.1},
])
def test_a_malformed_pricing_block_leaves_the_provider_usable_and_unpriced(bad):
    """source: owner 2026-10-10 "token usage rates for other providers"
    Rates are accounting: a bad block is ignored, the provider still parses."""
    cfg = _cfg_with_gig()
    cfg.gigwork["providers"]["kimi"]["pricing"] = bad
    p = gig_providers(cfg)["kimi"]
    assert p.model == "moonshot-v1-128k"
    assert p.pricing is None


def test_a_good_pricing_block_parses_with_optional_cached_rate():
    """source: owner 2026-10-10 "token usage rates for other providers"
    Input + output required, cached optional, unknown keys dropped."""
    cfg = _cfg_with_gig()
    cfg.gigwork["providers"]["kimi"]["pricing"] = {
        **RATES, "cached_input_per_million": 0.06, "note": "dropped"}
    assert gig_providers(cfg)["kimi"].pricing == {**RATES, "cached_input_per_million": 0.06}


def test_re_adding_a_provider_keeps_its_rates():
    """source: owner 2026-10-10 "token usage rates for other providers"
    add_provider_to_config replaces the entry; hand-set or --price rates survive a re-add."""
    cfg = C.GlobalConfig()
    add_provider_to_config(cfg, "kimi", preset="kimi", pricing=RATES)
    p = add_provider_to_config(cfg, "kimi", preset="kimi", model="k3-turbo")
    assert p.model == "k3-turbo"
    assert p.pricing == RATES
    newer = {"input_per_million": 1.0, "output_per_million": 4.0}
    assert add_provider_to_config(cfg, "kimi", preset="kimi", pricing=newer).pricing == newer


def test_price_arg_parses_in_out_and_optional_cached():
    """source: owner 2026-10-10 "token usage rates for other providers"
    IN/OUT[/CACHED] in USD per million tokens; anything else is refused by name."""
    assert parse_price_arg("0.6/2.5") == RATES
    assert parse_price_arg("$0.6/$2.5/0.06") == {**RATES, "cached_input_per_million": 0.06}
    for bad in ("0.6", "0.6/", "a/b", "-1/2", "1/2/3/4", ""):
        with pytest.raises(ValueError, match="--price"):
            parse_price_arg(bad)


def test_gigwork_add_price_writes_the_block_and_refuses_bad_input(tmp_path, monkeypatch):
    """source: owner 2026-10-10 "token usage rates for other providers"
    /gigwork add … --price IN/OUT sets rates without hand-editing JSON."""
    _global_cfg_sandbox(monkeypatch, tmp_path)
    agent = make_agent(tmp_path)
    agent.cfg = C.GlobalConfig.load()
    handled, out = _run_cmd("/gigwork add deepseek --price 0.6/2.5", agent)
    assert handled and "$0.6/$2.5 per M" in out
    assert gig_providers(C.GlobalConfig.load())["deepseek"].pricing == RATES

    handled, out = _run_cmd(
        "/gigwork add --custom lan https://llm.lan/v1 LAN_KEY m --price 0/0", agent)
    assert handled and "gigwork[lan]" in out
    assert gig_providers(C.GlobalConfig.load())["lan"].pricing == {
        "input_per_million": 0.0, "output_per_million": 0.0}

    handled, out = _run_cmd("/gigwork add groq --price cheap", agent)
    assert handled and "--price" in out
    handled, out = _run_cmd("/gigwork add groq --price", agent)
    assert handled and "--price needs" in out
    assert "groq" not in gig_providers(C.GlobalConfig.load())


def test_gigwork_ls_shows_the_rate_or_unpriced(tmp_path, monkeypatch):
    """source: owner 2026-10-10 "token usage rates for other providers"
    Every listed provider shows its rate or the word unpriced."""
    agent = make_agent(tmp_path)
    agent.cfg = _cfg_with_gig()
    agent.cfg.gigwork["providers"]["deep"] = {
        "kind": "openai_compat", "base_url": "https://api.deep.test/v1",
        "api_key_env": "DEEP_TEST_KEY", "model": "d1",
        "pricing": {**RATES, "cached_input_per_million": 0.06}}
    handled, out = _run_cmd("/gigwork ls", agent)
    lines = {ln.split()[0]: ln for ln in out.splitlines() if ln.startswith("  ")}
    assert "$0.6/$2.5 per M (cached $0.06)" in lines["deep"]
    assert "unpriced" in lines["kimi"]
    assert format_rates(None) == "unpriced"
