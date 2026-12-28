"""Brain posture F0: the reader's semantics and the no-op layer
(proposals/one-provider.md F0)."""

from __future__ import annotations

import pytest

from xlii import brain_posture as bp


@pytest.fixture()
def posture_file(tmp_path, monkeypatch):
    path = tmp_path / "brain_posture"
    monkeypatch.setattr(bp, "_posture_path", lambda: path)
    monkeypatch.delenv("XLII_BRAIN_POSTURE", raising=False)
    return path


def test_absent_everywhere_is_multi(posture_file):
    """source: shape — no env and no posture file reads as multi-brain,
    as no meter reads as LIVE (semantics proposed on speak-easy #32)."""
    assert bp.brain_posture() == bp.MULTI


def test_env_positions_read_back(posture_file, monkeypatch):
    """source: shape — a valid XLII_BRAIN_POSTURE value is the posture."""
    for want in (bp.MULTI, bp.ONE, bp.PARANOID):
        monkeypatch.setenv("XLII_BRAIN_POSTURE", want)
        assert bp.brain_posture() == want


def test_unknown_env_fails_closed_to_paranoid(posture_file, monkeypatch):
    """source: shape — an unknown XLII_BRAIN_POSTURE value reads as the
    strictest position, never multi-brain (by the meter's example; the
    owner's yes of 2026-12-13 on speak-easy #32 names the file)."""
    monkeypatch.setenv("XLII_BRAIN_POSTURE", "turbo")
    assert bp.brain_posture() == bp.PARANOID


def test_garbage_file_fails_closed_to_paranoid(posture_file):
    """source: owner 2026-12-13 "i agree. yes on all 6" (speak-easy #32, question 1: fail closed to paranoid)
    — a posture file that exists but is empty or holds no known position
    reads as paranoid, not multi-brain."""
    posture_file.write_text("banana\n", encoding="utf-8")
    assert bp.brain_posture() == bp.PARANOID
    posture_file.write_text("", encoding="utf-8")
    assert bp.brain_posture() == bp.PARANOID


def test_stricter_wins_between_env_and_file(posture_file, monkeypatch):
    """source: owner 2026-12-13 "i agree. yes on all 6" (speak-easy #32, question 2: the stricter position wins)
    — env never loosens the file: the stricter of the two positions holds,
    as file-DARK beats env-LIVE."""
    posture_file.write_text("paranoid\n", encoding="utf-8")
    monkeypatch.setenv("XLII_BRAIN_POSTURE", "multi")
    assert bp.brain_posture() == bp.PARANOID
    posture_file.write_text("one\n", encoding="utf-8")
    monkeypatch.setenv("XLII_BRAIN_POSTURE", "paranoid")
    assert bp.brain_posture() == bp.PARANOID
    monkeypatch.setenv("XLII_BRAIN_POSTURE", "multi")
    assert bp.brain_posture() == bp.ONE


def _cfg_with_gig():
    from xlii import config as C

    cfg = C.GlobalConfig()
    cfg.gigwork = {
        "providers": {
            "kimi": {
                "kind": "openai_compat",
                "base_url": "https://api.moonshot.test/v1",
                "api_key_env": "KIMI_TEST_KEY",
                "model": "moonshot-v1-128k",
            }
        }
    }
    return cfg


# One provider row of each kind resolve_gig_backend can mint.
_KIND_ROWS = {
    "openai_compat": {"kind": "openai_compat", "base_url": "https://api.moonshot.test/v1",
                      "api_key_env": "KIMI_TEST_KEY", "model": "moonshot-v1-128k"},
    "gemini_native": {"kind": "gemini_native",
                      "base_url": "https://generativelanguage.googleapis.com/v1beta",
                      "api_key_env": "KIMI_TEST_KEY", "model": "gemini-3-pro"},
    "openai_native": {"kind": "openai_native", "base_url": "https://api.openai.com/v1",
                      "api_key_env": "KIMI_TEST_KEY", "model": "gpt-5"},
    "anthropic_native": {"kind": "anthropic_native", "base_url": "https://api.anthropic.com/v1",
                         "api_key_env": "KIMI_TEST_KEY", "model": "claude-sonnet-5"},
    "bedrock_native": {"kind": "bedrock_native",
                       "base_url": "https://bedrock-runtime.us-east-1.amazonaws.com",
                       "api_key_env": "KIMI_TEST_KEY", "model": "global.amazon.ergo-1.0"},
}


def _cfg_with_every_kind(home: str = ""):
    from xlii import config as C

    cfg = C.GlobalConfig()
    cfg.gigwork = {"providers": {name: dict(row) for name, row in _KIND_ROWS.items()}}
    if home:
        cfg.home = {"provider": home}
    return cfg


def test_a_posture_file_that_cannot_be_read_fails_closed_to_paranoid(tmp_path, monkeypatch):
    """source: owner 2026-12-13 "i agree. yes on all 6" (speak-easy #32, question 1: fail closed to paranoid)
    — a posture file that exists and cannot be read is paranoid, never
    multi-brain. Read at its real place, <config>/brain_posture, beside the
    meter's file."""
    from pathlib import Path

    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("XLII_BRAIN_POSTURE", raising=False)
    path = tmp_path / "brain_posture"
    path.write_text("one\n", encoding="utf-8")
    assert bp.brain_posture() == bp.ONE
    path.write_bytes(b"\xff\xfe multi")             # bytes that are not text
    assert bp.brain_posture() == bp.PARANOID
    path.write_text("multi\n", encoding="utf-8")

    def denied(*args, **kwargs):
        raise PermissionError("denied")

    monkeypatch.setattr(Path, "read_text", denied)   # a file that will not open
    assert bp.brain_posture() == bp.PARANOID


# --------------------------------------------------------------------------- #
# F1: the selector forces
# --------------------------------------------------------------------------- #

def _designate(cfg, position, provider, **row):
    cfg.brain_posture = {**(cfg.brain_posture or {}), position: {"provider": provider, **row}}
    return cfg


def test_multi_brain_leaves_every_pick_as_asked(posture_file, monkeypatch):
    """source: spec proposals/one-provider.md F1 gate ("multi-brain restores every resolver's answer") — with a designation set and the house on multi-brain, each pick is the brain asked for and is not marked."""
    from xlii import chat_backend as cb

    monkeypatch.setenv("KIMI_TEST_KEY", "test-key")
    cfg = _designate(_cfg_with_every_kind(), bp.ONE, "anthropic_native")
    for kind in _KIND_ROWS:
        backend = cb.resolve_gig_backend(cfg, kind)
        assert backend.label == kind and not bp.is_forced(backend)
    assert cb.resolve_home_backend(cfg) is None
    assert cb.home_provider_name(cfg) == "xai" and cb.home_is_xai(cfg)


def test_one_brain_puts_a_pick_of_every_kind_on_the_designated_provider(posture_file, monkeypatch):
    """source: spec proposals/one-provider.md F1 gate — in one-brain a seat naming gig:<other> runs on the designated provider; the backend says it was moved and what was asked."""
    from xlii import chat_backend as cb

    monkeypatch.setenv("KIMI_TEST_KEY", "test-key")
    cfg = _designate(_cfg_with_every_kind(), bp.ONE, "anthropic_native")
    posture_file.write_text("one\n", encoding="utf-8")
    for kind in _KIND_ROWS:
        backend = cb.resolve_gig_backend(cfg, kind)
        assert backend.label == "anthropic_native", kind
        assert backend.model == "claude-sonnet-5"
        info = backend.posture_forced
        assert info["posture"] == bp.ONE and info["asked"] == f"gig:{kind}"
        assert info["moved"] is (kind != "anthropic_native")


def test_the_brain_asked_for_is_never_minted_so_its_missing_key_does_not_refuse(posture_file, monkeypatch):
    """source: invariant the layer decides before anything is minted: a brain the posture moves away from is not looked up, and its missing key refuses nothing"""
    from xlii import chat_backend as cb

    monkeypatch.setenv("KIMI_TEST_KEY", "test-key")
    cfg = _designate(_cfg_with_every_kind(), bp.ONE, "openai_compat")
    cfg.gigwork["providers"]["nokey"] = {**_KIND_ROWS["openai_compat"], "api_key_env": "NOT_SET_ANYWHERE"}
    monkeypatch.delenv("NOT_SET_ANYWHERE", raising=False)
    with pytest.raises(cb.GigError):
        cb.resolve_gig_backend(cfg, "nokey")             # multi-brain: the missing key refuses
    posture_file.write_text("one\n", encoding="utf-8")
    assert cb.resolve_gig_backend(cfg, "nokey").label == "openai_compat"


def test_one_brain_moves_home_seats_and_tier_rows_and_says_who_is_home(posture_file, monkeypatch):
    """source: spec proposals/one-provider.md F1 — home, a gig seat, a home seat and a tier row resolve to the designated provider; the readers answer for it, so an xAI home takes its foreign branch (xlii-desk's reader family, #32)"""
    from xlii import chat_backend as cb
    from xlii import chat_tiers as ct
    from xlii.roster import Roster, Seat, seat_brain_backend

    monkeypatch.setenv("KIMI_TEST_KEY", "test-key")
    cfg = _designate(_cfg_with_every_kind(), bp.ONE, "gemini_native")
    posture_file.write_text("one\n", encoding="utf-8")
    assert cb.home_provider_name(cfg) == "gemini_native"
    assert not cb.home_is_xai(cfg) and not cb.home_has_media_extra(cfg)
    assert cb.home_workers_mode(cfg) == "home"
    assert cb.home_model(cfg, "grok-x") == "gemini-3-pro"
    assert cb.home_provider_name(cfg, raw=True) == "xai"
    assert cb.resolve_home_backend(cfg).label == "gemini_native"
    roster = Roster(seats={
        name: Seat(name=name, persona=name, role="r", brain=brain)
        for name, brain in {"on-a-gig": "gig:bedrock_native", "on-home": "home"}.items()
    })
    assert seat_brain_backend("on-a-gig", cfg, roster=roster).label == "gemini_native"
    assert seat_brain_backend("on-home", cfg, roster=roster).label == "gemini_native"
    row = ct.ChatTier(name="t", profile="expert", strategy=ct.STRATEGY_SINGLE, label="t",
                      blurb="", brain="gig:anthropic_native")
    assert ct.tier_backend(cfg, row).label == "gemini_native"


def test_rungs_survive_and_a_pin_holds_every_rung(posture_file, monkeypatch):
    """source: spec proposals/one-provider.md decision 3 ("rungs survive"; the pin is an option on the designation) — a pick at a rung lands on the designated provider's same rung, and a pinned model wins over every rung"""
    from xlii import chat_backend as cb

    monkeypatch.setenv("KIMI_TEST_KEY", "test-key")
    cfg = _cfg_with_every_kind()
    cfg.gigwork["providers"]["openai_compat"]["rungs"] = {"fast": {"model": "moonshot-small"}}
    _designate(cfg, bp.ONE, "openai_compat")
    posture_file.write_text("one\n", encoding="utf-8")
    assert cb.resolve_gig_backend(cfg, "gemini_native", rung="fast").model == "moonshot-small"
    _designate(cfg, bp.ONE, "openai_compat", model="moonshot-pinned")
    for rung in ("", "fast"):
        backend = cb.resolve_gig_backend(cfg, "openai_compat", rung=rung)
        assert backend.model == "moonshot-pinned" and bp.is_moved(backend)
    assert cb.home_model(cfg) == "moonshot-pinned"


def test_a_moved_backend_keeps_its_model_and_knobs_against_the_tier_row(posture_file, monkeypatch):
    """source: spec speak-easy #32 review 2026-12-13 ("three places change the backend after the layer") — a tier row's @model and knobs are the asked brain's and are not set on a backend the posture moved"""
    from xlii import chat_tiers as ct

    monkeypatch.setenv("KIMI_TEST_KEY", "test-key")
    cfg = _designate(_cfg_with_every_kind(), bp.ONE, "openai_compat")
    posture_file.write_text("one\n", encoding="utf-8")
    row = ct.ChatTier(name="t", profile="expert", strategy=ct.STRATEGY_SINGLE, label="t", blurb="",
                      brain="gig:anthropic_native", member_model="claude-opus-9", effort="max")
    backend = ct.tier_backend(cfg, row)
    assert backend.label == "openai_compat" and backend.model == "moonshot-v1-128k"
    assert getattr(backend, "effort", None) != "max"


def test_the_configured_homes_cache_ttl_is_not_set_on_the_forced_brain(posture_file, monkeypatch):
    """source: spec speak-easy #32 review 2026-12-13 — resolve_home_backend's cache_ttl is the configured home's, not the designated provider's"""
    from xlii import chat_backend as cb

    monkeypatch.setenv("KIMI_TEST_KEY", "test-key")
    cfg = _designate(_cfg_with_every_kind(home="anthropic_native"), bp.ONE, "bedrock_native")
    cfg.home["cache_ttl"] = "1h"
    posture_file.write_text("one\n", encoding="utf-8")
    backend = cb.resolve_home_backend(cfg, for_orchestrator=True)
    assert backend.label == "bedrock_native"
    assert getattr(backend, "cache_ttl", "5m") == "5m"


def test_forced_with_nothing_designated_refuses_every_pick_by_name(posture_file, monkeypatch):
    """source: owner 2026-12-13 "i agree. yes on all 6" (speak-easy #32, question 1) — a damaged posture file reads paranoid; with no paranoid provider every pick is refused with a sentence that says how to fix it, and the readers do not fall over"""
    from xlii import chat_backend as cb

    monkeypatch.setenv("KIMI_TEST_KEY", "test-key")
    cfg = _designate(_cfg_with_every_kind(), bp.ONE, "openai_compat")
    posture_file.write_text("banana\n", encoding="utf-8")
    assert cb.home_provider_name(cfg) == bp.UNDESIGNATED and not cb.home_is_xai(cfg)
    for pick in (lambda: cb.resolve_gig_backend(cfg, "openai_compat"), lambda: cb.resolve_home_backend(cfg)):
        with pytest.raises(cb.PostureRefusal) as e:
            pick()
        assert "paranoid" in str(e.value) and "xlii brain designate paranoid" in str(e.value)
        assert isinstance(e.value, cb.GigError)


def test_the_muse_bridge_is_forced_from_the_preset_and_from_a_row(posture_file, monkeypatch):
    """source: spec proposals/one-provider.md F1 — the Muse bridge's brain moves to the designated provider whether it is built from the preset or from a config row"""
    from xlii import config as C
    from xlii import muse_acp

    monkeypatch.setenv("KIMI_TEST_KEY", "test-key")
    cfg = _designate(_cfg_with_every_kind(), bp.ONE, "openai_compat")
    monkeypatch.setattr(C.GlobalConfig, "load", classmethod(lambda cls: cfg))
    posture_file.write_text("one\n", encoding="utf-8")
    assert muse_acp.make_backend().label == "openai_compat"          # no row, no muse key: the preset
    cfg.gigwork["providers"][muse_acp.PROVIDER] = dict(_KIND_ROWS["gemini_native"])
    backend = muse_acp.make_backend(model="muse-x")
    assert backend.label == "openai_compat" and backend.model == "moonshot-v1-128k"


# --------------------------------------------------------------------------- #
# F1: the flip and the designations
# --------------------------------------------------------------------------- #

def test_the_flip_writes_the_state_file_not_the_config(tmp_path, monkeypatch):
    """source: spec proposals/one-provider.md F1 gate ("flipping changes no byte of config.json"; the owner 2026-12-14: the posture outlives a restart) — the flip is a 0600 file beside the power file with an audit line; config.json is untouched"""
    from xlii import config as C
    from xlii import power

    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path))
    audits = []
    monkeypatch.setattr(power, "audit", lambda actor, decision: audits.append((actor, decision)))
    monkeypatch.setenv("KIMI_TEST_KEY", "test-key")
    cfg = _designate(_cfg_with_every_kind(), bp.ONE, "openai_compat")
    cfg_file = tmp_path / "config.json"
    cfg_file.write_text('{"keep": "these bytes"}\n', encoding="utf-8")
    before = cfg_file.read_bytes()
    assert bp.set_posture("one", cfg, actor="sample_owner") == bp.ONE
    path = tmp_path / "brain_posture"
    assert path.read_text(encoding="utf-8") == "one\n"
    assert path.stat().st_mode & 0o777 == 0o600
    assert bp.brain_posture() == bp.ONE                   # read back as a new process would
    assert bp.set_posture("multi", cfg, actor="sample_owner") == bp.MULTI
    assert cfg_file.read_bytes() == before
    assert audits == [("sample_owner", "brain posture one"), ("sample_owner", "brain posture multi")]
    del C


def test_a_flip_to_an_undesignated_position_is_refused_and_writes_nothing(posture_file):
    """source: spec proposals/one-provider.md decision 7 ("flipping to a position with nothing designated refuses by name and says how to set one")"""
    from xlii import config as C

    with pytest.raises(bp.PostureError) as e:
        bp.set_posture("paranoid", C.GlobalConfig(), actor="t")
    assert "xlii brain designate paranoid" in str(e.value)
    assert not posture_file.exists()
    with pytest.raises(bp.PostureError):
        bp.set_posture("turbo", C.GlobalConfig(), actor="t")


def test_a_flip_returns_the_posture_in_force_when_the_env_is_stricter(posture_file, monkeypatch):
    """source: owner 2026-12-13 "i agree. yes on all 6" (speak-easy #32, question 2) — the flip says the posture now in force; an environment holding a stricter one still wins"""
    from xlii import config as C

    monkeypatch.setenv("XLII_BRAIN_POSTURE", "paranoid")
    assert bp.set_posture("multi", C.GlobalConfig(), actor="t") == bp.PARANOID


def test_designate_refuses_an_unknown_provider_a_missing_key_and_a_lenient_paranoid(posture_file, monkeypatch):
    """source: spec proposals/one-provider.md decision 7 ("a provider with no key is refused by name at designation time, as /home refuses it today; a keyless loopback provider passes")"""
    from xlii import config as C

    cfg = C.GlobalConfig()
    cfg.gigwork = {"providers": {
        "kimi": dict(_KIND_ROWS["openai_compat"]),
        "ollama": {"kind": "openai_compat", "base_url": "http://127.0.0.1:11434/v1",
                   "api_key_env": "OLLAMA_API_KEY", "model": "llama3", "key_optional": True},
    }}
    monkeypatch.delenv("KIMI_TEST_KEY", raising=False)
    with pytest.raises(bp.PostureError, match="no gigwork provider 'nope'"):
        bp.designate(cfg, bp.ONE, "nope")
    with pytest.raises(bp.PostureError, match="KIMI_TEST_KEY"):
        bp.designate(cfg, bp.ONE, "kimi")
    with pytest.raises(bp.PostureError, match="strict by definition"):
        bp.designate(cfg, bp.PARANOID, "ollama", lenient=True)
    assert cfg.brain_posture == {}
    d = bp.designate(cfg, bp.PARANOID, "ollama")
    assert (d.provider, d.strict) == ("ollama", True)
    d = bp.designate(cfg, bp.ONE, "ollama", model="llama3:70b", lenient=True)
    assert (d.provider, d.model, d.strict) == ("ollama", "llama3:70b", False)
    assert cfg.brain_posture == {"paranoid": {"provider": "ollama"},
                                 "one": {"provider": "ollama", "model": "llama3:70b", "strict": False}}


def test_one_brain_is_strict_unless_the_designation_says_lenient():
    """source: owner 2026-12-13 "yes, write both on 32" (one-brain ships with refuse as the default) — a one-brain designation with no strict key is strict"""
    from xlii import config as C

    cfg = _designate(C.GlobalConfig(), bp.ONE, "kimi")
    assert bp.designation(cfg, bp.ONE).strict is True
    cfg = _designate(C.GlobalConfig(), bp.PARANOID, "ollama", strict=False)
    assert bp.designation(cfg, bp.PARANOID).strict is True


def test_no_test_inherits_the_shells_brain_posture():
    """source: spec speak-easy #32 review 2026-12-13 ("nothing scrubs XLII_BRAIN_POSTURE for the test run") — the suite's conftest removes it for every test"""
    import os

    assert "XLII_BRAIN_POSTURE" not in os.environ


# --------------------------------------------------------------------------- #
# F1: picks that end on xAI's own plane, which no resolver sees
# --------------------------------------------------------------------------- #

def _one_on(posture_file, monkeypatch, provider="openai_compat", **row):
    monkeypatch.setenv("KIMI_TEST_KEY", "test-key")
    cfg = _designate(_cfg_with_every_kind(), bp.ONE, provider, **row)
    posture_file.write_text("one\n", encoding="utf-8")
    return cfg


def test_a_model_seat_runs_on_the_designated_provider_and_drops_its_pin(posture_file, monkeypatch):
    """source: spec proposals/one-provider.md F1 gate ("a seat naming model:<id> runs on the designated provider") — the backend is the designated one, and neither the xAI model nor the named-model pin is handed back"""
    from xlii.roster import Roster, Seat, seat_brain_backend, seat_brain_model, seat_named_model

    roster = Roster(seats={"pinned": Seat(name="pinned", persona="pinned", role="r", brain="model:grok-4")})
    cfg = _cfg_with_every_kind()
    assert seat_brain_backend("pinned", cfg, roster=roster) is None          # multi: xAI's plane, as today
    assert seat_named_model("pinned", roster=roster, cfg=cfg) == "model:grok-4"
    cfg = _one_on(posture_file, monkeypatch)
    backend = seat_brain_backend("pinned", cfg, roster=roster)
    assert backend.label == "openai_compat" and backend.posture_forced["asked"] == "model:grok-4"
    assert seat_brain_model("pinned", cfg, roster=roster) is None
    assert seat_named_model("pinned", roster=roster, cfg=cfg) is None
    assert seat_named_model("pinned", roster=roster) == "model:grok-4"       # no cfg: as written


def test_a_designated_xai_leaves_a_model_seat_on_its_own_model(posture_file, monkeypatch):
    """source: invariant the posture moves a pick only to another provider or a pinned model: a model:<id> seat under a designated xAI with no pin keeps xAI's plane and its own model"""
    from xlii.roster import Roster, Seat, seat_brain_backend, seat_brain_model

    roster = Roster(seats={"pinned": Seat(name="pinned", persona="pinned", role="r", brain="model:grok-4")})
    cfg = _designate(_cfg_with_every_kind(), bp.ONE, "xai")
    posture_file.write_text("one\n", encoding="utf-8")
    assert seat_brain_backend("pinned", cfg, roster=roster) is None
    assert seat_brain_model("pinned", cfg, roster=roster)


def test_a_model_tier_row_moves_and_gives_up_the_chat_slot(posture_file, monkeypatch):
    """source: spec proposals/one-provider.md F1 — a model:<id> tier row comes back as the designated provider's backend, and its xAI id is not put in the chat slot"""
    from xlii import chat_tiers as ct

    row = ct.ChatTier(name="m", profile="expert", strategy=ct.STRATEGY_SINGLE, label="m",
                      blurb="", brain="model:grok-4")
    cfg = _cfg_with_every_kind()
    assert ct.tier_backend(cfg, row) is None
    cfg = _one_on(posture_file, monkeypatch, "gemini_native")
    assert ct.tier_backend(cfg, row).label == "gemini_native"
    cfg.brain_tiers = {"m": {"brain": "model:grok-4"}}
    assert ct.resolve_tier_model(cfg, "m") is None


def test_a_jams_xai_member_and_merge_move(posture_file, monkeypatch):
    """source: spec proposals/jam-brains.md + one-provider.md ("under the switch every member is the one provider") — an xai member and an xai merge come back on the designated provider"""
    from xlii import jam

    cfg = _one_on(posture_file, monkeypatch)
    spec = jam.JamSpec(name="j", members=(jam.JamMember(backend="xai"), jam.JamMember(backend="xai")),
                       merge="synth_conflicts", max_parallel=2)
    planes, merge = jam._resolve_planes(spec, cfg=cfg, clients=None, pool=None)
    assert [p.backend.label for p in planes] == ["openai_compat", "openai_compat"]
    assert merge.backend.label == "openai_compat"


def test_home_then_collapses_while_forced_and_set_then_reads_the_configured_home(posture_file, monkeypatch):
    """source: spec proposals/one-provider.md decision 7 ("home.then's per-turn fallback collapses to the designated provider") — no fallback brain while forced; /home --then still checks against the home as configured"""
    from xlii.chat_backend import GigError
    from xlii.home_brain import home_then, set_then

    cfg = _cfg_with_every_kind(home="anthropic_native")
    monkeypatch.setenv("KIMI_TEST_KEY", "test-key")
    cfg.home["then"] = ["bedrock_native", "openai_compat"]
    assert home_then(cfg) == ["bedrock_native", "openai_compat"]
    _designate(cfg, bp.ONE, "openai_compat")
    posture_file.write_text("one\n", encoding="utf-8")
    assert home_then(cfg) == []
    with pytest.raises(GigError, match="is the home brain already"):
        set_then(cfg, ["anthropic_native"])
    assert set_then(cfg, ["openai_compat"]) == ["openai_compat"]


def test_the_consult_judge_moves_and_says_it_was_not_independent(posture_file, monkeypatch):
    """source: spec speak-easy #32 xlii-desk 2026-12-13 19:25 ("secondary_ai moves, receipt says not independent") — a judge bound to another provider answers on the designated one, its own key never looked up, and says so"""
    from types import SimpleNamespace

    from xlii import config as C
    from xlii import secondary_ai

    cfg = _one_on(posture_file, monkeypatch)
    monkeypatch.setattr(C.GlobalConfig, "load", classmethod(lambda cls: cfg))
    monkeypatch.setattr(secondary_ai.GlobalConfig, "load", classmethod(lambda cls: cfg))
    sent = []

    def create(self, **kw):
        sent.append((self.label, kw["model"]))
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="verdict"))],
                               usage=SimpleNamespace(prompt_tokens=3, completion_tokens=1))

    from xlii.chat_backend import OpenAICompatBackend

    monkeypatch.setattr(OpenAICompatBackend, "create", create)
    out = secondary_ai.query_with_profile(None, "is it so?", profile={
        "provider": "anthropic", "model": "claude-x", "api_key_env": "NO_SUCH_JUDGE_KEY"})
    assert sent == [("openai_compat", "moonshot-v1-128k")]
    assert out.text == "verdict" and out.model == "moonshot-v1-128k"
    assert "not an independent judge" in out.provider and "asked anthropic" in out.provider


def test_shell_suggest_wiki_author_and_the_deep_search_coordinator_ask_the_layer(posture_file, monkeypatch):
    """source: spec speak-easy #32 xlii-desk 2026-12-13 19:25 (Clients.chat sites no reader guards) — the three xAI-only helpers speak through the designated backend while forced, and through xAI's client when not"""
    from types import SimpleNamespace

    from xlii import deep_search, shell_suggest, wiki_author

    calls = []
    xai = SimpleNamespace(chat=SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(
        create=lambda **kw: calls.append(("xai", kw["model"])) or _reply("a")))))

    def _reply(text):
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text))])

    from xlii.chat_backend import OpenAICompatBackend

    monkeypatch.setattr(OpenAICompatBackend, "create",
                        lambda self, **kw: calls.append((self.label, kw["model"])) or _reply("b"))
    monkeypatch.setattr(shell_suggest, "shell_suggest_ai_enabled", lambda: True)
    monkeypatch.setattr("xlii.power.assert_live", lambda **kw: None)

    def run_both(cfg):
        cfg.worker = lambda: "grok-mini"
        cfg.chat = lambda: "grok-chat"
        state = SimpleNamespace(pool=SimpleNamespace(primary=lambda: xai), cfg=cfg)
        shell_suggest.build_shell_distiller(state)(["ls"])
        wiki_author.session_completer(state)([{"role": "user", "content": "x"}])

    run_both(_cfg_with_every_kind())
    assert calls == [("xai", "grok-mini"), ("xai", "grok-chat")]
    calls.clear()
    cfg = _one_on(posture_file, monkeypatch)
    run_both(cfg)
    assert calls == [("openai_compat", "moonshot-v1-128k")] * 2

    picked = []
    monkeypatch.setattr(deep_search, "_make_default_plan",
                        lambda clients, cfg, note=None, backend=None: picked.append(backend) or (lambda *a, **k: []))
    monkeypatch.setattr(deep_search, "_make_default_synth",
                        lambda clients, cfg, note=None, backend=None: (lambda *a, **k: ("", [])))
    try:
        deep_search.run_deep_search("q", clients=None, cfg=cfg, search_fn=lambda *a, **k: None,
                                    investigate_fn=lambda *a, **k: None)
    except Exception:  # noqa: BLE001 — only the coordinator's pick is under test here
        pass
    assert picked and picked[0].label == "openai_compat"


def test_the_brain_test_asks_the_configured_home_by_name_under_one_brain(posture_file, monkeypatch):
    """source: spec speak-easy #32 xlii-desk 2026-12-13 19:25 ("brain_test and doctor must not be forced") — the daily test reaches this machine's own home, not the designated provider, and a forced turn proves nothing about it"""
    from xlii import brain_test as B
    from xlii import chat_backend as cb

    cfg = _one_on(posture_file, monkeypatch, "openai_compat")
    cfg.home = {"provider": "gemini_native"}
    asked = []
    monkeypatch.setattr(cb.GeminiNativeBackend if hasattr(cb, "GeminiNativeBackend") else
                        __import__("xlii.gemini_native", fromlist=["x"]).GeminiNativeBackend,
                        "create", lambda self, **kw: asked.append(self.label))
    B._send_home(cfg, "")
    assert asked == ["gemini_native"]
    assert B._home_names(cfg)[0] == "gemini_native"
    assert B.turn_answered(cfg, "home", "m") is False


def test_slash_brain_says_flips_and_refuses(posture_file, monkeypatch):
    """source: owner 2026-12-14 "yes to 1 and 2, and /brain" (speak-easy #32) — /brain says where the house stands, /brain one flips it, a position with nothing designated is refused, and only a person at the desk may use it"""
    from xlii import config as C
    from xlii.commands import find_repl_command
    from xlii.repl_cmds import brain as brain_cmd

    printed = []
    console = type("C", (), {"print": lambda self, *a, **k: printed.append(str(a[0]))})()
    cfg = _cfg_with_every_kind()
    monkeypatch.setattr(C.GlobalConfig, "load", classmethod(lambda cls: cfg))
    monkeypatch.setattr("xlii.power.audit", lambda actor, decision: None)
    from xlii.repl_cmds import register_all

    register_all()                       # once per process; /brain is among them
    assert find_repl_command("/brain").human_only is True
    brain_cmd.h_brain("/brain", {"console": console})
    assert printed[0].startswith("brain posture: multi-brain")
    printed.clear()
    brain_cmd.h_brain("/brain one", {"console": console})
    assert "xlii brain designate one" in printed[0] and not posture_file.exists()
    monkeypatch.setenv("KIMI_TEST_KEY", "test-key")
    _designate(cfg, bp.ONE, "openai_compat")
    printed.clear()
    brain_cmd.h_brain("/brain one", {"console": console})
    assert printed[0] == "brain posture: one-brain → openai_compat"
    assert posture_file.read_text(encoding="utf-8") == "one\n"
    printed.clear()
    brain_cmd.h_brain("/brain turbo", {"console": console})
    assert printed[0].startswith("usage: /brain")


def test_xlii_brain_designates_tests_once_and_flips(posture_file, monkeypatch, capsys):
    """source: spec proposals/one-provider.md decision 7 ("setting one runs the test once and shows the result") — xlii brain designate saves the designation and tests the provider by name; xlii brain one then flips"""
    from xlii import config as C
    from xlii.cli import build_parser
    from xlii.cmds import brain as brain_cli
    from xlii.command_class import COMMAND_CLASS, OWNER

    assert COMMAND_CLASS["brain"] == OWNER
    cfg = _cfg_with_every_kind()
    saved = []
    cfg.save = lambda: saved.append(dict(cfg.brain_posture))
    monkeypatch.setattr(C.GlobalConfig, "load", classmethod(lambda cls: cfg))
    monkeypatch.setattr("xlii.power.audit", lambda actor, decision: None)
    monkeypatch.setattr(brain_cli, "_test_once", lambda cfg, provider: f"tested {provider}")
    monkeypatch.setenv("KIMI_TEST_KEY", "test-key")
    parser = build_parser()
    args = parser.parse_args(["brain", "designate", "one", "openai_compat", "--lenient"])
    assert args.func(args) == 0
    assert saved == [{"one": {"provider": "openai_compat", "strict": False}}]
    out = capsys.readouterr().out
    assert "designated one: openai_compat · lenient" in out and "tested openai_compat" in out
    args = parser.parse_args(["brain", "one"])
    assert args.func(args) == 0 and posture_file.read_text(encoding="utf-8") == "one\n"
    args = parser.parse_args(["brain", "paranoid"])
    assert args.func(args) == 1 and "xlii brain designate paranoid" in capsys.readouterr().out


# --------------------------------------------------------------------------- #
# F1 review (speak-easy #32): faults found by running the branch, each with its fix
# --------------------------------------------------------------------------- #

def test_a_designated_xai_runs_a_moved_pick_on_the_chat_key_alone(posture_file, monkeypatch):
    """source: invariant a designation the house accepted is one every moved pick can run on: xAI's chat plane needs the chat key, and the management key is for Collections only"""
    from xlii import chat_backend as cb
    from xlii.ladders import xai_ladder

    monkeypatch.setenv("KIMI_TEST_KEY", "test-key")
    cfg = _cfg_with_every_kind()
    cfg.keys = [{"api_key": "xai-test-key", "label": "primary"}]         # no management key anywhere
    bp.designate(cfg, bp.ONE, "xai")                                       # accepted, as the command accepts it
    posture_file.write_text("one\n", encoding="utf-8")
    backend = cb.resolve_gig_backend(cfg, "openai_compat")
    assert isinstance(backend, cb.HomeBackend) and bp.is_moved(backend)
    assert backend.model == cfg.get_model_for_role("chat")
    fast = xai_ladder(cfg).get("fast")
    assert fast is not None and fast.model != backend.model
    assert cb.resolve_gig_backend(cfg, "openai_compat", rung="fast").model == fast.model


def test_a_forced_home_that_is_the_configured_home_keeps_its_cache_ttl(posture_file, monkeypatch):
    """source: invariant a pick the posture does not move is the pick multi-brain gives: designated to the home's own provider, the home's cache_ttl still holds"""
    from xlii import chat_backend as cb

    monkeypatch.setenv("KIMI_TEST_KEY", "test-key")
    cfg = _designate(_cfg_with_every_kind(home="anthropic_native"), bp.ONE, "anthropic_native")
    cfg.home["cache_ttl"] = "1h"
    as_multi = cb.resolve_home_backend(cfg, for_orchestrator=True)
    posture_file.write_text("one\n", encoding="utf-8")
    forced = cb.resolve_home_backend(cfg, for_orchestrator=True)
    assert not bp.is_moved(forced)
    assert as_multi.cache_ttl == forced.cache_ttl == "1h"


def test_slash_brain_moves_a_session_that_opened_before_the_designation_was_made(posture_file, monkeypatch):
    """source: invariant a flip that says where the house now stands leaves the session that made it on that brain: the designation is made in a terminal, so a session already open does not hold it yet"""
    from types import SimpleNamespace

    from xlii import config as C
    from xlii.repl_cmds import brain as brain_cmd

    monkeypatch.setenv("KIMI_TEST_KEY", "test-key")
    on_disk = _designate(_cfg_with_every_kind(), bp.ONE, "openai_compat")      # after `xlii brain designate one …`
    monkeypatch.setattr(C.GlobalConfig, "load", classmethod(lambda cls: on_disk))
    monkeypatch.setattr("xlii.power.audit", lambda actor, decision: None)
    opened_before = C.GlobalConfig()                     # holds neither the provider's row nor the designation
    agent = SimpleNamespace(cfg=opened_before, pool=None, chat_backend=None)
    state = SimpleNamespace(agent=agent, pool=None, cfg=opened_before)
    printed = []
    console = SimpleNamespace(print=lambda *a, **k: printed.append(str(a[0])))
    brain_cmd.h_brain("/brain one", {"console": console, "state": state})
    assert printed == ["brain posture: one-brain → openai_compat"]
    assert agent.chat_backend is not None and agent.chat_backend.label == "openai_compat"


def test_a_session_the_flip_moved_stays_moved_after_its_next_surface_switch(posture_file, monkeypatch):
    """source: invariant the brain a session goes back to on leaving a seat's room is its own brain as it is now, not the one it had before /brain (or /home) moved it"""
    from types import SimpleNamespace

    from xlii import config as C
    from xlii.repl_cmds import brain as brain_cmd
    from xlii.repl_cmds import switch as sw

    monkeypatch.setenv("KIMI_TEST_KEY", "test-key")
    cfg = _designate(_cfg_with_every_kind(), bp.ONE, "openai_compat")
    cfg.keys = [{"api_key": "xai-test-key", "management_api_key": "mgmt-test-key", "label": "primary"}]
    monkeypatch.setattr(C.GlobalConfig, "load", classmethod(lambda cls: cfg))
    monkeypatch.setattr("xlii.power.audit", lambda actor, decision: None)
    agent = SimpleNamespace(cfg=cfg, pool=None, chat_backend=None, model_override=None)    # an xAI home, multi-brain
    state = SimpleNamespace(agent=agent, pool=None, cfg=cfg)
    console = SimpleNamespace(print=lambda *a, **k: None)
    sw._apply_seat_brain(state, agent, None)             # a surface switch before the flip remembers the xAI plane
    brain_cmd.h_brain("/brain one", {"console": console, "state": state})
    assert agent.chat_backend.label == "openai_compat"
    sw._apply_seat_brain(state, agent, None)             # the next one hands the session its own brain back
    assert agent.chat_backend is not None and agent.chat_backend.label == "openai_compat"
    brain_cmd.h_brain("/brain multi", {"console": console, "state": state})
    sw._apply_seat_brain(state, agent, None)
    assert agent.chat_backend is None                    # multi-brain again: the xAI plane, not the forced brain


# --------------------------------------------------------------------------- #
# F1 review (speak-easy #32): single breaks of the branch that no test noticed
# --------------------------------------------------------------------------- #

def test_workers_follow_a_forced_foreign_brain_even_when_the_home_says_pool(posture_file, monkeypatch):
    """source: spec proposals/one-provider.md F1 gate ("with the designated provider not xAI, no turn reaches Clients.chat") — home.workers: pool is xAI's pool, so a forced foreign brain takes the workers too"""
    from xlii import chat_backend as cb

    monkeypatch.setenv("KIMI_TEST_KEY", "test-key")
    cfg = _designate(_cfg_with_every_kind(), bp.ONE, "openai_compat")
    cfg.home = {"workers": "pool"}
    assert cb.home_workers_mode(cfg) == "pool"
    posture_file.write_text("one\n", encoding="utf-8")
    assert cb.home_workers_mode(cfg) == "home"
    _designate(cfg, bp.ONE, "xai")
    assert cb.home_workers_mode(cfg) == "pool"           # a designated xAI: the pool is its own


def test_moves_says_so_when_nothing_is_designated_and_under_a_pin(posture_file, monkeypatch):
    """source: invariant moves() is the layer's answer said ahead of the pick: a pick that will be refused, and one a pinned model takes, both give up the xAI model they named"""
    monkeypatch.setenv("KIMI_TEST_KEY", "test-key")
    cfg = _cfg_with_every_kind()
    assert not bp.moves(cfg, "xai") and not bp.moves(cfg, "gig:openai_compat")          # multi-brain
    posture_file.write_text("banana\n", encoding="utf-8")                               # paranoid, nothing designated
    assert bp.moves(cfg, "xai") and bp.moves(cfg, "model:grok-4")
    _designate(cfg, bp.ONE, "xai")
    posture_file.write_text("one\n", encoding="utf-8")
    assert not bp.moves(cfg, "model:grok-4") and bp.moves(cfg, "gig:openai_compat")
    _designate(cfg, bp.ONE, "xai", model="grok-pin")
    assert bp.moves(cfg, "xai") and bp.moves(cfg, "model:grok-4")                       # the pin holds every pick


def test_the_designate_test_asks_the_named_provider_whatever_the_posture(posture_file, monkeypatch):
    """source: spec proposals/one-provider.md F1 gate ("the brain test under one-brain still reports each provider on its own") — designating a second provider while one-brain is in force tests that provider; a DARK house sends nothing"""
    from types import SimpleNamespace

    from xlii.chat_backend import OpenAICompatBackend
    from xlii.cmds import brain as brain_cli

    cfg = _one_on(posture_file, monkeypatch)             # one-brain → openai_compat
    cfg.gigwork["providers"]["other"] = {**_KIND_ROWS["openai_compat"], "base_url": "https://other.test/v1",
                                         "model": "other-1"}
    asked = []
    monkeypatch.setattr(OpenAICompatBackend, "create",
                        lambda self, **kw: asked.append((self.label, kw["model"])) or SimpleNamespace(choices=[]))
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    assert brain_cli._test_once(cfg, "other") == "tested: answered"
    assert asked == [("other", "other-1")]
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: True)
    assert brain_cli._test_once(cfg, "other") == "not tested: the house is DARK"
    assert len(asked) == 1


def test_the_words_refuse_what_they_do_not_take(posture_file, monkeypatch, capsys):
    """source: spec docs/help/commands/brain.md — /brain is an admin's word; a flip takes no --model and no --lenient (they are designate's) and flips nothing when given one; xAI with no keys is not designated"""
    from xlii import config as C
    from xlii.cli import build_parser
    from xlii.commands import find_repl_command
    from xlii.repl_cmds import register_all

    register_all()
    assert find_repl_command("/brain").capability == "admin"
    monkeypatch.setenv("KIMI_TEST_KEY", "test-key")
    cfg = _designate(_cfg_with_every_kind(), bp.ONE, "openai_compat")
    monkeypatch.setattr(C.GlobalConfig, "load", classmethod(lambda cls: cfg))
    monkeypatch.setattr("xlii.power.audit", lambda actor, decision: None)
    parser = build_parser()
    for extra in (["--model", "m"], ["--lenient"]):
        args = parser.parse_args(["brain", "one", *extra])
        assert args.func(args) == 1 and capsys.readouterr().out.startswith("usage: /brain")
        assert not posture_file.exists()
    with pytest.raises(bp.PostureError, match="no xAI keys"):
        bp.designate(C.GlobalConfig(), bp.ONE, "xai")


def test_the_doctor_reads_the_house_as_configured_under_one_brain(posture_file, monkeypatch, tmp_path):
    """source: spec speak-easy #32 xlii-desk 2026-12-13 19:25 ("brain_test and doctor must not be forced") — the doctor's key check and home check are about this machine's own home, whatever the posture forces"""
    import json
    import os
    import shutil
    import stat

    from xlii.doctor import collect_doctor_findings

    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("KIMI_TEST_KEY", "test-key")
    monkeypatch.setattr("xlii.vault._resolve_key", lambda: (None, None))
    real_which = shutil.which
    monkeypatch.setattr("shutil.which", lambda cmd, *a, **k: None if cmd == "xlii" else real_which(cmd, *a, **k))
    rows = {"ollama": {"kind": "openai_compat", "base_url": "http://127.0.0.1:11434/v1",
                       "api_key_env": "OLLAMA_API_KEY", "model": "llama3.2", "key_optional": True},
            "kimi": dict(_KIND_ROWS["openai_compat"])}
    cfg_path = tmp_path / "config.json"
    posture_file.write_text("one\n", encoding="utf-8")

    def said(home):
        cfg_path.write_text(json.dumps({"keys": [], "home": home, "gigwork": {"providers": rows},
                                        "brain_posture": {"one": {"provider": "kimi"}}}), encoding="utf-8")
        os.chmod(cfg_path, stat.S_IMODE(stat.S_IRUSR | stat.S_IWUSR))
        return [f.message for f in collect_doctor_findings(tmp_path, config_file=cfg_path).findings]

    foreign = said({"provider": "ollama"})
    assert any("no xAI chat keys — home is ollama" in m for m in foreign)
    assert any(m.startswith("home[ollama]") for m in foreign) and not any("home[kimi]" in m for m in foreign)
    assert any("no API keys configured" in m for m in said({}))          # an xAI home with no keys is still told so


def test_a_model_seat_the_posture_moves_is_not_refused_for_want_of_an_xai_client(posture_file, monkeypatch):
    """source: spec proposals/one-provider.md F1 gate ("a seat naming model:<id> runs on the designated provider") — its room opens in a session that holds no xAI chat client; the refusal is for a seat that would speak on xAI's plane"""
    from types import SimpleNamespace

    from xlii import config as C
    from xlii.repl_cmds import switch as SW
    from xlii.roster import Seat

    seat = Seat(name="news", persona="news", role="r", brain="model:grok-4")
    monkeypatch.setattr("xlii.roster._seat_for", lambda name, roster=None: seat if name == "news" else None)
    cfg = _cfg_with_every_kind()
    monkeypatch.setattr(C.GlobalConfig, "load", classmethod(lambda cls: cfg))
    no_xai = SimpleNamespace(pool=SimpleNamespace(primary=lambda: SimpleNamespace(chat=None)))
    assert "no xAI chat client" in SW._model_seat_refusal("news", no_xai)       # multi-brain: xAI's plane, refused
    monkeypatch.setenv("KIMI_TEST_KEY", "test-key")
    _designate(cfg, bp.ONE, "openai_compat")
    posture_file.write_text("one\n", encoding="utf-8")
    assert SW._model_seat_refusal("news", no_xai) == ""                          # moved: it needs none
