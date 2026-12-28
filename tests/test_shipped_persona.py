"""The shipped identity: Mojo (the journal) + the naming ritual. xlii ships no
second chat persona (owner, 2026-10-01: just Mojo).

All disk-only / monkeypatched: no network, no real ~/.config, no terminal. The
load-bearing guarantees:
  - a fresh install equips mojo as the journal, and bare chat sits with it;
  - jobs are `/role`, not extra stock personas;
  - `/edit --id mojo` opens the *real* seeded file, not an auto-created blank;
  - code mode gets ZERO personality injection (byte-identical to pre-vector).
"""

from types import SimpleNamespace

import pytest

import xlii.persona

DEFAULT_PERSONA_DISPLAY = xlii.persona.DEFAULT_PERSONA_DISPLAY
DEFAULT_PERSONA_ID = xlii.persona.DEFAULT_PERSONA_ID
Persona = xlii.persona.Persona
ensure_default_persona = xlii.persona.ensure_default_persona
list_personas = xlii.persona.list_personas
stock_persona_prompt = xlii.persona.stock_persona_prompt
stock_personas_dir = xlii.persona.stock_personas_dir


@pytest.fixture()
def personas(tmp_path, monkeypatch):
    """Isolate the persona prompt dir (and lazy project dir) to tmp."""
    monkeypatch.setattr(xlii.persona, "PERSONAS_DIR", tmp_path / "personas")
    monkeypatch.setattr(xlii.persona, "CHAT_STATE_DIR", tmp_path / "chat")
    return tmp_path


# --------------------------------------------------------------------------- #
#  The stock asset + seeding
# --------------------------------------------------------------------------- #

def test_stock_template_ships_and_has_name_slot():
    """source: shape
    The bundled template exists and carries an unresolved `{name}` slot (proof
    that seeding substitutes rather than copying a hard-coded identity)."""
    raw = (stock_personas_dir() / f"{DEFAULT_PERSONA_ID}.md").read_text()
    assert "{name}" in raw
    assert "Mojo" in raw or "mojo" in raw


def test_stock_persona_prompt_substitutes_name():
    """source: shape"""
    text = stock_persona_prompt("SampleMojo")
    assert "{name}" not in text
    assert "The mojo is SampleMojo" in text


def test_stock_personas_are_voices_not_roles():
    """source: shape
    Shipped chat files are costumes. Jobs live in stock_roles / `/role`."""
    names = {p.stem for p in stock_personas_dir().glob("*.md")}
    assert "mojo" in names
    assert names.isdisjoint({"doctor", "gopher", "julie", "stubing", "capn"})


def test_ensure_default_persona_seeds_mojo(personas):
    """source: spec proposals/mojo-plus.md (the shipped identity: Mojo and the naming ritual)"""
    p = ensure_default_persona()
    assert p.name == DEFAULT_PERSONA_ID
    assert p.exists()
    # Speaks as the mojo (display name), parses as a plain prompt (empty
    # loadout), and carries the three virtues as behavioral directives.
    body = p.prompt_body()
    assert body.startswith(f"The mojo is {DEFAULT_PERSONA_DISPLAY}")
    assert p.loadout() == {}
    assert not p.system_prompt().startswith("---")
    for virtue in ("Continuity", "Restraint", "Stewardship"):
        assert virtue in body


def test_the_journals_old_spelling_island_is_adopted_as_mojo(personas):
    """source: shape"""
    old = Persona(xlii.persona._LEGACY_UNNAMED_ID)
    old.write_prompt("LEGACY JOURNAL")
    old.project_root.mkdir(parents=True)
    p = ensure_default_persona()
    assert p.name == "mojo"
    assert p.read_prompt() == "LEGACY JOURNAL"
    assert not old.exists()


def test_stale_mojo_island_with_the_old_id_is_retargeted(personas):
    """source: shape
    Half-migrated journal: mojo.md exists, island json still says the old id."""
    import json

    adopt = xlii.persona._adopt_legacy_unnamed_journal
    legacy = xlii.persona._LEGACY_UNNAMED_ID

    mojo = Persona(DEFAULT_PERSONA_ID)
    mojo.write_prompt("JOURNAL")
    xli = mojo.project_root / ".xlii"
    xli.mkdir(parents=True)
    (xli / "project.json").write_text(json.dumps({
        "name": f"chat/{legacy}",
        "root": str(Persona(legacy).project_root),
        "collection_id": "col-1",
        "created_at": "t",
        "local_only": True,
    }))
    Persona(legacy).write_prompt("SOMEONE ELSE")   # a persona the owner made under that name
    adopt()
    data = json.loads((xli / "project.json").read_text())
    assert data["name"] == f"chat/{DEFAULT_PERSONA_ID}"
    assert data["root"] == str(mojo.project_root.resolve())
    from xlii.config import ProjectConfig

    assert ProjectConfig.load(mojo.project_root) is not None
    # A persona file under that name stays; mojo exists, so nothing is moved.
    assert Persona(legacy).read_prompt() == "SOMEONE ELSE"


def test_ensure_default_persona_is_idempotent_and_non_clobbering(personas):
    """source: spec proposals/mojo-plus.md (the shipped identity: Mojo and the naming ritual)"""
    p = ensure_default_persona()
    p.write_prompt("EDITED BY USER")           # simulate an edit
    again = ensure_default_persona()            # re-run setup / init
    assert again.read_prompt() == "EDITED BY USER"  # never clobbered


def test_custom_name_seeds_from_template_under_that_name(personas):
    """source: shape"""
    p = ensure_default_persona("SampleMojo")
    assert p.name == "SampleMojo"
    assert p.prompt_body().startswith("The mojo is SampleMojo")
    assert not Persona(DEFAULT_PERSONA_ID).exists()  # only the chosen name is made


# --------------------------------------------------------------------------- #
#  The install-time naming ritual (xlii setup)
# --------------------------------------------------------------------------- #

def _fake_console():
    return SimpleNamespace(print=lambda *a, **k: None)


def _install(monkeypatch, *, interactive, answer=None):
    import xlii.cmds.provision.setup as setup_mod
    monkeypatch.setattr(setup_mod, "_prompt_is_interactive", lambda: interactive)
    calls = {"input": 0}

    def fake_input(prompt=""):
        calls["input"] += 1
        return answer

    monkeypatch.setattr("builtins.input", fake_input)
    name = setup_mod._install_companion_persona(_fake_console())
    return name, calls


def test_ritual_enter_keeps_mojo(personas, monkeypatch):
    """source: shape"""
    name, calls = _install(monkeypatch, interactive=True, answer="")  # bare enter
    assert name == DEFAULT_PERSONA_ID
    assert Persona(DEFAULT_PERSONA_ID).exists()
    assert [p.name for p in list_personas()] == [DEFAULT_PERSONA_ID]   # nothing else seeded
    assert calls["input"] == 1


def test_ritual_custom_name_is_honored(personas, monkeypatch):
    """source: shape"""
    name, _ = _install(monkeypatch, interactive=True, answer="SampleMojo")
    assert name == "SampleMojo"
    assert Persona("SampleMojo").exists()
    assert not Persona(DEFAULT_PERSONA_ID).exists()


def test_ritual_invalid_name_falls_back_to_mojo(personas, monkeypatch):
    """source: shape"""
    name, _ = _install(monkeypatch, interactive=True, answer="../evil")
    assert name == DEFAULT_PERSONA_ID
    assert Persona(DEFAULT_PERSONA_ID).exists()
    assert not Persona("../evil").exists()


def test_ritual_non_tty_defaults_silently(personas, monkeypatch):
    """source: shape"""
    name, calls = _install(monkeypatch, interactive=False, answer="ignored")
    assert name == DEFAULT_PERSONA_ID
    assert Persona(DEFAULT_PERSONA_ID).exists()
    assert calls["input"] == 0                 # never prompts off a TTY


def test_ritual_non_tty_honors_throne_journal_env(personas, monkeypatch):
    """source: shape"""
    monkeypatch.setenv("XLII_MOJO_NAME", "SampleMojo")
    name, calls = _install(monkeypatch, interactive=False)
    assert name == "SampleMojo"
    assert Persona("SampleMojo").exists()
    assert not Persona(DEFAULT_PERSONA_ID).exists()
    assert calls["input"] == 0


def test_rename_factory_moves_file_and_refuses_existing(personas):
    """source: invariant rename factory moves file and refuses existing"""
    from types import SimpleNamespace

    FactoryRenameError = xlii.persona.FactoryRenameError
    create_persona = xlii.persona.create_persona
    factory_persona_id = xlii.persona.factory_persona_id
    list_bindable_personas = xlii.persona.list_bindable_personas
    rename_factory_persona = xlii.persona.rename_factory_persona

    ensure_default_persona()
    cfg = SimpleNamespace(fallback_persona="", saves=0)
    cfg.save = lambda: setattr(cfg, "saves", cfg.saves + 1)
    assert rename_factory_persona("primebot", cfg=cfg) == "primebot"
    assert Persona("primebot").exists()
    assert not Persona(DEFAULT_PERSONA_ID).exists()
    assert cfg.fallback_persona == "primebot"
    create_persona("other")
    try:
        rename_factory_persona("other", cfg=cfg)
        raise AssertionError("should refuse existing persona")
    except FactoryRenameError as e:
        assert "already exists" in str(e)
    try:
        rename_factory_persona("default", cfg=cfg)
        raise AssertionError("should refuse reserved")
    except FactoryRenameError as e:
        assert "mobile journal" in str(e)
    assert factory_persona_id(cfg) == "primebot"
    names = [p.name for p in list_bindable_personas()]
    assert "default" not in names
    assert "primebot" in names


def test_rename_factory_target_state_conflict_does_not_move_prompt(personas):
    """source: spec proposals/mojo-plus.md (the shipped identity: Mojo and the naming ritual)"""
    from types import SimpleNamespace

    FactoryRenameError = xlii.persona.FactoryRenameError
    rename_factory_persona = xlii.persona.rename_factory_persona

    src = ensure_default_persona()
    src.write_prompt("USER EDITED PROMPT")
    cfg = SimpleNamespace(fallback_persona="", saves=0)
    cfg.save = lambda: setattr(cfg, "saves", cfg.saves + 1)
    Persona("orphan").project_root.mkdir(parents=True)

    with pytest.raises(FactoryRenameError, match="already exists"):
        rename_factory_persona("orphan", cfg=cfg)

    assert Persona(DEFAULT_PERSONA_ID).exists()
    assert Persona(DEFAULT_PERSONA_ID).read_prompt() == "USER EDITED PROMPT"
    assert not Persona("orphan").exists()
    assert cfg.fallback_persona == ""
    assert cfg.saves == 0


def test_list_bindable_hides_default_file(personas):
    """source: shape"""
    list_bindable_personas = xlii.persona.list_bindable_personas

    ensure_default_persona()
    Persona("default").write_prompt("leftover role-word file")
    assert any(p.name == "default" for p in list_personas())
    assert all(p.name != "default" for p in list_bindable_personas())


def test_ritual_never_clobbers_existing_companion(personas, monkeypatch):
    """source: invariant ritual never clobbers existing companion"""
    ensure_default_persona("SampleMojo")           # user already onboarded
    name, calls = _install(monkeypatch, interactive=True, answer="Somethingelse")
    assert name == "SampleMojo"                    # kept; ritual skipped
    assert calls["input"] == 0
    assert not Persona("Somethingelse").exists()


def test_ritual_adopts_the_journals_old_spelling_and_seeds_nothing_else(personas, monkeypatch):
    """source: shape
    An earlier build spelled the journal's id differently. Setup moves that
    island to mojo and seeds no second persona."""
    old = Persona(xlii.persona._LEGACY_UNNAMED_ID)
    old.write_prompt("LEGACY JOURNAL")
    name, calls = _install(monkeypatch, interactive=True, answer="ignored")
    assert name == DEFAULT_PERSONA_ID
    assert calls["input"] == 0
    assert Persona(DEFAULT_PERSONA_ID).read_prompt() == "LEGACY JOURNAL"
    assert [p.name for p in list_personas()] == [DEFAULT_PERSONA_ID]


# --------------------------------------------------------------------------- #
#  Default resolution on the chat surface
# --------------------------------------------------------------------------- #

def test_naked_chat_with_no_personas_sits_with_mojo(personas):
    """source: spec proposals/mojo-plus.md (the shipped identity: Mojo and the naming ritual)"""
    from xlii.cmds.sessions.resolve import _resolve_persona_to_load
    p = _resolve_persona_to_load(None)
    assert p is not None and p.name == DEFAULT_PERSONA_ID
    assert p.prompt_body().startswith(f"The mojo is {DEFAULT_PERSONA_DISPLAY}")
    assert [x.name for x in list_personas()] == [DEFAULT_PERSONA_ID]   # nothing else seeded


def test_naked_chat_skips_journal_last_used(personas):
    """source: shape
    Last-used mojo is not a "last persona" hit — bare chat lands on mojo anyway."""
    mojo = ensure_default_persona()
    mojo.touch_used()
    from xlii.cmds.sessions.resolve import _resolve_persona_to_load
    p = _resolve_persona_to_load(None)
    assert p.name == DEFAULT_PERSONA_ID


def test_naked_chat_keeps_last_used_costume(personas):
    """source: shape"""
    create_persona = xlii.persona.create_persona
    from xlii.cmds.sessions.resolve import _resolve_persona_to_load

    ensure_default_persona()
    other = create_persona("sample_persona")
    other.touch_used()
    p = _resolve_persona_to_load(None)
    assert p.name == "sample_persona"


def test_explicit_mojo_before_setup_seeds_from_stock(personas):
    """source: shape"""
    from xlii.cmds.sessions.resolve import _resolve_persona_to_load
    p = _resolve_persona_to_load(DEFAULT_PERSONA_ID)   # missing → seed real template
    assert p.name == DEFAULT_PERSONA_ID
    assert p.prompt_body().startswith(f"The mojo is {DEFAULT_PERSONA_DISPLAY}")
    assert list_personas()[0].name == DEFAULT_PERSONA_ID


# --------------------------------------------------------------------------- #
#  /edit --id mojo opens the real file (never a blank auto-create)
# --------------------------------------------------------------------------- #

def test_edit_id_mojo_opens_the_real_seeded_file(personas, monkeypatch):
    """source: shape"""
    ensure_default_persona()                   # the shipped journal is on disk
    import xlii.repl_cmds.chat as chat_mod
    opened = {}
    monkeypatch.setattr(chat_mod, "open_in_editor", lambda path: opened.setdefault("path", path))
    ctx = {"console": _fake_console(), "state": None, "persona": None}
    chat_mod._edit_handler(f"/edit --id {DEFAULT_PERSONA_ID}", ctx)
    assert opened["path"] == Persona(DEFAULT_PERSONA_ID).prompt_path
    # opened the REAL seeded content, not a blank generic prompt
    assert f"The mojo is {DEFAULT_PERSONA_DISPLAY}" in Persona(DEFAULT_PERSONA_ID).read_prompt()


# --------------------------------------------------------------------------- #
#  Code mode: ZERO personality injection (the most important guarantee)
# --------------------------------------------------------------------------- #

def test_code_mode_prompt_is_invariant_to_persona(personas, monkeypatch):
    """source: shape
    Creating the journal persona must not change the code-mode system prompt by a
    single byte — code stays deterministic (Vector C exit gate)."""
    from xlii.turn_prompt import build_code_system_prompt

    xli_dir = personas / ".xlii"
    xli_dir.mkdir(parents=True, exist_ok=True)
    project = SimpleNamespace(xli_dir=xli_dir, project_root=personas, local_only=True)

    before = build_code_system_prompt(project)
    ensure_default_persona()                   # equip the companion
    after = build_code_system_prompt(project)

    assert before == after                     # byte-identical
    for marker in ("The mojo is", "Continuity", "Stewardship", "summoned deliberately"):
        assert marker not in after             # no persona text leaked in
