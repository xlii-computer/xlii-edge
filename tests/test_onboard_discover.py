"""Onboarding discovery — what's here + the door to it, read-only."""

from __future__ import annotations

from types import SimpleNamespace

import xlii.onboard_discover as od


def _patch(monkeypatch, *, harnesses=(), gigs=(), stock=(), keys=(0, 0)):
    monkeypatch.setattr(od, "_probe_harnesses", lambda: list(harnesses))
    monkeypatch.setattr(od, "_probe_gigs", lambda cfg: list(gigs))
    monkeypatch.setattr(od, "_probe_stock_agents", lambda: list(stock))

    def fake_slots(cfg):
        s, t = keys
        return [{"set": True}] * s + [{"set": False}] * (t - s)

    monkeypatch.setattr("xlii.key_slots.key_slots", fake_slots)


def test_discover_assembles_all_probes(monkeypatch):
    """source: shape"""
    _patch(
        monkeypatch,
        harnesses=[{"name": "cursor", "binary": "cursor-agent", "path": "/x"}],
        gigs=[{"name": "kimi", "key_env": "KIMI_API_KEY", "has_key": True,
               "key_optional": False, "allowed": False, "key_door": "keyform://gig/KIMI_API_KEY"}],
        stock=[{"name": "newton", "tagline": "cruncher", "installed": False, "needs": []}],
        keys=(2, 5),
    )
    d = od.discover(SimpleNamespace())
    assert d.anything
    assert d.harnesses[0]["name"] == "cursor"
    assert d.keys_set == 2 and d.keys_total == 5


def test_lines_offer_the_right_door(monkeypatch):
    """source: shape"""
    _patch(
        monkeypatch,
        harnesses=[{"name": "claude", "binary": "claude", "path": "/x"}],
        gigs=[
            {"name": "kimi", "key_env": "KIMI_API_KEY", "has_key": True,
             "key_optional": False, "allowed": False, "key_door": ""},
            {"name": "deepseek", "key_env": "DEEPSEEK_API_KEY", "has_key": False,
             "key_optional": False, "allowed": False, "key_door": ""},
            {"name": "already", "key_env": "A", "has_key": True,
             "key_optional": False, "allowed": True, "key_door": ""},
        ],
        stock=[
            {"name": "newton", "tagline": "cruncher", "installed": False, "needs": []},
            {"name": "sarah", "tagline": "planner", "installed": True, "needs": []},
        ],
        keys=(1, 3),
    )
    text = "\n".join(od.discovery_lines(od.discover(SimpleNamespace())))
    assert "claude" in text and "/gigwork allow" in text
    assert "kimi" in text                       # has key, not allowed → allow offer
    assert "deepseek" in text and "/panel keys" in text  # keyless → key offer
    assert "already" not in text                # allowed already → not offered
    assert "newton" in text and "+ agent" in text        # uninstalled → install offer
    assert "sarah" not in text.split("install:")[-1] if "install:" in text else True


def test_empty_machine_still_helps(monkeypatch):
    """source: shape"""
    _patch(monkeypatch, keys=(0, 0))
    d = od.discover(SimpleNamespace())
    assert not d.anything
    text = "\n".join(od.discovery_lines(d))
    assert "/panel keys" in text and "+ agent" in text


def test_install_plan_includes_discovery():
    """source: shape"""
    from xlii.onboard import INTENT_LOCAL, MODE_INSTALL, MODE_SWITCH, plan_onboard

    plan = plan_onboard(mode=MODE_INSTALL, intent=INTENT_LOCAL, env={})
    assert "discover_agents" in [s.kind for s in plan.steps]
    # switch mode does not re-discover
    switch = plan_onboard(mode=MODE_SWITCH, intent=INTENT_LOCAL, env={},
                          cfg=__import__("xlii.config", fromlist=["GlobalConfig"]).GlobalConfig())
    assert "discover_agents" not in [s.kind for s in switch.steps]


def test_discover_agents_step_never_fails_onboard(monkeypatch):
    """source: shape"""
    from xlii.onboard import OnboardExecutor

    monkeypatch.setattr(od, "discover",
                        lambda cfg=None: (_ for _ in ()).throw(RuntimeError("boom")))
    ex = OnboardExecutor()
    assert ex.discover_agents() == 0  # a discovery blowup is a courtesy miss, not a gate


def test_probe_finds_agy_and_gemini_on_path(tmp_path, monkeypatch):
    """source: spec proposals/antigravity-google-parity.md §1.1 (A0 gate: onboard_discover finds agy and gemini on PATH)"""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("agy", "gemini"):
        exe = bin_dir / name
        exe.write_text("#!/bin/sh\nexit 0\n")
        exe.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir))
    found = {h["name"]: h for h in od._probe_harnesses()}
    assert set(found) == {"agy", "gemini"}                  # nothing else on this PATH
    assert found["agy"]["binary"] == "agy" and found["agy"]["path"] == str(bin_dir / "agy")
    assert found["gemini"]["path"] == str(bin_dir / "gemini")


def test_harness_binaries_match_the_harness_specs():
    """source: invariant onboarding probes the same binary each harness driver spawns (xlii/harness/detect.py)"""
    from xlii.harness.detect import HARNESS_SPECS

    for name, binary in od._HARNESS_BINARIES.items():
        assert binary in HARNESS_SPECS[name].binaries, name
