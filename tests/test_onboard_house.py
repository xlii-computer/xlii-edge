"""The onboarding house plan (proposals/jam-brains.md J4): house agents,
workers and memory, one checked plan, and the store a new project takes."""

from __future__ import annotations

from xlii import onboard_interview as OI
from tests.test_onboard_interview import Script, cfg  # noqa: F401 — the fixture


def _claude_only(cfg, monkeypatch, **look):  # noqa: F811
    monkeypatch.setattr(OI, "check_key", lambda ctx, home: (True, ""))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")     # the key the machine holds
    return OI.Look(gig_keys={"anthropic": True}, **look)


def test_a_claude_only_machine_writes_no_xai_standard_brain_and_names_heavy_as_a_jam(cfg, monkeypatch):  # noqa: F811
    """source: spec proposals/jam-brains.md J4 gate ("a fresh onboarding on a Claude-only machine writes no model:latest system brain, shows the plan above, and names heavy as a jam")"""
    r = Script(["none", "anthropic", "sk-ant-FAKE-house", "no", "none"])
    OI.run(r, cfg_load=cfg.load, seen=_claude_only(cfg, monkeypatch))
    saved = cfg.load()
    assert saved.system_brain == "home"
    assert (saved.home or {}).get("workers") == "home"
    assert (saved.memory or {}).get("store") == "local"
    plan = r.said[r.said.index("The house plan:"):]
    assert any(ln.startswith("  home brain     anthropic") and "✓" in ln for ln in plan)
    assert any("heavy          4 × anthropic · claude-sonnet-5-5" in ln and "(a jam" in ln for ln in plan)
    assert any(ln.startswith("  house agents   the home brain (system_brain = home)") for ln in plan)
    assert not any(q.id in ("workers", "memory") for q in r.asked)      # no real choice: nothing asked


def test_workers_and_memory_are_asked_only_where_there_is_a_choice(cfg, monkeypatch):  # noqa: F811
    """source: spec proposals/jam-brains.md J4 ("Questions: … where should xlii remember things (this machine, or a cloud store already paid for)")"""
    seen = _claude_only(cfg, monkeypatch, xai_keys=True, mgmt_key=True)

    class ById(Script):
        def ask(self, q):
            self.asked.append(q)
            return {"subscriptions": "none", "home": "anthropic", "house_brain": "yes",
                    "workers": "pool", "memory": "collections"}.get(q.id, OI.LATER)

    r = ById([])
    OI.run(r, cfg_load=cfg.load, seen=seen)
    asked = {q.id: q for q in r.asked}
    assert [k for k, _ in asked["memory"].options] == ["local", "collections"]
    saved = cfg.load()
    assert (saved.home or {}).get("workers") == "pool"
    assert (saved.memory or {}).get("store") == "collections"


def test_a_new_project_takes_the_house_store_and_an_explicit_choice_wins():
    """source: owner 2026-11-20 "i honestly never thought of per project. that is a great idea" (memory is a house default with a per-project override)"""
    from types import SimpleNamespace as NS

    from xlii.sync import new_project_store

    house = NS(memory={"store": "gemini"})
    assert new_project_store(house, None) == "gemini"
    assert new_project_store(house, "pinecone") == "pinecone"          # the project's own choice
    assert new_project_store(house, None, local_only=True) is None     # --local stays local
    assert new_project_store(NS(memory={}), None) is None              # no default: today's pick
