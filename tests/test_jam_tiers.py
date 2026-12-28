"""Jams as tiers (proposals/jam-brains.md J2): a tier is a name for a jam."""

from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

from tests.helpers import make_agent

_KIMI = {"base_url": "https://api.kimi.com/coding/v1", "api_key_env": "KIMI_JAMTIER_TEST",
         "model": "k3"}


def _with_gig(agent, **jams):
    agent.cfg.gigwork = {"providers": {"kimi": dict(_KIMI)}, "jams": jams}
    agent.cfg.brain_tiers = {}
    return agent


def _fake_result(name, merged):
    from xlii.jam import JamMember, JamResult, JamSpec, MemberResult

    members = (JamMember("home"), JamMember("kimi"))
    spec = JamSpec(name=name, members=members, merge="synth_conflicts", max_parallel=2)
    return JamResult(
        spec=spec,
        results=[MemberResult(member=members[0], text="a", model="claude-sonnet-5", brain="anthropic"),
                 MemberResult(member=members[1], text="b", model="k3", brain="kimi")],
        merged=merged, synth_model="claude-opus-5-5", synth_brain="anthropic",
    )


def test_a_jam_sigil_lands_one_merged_answer_in_the_thread(tmp_path, monkeypatch):
    """source: spec proposals/jam-brains.md J2 gate (">>second-opinion <q> runs Claude + the default gig and lands one merged answer in the thread")"""
    agent = _with_gig(make_agent(tmp_path))
    agent.session.conversational = True
    sticky = agent.session.chat_tier
    calls = []

    def fake_run_jam(name, question, **kw):
        calls.append((name, question))
        return _fake_result(name, "## Agreements\nx\n## Conflicts\ny\n## Verdict\nz")

    monkeypatch.setattr("xlii.jam.run_jam", fake_run_jam)
    text, _dirty, stats = agent.run_turn(">>second-opinion is the cache warm?")
    assert calls == [("second-opinion", "is the cache warm?")]
    assert text.startswith("## Agreements")
    assert agent.history[-1] == {"role": "assistant", "content": text}
    assert agent.history[-2]["content"] == "is the cache warm?"
    assert stats.tier == "second-opinion"
    assert stats.orch.model == "claude-opus-5-5"      # the merge's brain answered
    assert agent.session.chat_tier == sticky          # the sigil steered one message


def test_a_jam_that_cannot_run_rolls_the_turn_out_and_names_why(tmp_path, monkeypatch):
    """source: spec proposals/jam-brains.md decision 6 ("Nothing degrades in silence. A jam … that cannot be reached fails by name")"""
    from xlii.chat_backend import GigError

    agent = _with_gig(make_agent(tmp_path))
    agent.session.conversational = True

    def no_key(name, question, **kw):
        raise GigError("jam 'second-opinion' cannot run — member kimi(explore): no key")

    monkeypatch.setattr("xlii.jam.run_jam", no_key)
    before = list(agent.history)
    with pytest.raises(GigError, match="member kimi"):
        agent.run_turn(">>second-opinion q?")
    assert agent.history == before


def test_a_config_jam_named_fast_moves_the_fast_tier(tmp_path, monkeypatch):
    """source: owner 2026-11-20 "so it'd kind of be like 'aliasing a jam as a tier'" (spec jam-brains.md J2: fast / expert are stock jams; shadow one to move the tier)"""
    from xlii.chat_tiers import CONCRETE_TIERS, effective_tiers, tier_backend

    monkeypatch.setenv("KIMI_JAMTIER_TEST", "sk-test")
    agent = make_agent(tmp_path)
    cfg = agent.cfg
    assert effective_tiers(_with_gig(agent).cfg)["fast"] == CONCRETE_TIERS["fast"]
    cfg.gigwork["jams"] = {"fast": {"members": [{"backend": "kimi", "model": "fast"}]}}
    row = effective_tiers(cfg)["fast"]
    assert (row.brain, row.rung, row.jam) == ("gig:kimi", "fast", "fast")
    backend = tier_backend(cfg, row)
    assert backend.label == "kimi" and backend.model == "k3"   # kimi declares no fast rung


def test_a_brain_tiers_row_may_name_a_jam(tmp_path):
    """source: spec proposals/jam-brains.md J2 ("brain_tiers rows may say jam:")"""
    from xlii.chat_tiers import STRATEGY_JAM, effective_tiers, lint_tiers

    agent = _with_gig(make_agent(tmp_path))
    agent.cfg.brain_tiers = {"so": {"jam": "second-opinion"}, "bad": {"jam": "nope"}}
    tiers = effective_tiers(agent.cfg)
    assert (tiers["so"].strategy, tiers["so"].jam) == (STRATEGY_JAM, "second-opinion")
    assert "bad" not in tiers
    assert any(p.startswith("tier bad: unknown jam 'nope'") for p in lint_tiers(agent.cfg))


def test_at_rung_in_a_member_token_names_a_rung():
    """source: spec proposals/jam-brains.md J2 ("Members carry rung")"""
    from xlii.chat_backend import GigError
    from xlii.jam import _spec_from_raw, parse_member_token

    spec = _spec_from_raw("x", {"members": [parse_member_token("home@top"),
                                            parse_member_token("kimi:bash@k3-max")]})
    assert (spec.members[0].rung, spec.members[0].model) == ("top", "")
    assert (spec.members[1].rung, spec.members[1].model) == ("", "k3-max")
    assert spec.members[0].token == "home@top" and spec.members[0].label == "home(explore)@top"
    with pytest.raises(GigError, match="rung 'slow'"):
        _spec_from_raw("x", {"members": [{"backend": "home", "rung": "slow"}]})
    with pytest.raises(GigError, match="merge_rung"):
        _spec_from_raw("x", {"members": [{"backend": "home"}], "merge_rung": "max"})


def test_one_member_needs_no_merge_and_a_one_gig_jam_merges_on_that_gig(tmp_path, monkeypatch):
    """source: spec proposals/jam-brains.md J2 ("The merge runs on a named rung (default: the jam's provider's top; for a mixed jam, the home's top)")"""
    import xlii.jam as J

    cfg = NS(gigwork={"providers": {"kimi": dict(_KIMI, rungs={"top": "k3-max"})}},
             home={}, model_profiles={})
    monkeypatch.setenv("KIMI_JAMTIER_TEST", "sk-test")
    planes = []

    def gig_plane(who, name, *, cfg, clients, rung=""):
        planes.append((who, name, rung))
        return J._Plane(brain=name, clients=clients, backend=NS(model="k3"))

    monkeypatch.setattr(J, "_gig_plane", gig_plane)
    two = J.JamSpec("t", (J.JamMember("kimi"), J.JamMember("kimi", rung="fast")),
                    "synth_conflicts", 2)
    J._resolve_planes(two, cfg=cfg, clients=None, pool=None)
    assert planes[-1] == ("the merge (top)", "kimi", "top")
    planes.clear()
    one = J.JamSpec("o", (J.JamMember("kimi"),), "synth_conflicts", 1)
    _members, merge = J._resolve_planes(one, cfg=cfg, clients=None, pool=None)
    assert merge is None and len(planes) == 1
