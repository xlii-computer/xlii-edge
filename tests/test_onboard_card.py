"""The terminal's onboarding as cards (owner, 2026-11-08: "clear the screen..
show a question.. proper spacing. make it readable. not intimidating.
welcoming. simple. clear. very clear. clear screen next question. repeat.")."""

from __future__ import annotations

import io

import pytest
from rich.console import Console

from xlii import onboard_interview as OI
from xlii.onboard_card import CardRunner, hint_line, option_rows, split_question


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("HOME", str(tmp_path))
    for env in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY", "XAI_API_KEY"):
        monkeypatch.delenv(env, raising=False)
    import xlii.config as C
    from xlii.config import GlobalConfig

    (tmp_path / "cfg").mkdir(exist_ok=True)
    monkeypatch.setattr(C, "GLOBAL_CONFIG_DIR", tmp_path / "cfg")
    monkeypatch.setattr(C, "GLOBAL_CONFIG_FILE", tmp_path / "cfg" / "config.json")
    GlobalConfig.load().save()
    monkeypatch.setattr(OI, "check_key", lambda ctx, home: (True, ""))
    monkeypatch.setattr(OI.shutil, "which", lambda name: None)
    monkeypatch.setattr(OI, "_run_install", lambda argv: (True, ""))
    return GlobalConfig


class _Clears(Console):
    """A Rich console that writes to a buffer and counts its clears."""

    def __init__(self):
        super().__init__(file=io.StringIO(), width=86, force_terminal=False, color_system=None, record=True)
        self.clears = 0

    def clear(self, home: bool = True) -> None:
        self.clears += 1
        self.print("<<clear>>")


def _drive(cfg, answers, seen=None):
    feed = iter(answers)
    console = _Clears()
    runner = CardRunner(console, read=lambda p: next(feed, ""), secret=lambda p: next(feed, ""))
    ctx = OI.run(runner, cfg_load=cfg.load, seen=seen or OI.Look(harnesses=["claude"]))
    cards = [c for c in console.export_text().split("<<clear>>") if c.strip()]
    return ctx, runner, console, cards


def test_every_card_clears_the_screen_and_holds_one_question(cfg):
    """source: owner 2026-11-08 "clear the screen.. show a question.. proper spacing … clear screen next question. repeat." """
    ctx, runner, console, cards = _drive(cfg, ["", "none", "2", "sk-ant-CARD-not-a-key", "1"])
    assert console.clears == runner.cards == len(cards) and len(cards) >= 5
    assert cards[0].count("Welcome to") == 1 and "Enter to go on" in cards[0]
    assert "•" not in cards[0]                                             # the block letters stand as drawn
    brain = next(c for c in cards if "Which brain should be xlii's home?" in c)
    assert "\n   the one Mojo and the house speak with\n" in brain                  # the aside, on its own line
    assert "   1   xAI (Grok)" in brain and f"2 of {len(OI.STEPS)}" in brain and "type a number" in brain
    for card in cards:
        assert card.count("xlii · getting set up") == 1                    # one card per screen
    assert (cfg.load().home or {}).get("provider") == "anthropic"          # "2" picked the second brain


def test_the_last_card_says_what_was_set_and_where_it_changes(cfg):
    """source: owner 2026-11-08 "easier to point to eventual later commands a user uses to change brains or workspaces" """
    _ctx, _runner, _console, cards = _drive(cfg, ["", "none", "2", "sk-ant-CARD-not-a-key", "1"])
    last = cards[-1]
    assert "all set" in last and "Done:" in last and "✓  home brain: anthropic" in last
    for command, _what in OI.CHANGE_LATER:
        assert command in last
    assert "•  /home" not in last                                          # command rows keep their columns


class _Answers(OI.Runner):
    """Answers by question id (anything else: later); records what was said."""

    def __init__(self, by_id):
        self.by_id, self.said, self.asked = dict(by_id), [], []

    def say(self, lines):
        self.said += lines

    def ask(self, q):
        self.asked.append(q)
        return self.by_id.get(q.id, OI.LATER)


_BRAIN = {"subscriptions": ["none"], "home": "anthropic", "key_anthropic": "sk-ant-CARD-not-a-key"}


def test_the_face_card_writes_how_bare_xlii_opens_and_onboarding_completes(cfg):
    """source: owner 2026-11-08 "how does the user want to run xlii? as a terminal only … in tui... or in a tauri face. which is the prefered modern one of course" """
    from xlii.launch import launch_spec, onboard_completed

    r = _Answers({**_BRAIN, "launch_face": "tauri"})
    OI.run(r, cfg_load=cfg.load, seen=OI.Look(desktop=True))
    q = next(q for q in r.asked if q.id == "launch_face")
    assert [v for v, _l in q.options] == ["tauri", "tui", "repl", "serve"]
    assert q.options[0][1] == "The face — a desktop app · recommended · ready"
    ids = [q.id for q in r.asked]
    assert ids.index("launch_face") == ids.index("house_brain") + 1              # right after the brain step
    c = cfg.load()
    assert launch_spec(c)["face"] == "tauri" and onboard_completed(c)            # bare `xlii` opens the face
    assert any("✓  xlii opens: the face" in s for s in r.said)


def test_the_face_without_its_app_opens_in_the_browser_and_full_screen_installs_its_extra(cfg):
    """source: invariant a launch choice never saves a surface that fails to open — the desktop face without xlii-desktop is the browser face until the app is here"""
    from xlii.launch import launch_spec

    r = _Answers({**_BRAIN, "launch_face": "tauri"})
    OI.run(r, cfg_load=cfg.load, seen=OI.Look(desktop=False))
    assert launch_spec(cfg.load())["face"] == "serve"
    assert any("opens the face in your browser for now" in s for s in r.said)
    assert next(q for q in r.asked if q.id == "launch_face").options[0][1].endswith("not installed yet")
    r2 = _Answers({**_BRAIN, "launch_face": "tui", "extras": ["none"]})
    ctx = OI.run(r2, cfg_load=cfg.load, seen=OI.Look(extras={"tui": False}))
    assert launch_spec(cfg.load())["face"] == "tui" and "tui" in ctx.extras   # offered at the extras step
    assert any(q.id == "extras" and "tui" in [v for v, _l in q.options] for q in r2.asked)


def test_a_run_stopped_before_the_brain_is_not_onboarded(cfg):
    """source: invariant onboarding completes with a home brain — a run that stops before one leaves bare `xlii` saying so"""
    from xlii.launch import onboard_completed

    class _StopAtHome(_Answers):
        def ask(self, q):
            if q.id == "home":
                raise OI.Stopped(q.id)
            return super().ask(q)

    OI.run(_StopAtHome({"subscriptions": ["none"]}), cfg_load=cfg.load, seen=OI.Look())
    assert not onboard_completed(cfg.load())


def test_a_number_answers_an_option_on_every_surface():
    """source: owner 2026-11-08 card mock — options are numbered and a number picks one; the word still works"""
    q = OI.Question("home", "Which brain?", (("xai", "xAI"), ("anthropic", "Anthropic"), ("ollama", "local")),
                    later=False)
    assert OI.read_answer(q, "2") == (True, "anthropic") and OI.read_answer(q, "ollama") == (True, "ollama")
    assert OI.read_answer(q, "4") == (False, None) and OI.read_answer(q, "0") == (False, None)
    multi = OI.Question("agents", "Which?", (("gauge", "gauge"), ("sarah", "sarah"), ("none", "none")), multi=True)
    assert OI.read_answer(multi, "1, 2") == (True, ["gauge", "sarah"])
    numeric = OI.Question("n", "Pick", (("2", "two"), ("5", "five")))
    assert OI.read_answer(numeric, "2") == (True, "2")                    # a value that is a number is itself


def test_questions_and_options_are_cut_to_one_clear_line():
    """source: owner 2026-11-08 "no run on sentence screen problem … readable. not intimidating" """
    assert split_question("Which brain should be xlii's home? (the one Mojo and the house speak with)") == \
        ("Which brain should be xlii's home?", "the one Mojo and the house speak with")
    assert split_question("Which should I set up now? (comma-separated, all, or none)") == \
        ("Which should I set up now?", "")                                  # the hint line says how to type
    head, note = split_question("Paste your anthropic API key (ANTHROPIC_API_KEY). It goes into the vault, "
                                "never into chat or a file.")
    assert head == "Paste your anthropic API key (ANTHROPIC_API_KEY)." and note.startswith("It goes into the vault")
    q = OI.Question("x", "?", (("a", "OpenAI — ready"), ("b", "xAI (Grok)"),
                               ("c", "hear the home brain say hello about this machine (one short paid call)")))
    assert option_rows(q) == [("1", "OpenAI", "ready"), ("2", "xAI (Grok)", ""),
                              ("3", "hear the home brain say hello about this machine", "one short paid call")]
    assert hint_line(OI.Question("k", "Paste", secret=True, later=False)) == "paste it (it won't show)   ·   stop"
