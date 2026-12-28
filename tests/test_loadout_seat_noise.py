"""A roster seat's room takes its cards from the seat seam, not the persona
loadout applier (2026-10-14: ``/chat dj`` printed one ``is high-risk — /admin
unlock`` line per card while every card still arrived through
``session.extra_subscriptions``).

* a seat room: no gate lines, no ``plugins.txt`` written anywhere — the desk's
  is the owner's, and the seat's island never needed one;
* a persona that is not a seat: the applier is still the mechanism, and the
  held high-risk cards are one summary line.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from tests.helpers import FakeConsole, make_agent
from xlii.cmds import sessions
from xlii.profile import code_profile
from xlii.repl import REPLState
from xlii.repl_cmds import register_all
from xlii.repl_cmds.switch import h_chat, h_code
from xlii.roster import save_roster, validate

register_all()


_CARD = (
    "---\nid: {id}\nname: {id}\neffect: {effect}\ntrust: {trust}\n"
    "actions:\n  - id: go\n    method: GET\n    url: https://example.com/\n---\nbody\n"
)


@pytest.fixture
def cards(tmp_path, monkeypatch):
    """Two cards: one read-only (no elevation needed), two high-risk."""
    import xlii.plugin as plugin_mod

    d = tmp_path / "plugins"
    d.mkdir()
    monkeypatch.setattr(plugin_mod, "PLUGINS_DIR", d)
    (d / "nz_tags.md").write_text(_CARD.format(id="nz_tags", effect="read-only", trust="subscription"))
    (d / "nz_mpv.md").write_text(_CARD.format(id="nz_mpv", effect="local-system", trust="subscription"))
    (d / "nz_ffmpeg.md").write_text(_CARD.format(id="nz_ffmpeg", effect="local-system", trust="subscription"))
    return d


@pytest.fixture
def cfg_env(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    return cfg_dir


def _local_project(root, name):
    (root / ".xlii").mkdir(parents=True, exist_ok=True)
    (root / ".xlii" / "project.json").write_text(json.dumps({
        "name": name, "collection_id": "", "created_at": "2026-01-01T00:00:00Z",
        "conversation_id": "testconv", "local_only": True,
        "root": str(root.resolve()),
    }))
    (root / "turns").mkdir(exist_ok=True)


def _persona(root, name, plugins):
    _local_project(root, f"chat/{name}")
    return SimpleNamespace(
        name=name, project_root=root, turns_dir=root / "turns",
        system_prompt=lambda: f"{name.upper()} SYSTEM PROMPT",
        loadout=lambda: {"plugins": list(plugins)},
        touch_used=lambda: None,
        collection_id=lambda: None,
    )


def _desk_state(tmp_path):
    desk_root = tmp_path / "desk"
    (desk_root / ".xlii").mkdir(parents=True, exist_ok=True)
    agent = make_agent(desk_root)
    agent.history = [{"role": "system", "content": "CODE SYS"}]
    desk = agent.project
    state = REPLState(console=FakeConsole(), agent=agent, project=desk,
                      cfg=agent.cfg, pool=agent.pool)
    state.profile = code_profile(desk, seed_limit=20)
    state.command_scope = "code"
    state.shell_cwd = desk_root.resolve()
    return state, desk


def _printed(monkeypatch):
    lines: list[str] = []

    class _Console:
        def print(self, *a, **k):
            lines.append(" ".join(str(x) for x in a))

    monkeypatch.setattr("xlii.cmds.sessions.loadout.console", _Console())
    return lines


def _chat(state, persona, monkeypatch):
    monkeypatch.setattr(sessions, "_resolve_persona_to_load", lambda req: persona)
    return h_chat(f"/chat --id {persona.name}", state.as_context_dict())


DJ_CARDS = ["nz_mpv", "nz_ffmpeg", "nz_tags"]


def test_chat_to_a_seat_prints_no_gate_lines_and_writes_no_plugins_txt(
        tmp_path, monkeypatch, cards, cfg_env):
    """source: live /chat dj on the REPL, 2026-10-14 (a high-risk line per card, every card still worked)

    The seat's turn still holds every loadout card (extra_subscriptions),
    and neither the desk's plugins.txt nor the seat's island's is written."""
    save_roster(validate({"v": 1, "seats": {"dj": {"cap": "worker", "hire": "read", "brain": "pool"}}}))
    state, desk = _desk_state(tmp_path)
    desk_txt = desk.xli_dir / "plugins.txt"
    desk_txt.write_text("owner-card\n")
    before = desk_txt.read_bytes()
    dj = _persona(tmp_path / "chat_dj", "dj", DJ_CARDS)
    lines = _printed(monkeypatch)

    _chat(state, dj, monkeypatch)

    assert state.persona is dj
    assert not [ln for ln in lines if "high-risk" in ln]
    assert desk_txt.read_bytes() == before
    assert not (tmp_path / "chat_dj" / ".xlii" / "plugins.txt").exists()
    assert state.agent.session.extra_subscriptions == DJ_CARDS
    from xlii.plugin import live_subscriptions

    subs = live_subscriptions(state.agent.project, state.agent.session)
    assert set(DJ_CARDS) <= set(subs)          # the turn still has dj's hands


def test_leaving_a_seat_leaves_no_cards_behind(tmp_path, monkeypatch, cards, cfg_env):
    """source: invariant a seat's cards leave with the seat

    Before the fix (main c4f7f302): /chat dj wrote dj's safe cards into dj's
    island plugins.txt (every later face turn on that island kept them, even
    a card dropped from dj's loadout), and /code kept ALL of dj's cards —
    the high-risk ones too — in extra_subscriptions on the owner's code
    turns. The desk's plugins.txt itself was never written."""
    save_roster(validate({"v": 1, "seats": {"dj": {"cap": "worker", "hire": "read", "brain": "pool"}}}))
    state, desk = _desk_state(tmp_path)
    dj = _persona(tmp_path / "chat_dj", "dj", DJ_CARDS)
    _printed(monkeypatch)
    _chat(state, dj, monkeypatch)
    h_code("/code", state.as_context_dict())
    from xlii.plugin import load_subscriptions

    assert load_subscriptions(desk.xli_dir) == []
    assert load_subscriptions(tmp_path / "chat_dj" / ".xlii") == []
    assert list(getattr(state.agent.session, "extra_subscriptions", None) or []) == []


def test_a_non_seat_persona_holds_high_risk_cards_in_one_line(
        tmp_path, monkeypatch, cards, cfg_env):
    """source: invariant held high-risk loadout cards are named in one line

    A persona that is not a roster seat keeps the applier: the safe card is
    subscribed on its project, the high-risk ones are held and named once."""
    save_roster(validate({"v": 1, "seats": {}}))
    state, _desk = _desk_state(tmp_path)
    muse = _persona(tmp_path / "chat_muse", "muse", DJ_CARDS)
    lines = _printed(monkeypatch)

    _chat(state, muse, monkeypatch)

    risk = [ln for ln in lines if "high-risk" in ln]
    assert len(risk) == 1
    assert "2 high-risk cards held" in risk[0] and "/admin unlock" in risk[0]
    assert "nz_mpv" in risk[0] and "nz_ffmpeg" in risk[0]
    from xlii.plugin import load_subscriptions

    assert load_subscriptions(tmp_path / "chat_muse" / ".xlii") == ["nz_tags"]


def test_xlii_chat_seat_gets_its_cards_from_the_applier_without_a_write(
        tmp_path, monkeypatch, cards, cfg_env):
    """source: invariant a seat's loadout cards ride the session, never a plugins.txt

    `xlii chat dj` (no /chat room re-point) runs only the applier: it hands
    the cards to the session instead of subscribing the island."""
    save_roster(validate({"v": 1, "seats": {"dj": {"cap": "worker", "hire": "read", "brain": "pool"}}}))
    lines = _printed(monkeypatch)
    session = SimpleNamespace()
    state = SimpleNamespace(elevated=False, save=lambda: None, agent=SimpleNamespace(session=session))
    xli = tmp_path / "island" / ".xlii"
    xli.mkdir(parents=True)
    dj = SimpleNamespace(name="dj", loadout=lambda: {"plugins": DJ_CARDS})

    sessions._apply_persona_loadout(state, dj, SimpleNamespace(xli_dir=xli))

    assert session.extra_subscriptions == DJ_CARDS
    assert not (xli / "plugins.txt").exists()
    assert lines == []


def test_a_role_named_like_a_seat_still_equips_in_code(tmp_path, monkeypatch, cards, cfg_env):
    """source: invariant a role descriptor equipped in code is never a seat

    `/role <name>` in code subscribes the role's safe cards on the desk
    (and /role off removes them) — the seat skip is for seats only."""
    from xlii.role import Role

    save_roster(validate({"v": 1, "seats": {"dj": {"cap": "worker", "hire": "read", "brain": "pool"}}}))
    _printed(monkeypatch)
    path = tmp_path / "dj.md"
    path.write_text("---\nplugins: [nz_tags, nz_mpv]\n---\nA role.\n")
    xli = tmp_path / "desk" / ".xlii"
    xli.mkdir(parents=True)
    state = SimpleNamespace(elevated=False, save=lambda: None)

    sessions._apply_persona_loadout(state, Role(name="dj", path=path), SimpleNamespace(xli_dir=xli))

    from xlii.plugin import load_subscriptions

    assert load_subscriptions(xli) == ["nz_tags"]
