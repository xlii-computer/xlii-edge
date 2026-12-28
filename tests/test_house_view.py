"""The house view: the router's capability lookup searches the whole house
(2026-10-18) — and /seat restock installs the seat's missing stock cards.

Live on the owner's desk: "/seat restock biff", then to Mojo "i'd like to make
a short video. some of the agents in our roster do that. and we have a task
for it now". Mojo called plugin_search once, saw only the home desk's own
subscriptions (slopcannon, paid) and said no other video maker was on the box.
grok-video was on Iris's loadout, cutlist on dj's, the stock film task one line
away; and six stock cards (sqlite3 on Biff's loadout among them) were in no
list because restock never installed a seat's cards."""

from __future__ import annotations

import pytest

from tests.helpers import FakeConsole, make_agent, make_tool_ctx, script_iterations
from xlii.plugin import NO_PLUGIN_MATCH_MARKER, stock_markdown


@pytest.fixture
def house(tmp_path, monkeypatch):
    cfg = tmp_path / "config"
    (cfg / "plugins").mkdir(parents=True)
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr("xlii.persona.PERSONAS_DIR", cfg / "personas")
    monkeypatch.setattr("xlii.plugin.PLUGINS_DIR", cfg / "plugins")
    return cfg


def _seat(house, name, cards):
    from xlii.roster import Roster, Seat, load_roster, save_roster

    pdir = house / "personas"
    pdir.mkdir(exist_ok=True)
    (pdir / f"{name}.md").write_text(
        f"---\nid: {name}\nplugins: [{', '.join(cards)}]\n---\n{name}.\n", encoding="utf-8")
    try:
        roster = load_roster()
    except Exception:  # noqa: BLE001
        roster = Roster(seats={})
    roster.seats[name] = Seat(name=name, persona=name, role=f"You are {name}.", plugins=True)
    save_roster(roster)


def _install(house, *ids):
    for pid in ids:
        (house / "plugins" / f"{pid}.md").write_text(stock_markdown(pid), encoding="utf-8")


def _video_house(house):
    _seat(house, "iris", ["gimp", "grok-video"])
    _seat(house, "dj", ["mpv", "cutlist"])
    _install(house, "slopcannon", "gimp", "grok-video", "mpv", "cutlist")


def _search(tmp_path, intent, *, subs, house_view=True, seat_name=""):
    from xlii.tool_handlers.plugins import t_plugin_search

    ctx = make_tool_ctx(tmp_path / "desk", subscribed_plugins=subs)
    ctx.house_view = house_view
    ctx.seat_name = seat_name
    return t_plugin_search(ctx, {"intent": intent}).content


def test_router_video_search_finds_iris_card_and_the_film_task(house, tmp_path):
    """source: live owner's desk 2026-10-18, Mojo answered "video" from its own subscriptions only
    The home desk subscribes only slopcannon; the router's search still names
    grok-video as Iris's, to be routed, and the stock film task with its run
    line — and claims nothing is free."""
    _video_house(house)
    out = _search(tmp_path, "make a short video", subs=["slopcannon"])
    assert "[slopcannon]" in out                                  # its own card, as today
    # a paid card is the owner's line, never routed (2026-10-18, below)
    assert "[grok-video] held by iris — a paid render, the owner's: their `/play grok-video start …` line" in out
    assert "external-write · always-confirm" in out               # the card's effect/trust rides along
    assert "film (stock" in out
    assert "/tasks --durable film name=… brief=… (track=… or length=… or script=… or footage=…)" in out
    assert "a real value in place of every …" in out and "A placeholder is refused" in out
    assert "free" not in out.lower()


def test_seat_own_search_is_its_own_cards(house, tmp_path):
    """source: owner 2026-10-18 "a seat sees its own cards. Only the router gets the house view."
    Iris's own search lists her cards and nothing another seat holds."""
    _video_house(house)
    out = _search(tmp_path, "make a short video", subs=["gimp", "grok-video"],
                  house_view=False, seat_name="iris")
    assert out.startswith("Top matches")
    assert "[grok-video]" in out
    assert "held by" not in out and "/tasks" not in out and "cutlist" not in out
    nothing = _search(tmp_path, "weather in tokyo", subs=["gimp"], house_view=False, seat_name="iris")
    assert nothing.startswith(NO_PLUGIN_MATCH_MARKER) and "house" not in nothing


def test_loadout_card_not_installed_is_never_listed_available(house, tmp_path):
    """source: invariant a card on a loadout with no copy installed is named not installed, never available"""
    _seat(house, "iris", ["grok-video"])
    _install(house, "slopcannon")
    out = _search(tmp_path, "render a video scene", subs=["slopcannon"])
    assert "[grok-video] on iris's loadout, not installed — `xlii plugin --install-stock`" in out
    assert "held by iris" not in out


def test_empty_router_search_says_it_searched_the_house(house, tmp_path):
    """source: invariant a router's "nothing" is a claim about the whole house"""
    _video_house(house)
    out = _search(tmp_path, "zzqx flurble", subs=["slopcannon"])
    assert out.startswith(f"{NO_PLUGIN_MATCH_MARKER} for intent='zzqx flurble'")
    assert "Searched the whole house: your 1 subscribed card(s), 4 card(s) on 2 roster seat(s)' loadouts" in out
    assert "stock and desk task(s). Nothing fits." in out


def test_a_mojo_turn_is_the_one_holding_assign_seat(house, tmp_path):
    """source: invariant only the turn handed assign_seat gets the house view
    Mojo's talk with a roster searches the house; the code desk (no assign_seat)
    searches its own subscriptions."""
    from xlii.door_tools import register

    register()
    _video_house(house)

    def turn(conversational, subs=("slopcannon",)):
        agent = make_agent(tmp_path / "desk", console=FakeConsole())
        agent.session.conversational = conversational
        agent.session.hire = "read"
        agent._turn_subscriptions = lambda: list(subs)
        script_iterations(agent, (None, [("plugin_search", {"intent": "make a short video"})]),
                          ("done", None))
        agent.run_turn("make a short video")
        return "\n".join(str(m.get("content") or "") for m in agent.history if m.get("role") == "tool")

    assert "held by iris" in turn(True)
    assert "held by iris" not in turn(False)
    # a home desk with nothing subscribed still searches the house: the router
    # keeps plugin_search (plugin_get, for its own cards, goes as before)
    assert "held by iris" in turn(True, subs=())


def test_mojo_brief_names_each_seats_cards(house):
    """source: shape"""
    from xlii.turn_prompt import house_assigner_addendum

    _video_house(house)
    text = house_assigner_addendum()
    line = next(x for x in text.splitlines() if x.startswith("[HOUSE LEDGER] seats' cards:"))
    assert "dj: cutlist, mpv" in line and "iris: gimp, grok-video" in line


def test_restock_installs_missing_loadout_cards_and_keeps_edited_ones(house):
    """source: live owner's desk 2026-10-18, /seat restock biff left sqlite3 uninstalled
    Restock writes the stock cards on the seat's loadout that have no copy,
    never over one the owner has, and names what it wrote."""
    from xlii.repl_cmds.roster import _seat_handler
    from xlii.stock_seats import STOCK_SEATS, install_stock_seat, stock_loadout

    assert install_stock_seat("biff")[0]
    plugins = house / "plugins"
    loadout = stock_loadout(STOCK_SEATS["biff"])
    assert "sqlite3" in loadout and all((plugins / f"{p}.md").exists() for p in loadout)
    (plugins / "sqlite3.md").unlink()
    edited = plugins / "yahoo-finance.md"
    edited.write_bytes(b"---\nid: yahoo-finance\n---\nmine, edited\n")
    before = edited.read_bytes()
    console = FakeConsole()
    # Show-first (#58): bare /seat restock previews without changing anything.
    _seat_handler("/seat restock biff", {"console": console})
    assert "sqlite3" in console.text and not (plugins / "sqlite3.md").exists()
    console = FakeConsole()
    _seat_handler("/seat restock biff --apply", {"console": console})
    said = console.text
    assert "installed 1 card: sqlite3" in said
    assert (plugins / "sqlite3.md").read_text(encoding="utf-8") == stock_markdown("sqlite3")
    assert edited.read_bytes() == before
    done, note = install_stock_seat("biff", refresh=True)
    assert done and "installed" not in note                       # nothing missing: nothing said


def test_a_short_video_lists_the_film_task_first_as_the_owners_door(house, tmp_path):
    """source: live owner's desk 2026-10-18, Mojo routed a four-scene film to Iris as a background ticket
    For a video intent the film task leads the answer — ahead of the router's
    own cards and the seats' — named the owner's door for paid renders, and
    grok-video (a paid card) is the owner's /play line, never one to route."""
    _video_house(house)
    out = _search(tmp_path, "make a short video", subs=["slopcannon"])
    lines = out.splitlines()
    assert lines[0].startswith("Tasks — the owner's door for paid renders")
    # a seat spends only under a grant the owner approves (owner 2026-10-18, spend grants)
    assert "spends only under a spend grant the owner approves" in lines[0]
    assert lines[1].startswith("- film (stock") and "the owner's door for paid renders (grok-video start, gemini-video start)" in lines[1]
    assert out.index("- film (stock") < min(out.index("[slopcannon]"), out.index("[grok-video]"))
    assert "[grok-video] held by iris — route with assign_seat" not in out
    assert "assign_seat it only with a spend grant the owner approves (spend_cap_usd=… spend_on=[grok-video:start])" in out
    # a free card on a seat is still routed to it
    assert "[cutlist] held by dj — route with assign_seat" in _search(tmp_path, "cut list of an audio track",
                                                                       subs=["slopcannon"])


def test_the_x_reply_is_the_owners_line_and_no_spend_grant_is_offered(house, tmp_path):
    """source: live 2026-11-17 20:16 desk face — Mojo asked a spend grant for x reply, it was refused, then it handed the owner to=<a handle>"""
    _seat(house, "courier", ["x"])
    _install(house, "x")
    out = _search(tmp_path, "reply to a mention on my X account", subs=[])
    line = next(ln for ln in out.splitlines() if "[x] held by courier" in ln)
    assert "the owner's line every time" in line and "`/play x reply …`" in line
    assert "spend_cap_usd" not in line and "no spend grant" in line
