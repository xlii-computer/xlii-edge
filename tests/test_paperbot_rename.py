"""Offline tests for the news -> paperbot clean cut, keeping-restock migration,
and paperbot's read-only pool tool (speak-easy #53)."""

from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from xlii import pool_sources, radio_news as rn
from xlii.instrument_scripts import paperbot as pb_verbs
from xlii.plugin import Plugin, lint_plugins


class _CaptureConsole:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.xlii_foreground = False

    def print(self, *args, **_kwargs) -> None:
        self.lines.append(" ".join(str(a) for a in args))

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


@pytest.fixture
def house(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    import xlii.config as C
    from xlii.seat_restock import reset_startup_notice_state

    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XLII_POWER_FILE", str(tmp_path / "power"))
    monkeypatch.delenv("XLII_HOUSE_METER", raising=False)
    monkeypatch.setattr(C, "GLOBAL_CONFIG_DIR", cfg_dir)
    monkeypatch.setattr(C, "GLOBAL_CONFIG_FILE", cfg_dir / "config.json")
    monkeypatch.setattr("xlii.persona.PERSONAS_DIR", cfg_dir / "personas")
    monkeypatch.setattr("xlii.plugin.PLUGINS_DIR", cfg_dir / "plugins")
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    reset_startup_notice_state()
    yield cfg_dir
    reset_startup_notice_state()


def _seed_installed_news(house: Path, *, role: str, stock_role_sha: str = "", plugins_on: bool = True) -> dict[str, Path]:
    """Install a pre-rename `news` seat with full owner choices & linked assets."""
    from xlii.config import GlobalConfig
    from xlii.project_paths import agent_home
    from xlii.roster import Roster, Seat, save_roster
    from xlii.watch_engine import save_radar
    from xlii.watch_triggers import save_triggers

    personas_dir = house / "personas"
    personas_dir.mkdir(parents=True, exist_ok=True)
    pfile = personas_dir / "news.md"
    pfile.write_text(
        "---\nid: news\nplugins: [google-news, my-custom-card]\n---\n"
        "My custom newsroom voice.\n",
        encoding="utf-8",
    )

    save_roster(Roster(seats={
        "news": Seat(
            name="news",
            persona="news",
            role=role,
            brain="gig:claude",
            lane=True,
            lane_cap_usd=4.5,
            overlay="warm",
            plugins=plugins_on,
            agent_desk=True,
            live=False,
            stock_role_sha=stock_role_sha,
        )
    }))

    # Desk contents under ~/.xlii/agents/news/desk/
    old_area = agent_home("news")
    digest_file = old_area / "desk" / "digest.md"
    digest_file.parent.mkdir(parents=True, exist_ok=True)
    digest_file.write_text("# Sample Digest\n", encoding="utf-8")

    # Radar & triggers owned by news (and one owned by biff that must stay biff)
    save_radar([
        {"subject": "AAPL", "kind": "market", "owner": "news", "label": "Apple", "added": 1.0, "seen": 1.0, "expires": None, "pinned": True},
        {"subject": "NVDA", "kind": "market", "owner": "biff", "label": "Nvidia", "added": 1.0, "seen": 1.0, "expires": None, "pinned": True},
    ])
    save_triggers([
        {"id": "t1", "subject": "AAPL", "owner": "news", "kind": "market", "cond": {"type": "move", "pct": 5}},
        {"id": "t2", "subject": "NVDA", "owner": "biff", "kind": "market", "cond": {"type": "move", "pct": 5}},
    ])

    # Hub address ledger row for news + its OMEMO store
    cfg = GlobalConfig.load()
    cfg.xmpp = {
        "domain": "home.example",
        "accounts": {
            "news": {"jid": "news@home.example", "role": "seat", "seat": "news"},
            "dj": {"jid": "dj@home.example", "role": "seat", "seat": "dj"},
        },
    }
    cfg.save()
    omemo_file = house / "omemo-seat-news.json"
    omemo_file.write_text('{"device_id": 42}', encoding="utf-8")

    # Project copy of morning-brief.toml referencing seat = "news"
    proj_dir = house.parent / "sample-proj"
    brief_copy = proj_dir / ".xlii" / "tasks" / "morning-brief.toml"
    brief_copy.parent.mkdir(parents=True, exist_ok=True)
    brief_copy.write_text(
        'name = "morning-brief"\n[[step]]\nid = "brief"\nseat = "news"\nask = "Write brief"\n',
        encoding="utf-8",
    )
    (house / "projects.json").write_text(
        json.dumps({"entries": [{"path": str(proj_dir), "collection_id": "", "name": "sample-proj", "created_at": "2026-12-16"}]}),
        encoding="utf-8",
    )
    return {
        "persona": pfile,
        "digest": digest_file,
        "omemo": omemo_file,
        "brief_copy": brief_copy,
    }


def test_stock_seat_clean_cut_paperbot_present_and_news_removed(house: Path):
    """source: spec speak-easy #53 (clean cut: paperbot replaces news in STOCK_SEATS, ships live=False with paperbot card on loadout, and install_stock_seat('news') points to restock/paperbot)"""
    from xlii.stock_seats import STOCK_SEATS, install_stock_seat, stock_loadout

    assert "paperbot" in STOCK_SEATS
    assert "news" not in STOCK_SEATS
    spec = STOCK_SEATS["paperbot"]
    assert spec.live is False
    assert spec.plugins is True and spec.agent_desk is True
    assert "paperbot" in stock_loadout(spec)
    assert "~/.xlii/agents/paperbot/desk/" in spec.role

    ok, note = install_stock_seat("news")
    assert ok is False
    assert "renamed to 'paperbot'" in note and "/seat restock news" in note

    ok2, _note2 = install_stock_seat("paperbot")
    assert ok2 is True


def test_keeping_restock_migrates_installed_news_to_paperbot_keeping_all_owner_choices(house: Path):
    """source: spec proposals/paperbot-plan.md §1 (keeping restock renames installed news -> paperbot, keeping brain, lane, voice, extra cards, off switches, desk, radar, triggers, hub address/OMEMO, and updating project morning-brief copies)"""
    from xlii.config import GlobalConfig
    from xlii.jid_house import seat_jid
    from xlii.project_paths import agent_home
    from xlii.repl_cmds.roster import _seat_handler
    from xlii.roster import load_roster
    from xlii.seat_restock import role_digest, seats_with_stock_updates, stock_restock_notice
    from xlii.seat_room import parse_loadout_plugins
    from xlii.frontmatter import parse_frontmatter
    from xlii.stock_seats import STOCK_SEATS
    from xlii.watch_engine import load_radar
    from xlii.watch_triggers import load_triggers

    old_stock_role = "You are News, the old stock role."
    assets = _seed_installed_news(house, role=old_stock_role, stock_role_sha=role_digest(old_stock_role), plugins_on=False)

    # Read-only startup notice & preview detect the rename and touch nothing on disk
    assert "news" in seats_with_stock_updates()
    assert "news" in stock_restock_notice()
    con_preview = _CaptureConsole()
    assert _seat_handler("/seat restock news", {"console": con_preview}) is True
    assert "news -> paperbot" in con_preview.text
    assert "no changes made" in con_preview.text
    assert "news" in load_roster().seats and "paperbot" not in load_roster().seats
    assert assets["digest"].exists() and not (agent_home("paperbot") / "desk" / "digest.md").exists()

    # Apply via `/seat restock news --apply`
    con_apply = _CaptureConsole()
    assert _seat_handler("/seat restock news --apply", {"console": con_apply}) is True
    assert "restocked" in con_apply.text and "news -> paperbot" in con_apply.text

    # 1. Roster re-keyed; owner choices kept; switch turned off by owner stays off!
    roster = load_roster()
    assert "news" not in roster.seats and "paperbot" in roster.seats
    seat = roster.seats["paperbot"]
    assert seat.name == "paperbot" and seat.persona == "paperbot"
    assert seat.role == STOCK_SEATS["paperbot"].role
    assert seat.brain == "gig:claude"
    assert seat.lane is True and seat.lane_cap_usd == 4.5
    assert seat.overlay == "warm"
    assert seat.plugins is False  # never turns switches on!
    assert seat.live is False

    # 2. Persona moved, id updated, stock card added, owner card + voice body preserved
    assert not (house / "personas" / "news.md").exists()
    new_persona = house / "personas" / "paperbot.md"
    assert new_persona.exists()
    raw_p = new_persona.read_text(encoding="utf-8")
    meta, body = parse_frontmatter(raw_p)
    assert meta.get("id") == "paperbot"
    cards = parse_loadout_plugins(meta)
    assert "paperbot" in cards and "google-news" in cards and "my-custom-card" in cards
    assert "My custom newsroom voice." in body

    # 3. Desk moved
    assert not assets["digest"].exists()
    assert (agent_home("paperbot") / "desk" / "digest.md").read_text(encoding="utf-8") == "# Sample Digest\n"

    # 4. Radar & triggers owners rewritten (biff untouched)
    radar = {e["subject"]: e["owner"] for e in load_radar()}
    assert radar == {"AAPL": "paperbot", "NVDA": "biff"}
    triggers = {t["id"]: t["owner"] for t in load_triggers()}
    assert triggers == {"t1": "paperbot", "t2": "biff"}

    # 5. Hub address kept with OMEMO store intact, seat rebound to paperbot
    cfg = GlobalConfig.load()
    assert seat_jid(cfg, "paperbot") == "news@home.example"
    assert seat_jid(cfg, "news") == ""
    assert assets["omemo"].read_text(encoding="utf-8") == '{"device_id": 42}'

    # 6. Project morning-brief copy updated
    assert 'seat = "paperbot"' in assets["brief_copy"].read_text(encoding="utf-8")
    assert 'seat = "news"' not in assets["brief_copy"].read_text(encoding="utf-8")

    # No longer pending in startup notice
    assert "news" not in seats_with_stock_updates()
    assert "paperbot" not in seats_with_stock_updates()


def test_keeping_restock_owner_edited_role_updates_only_seat_name_and_desk_path_and_logs_both(house: Path):
    """source: spec proposals/paperbot-plan.md §1 (owner-edited role kept through rename is mechanically updated in exactly two places — seat name News->Paperbot and desk path agents/news/->agents/paperbot/ — touching no other word and logging both)"""
    from xlii.roster import load_roster
    from xlii.seat_restock import apply_keeping_restock

    custom_role = (
        "You are News, my custom digest helper. Check Google News and BBC News, "
        "then write to ~/.xlii/agents/news/desk/notes.md. Keep it punchy."
    )
    _seed_installed_news(house, role=custom_role, stock_role_sha="")

    # Invoking by the new name ('paperbot') also finds and migrates the installed 'news' seat!
    ok_auto, msg_auto = apply_keeping_restock("paperbot", role_choice="auto")
    assert ok_auto is False and "--role keep" in msg_auto

    ok, note = apply_keeping_restock("paperbot", role_choice="keep")
    assert ok is True
    assert "seat name 'News' -> 'Paperbot' [1x]" in note
    assert "desk path 'agents/news/' -> 'agents/paperbot/' [1x]" in note

    seat = load_roster().seats["paperbot"]
    assert seat.role == (
        "You are Paperbot, my custom digest helper. Check Google News and BBC News, "
        "then write to ~/.xlii/agents/paperbot/desk/notes.md. Keep it punchy."
    )


def test_keeping_restock_refuses_rename_collision_when_both_news_and_paperbot_exist(house: Path):
    """source: invariant keeping restock never clobbers an existing paperbot seat when migrating news"""
    from xlii.repl_cmds.roster import _seat_handler
    from xlii.roster import Seat, load_roster, save_roster

    _seed_installed_news(house, role="old news role")
    r = load_roster()
    r.seats["paperbot"] = Seat(name="paperbot", persona="paperbot", role="existing paperbot role")
    save_roster(r)

    con = _CaptureConsole()
    assert _seat_handler("/seat restock news --apply --role stock", {"console": con}) is True
    assert "blocked" in con.text.lower()
    after = load_roster()
    assert after.seats["paperbot"].role == "existing paperbot role"
    assert "news" in after.seats


def test_paperbot_pool_tool_reads_headlines_and_weather_readings_readonly_without_vault_or_private_mail(
    house: Path, monkeypatch: pytest.MonkeyPatch
):
    """source: spec proposals/paperbot-plan.md §1 & dispatch 2026-12-16 13:49 CST (paperbot pool tool is read-only, filters headlines by category/kind/hours, reads enrolled weather readings in F+mph, reports not-yet without opening vault, never reads private mail or watch observations)"""
    from xlii.vault import Vault

    # Card lint & manifest check
    man = Plugin(id="paperbot").manifest()
    pool_act = man.get_action("pool")
    assert pool_act is not None and pool_act.risk == "observe" and pool_act.untrusted_output is True
    assert man.needs_plan(pool_act) is False
    findings = {f.plugin_id: f.problems for f in lint_plugins() if f.origin == "stock"}
    assert findings["paperbot"] == []

    # Plant private watch observation (must NEVER appear)
    obs_dir = house / "watch" / "observations"
    obs_dir.mkdir(parents=True)
    (obs_dir / "2026-12.jsonl").write_text(
        json.dumps({"kind": "post", "channel": "mail", "subject": "mail:gmail", "text": "PRIVATE INBOX SECRET"}) + "\n",
        encoding="utf-8",
    )

    # Vault must never be unlocked by read-only paperbot pool
    monkeypatch.setattr(
        Vault,
        "unlock",
        classmethod(lambda cls, *a, **kw: (_ for _ in ()).throw(AssertionError("vault opened"))),
    )

    def _ns(**kw):
        defaults = {"what": "all", "category": "", "kind": "", "hours": "24", "limit": "25", "desk": ""}
        defaults.update(kw)
        return SimpleNamespace(**defaults)

    # Empty pool: honest not-yet for both headlines and weather
    empty = pb_verbs.v_pool(_ns())
    assert "no public RSS feeds" in empty
    assert "No town set" in empty or "weather" in empty.lower()

    # Seed public headlines (sport + finance) and a fresh weather reading
    sport_url = "https://sports.sample.example/rss.xml"
    fin_url = "https://finance.sample.example/rss.xml"
    rn.add_feed(sport_url, kind="news", category="sport", label="Sports Desk")
    rn.add_feed(fin_url, kind="news", category="finance", label="Market Wire")
    now = time.time()
    pub = time.strftime("%a, %d %b %Y %H:%M:%S GMT", time.gmtime(now - 300))
    xml_by_url = {
        sport_url: (
            f'<?xml version="1.0"?><rss><channel>'
            f'<item><title>Home team wins opener</title><link>https://sports.sample.example/1</link><pubDate>{pub}</pubDate></item>'
            f'<item><title>Bad link story</title><link>javascript:alert(1)</link><pubDate>{pub}</pubDate></item>'
            f'</channel></rss>'
        ),
        fin_url: (
            f'<?xml version="1.0"?><rss><channel>'
            f'<item><title>Bond yields steady</title><link>https://finance.sample.example/1</link><pubDate>{pub}</pubDate></item>'
            f'</channel></rss>'
        ),
    }
    rn.refresh_pool(now=now, fetch=lambda u: (xml_by_url[u], ""))

    pool_sources.register_pool_source("open-meteo")
    readings_path = house / "radio" / "pool_readings.json"
    readings_path.parent.mkdir(parents=True, exist_ok=True)
    readings_path.write_text(
        json.dumps({
            "sources": {
                "open-meteo": {
                    "plugin_id": "open-meteo",
                    "action": "current_weather",
                    "kind": "weather",
                    "category": "weather",
                    "place": "Sampleville",
                    "units": "F",
                    "fetched_at": now - 120.0,
                    "ttl_s": 7200,
                    "now": {"temp": 72, "sky": "Clear", "wind": 6},
                    "summary": "Sampleville: 72°F, Clear, wind 6 mph",
                    "error": "",
                }
            }
        }),
        encoding="utf-8",
    )

    # Full pool view returns both headlines and weather reading, never private mail, drops javascript: link
    full = pb_verbs.v_pool(_ns(what="all"))
    assert "Home team wins opener" in full and "Bond yields steady" in full
    assert "Sampleville: 72°F, Clear, wind 6 mph" in full
    assert "PRIVATE INBOX SECRET" not in full
    assert "javascript:" not in full

    # Category filter (sport only)
    sport_only = pb_verbs.v_pool(_ns(what="headlines", category="sport"))
    assert "Home team wins opener" in sport_only
    assert "Bond yields steady" not in sport_only

    # Kind filter (weather reading only)
    weather_only = pb_verbs.v_pool(_ns(kind="weather"))
    assert "Sampleville: 72°F, Clear, wind 6 mph" in weather_only
    assert "Home team wins opener" not in weather_only

    # Real instrument door: a paperbot seat turn invokes `pool` without owner approval
    from xlii import instrument_run as ir

    desk = house.parent / "pb-desk"
    desk.mkdir()
    rc, out, err = ir.run_instrument_action(
        man, pool_act, {"what": "all"}, desk=str(desk), seat="paperbot", owner_approved=False, timeout=30
    )
    assert rc == 0 and not err
    assert "Home team wins opener" in out and "Sampleville: 72°F, Clear, wind 6 mph" in out
    assert "PRIVATE INBOX SECRET" not in out


def test_keeping_restock_carries_the_owners_config_entries_that_name_the_seat(house: Path):
    """source: spec proposals/paperbot-plan.md §1 "a rename is a restock that keeps everything" (the seat's brain budget, agent:<seat>, and a mode bound to the seat follow the new name; the preview names them first)"""
    from xlii.config import GlobalConfig
    from xlii.seat_restock import apply_keeping_restock, diff_stock_seat, format_restock_diff

    _seed_installed_news(house, role="old news role")
    cfg = GlobalConfig.load()
    cfg.brain_budgets = {"agent:news": {"day": 3}, "agent:dj": {"day": 1}}
    cfg.mode_seats = {"code": "news", "howto": "howie"}
    cfg.save()

    preview = format_restock_diff(diff_stock_seat("news"))
    assert "brain budget agent:news" in preview and "mode code" in preview
    assert GlobalConfig.load().brain_budgets == {"agent:news": {"day": 3}, "agent:dj": {"day": 1}}

    ok, note = apply_keeping_restock("news", role_choice="keep")
    assert ok is True and "brain budget agent:news -> agent:paperbot" in note
    after = GlobalConfig.load()
    assert after.brain_budgets == {"agent:paperbot": {"day": 3}, "agent:dj": {"day": 1}}
    assert after.mode_seats == {"code": "paperbot", "howto": "howie"}


def test_keeping_restock_never_overwrites_a_budget_the_new_name_already_has(house: Path):
    """source: invariant keeping restock never clobbers what the new name already has"""
    from xlii.config import GlobalConfig
    from xlii.seat_restock import apply_keeping_restock

    _seed_installed_news(house, role="old news role")
    cfg = GlobalConfig.load()
    cfg.brain_budgets = {"agent:news": {"day": 3}, "agent:paperbot": {"day": 5}}
    cfg.save()

    ok, note = apply_keeping_restock("news", role_choice="keep")
    assert ok is True and "brain budget agent:news kept" in note
    assert GlobalConfig.load().brain_budgets == {"agent:news": {"day": 3}, "agent:paperbot": {"day": 5}}


def test_keeping_restock_moves_the_seats_tool_guidance_to_the_new_name(house: Path):
    """source: spec proposals/paperbot-plan.md §1 "a rename is a restock that keeps everything" (the owner's tool guidance for the seat, <config>/tool_guidance/<seat>.md, is read by the seat's name and follows it; the preview names it first)"""
    from xlii.seat_restock import apply_keeping_restock, diff_stock_seat, format_restock_diff
    from xlii.tool_guidance import load_guidance, seat_path

    _seed_installed_news(house, role="old news role")
    old = seat_path("news")
    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_text("Cite the feed's own name on every line.\n", encoding="utf-8")

    assert "tool guidance news.md -> paperbot.md" in format_restock_diff(diff_stock_seat("news"))
    assert old.is_file()

    ok, note = apply_keeping_restock("news", role_choice="keep")
    assert ok is True and "tool guidance moved (news.md -> paperbot.md)" in note
    assert not old.exists()
    assert "Cite the feed's own name on every line." in load_guidance(seat="paperbot").text


def test_keeping_restock_never_overwrites_tool_guidance_the_new_name_already_has(house: Path):
    """source: invariant keeping restock never clobbers what the new name already has"""
    from xlii.seat_restock import apply_keeping_restock
    from xlii.tool_guidance import seat_path

    _seed_installed_news(house, role="old news role")
    old, new = seat_path("news"), seat_path("paperbot")
    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_text("old seat's lines\n", encoding="utf-8")
    new.write_text("new seat's lines\n", encoding="utf-8")

    ok, note = apply_keeping_restock("news", role_choice="keep")
    assert ok is True and "tool guidance news.md kept" in note
    assert old.read_text(encoding="utf-8") == "old seat's lines\n"
    assert new.read_text(encoding="utf-8") == "new seat's lines\n"
