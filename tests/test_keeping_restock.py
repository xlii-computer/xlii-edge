"""Tests for keeping seat restock (#58) — show first, keep owner choices,
role baseline detection, additive cards, --replace, and once-per-start notice."""

from __future__ import annotations

from argparse import Namespace

import pytest


class _CaptureConsole:
    """Non-interactive capturing console (can_prompt -> False)."""

    def __init__(self) -> None:
        self.lines: list[str] = []
        self.xlii_foreground = False

    def print(self, *args, **_kwargs) -> None:
        self.lines.append(" ".join(str(a) for a in args))

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


class _InteractiveConsole:
    """Foreground console backed by scripted request_input replies."""

    def __init__(self, answers: list[str | None]) -> None:
        self.lines: list[str] = []
        self._answers = list(answers)
        self.prompts: list[str] = []

    def print(self, *args, **_kwargs) -> None:
        self.lines.append(" ".join(str(a) for a in args))

    def request_input(self, prompt: str, *, secret: bool = False) -> str | None:
        self.prompts.append(prompt)
        return self._answers.pop(0) if self._answers else None

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


@pytest.fixture
def house(tmp_path, monkeypatch):
    """Isolated scratch house: config dir, personas dir, plugins dir."""
    import xlii.config as C
    from xlii.seat_restock import reset_startup_notice_state

    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(C, "GLOBAL_CONFIG_DIR", cfg_dir)
    monkeypatch.setattr(C, "GLOBAL_CONFIG_FILE", cfg_dir / "config.json")
    monkeypatch.setattr("xlii.persona.PERSONAS_DIR", cfg_dir / "personas")
    monkeypatch.setattr("xlii.plugin.PLUGINS_DIR", cfg_dir / "plugins")
    reset_startup_notice_state()
    yield cfg_dir
    reset_startup_notice_state()


def test_show_first_prints_all_five_fields_and_changes_nothing(house):
    """source: spec #58 req 1 — show first field by field (role, cards, brain, lane, voice) and change nothing until owner says so"""
    from xlii.repl_cmds.roster import _seat_handler
    from xlii.roster import load_roster, save_roster
    from xlii.seat_restock import role_digest
    from xlii.stock_seats import install_stock_seat

    assert install_stock_seat("iris")[0]
    pfile = house / "personas" / "iris.md"
    pfile.write_text("---\nid: iris\nplugins: [gimp, custom-tool]\n---\nMy custom Iris voice.\n", encoding="utf-8")
    (house / "plugins" / "pillow.md").unlink()
    r = load_roster()
    old_role = "You are Iris, an older stock role."
    r.seats["iris"].role = old_role
    r.seats["iris"].stock_role_sha = role_digest(old_role)
    r.seats["iris"].brain = "gig:claude"
    r.seats["iris"].lane = True
    r.seats["iris"].lane_cap_usd = 5.0
    r.seats["iris"].overlay = "warm"
    save_roster(r)

    roster_before = (house / "roster.json").read_text(encoding="utf-8")
    persona_before = pfile.read_text(encoding="utf-8")

    con = _CaptureConsole()
    assert _seat_handler("/seat restock iris", {"console": con}) is True

    # All five named fields shown in plain words.
    out = con.text
    for field in ("role:", "cards:", "brain:", "lane:", "voice:"):
        assert field in out, out
    assert "gig:claude" in out
    assert "open" in out and "never turned off" in out
    assert "warm" in out and "persona voice edited" in out
    assert "pillow" in out and "custom-tool" in out
    assert "no changes made" in out

    # Disk is completely untouched.
    assert (house / "roster.json").read_text(encoding="utf-8") == roster_before
    assert pfile.read_text(encoding="utf-8") == persona_before
    assert not (house / "plugins" / "pillow.md").exists()


def test_keeping_restock_preserves_brain_lane_voice_and_owner_cards(house):
    """source: spec #58 req 2 & 4 — keep brain, phone lane, voice, extra cards; add missing stock cards and never turn a lane off"""
    from xlii.persona import Persona
    from xlii.repl_cmds.roster import _seat_handler
    from xlii.roster import load_roster, save_roster
    from xlii.seat_restock import role_digest
    from xlii.seat_room import parse_loadout_plugins
    from xlii.stock_seats import STOCK_SEATS, install_stock_seat, stock_loadout

    assert install_stock_seat("iris")[0]
    pfile = house / "personas" / "iris.md"
    pfile.write_text(
        "---\nid: iris\nplugins:\n  - gimp\n  - my-custom-card\nmodel: grok-4\n---\nMy warm personal Iris voice.\n",
        encoding="utf-8",
    )
    (house / "plugins" / "pillow.md").unlink()
    edited_card = house / "plugins" / "gimp.md"
    edited_card.write_text("---\nid: gimp\n---\nowner edited gimp card\n", encoding="utf-8")

    r = load_roster()
    old_stock = "You are Iris, v1 stock role."
    r.seats["iris"].role = old_stock
    r.seats["iris"].stock_role_sha = role_digest(old_stock)
    r.seats["iris"].brain = "gig:gemini"
    r.seats["iris"].lane = True
    r.seats["iris"].lane_cap_usd = 12.5
    r.seats["iris"].overlay = "dry"
    r.seats["iris"].desk = "/tmp/studio"
    save_roster(r)

    con = _CaptureConsole()
    assert _seat_handler("/seat restock iris --apply", {"console": con}) is True
    assert "[green]restocked[/green] iris" in con.text

    seat = load_roster().seats["iris"]
    # Owner settings preserved.
    assert seat.brain == "gig:gemini"
    assert seat.lane is True
    assert seat.lane_cap_usd == 12.5
    assert seat.overlay == "dry"
    assert seat.desk == "/tmp/studio"
    # Older stock role upgraded cleanly to current stock + updated baseline.
    assert seat.role == STOCK_SEATS["iris"].role
    assert seat.stock_role_sha == role_digest(STOCK_SEATS["iris"].role)
    # Persona voice body and extra frontmatter key preserved.
    raw_persona = pfile.read_text(encoding="utf-8")
    assert "My warm personal Iris voice." in raw_persona
    assert "model: grok-4" in raw_persona
    # Missing stock cards added; owner card kept; missing card file installed; edited card kept.
    cards = parse_loadout_plugins(Persona("iris").loadout())
    assert "my-custom-card" in cards
    for stock_card in stock_loadout(STOCK_SEATS["iris"]):
        assert stock_card in cards
    assert (house / "plugins" / "pillow.md").exists()
    assert edited_card.read_text(encoding="utf-8") == "---\nid: gimp\n---\nowner edited gimp card\n"


def test_edited_role_refuses_silent_overwrite_and_supports_keep_stock_both(house):
    """source: spec #58 req 3 — owner-edited role shows both and supports keep, stock, or both (new stock paragraphs beside mine)"""
    from xlii.repl_cmds.roster import _seat_handler
    from xlii.roster import load_roster, save_roster
    from xlii.seat_restock import role_digest
    from xlii.stock_seats import STOCK_SEATS, install_stock_seat

    assert install_stock_seat("iris")[0]
    stock_role = STOCK_SEATS["iris"].role
    # Owner started from an earlier Iris role (up to HANDS.) and added their own rule.
    kept_prefix = stock_role.split("FILM.")[0].strip()
    owner_custom = kept_prefix + "\n\nAlways favor warm analog film grain."

    r = load_roster()
    r.seats["iris"].role = owner_custom
    # stock_role_sha still holds the original stock digest -> proves owner edited role!
    save_roster(r)

    # 1. --apply without --role must refuse to guess and show both roles.
    con = _CaptureConsole()
    _seat_handler("/seat restock iris --apply", {"console": con})
    assert "edited by you" in con.text
    assert "yours:" in con.text and "stock:" in con.text
    assert "no changes made" in con.text
    assert load_roster().seats["iris"].role == owner_custom

    # 2. --role keep preserves owner's role verbatim.
    con_keep = _CaptureConsole()
    _seat_handler("/seat restock iris --apply --role keep", {"console": con_keep})
    seat_keep = load_roster().seats["iris"]
    assert seat_keep.role == owner_custom
    assert seat_keep.stock_role_seen_sha == role_digest(stock_role)

    # 3. --role both keeps owner's role and appends ONLY stock's new sections (FILM, GOOGLE PICTURES, META PICTURES).
    con_both = _CaptureConsole()
    _seat_handler("/seat restock iris --apply --role both", {"console": con_both})
    merged = load_roster().seats["iris"].role
    assert merged.startswith(owner_custom)
    assert "FILM." in merged and "GOOGLE PICTURES." in merged and "META PICTURES." in merged
    # Earlier sections already present in owner's role are NOT duplicated.
    assert merged.count("ONE SITTING.") == 1
    assert merged.count("HANDS.") == 1

    # 4. --role stock takes current stock role and updates stock_role_sha.
    con_stock = _CaptureConsole()
    _seat_handler("/seat restock iris --apply --role stock", {"console": con_stock})
    seat_stock = load_roster().seats["iris"]
    assert seat_stock.role == stock_role
    assert seat_stock.stock_role_sha == role_digest(stock_role)


def test_legacy_seat_without_stock_role_sha_fails_safe_and_prompts_interactively(house):
    """source: spec #58 req 1 & 3 — seat installed before #58 (no stock_role_sha) fails safe as unverified and lets interactive owner choose"""
    from xlii.repl_cmds.roster import _seat_handler
    from xlii.roster import load_roster, save_roster
    from xlii.stock_seats import STOCK_SEATS, install_stock_seat

    assert install_stock_seat("biff")[0]
    r = load_roster()
    r.seats["biff"].role = "My custom pre-#58 Biff role."
    r.seats["biff"].stock_role_sha = ""
    save_roster(r)

    # Cancel ('n') changes nothing.
    con_no = _InteractiveConsole(["n"])
    _seat_handler("/seat restock biff", {"console": con_no})
    assert "cancelled" in con_no.text
    assert load_roster().seats["biff"].role == "My custom pre-#58 Biff role."

    # Choose 'b' (both) merges stock's paragraphs beside owner's.
    con_both = _InteractiveConsole(["b"])
    _seat_handler("/seat restock biff", {"console": con_both})
    merged = load_roster().seats["biff"].role
    assert merged.startswith("My custom pre-#58 Biff role.")
    assert STOCK_SEATS["biff"].role in merged


def test_replace_flag_keeps_old_full_replace_and_never_closes_open_lane(house):
    """source: spec #58 req 2 & 5 — --replace restores old full-replace behavior while never turning an open phone lane off"""
    from xlii.cmds.roster import cmd_seat_restock
    from xlii.repl_cmds.roster import _seat_handler
    from xlii.roster import load_roster, save_roster
    from xlii.stock_seats import STOCK_SEATS, install_stock_seat

    assert install_stock_seat("dj")[0]
    pfile = house / "personas" / "dj.md"
    pfile.write_text("---\nid: dj\nplugins: [radio, extra-one]\n---\nMy custom DJ persona.\n", encoding="utf-8")
    r = load_roster()
    r.seats["dj"].role = "Custom DJ role."
    r.seats["dj"].brain = "gig:openai"
    r.seats["dj"].overlay = "warm"
    r.seats["dj"].lane = True
    r.seats["dj"].lane_cap_usd = 3.25
    save_roster(r)

    con = _CaptureConsole()
    assert _seat_handler("/seat restock dj --replace", {"console": con}) is True
    assert "full replace" in con.text

    seat = load_roster().seats["dj"]
    assert seat.role == STOCK_SEATS["dj"].role
    assert seat.brain == STOCK_SEATS["dj"].brain
    assert seat.overlay == ""
    assert pfile.read_text(encoding="utf-8") == STOCK_SEATS["dj"].persona_md
    # Absolute invariant: an open phone lane is NEVER turned off.
    assert seat.lane is True
    assert seat.lane_cap_usd == 3.25

    # CLI twin xlii seat restock --replace works too.
    r = load_roster()
    r.seats["dj"].role = "Temporary edit"
    save_roster(r)
    assert cmd_seat_restock(Namespace(name="dj", apply=False, role=None, replace=True)) == 0
    assert load_roster().seats["dj"].role == STOCK_SEATS["dj"].role
    assert load_roster().seats["dj"].lane is True


def test_startup_notice_fires_once_in_one_line_and_never_mutates(house):
    """source: spec #58 req 6 — one-line startup notice naming seats and command, once per start, read-only, silent when current"""
    from xlii.roster import load_roster, save_roster
    from xlii.seat_restock import (
        apply_keeping_restock,
        reset_startup_notice_state,
        role_digest,
        stock_restock_notice,
        take_startup_restock_notice,
    )
    from xlii.stock_seats import install_stock_seat

    # Freshly installed stock seats are current -> completely silent.
    assert install_stock_seat("biff")[0]
    assert install_stock_seat("dj")[0]
    assert stock_restock_notice() == ""

    # Changing ONLY owner choices (brain, lane, overlay, persona voice) stays silent.
    r = load_roster()
    r.seats["biff"].brain = "gig:claude"
    r.seats["biff"].lane = True
    r.seats["biff"].overlay = "warm"
    save_roster(r)
    assert stock_restock_notice() == ""

    # Older stock role on biff + missing stock card on dj -> notice names both in ONE line.
    r = load_roster()
    r.seats["biff"].role = "Older stock biff."
    r.seats["biff"].stock_role_sha = role_digest("Older stock biff.")
    save_roster(r)
    dj_md = house / "personas" / "dj.md"
    dj_md.write_text("---\nid: dj\nplugins: [radio]\n---\nDJ voice.\n", encoding="utf-8")

    roster_before = (house / "roster.json").read_text(encoding="utf-8")
    dj_before = dj_md.read_text(encoding="utf-8")

    first = take_startup_restock_notice("boot")
    assert first != ""
    assert "\n" not in first
    assert "biff" in first and "dj" in first
    assert "/seat restock" in first
    # Second call on the same startup channel is silent (once!).
    assert take_startup_restock_notice("boot") == ""
    # Strictly read-only: zero mutations on disk.
    assert (house / "roster.json").read_text(encoding="utf-8") == roster_before
    assert dj_md.read_text(encoding="utf-8") == dj_before

    # After applying keeping restock to both, notice goes silent again.
    assert apply_keeping_restock("biff")[0]
    assert apply_keeping_restock("dj")[0]
    reset_startup_notice_state()
    assert stock_restock_notice() == ""

    # Choosing --role keep silences notice for this stock version (no endless nag).
    r = load_roster()
    r.seats["biff"].role = "My kept biff role."
    save_roster(r)
    assert "biff" in stock_restock_notice()
    assert apply_keeping_restock("biff", role_choice="keep")[0]
    assert stock_restock_notice() == ""


def test_plugins_all_wildcard_is_preserved_during_restock(house):
    """source: invariant #58 cards — a persona with plugins: [all] stays wildcard without losing it"""
    from xlii.seat_restock import apply_keeping_restock, diff_stock_seat
    from xlii.stock_seats import install_stock_seat

    assert install_stock_seat("biff")[0]
    pfile = house / "personas" / "biff.md"
    pfile.write_text("---\nid: biff\nplugins: [all]\n---\nMy Biff.\n", encoding="utf-8")
    diff = diff_stock_seat("biff")
    assert diff is not None and diff.cards_all_wildcard is True and diff.cards_to_add == ()
    ok, _note = apply_keeping_restock("biff")
    assert ok
    assert "plugins: [all]" in pfile.read_text(encoding="utf-8")


def test_cli_seat_restock_shows_first_and_applies_on_flag(house, capsys):
    """source: spec #58 req 1 & 2 — CLI xlii seat restock previews without changing and applies on --apply while keeping choices"""
    from xlii.cmds.roster import cmd_seat_restock
    from xlii.roster import load_roster, save_roster
    from xlii.seat_restock import role_digest
    from xlii.stock_seats import STOCK_SEATS, install_stock_seat

    assert install_stock_seat("biff")[0]
    r = load_roster()
    old = "Older Biff stock role."
    r.seats["biff"].role = old
    r.seats["biff"].stock_role_sha = role_digest(old)
    r.seats["biff"].brain = "gig:claude"
    r.seats["biff"].lane = True
    save_roster(r)

    # Preview only (non-tty capture in pytest): returns 0 and mutates nothing.
    assert cmd_seat_restock(Namespace(name="biff", apply=False, role=None, replace=False)) == 0
    out = capsys.readouterr().out
    assert "restock preview for biff" in out
    assert "no changes made" in out
    assert load_roster().seats["biff"].role == old

    # Apply: updates older stock role and keeps brain + lane.
    assert cmd_seat_restock(Namespace(name="biff", apply=True, role=None, replace=False)) == 0
    seat = load_roster().seats["biff"]
    assert seat.role == STOCK_SEATS["biff"].role
    assert seat.brain == "gig:claude"
    assert seat.lane is True



def test_anything_but_yes_at_the_plain_question_leaves_the_house_as_it_was(house):
    """source: spec speak-easy #58 item 1 ("changes nothing until the owner says so"): where the role needs no choice the question is a plain yes or no, and an answer that is not yes changes no file"""
    from xlii.repl_cmds.roster import _seat_handler
    from xlii.roster import load_roster, save_roster
    from xlii.seat_restock import role_digest
    from xlii.stock_seats import STOCK_SEATS, install_stock_seat

    assert install_stock_seat("biff")[0]
    r = load_roster()
    old = "Older Biff stock role."
    r.seats["biff"].role = old
    r.seats["biff"].stock_role_sha = role_digest(old)      # an older stock role, never edited
    r.seats["biff"].lane = True
    save_roster(r)
    pfile = house / "personas" / "biff.md"
    pfile.write_text("---\nid: biff\nplugins: [my-own]\n---\nMy Biff.\n", encoding="utf-8")

    def files() -> dict[str, bytes]:
        return {str(p.relative_to(house)): p.read_bytes() for p in sorted(house.rglob("*")) if p.is_file()}

    before = files()
    for answer in ("n", "no", "", None, "maybe", "k", "stock", " "):
        con = _InteractiveConsole([answer])
        assert _seat_handler("/seat restock biff", {"console": con}) is True
        assert con.prompts == ["Apply restock to biff? [y/N]"], answer
        assert "restock preview for biff" in con.text and "cancelled" in con.text, answer
        assert files() == before, answer

    # the owner's yes is what applies it
    con = _InteractiveConsole(["y"])
    assert _seat_handler("/seat restock biff", {"console": con}) is True
    seat = load_roster().seats["biff"]
    assert seat.role == STOCK_SEATS["biff"].role and seat.lane is True
    assert "my-own" in pfile.read_text(encoding="utf-8")


def test_cli_apply_that_was_refused_does_not_exit_zero(house, capsys):
    """source: invariant a command that was asked to apply and applied nothing does not report success: `xlii seat restock <name> --apply` on a role that needs the owner's choice, with no --role and nobody to ask (speak-easy #58)"""
    from xlii.cmds.roster import cmd_seat_restock
    from xlii.roster import load_roster, save_roster
    from xlii.stock_seats import STOCK_SEATS, install_stock_seat

    assert install_stock_seat("biff")[0]
    r = load_roster()
    r.seats["biff"].role = "A role from before the fingerprint."
    r.seats["biff"].stock_role_sha = ""
    save_roster(r)
    before = (house / "roster.json").read_bytes()

    assert cmd_seat_restock(Namespace(name="biff", apply=True, role=None, replace=False)) == 1
    out = capsys.readouterr().out
    assert "no changes made" in out and "--role" in out
    assert (house / "roster.json").read_bytes() == before

    # the preview alone is still a success, and so is an apply that names the role
    assert cmd_seat_restock(Namespace(name="biff", apply=False, role=None, replace=False)) == 0
    assert (house / "roster.json").read_bytes() == before
    assert cmd_seat_restock(Namespace(name="biff", apply=True, role="stock", replace=False)) == 0
    assert load_roster().seats["biff"].role == STOCK_SEATS["biff"].role
    capsys.readouterr()
    # nothing left to bring: --apply with no role is a success again
    assert cmd_seat_restock(Namespace(name="biff", apply=True, role=None, replace=False)) == 0


def test_a_restock_turns_no_switch_on_by_any_door(house, capsys):
    """source: owner 2026-12-15 "restock should have switches should not turn switches on" (speak-easy #58)"""
    from xlii.cmds.roster import cmd_seat_restock
    from xlii.repl_cmds.roster import _seat_handler
    from xlii.roster import load_roster, save_roster
    from xlii.seat_restock import _STOCK_CAP_FLAGS, apply_keeping_restock, diff_stock_seat, format_restock_diff
    from xlii.stock_seats import CORE_SEATS, STOCK_SEATS, install_stock_seat

    def switches(name: str) -> dict[str, bool]:
        seat = load_roster().seats[name]
        return {flag: bool(getattr(seat, flag)) for flag in _STOCK_CAP_FLAGS}

    def age_role(name: str) -> None:
        """Give the restock something to do: an older role on the seat's row."""
        r = load_roster()
        r.seats[name].role = "An older role."
        save_roster(r)

    # biff ships with cards and an agent desk (live ships off per #58); the owner turned both off
    assert install_stock_seat("biff")[0]
    assert STOCK_SEATS["biff"].live is False and STOCK_SEATS["biff"].plugins and STOCK_SEATS["biff"].agent_desk
    r = load_roster()
    r.seats["biff"].plugins = False
    r.seats["biff"].agent_desk = False
    save_roster(r)
    age_role("biff")
    off = switches("biff")
    assert off["live"] is False and off["plugins"] is False and off["agent_desk"] is False

    # the preview names them and says they stay off; it does not offer to add them
    diff = diff_stock_seat("biff")
    assert diff.switches_off == ("plugins", "agent_desk")
    shown = format_restock_diff(diff)
    assert "switches: plugins, agent_desk off here, on in stock (yours — kept off" in shown
    assert "/seat edit biff --plugins on" in shown and "flags: add" not in shown

    # every answer at the role question
    for choice in ("keep", "stock", "both"):
        age_role("biff")
        done, note = apply_keeping_restock("biff", role_choice=choice)
        assert done and "flags added" not in note and "plugins, agent_desk off" in note
        assert switches("biff") == off, choice
    # the two doors with the word that applies
    age_role("biff")
    con = _CaptureConsole()
    assert _seat_handler("/seat restock biff --apply --role stock", {"console": con}) is True
    assert "restocked" in con.text and switches("biff") == off
    age_role("biff")
    assert cmd_seat_restock(Namespace(name="biff", apply=True, role="stock", replace=False)) == 0
    assert load_roster().seats["biff"].role == STOCK_SEATS["biff"].role and switches("biff") == off

    # the full replace takes stock's role and still turns nothing on, and says what it left off
    age_role("biff")
    con = _CaptureConsole()
    assert _seat_handler("/seat restock biff --replace", {"console": con}) is True
    assert "plugins, agent_desk left off" in con.text and "/seat edit biff --plugins on" in con.text
    assert load_roster().seats["biff"].role == STOCK_SEATS["biff"].role and switches("biff") == off
    age_role("biff")
    assert cmd_seat_restock(Namespace(name="biff", apply=False, role=None, replace=True)) == 0
    assert switches("biff") == off
    done, note = install_stock_seat("biff", refresh=True)                # its older name: seat add --stock --refresh
    assert done and "plugins, agent_desk left off" in note and switches("biff") == off
    capsys.readouterr()

    # with the switches only differing there is nothing to restock, and the start-up line stays quiet
    from xlii.seat_restock import seats_with_stock_updates

    assert diff_stock_seat("biff").has_stock_updates is False
    assert "biff" not in seats_with_stock_updates()

    # the owner's own switch still turns live on, and a keeping restock leaves it on and offers nothing for live
    assert _seat_handler("/seat edit biff --live on", {"console": _CaptureConsole()}) is True
    age_role("biff")
    diff_live = diff_stock_seat("biff")
    assert "live" not in diff_live.switches_off
    assert "live" not in format_restock_diff(diff_live)
    assert apply_keeping_restock("biff", role_choice="stock")[0]
    assert switches("biff") == {**off, "live": True}

    # every switch stock ships on, on every stock seat: turned off, it stays off through both restocks
    shipped_on = 0
    for name, spec in {**CORE_SEATS, **STOCK_SEATS}.items():
        install_stock_seat(name)
        r = load_roster()
        for flag in _STOCK_CAP_FLAGS:
            shipped_on += bool(getattr(spec, flag))
            setattr(r.seats[name], flag, False)
        save_roster(r)
        age_role(name)
        assert apply_keeping_restock(name, role_choice="stock")[0]
        assert not any(switches(name).values()), name
        age_role(name)
        assert install_stock_seat(name, refresh=True)[0]
        assert not any(switches(name).values()), name
        assert load_roster().seats[name].role == spec.role
    assert shipped_on > 20                                          # the loop had switches to turn off


def test_seat_views_and_onboarding_say_live_is_off_and_how_to_turn_it_on(house):
    """source: owner 2026-12-15 "b for the live switch only" (speak-easy #58: seat display and onboarding state live is off and show `/seat edit <name> --live on`)"""
    from types import SimpleNamespace

    from xlii import onboard_interview as OI
    from xlii import roster_form as RF
    from xlii.roster import Roster, format_seat_show, load_roster, save_roster
    from xlii.stock_seats import install_stock_seat

    assert install_stock_seat("biff")[0]
    seat = load_roster().seats["biff"]
    assert seat.live is False

    # format_seat_show (/seat show, xlii seat show, roster://<name>)
    shown_off = format_seat_show(seat)
    assert "  live: off (/seat edit biff --live on)" in shown_off

    # face roster:// card
    html_off = RF.render_html(RF.Wall(cards=(RF.SeatCard(name="biff", persona="biff", hands=("cards", "desk")),)))
    assert 'data-seed="/seat edit biff --live on"' in html_off
    html_on = RF.render_html(RF.Wall(cards=(RF.SeatCard(name="biff", persona="biff", hands=("cards", "live", "desk")),)))
    assert 'data-seed="/seat edit biff --live off"' in html_on

    # when the owner turns live on, format_seat_show reflects it without the off hint
    seat.live = True
    shown_on = format_seat_show(seat)
    assert "  live: on\n" in shown_on and "--live on" not in shown_on

    # onboarding installing biff tells the user live is off and how to turn it on
    save_roster(Roster(seats={}))
    said: list[str] = []

    class FakeCtx:
        look = OI.Look(keys={"alpha-vantage.ALPHA_VANTAGE_KEY"}, xai_keys=True)
        done: list[str] = []

        def say(self, *lines: str) -> None:
            said.extend(lines)

        def ask(self, q) -> list[str]:
            return ["biff"]

        def cfg_load(self):
            return SimpleNamespace(system_brain="")

    OI.step_agents(FakeCtx())
    assert any("biff" in line and "live is off (/seat edit biff --live on" in line for line in said)
    assert load_roster().seats["biff"].live is False
