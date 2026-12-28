"""Brain posture live reload (speak-easy #32, posture brief 2026-12-14 20:20 CST,
points 1 & 3): a running process follows a changed designation on disk at its
next pick or plain turn, an external flip moves a running session, and a
designated xAI pin is read fresh even when the process booted with no
``brain_posture`` block."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from tests.test_brain_posture import _cfg_with_every_kind, _designate
from xlii import brain_posture as bp
from xlii import config as C


@pytest.fixture()
def posture_home(tmp_path, monkeypatch):
    """Isolated posture file + real config.json path for live-reload tests."""
    pfile = tmp_path / "brain_posture"
    cfile = tmp_path / "config.json"
    monkeypatch.setattr(bp, "_posture_path", lambda: pfile)
    monkeypatch.setattr(C, "GLOBAL_CONFIG_DIR", tmp_path)
    monkeypatch.setattr(C, "GLOBAL_CONFIG_FILE", cfile)
    monkeypatch.setenv("KIMI_TEST_KEY", "test-key")
    bp._WARNED_LOAD_STAMPS.clear()
    return pfile, cfile


def _save_cfg(cfg: C.GlobalConfig) -> None:
    cfg.save()


# --------------------------------------------------------------------------- #
# Point 1, Part 1: fresh picks follow a changed config.json via stat stamp
# --------------------------------------------------------------------------- #

def test_fresh_pick_follows_redesignated_provider_and_reads_disk_only_when_changed(posture_home, monkeypatch):
    """source: owner 2026-12-14 (speak-easy #32, point 1: a running process follows a changed designation on disk at its next pick, reading config.json once per change and bringing in nothing unrelated)"""
    from xlii.chat_backend import resolve_gig_backend

    pfile, _cfile = posture_home
    pfile.write_text("one\n", encoding="utf-8")

    initial = _designate(_cfg_with_every_kind(), bp.ONE, "openai_compat")
    initial.model = "keep-my-running-default"
    _save_cfg(initial)

    running = C.GlobalConfig.load()
    loads = []
    real_load = C.GlobalConfig.load

    def counted_load(cls, *a, **k):
        loads.append("load")
        return real_load(*a, **k)

    monkeypatch.setattr(C.GlobalConfig, "load", classmethod(counted_load))

    # 1. Steady state: stamp unchanged -> zero disk loads
    b1 = resolve_gig_backend(running, "gemini_native")
    assert b1.label == "openai_compat"
    assert loads == []

    # 2. Another process re-designates one -> anthropic_native and edits an unrelated key
    updated = _designate(_cfg_with_every_kind(), bp.ONE, "anthropic_native")
    updated.model = "other-process-default"
    _save_cfg(updated)

    b2 = resolve_gig_backend(running, "gemini_native")
    assert b2.label == "anthropic_native"
    assert b2.posture_forced["provider"] == "anthropic_native"
    assert len(loads) == 1
    # Only brain_posture and the designated provider row came in; unrelated fields stay put
    assert running.model == "keep-my-running-default"

    # 3. Subsequent pick with no further disk change -> zero extra loads
    b3 = resolve_gig_backend(running, "gemini_native")
    assert b3.label == "anthropic_native"
    assert len(loads) == 1


def test_fresh_pick_follows_a_redesignated_paranoid_provider(posture_home):
    """source: spec speak-easy #32 posture brief 2026-12-14 20:20 CST (point 1, the tests: "Do it once each for one, paranoid and a changed pinned model") — review 2026-12-15: the paranoid one was not written"""
    from xlii.chat_backend import PostureRefusal, resolve_gig_backend

    pfile, _cfile = posture_home
    pfile.write_text("paranoid\n", encoding="utf-8")
    _save_cfg(_designate(_cfg_with_every_kind(), bp.PARANOID, "openai_compat"))
    running = C.GlobalConfig.load()
    backend = resolve_gig_backend(running, "gemini_native")
    assert (backend.label, backend.posture_forced["posture"]) == ("openai_compat", "paranoid")

    # another process designates another provider for paranoid: the next pick goes there
    _save_cfg(_designate(_cfg_with_every_kind(), bp.PARANOID, "anthropic_native"))
    backend = resolve_gig_backend(running, "gemini_native")
    assert (backend.label, backend.posture_forced["posture"]) == ("anthropic_native", "paranoid")

    # its row removed on disk: paranoid refuses and names the posture
    removed = _designate(_cfg_with_every_kind(), bp.PARANOID, "anthropic_native")
    del removed.gigwork["providers"]["anthropic_native"]
    _save_cfg(removed)
    with pytest.raises(PostureRefusal, match="paranoid, designated to anthropic_native"):
        resolve_gig_backend(running, "gemini_native")

    # the designation cleared on disk: refused as undesignated, never back to the brain asked for
    _save_cfg(_cfg_with_every_kind())
    with pytest.raises(PostureRefusal, match="no paranoid provider is designated"):
        resolve_gig_backend(running, "gemini_native")


def test_fresh_pick_follows_changed_pin_strictness_and_provider_row_fields(posture_home):
    """source: spec speak-easy #32 posture brief 2026-12-14 20:20 CST (point 1: changed model pin, strictness, or designated provider row on disk is picked up on the next call)"""
    from xlii.chat_backend import resolve_gig_backend

    pfile, _cfile = posture_home
    pfile.write_text("one\n", encoding="utf-8")

    initial = _designate(_cfg_with_every_kind(), bp.ONE, "openai_compat", model="pin-v1", strict=True)
    _save_cfg(initial)
    running = C.GlobalConfig.load()

    b1 = resolve_gig_backend(running, "anthropic_native")
    assert b1.model == "pin-v1" and b1.posture_forced["model"] == "pin-v1"
    assert bp.designation(running, bp.ONE).strict is True

    updated = _designate(_cfg_with_every_kind(), bp.ONE, "openai_compat", model="pin-v2", strict=False)
    updated.gigwork["providers"]["openai_compat"]["base_url"] = "https://updated.moonshot.test/v1"
    _save_cfg(updated)

    b2 = resolve_gig_backend(running, "anthropic_native")
    assert b2.model == "pin-v2" and b2.posture_forced["model"] == "pin-v2"
    assert bp.designation(running, bp.ONE).strict is False
    assert running.gigwork["providers"]["openai_compat"]["base_url"] == "https://updated.moonshot.test/v1"


def test_removed_designated_row_on_disk_refuses_with_lost_instead_of_keeping_stale_provider(posture_home):
    """source: spec speak-easy #32 posture brief 2026-12-14 20:20 CST (point 1: when the designated provider row is removed on disk, follow the disk and refuse with brain_posture.lost rather than keeping the old copy)"""
    from xlii.chat_backend import PostureRefusal, resolve_gig_backend

    pfile, _cfile = posture_home
    pfile.write_text("one\n", encoding="utf-8")

    initial = _designate(_cfg_with_every_kind(), bp.ONE, "openai_compat")
    _save_cfg(initial)
    running = C.GlobalConfig.load()
    assert resolve_gig_backend(running, "anthropic_native").label == "openai_compat"

    # Owner deletes the designated provider row on disk
    removed = _designate(_cfg_with_every_kind(), bp.ONE, "openai_compat")
    del removed.gigwork["providers"]["openai_compat"]
    _save_cfg(removed)

    with pytest.raises(PostureRefusal, match=r"brain posture is one, designated to openai_compat, .*cannot be used"):
        resolve_gig_backend(running, "anthropic_native")


def test_cleared_designation_on_disk_refuses_as_undesignated(posture_home):
    """source: spec speak-easy #32 posture brief 2026-12-14 20:20 CST (point 1: clearing the designation on disk makes the running process refuse fail-closed)"""
    from xlii.chat_backend import PostureRefusal, resolve_gig_backend

    pfile, _cfile = posture_home
    pfile.write_text("one\n", encoding="utf-8")

    _save_cfg(_designate(_cfg_with_every_kind(), bp.ONE, "openai_compat"))
    running = C.GlobalConfig.load()
    assert resolve_gig_backend(running, "anthropic_native").label == "openai_compat"

    cleared = _cfg_with_every_kind()
    cleared.brain_posture = {}
    _save_cfg(cleared)

    with pytest.raises(PostureRefusal, match="no one provider is designated"):
        resolve_gig_backend(running, "anthropic_native")


def test_unreadable_config_on_disk_keeps_current_designation_and_logs_once(posture_home, monkeypatch):
    """source: spec speak-easy #32 posture brief 2026-12-14 20:20 CST (point 1: a config.json that will not load keeps the current designation and logs once, then follows once repaired)"""
    from xlii.chat_backend import resolve_gig_backend

    pfile, cfile = posture_home
    pfile.write_text("one\n", encoding="utf-8")

    _save_cfg(_designate(_cfg_with_every_kind(), bp.ONE, "openai_compat"))
    running = C.GlobalConfig.load()
    assert resolve_gig_backend(running, "anthropic_native").label == "openai_compat"

    warns = []
    monkeypatch.setattr(bp.logger, "warning", lambda msg, *a: warns.append(msg))
    cfile.write_text("{corrupt json", encoding="utf-8")

    # Keeps holding openai_compat across multiple picks, logging only once
    assert resolve_gig_backend(running, "anthropic_native").label == "openai_compat"
    assert resolve_gig_backend(running, "anthropic_native").label == "openai_compat"
    assert len(warns) == 1

    # Once config.json is repaired with a new designation, follows it immediately
    _save_cfg(_designate(_cfg_with_every_kind(), bp.ONE, "anthropic_native"))
    assert resolve_gig_backend(running, "gemini_native").label == "anthropic_native"


def test_the_running_process_saving_its_own_config_does_not_hide_a_designation_made_elsewhere(posture_home, monkeypatch):
    """source: spec speak-easy #32 posture brief 2026-12-14 20:20 CST (point 1: a running process follows a changed designation at its next pick) — review 2026-12-15: its own save between the change and that pick merges the change into the file, and the file just written is not one this copy has seen"""
    from xlii.chat_backend import PostureRefusal, resolve_gig_backend

    pfile, _cfile = posture_home
    pfile.write_text("one\n", encoding="utf-8")

    def running_house(**row):
        _save_cfg(_designate(_cfg_with_every_kind(), bp.ONE, "openai_compat", **row))
        running = C.GlobalConfig.load()
        assert resolve_gig_backend(running, "gemini_native").label == "openai_compat"
        return running

    def elsewhere(change):
        other = C.GlobalConfig.load()                # another process: it loads, changes, saves
        change(other)
        other.save()

    # another provider is designated elsewhere, then this process saves a setting of its own
    running = running_house()
    elsewhere(lambda o: _designate(o, bp.ONE, "anthropic_native"))
    running.model = "a-setting-of-its-own"
    running.save()
    assert C.GlobalConfig.load().brain_posture == {"one": {"provider": "anthropic_native"}}     # the merge kept it
    assert resolve_gig_backend(running, "gemini_native").label == "anthropic_native"

    # the designated row is removed elsewhere: the pick refuses, as it does with no save in between
    running = running_house()
    elsewhere(lambda o: o.gigwork["providers"].pop("openai_compat"))
    running.model = "another-setting"
    running.save()
    with pytest.raises(PostureRefusal, match="designated to openai_compat"):
        resolve_gig_backend(running, "gemini_native")

    # the pinned model is changed elsewhere
    running = running_house(model="pin-v1")
    elsewhere(lambda o: _designate(o, bp.ONE, "openai_compat", model="pin-v2"))
    running.model = "a-third-setting"
    running.save()
    assert resolve_gig_backend(running, "gemini_native").model == "pin-v2"

    # and a save with nothing changed elsewhere is no reason to read the file again
    running = running_house()
    running.model = "its-own-again"
    running.save()
    loads: list[int] = []
    real_load = C.GlobalConfig.load
    monkeypatch.setattr(C.GlobalConfig, "load", classmethod(lambda cls, *a, **k: loads.append(1) or real_load(*a, **k)))
    assert resolve_gig_backend(running, "gemini_native").label == "openai_compat"
    assert loads == []


def test_a_designation_made_while_the_config_is_still_loading_is_read_at_the_first_pick(posture_home, monkeypatch):
    """source: spec speak-easy #32 posture brief 2026-12-14 20:20 CST (point 1: a running process follows a changed designation at its next pick) — review 2026-12-15: load read the file and took its stamp afterwards, so a change in between was counted as seen and never read"""
    import xlii.vault as vault
    from xlii.chat_backend import resolve_gig_backend

    pfile, _cfile = posture_home
    pfile.write_text("one\n", encoding="utf-8")
    _save_cfg(_designate(_cfg_with_every_kind(), bp.ONE, "openai_compat"))

    real_key = vault.management_key
    landed: list[int] = []

    def key_while_someone_designates():
        if not landed:                               # load reads the vault after it has read config.json
            landed.append(1)
            _save_cfg(_designate(_cfg_with_every_kind(), bp.ONE, "anthropic_native"))
        return real_key()

    monkeypatch.setattr(vault, "management_key", key_while_someone_designates)
    running = C.GlobalConfig.load()
    assert landed == [1]
    assert bp.designation(running, bp.ONE).provider == "openai_compat"          # what it read, before the change
    assert resolve_gig_backend(running, "gemini_native").label == "anthropic_native"


def test_a_row_changed_for_the_other_posture_is_not_left_stale_when_the_house_is_flipped_to_it(posture_home):
    """source: spec speak-easy #32 posture brief 2026-12-14 20:20 CST (point 1: a running process follows a changed designation at its next pick; a designated row removed on disk refuses) — review 2026-12-15: a pick under one-brain marked the file as seen, and brought in one-brain's row only"""
    from xlii.chat_backend import PostureRefusal, resolve_gig_backend

    pfile, _cfile = posture_home

    def both():
        return _designate(_designate(_cfg_with_every_kind(), bp.ONE, "openai_compat"), bp.PARANOID, "anthropic_native")

    def running_house():
        pfile.write_text("one\n", encoding="utf-8")
        _save_cfg(both())
        running = C.GlobalConfig.load()
        assert resolve_gig_backend(running, "gemini_native").label == "openai_compat"
        return running

    # paranoid's row gets another model while the house is in one-brain; a pick under one-brain; then the flip
    running = running_house()
    changed = both()
    changed.gigwork["providers"]["anthropic_native"]["model"] = "the-changed-model"
    _save_cfg(changed)
    assert resolve_gig_backend(running, "gemini_native").label == "openai_compat"
    pfile.write_text("paranoid\n", encoding="utf-8")
    backend = resolve_gig_backend(running, "gemini_native")
    assert (backend.label, backend.model) == ("anthropic_native", "the-changed-model")

    # paranoid's row is removed the same way: the flip refuses, it does not run on the copy held
    running = running_house()
    removed = both()
    del removed.gigwork["providers"]["anthropic_native"]
    _save_cfg(removed)
    assert resolve_gig_backend(running, "gemini_native").label == "openai_compat"
    pfile.write_text("paranoid\n", encoding="utf-8")
    with pytest.raises(PostureRefusal, match="paranoid, designated to anthropic_native"):
        resolve_gig_backend(running, "gemini_native")

    # and the other way round: one-brain's row changed while the house is in paranoid
    pfile.write_text("paranoid\n", encoding="utf-8")
    _save_cfg(both())
    running = C.GlobalConfig.load()
    assert resolve_gig_backend(running, "gemini_native").label == "anthropic_native"
    changed = both()
    changed.gigwork["providers"]["openai_compat"]["model"] = "one-brains-new-model"
    _save_cfg(changed)
    assert resolve_gig_backend(running, "gemini_native").label == "anthropic_native"
    pfile.write_text("one\n", encoding="utf-8")
    assert resolve_gig_backend(running, "gemini_native").model == "one-brains-new-model"


def test_a_save_by_the_running_process_does_not_write_what_it_brought_in_back_over_a_newer_change(posture_home):
    """source: invariant a save writes this copy's own changes and keeps another process's; what the reload brought in from the file is not a change of this copy's — review 2026-12-15 (speak-easy #32): the save wrote an older designation back over the newest, and a removed row back into the file"""
    import json

    from xlii.chat_backend import PostureRefusal, resolve_gig_backend

    pfile, cfile = posture_home
    pfile.write_text("one\n", encoding="utf-8")

    def running_house():
        _save_cfg(_designate(_cfg_with_every_kind(), bp.ONE, "openai_compat"))
        running = C.GlobalConfig.load()
        assert resolve_gig_backend(running, "gemini_native").label == "openai_compat"
        return running

    def elsewhere(change):
        other = C.GlobalConfig.load()                # another process: it loads, changes, saves
        change(other)
        other.save()

    def on_disk():
        return json.loads(cfile.read_text(encoding="utf-8"))

    # a designation made elsewhere is brought in at a pick; a newer one is made; then this process saves
    running = running_house()
    elsewhere(lambda o: _designate(o, bp.ONE, "anthropic_native"))
    assert resolve_gig_backend(running, "gemini_native").label == "anthropic_native"
    elsewhere(lambda o: _designate(o, bp.ONE, "gemini_native"))
    running.model = "a-setting-of-its-own"
    running.save()
    assert on_disk()["brain_posture"] == {"one": {"provider": "gemini_native"}}
    assert on_disk()["model"] == "a-setting-of-its-own"
    assert resolve_gig_backend(running, "openai_compat").label == "gemini_native"

    # the designated row is changed elsewhere and brought in; then it is removed; then this process saves
    running = running_house()
    elsewhere(lambda o: o.gigwork["providers"]["openai_compat"].update(model="model-two"))
    assert resolve_gig_backend(running, "gemini_native").model == "model-two"
    elsewhere(lambda o: o.gigwork["providers"].pop("openai_compat"))
    running.model = "another-setting"
    running.save()
    assert "openai_compat" not in on_disk()["gigwork"]["providers"]
    with pytest.raises(PostureRefusal, match="designated to openai_compat"):
        resolve_gig_backend(running, "gemini_native")

    # a row it saw removed and that is put back elsewhere is not removed again by its save
    running = running_house()
    row = dict(on_disk()["gigwork"]["providers"]["openai_compat"])
    elsewhere(lambda o: o.gigwork["providers"].pop("openai_compat"))
    with pytest.raises(PostureRefusal):
        resolve_gig_backend(running, "gemini_native")
    elsewhere(lambda o: o.gigwork["providers"].update(openai_compat=row))
    running.model = "a-third-setting"
    running.save()
    assert on_disk()["gigwork"]["providers"]["openai_compat"] == row
    assert resolve_gig_backend(running, "gemini_native").label == "openai_compat"

    # and a designation this process makes itself is still written
    running = running_house()
    _designate(running, bp.ONE, "anthropic_native")
    running.save()
    assert on_disk()["brain_posture"] == {"one": {"provider": "anthropic_native"}}

    # a copy made for one turn (home_brain.as_home) brings a change in for itself: the config it was
    # copied from has not, and its save must not take the change for something it undid
    import copy

    running = running_house()
    for_one_turn = copy.copy(running)
    elsewhere(lambda o: _designate(o, bp.ONE, "anthropic_native"))
    assert resolve_gig_backend(for_one_turn, "gemini_native").label == "anthropic_native"
    running.model = "a-fourth-setting"
    running.save()
    assert on_disk()["brain_posture"] == {"one": {"provider": "anthropic_native"}}
    assert resolve_gig_backend(running, "gemini_native").label == "anthropic_native"


def test_moves_follows_a_changed_designation_when_it_is_the_first_to_look(posture_home):
    """source: spec speak-easy #32 posture brief 2026-12-14 20:20 CST (point 7: "the home reader, moves and the pin reader each reading the copy alone", written against point 1's new current()) — review 2026-12-15: with moves() reading the copy alone every test passed"""
    pfile, _cfile = posture_home
    pfile.write_text("one\n", encoding="utf-8")
    _save_cfg(_designate(_cfg_with_every_kind(), bp.ONE, "xai"))
    running = C.GlobalConfig.load()
    assert bp.moves(running, "model:grok-4") is False        # designated to xai, no pin: an xAI seat keeps its own model

    # another process designates a gig provider, and moves() is the first reader to look
    _save_cfg(_designate(_cfg_with_every_kind(), bp.ONE, "openai_compat"))
    assert bp.moves(running, "model:grok-4") is True

    # back to xai elsewhere, now with a pin: the seat's own model is still set aside; without the pin it is kept
    _save_cfg(_designate(_cfg_with_every_kind(), bp.ONE, "xai", model="grok-pinned-1"))
    assert bp.moves(running, "model:grok-4") is True
    _save_cfg(_designate(_cfg_with_every_kind(), bp.ONE, "xai"))
    assert bp.moves(running, "model:grok-4") is False


# --------------------------------------------------------------------------- #
# Point 1, Part 2: plain turns in a running session notice changes & flips
# --------------------------------------------------------------------------- #

def _make_turn_state(tmp_path, cfg: C.GlobalConfig, *, persona=None):
    from xlii.agent import SessionState
    from xlii.session_boot import attach_session_clients, boot_session_pool

    boot = boot_session_pool(cfg)
    printed: list[str] = []
    console = SimpleNamespace(print=lambda *a, **k: printed.append(" ".join(str(x) for x in a)))
    sess = SessionState()
    agent = SimpleNamespace(
        cfg=cfg,
        pool=boot.pool,
        chat_backend=boot.chat_backend,
        xai_clients=boot.xai_clients,
        model_override=None,
        turn_record=("", "", ""),
        session=sess,
    )
    attach_session_clients(agent, boot)
    state = SimpleNamespace(
        agent=agent,
        cfg=cfg,
        pool=boot.pool,
        console=console,
        persona=persona,
        _home_chat_backend=boot.chat_backend,
        project=SimpleNamespace(xli_dir=tmp_path / ".xlii", name="demo"),
        conversation=None,
        loop=None,
        session=sess,
        live_attachment_paths=lambda: [],
    )
    return state, agent, printed


def test_drive_turn_moves_running_session_on_changed_designation_and_prints_notice(posture_home, tmp_path):
    """source: spec speak-easy #32 posture brief 2026-12-14 20:20 CST (point 1 part 2: through the real drive_turn path, a changed designation on disk rebinds the session before the turn runs and prints one dim line)"""
    from xlii.agent_stats import TurnStats
    from xlii.conversation import drive_turn

    pfile, _cfile = posture_home
    pfile.write_text("one\n", encoding="utf-8")

    _save_cfg(_designate(_cfg_with_every_kind(), bp.ONE, "openai_compat"))
    running = C.GlobalConfig.load()
    state, agent, printed = _make_turn_state(tmp_path, running)
    assert agent.chat_backend.label == "openai_compat"

    # Another process re-designates one -> anthropic_native
    _save_cfg(_designate(_cfg_with_every_kind(), bp.ONE, "anthropic_native"))

    seen_labels: list[str] = []
    errors: list[Exception] = []

    def fake_run_turn(prompt):
        seen_labels.append(agent.chat_backend.label)
        return "ok", set(), TurnStats()

    drive_turn(
        state, "hello", fake_run_turn,
        render=lambda r, p: None, on_error=errors.append,
        fold_attachments=False, continue_loop=False,
    )
    assert errors == []
    assert seen_labels == ["anthropic_native"]
    assert agent.chat_backend.label == "anthropic_native"
    assert any("one is now designated to anthropic_native; this session moved" in line for line in printed)

    # Second turn with nothing changed: does NOT rebind or print a second notice
    before = len(printed)
    drive_turn(
        state, "hello again", fake_run_turn,
        render=lambda r, p: None, on_error=errors.append,
        fold_attachments=False, continue_loop=False,
    )
    assert seen_labels == ["anthropic_native", "anthropic_native"]
    assert len(printed) == before


def test_drive_turn_moves_a_session_when_only_the_designated_row_changes(posture_home, tmp_path):
    """source: spec speak-easy #32 posture brief 2026-12-14 20:20 CST (point 1: a changed row of the designated provider is followed; part 2: by a running session at its next plain turn) — review 2026-12-15: the session's own check of the row had no test, and with it gone a session kept the backend made from the old row"""
    from xlii.agent_stats import TurnStats
    from xlii.conversation import drive_turn

    pfile, _cfile = posture_home
    pfile.write_text("one\n", encoding="utf-8")
    _save_cfg(_designate(_cfg_with_every_kind(), bp.ONE, "openai_compat"))
    running = C.GlobalConfig.load()
    state, agent, printed = _make_turn_state(tmp_path, running)
    first_model = agent.chat_backend.model

    ran: list[tuple[str, str]] = []

    def turn():
        errors: list[Exception] = []
        drive_turn(state, "hi", lambda p: (ran.append((agent.chat_backend.label, agent.chat_backend.model)), ("ok", set(), TurnStats()))[1],
                   render=lambda r, p: None, on_error=errors.append, fold_attachments=False, continue_loop=False)
        assert errors == []

    turn()
    assert ran == [("openai_compat", first_model)] and printed == []

    # the same provider stays designated; its row gets another model in another process
    changed = _designate(_cfg_with_every_kind(), bp.ONE, "openai_compat")
    changed.gigwork["providers"]["openai_compat"]["model"] = "the-rows-new-model"
    _save_cfg(changed)
    turn()
    turn()
    assert ran[1:] == [("openai_compat", "the-rows-new-model")] * 2
    assert len([line for line in printed if "this session moved" in line]) == 1


def test_drive_turn_moves_session_on_external_flip_on_and_off(posture_home, tmp_path):
    """source: spec speak-easy #32 posture brief 2026-12-14 20:20 CST (point 1 part 2: a flip made in another process — writing only the posture file — moves the next plain turn on and restores it when flipped back to multi)"""
    from xlii.agent_stats import TurnStats
    from xlii.conversation import drive_turn

    pfile, _cfile = posture_home
    pfile.write_text("multi\n", encoding="utf-8")

    _save_cfg(_designate(_cfg_with_every_kind(home="anthropic_native"), bp.ONE, "openai_compat"))
    running = C.GlobalConfig.load()
    state, agent, printed = _make_turn_state(tmp_path, running)
    assert agent.chat_backend.label == "anthropic_native"
    assert not bp.is_forced(agent.chat_backend)

    # External process flips posture to one
    pfile.write_text("one\n", encoding="utf-8")
    seen: list[tuple[str, bool]] = []
    errors: list[Exception] = []

    def fake_run_turn(prompt):
        seen.append((agent.chat_backend.label, bp.is_forced(agent.chat_backend)))
        return "ok", set(), TurnStats()

    drive_turn(
        state, "first", fake_run_turn,
        render=lambda r, p: None, on_error=errors.append,
        fold_attachments=False, continue_loop=False,
    )
    assert errors == []
    assert seen == [("openai_compat", True)]
    assert any("one is now designated to openai_compat; this session moved" in line for line in printed)

    # External process flips posture back to multi
    pfile.write_text("multi\n", encoding="utf-8")
    drive_turn(
        state, "second", fake_run_turn,
        render=lambda r, p: None, on_error=errors.append,
        fold_attachments=False, continue_loop=False,
    )
    assert errors == []
    assert seen == [("openai_compat", True), ("anthropic_native", False)]
    assert any("multi-brain restored; this session moved" in line for line in printed)


def test_drive_turn_reseats_open_seat_room_and_refuses_when_designated_row_removed(posture_home, tmp_path, monkeypatch):
    """source: spec speak-easy #32 posture brief 2026-12-14 20:20 CST (point 1 part 2: a rebind in a seat's room calls reseat_after_rebind; removing the designated row refuses before run_turn executes)"""
    from xlii.agent_stats import TurnStats
    from xlii.chat_backend import ForeignHomeBootError
    from xlii.conversation import drive_turn

    pfile, _cfile = posture_home
    pfile.write_text("one\n", encoding="utf-8")

    _save_cfg(_designate(_cfg_with_every_kind(), bp.ONE, "openai_compat"))
    running = C.GlobalConfig.load()
    state, agent, _printed = _make_turn_state(tmp_path, running, persona=SimpleNamespace(name="scribe"))

    reseated: list[str] = []
    monkeypatch.setattr(
        "xlii.repl_cmds.switch.reseat_after_rebind",
        lambda st, ag: reseated.append(getattr(getattr(st, "persona", None), "name", "")),
    )

    _save_cfg(_designate(_cfg_with_every_kind(), bp.ONE, "anthropic_native"))
    ran: list[str] = []
    errors: list[Exception] = []
    drive_turn(
        state, "hi", lambda p: (ran.append(p), ("ok", set(), TurnStats()))[1],
        render=lambda r, p: None, on_error=errors.append,
        fold_attachments=False, continue_loop=False,
    )
    assert errors == [] and ran == ["hi"] and reseated == ["scribe"]

    # Now delete anthropic_native from disk: drive_turn must refuse cleanly and never call run_turn
    removed = _designate(_cfg_with_every_kind(), bp.ONE, "anthropic_native")
    del removed.gigwork["providers"]["anthropic_native"]
    _save_cfg(removed)
    drive_turn(
        state, "blocked", lambda p: (ran.append(p), ("ok", set(), TurnStats()))[1],
        render=lambda r, p: None, on_error=errors.append,
        fold_attachments=False, continue_loop=False,
    )
    assert ran == ["hi"]
    assert len(errors) == 1 and isinstance(errors[0], ForeignHomeBootError)
    assert "anthropic_native" in str(errors[0])


def test_agent_run_turn_follows_changed_designation_for_direct_headless_callers(posture_home, tmp_path, monkeypatch):
    """source: spec speak-easy #32 posture brief 2026-12-14 20:20 CST (point 1 part 2: direct agent.run_turn callers such as loops and tasks also rebind before sending when config.json changes designation between turns)"""
    from tests.helpers import make_agent, make_msg
    from xlii.session_boot import attach_session_clients, boot_session_pool

    pfile, _cfile = posture_home
    pfile.write_text("one\n", encoding="utf-8")

    _save_cfg(_designate(_cfg_with_every_kind(), bp.ONE, "openai_compat"))
    running = C.GlobalConfig.load()
    boot = boot_session_pool(running)
    agent = make_agent(tmp_path, cfg=running)
    agent.pool = boot.pool
    agent.chat_backend = boot.chat_backend
    attach_session_clients(agent, boot)
    assert agent.chat_backend.label == "openai_compat"

    # Change designation on disk; run_turn() itself must rebind before calling the backend
    _save_cfg(_designate(_cfg_with_every_kind(), bp.ONE, "anthropic_native"))
    sent_labels: list[str] = []

    def fake_stream(*a, **k):
        sent_labels.append(agent.chat_backend.label)
        return make_msg("replied", None), None, False

    monkeypatch.setattr(agent, "_stream_orchestrator_iteration", fake_stream)

    text, _dirty, _stats = agent.run_turn("hello")
    assert text == "replied"
    assert sent_labels == ["anthropic_native"]
    assert agent.chat_backend.label == "anthropic_native"


def test_a_turn_built_for_one_run_on_xais_plane_is_not_rebound_under_a_house_forced_to_xai(posture_home, tmp_path, monkeypatch):
    """source: spec speak-easy #32 posture brief 2026-12-14 20:20 CST (point 1 part 2: rebind when what the session holds differs from what is forced) — review 2026-12-15: an agent built for one turn with no backend holds xAI's plane; forced to xai there is nothing to move, and every such turn booted a second pool"""
    import xlii.session_boot as sb
    from tests.helpers import make_agent, make_msg

    pfile, _cfile = posture_home
    pfile.write_text("one\n", encoding="utf-8")
    cfg = _designate(_cfg_with_every_kind(), bp.ONE, "xai")
    cfg.keys = [{"api_key": "xai-test-key", "label": "primary"}]
    _save_cfg(cfg)
    running = C.GlobalConfig.load()
    boot = sb.boot_session_pool(running)
    assert boot.chat_backend is None                     # xAI's own plane: a pool and no backend

    boots: list[int] = []
    real_boot = sb.boot_session_pool
    monkeypatch.setattr(sb, "boot_session_pool", lambda c, **k: boots.append(1) or real_boot(c, **k))

    def built_for_one_run():
        agent = make_agent(tmp_path, cfg=running)        # as a seat's run builds it: its caller's pool, no session clients attached
        agent.pool, agent.chat_backend = boot.pool, None
        monkeypatch.setattr(agent, "_stream_orchestrator_iteration", lambda *a, **k: (make_msg("ok", None), None, False))
        return agent

    for _ in range(3):
        agent = built_for_one_run()
        agent.run_turn("hello")
        assert boots == [] and agent.pool is boot.pool

    # the same agent still follows a later change: a gig provider is designated, and its next turn moves
    _save_cfg(_designate(_cfg_with_every_kind(), bp.ONE, "anthropic_native"))
    agent.run_turn("again")
    assert boots == [1] and agent.chat_backend.label == "anthropic_native"

    # and under a house forced to a gig provider, an agent on xAI's plane that nobody noted is moved
    stray = built_for_one_run()
    stray.run_turn("hello")
    assert boots == [1, 1] and stray.chat_backend.label == "anthropic_native"


def test_a_session_at_an_xai_home_is_still_told_when_the_house_is_forced_to_xai(posture_home, tmp_path):
    """source: spec speak-easy #32 posture brief 2026-12-14 20:20 CST (point 1 part 2: a flip made in another process moves the next plain turn, with one dim line) — review 2026-12-15: a session at an xAI home holds no backend either; it was bound as a session, so it is told, once"""
    from xlii.agent_stats import TurnStats
    from xlii.conversation import drive_turn

    pfile, _cfile = posture_home
    pfile.write_text("multi\n", encoding="utf-8")
    cfg = _designate(_cfg_with_every_kind(), bp.ONE, "xai", model="grok-pinned-1")
    cfg.keys = [{"api_key": "xai-test-key", "label": "primary"}]
    _save_cfg(cfg)
    running = C.GlobalConfig.load()
    state, agent, printed = _make_turn_state(tmp_path, running)
    assert agent.chat_backend is None                    # an xAI home: a pool and no backend

    def turn():
        errors: list[Exception] = []
        drive_turn(state, "hi", lambda p: ("ok", set(), TurnStats()), render=lambda r, p: None,
                   on_error=errors.append, fold_attachments=False, continue_loop=False)
        assert errors == []

    turn()
    assert printed == []                                 # multi-brain: nothing to say
    pfile.write_text("one\n", encoding="utf-8")         # flipped in another process
    turn()
    turn()
    told = [line for line in printed if "this session moved" in line]
    assert len(told) == 1 and "one is now designated to xai (grok-pinned-1)" in told[0]
    assert agent.chat_backend is None and running.get_model_for_role("chat") == "grok-pinned-1"


# --------------------------------------------------------------------------- #
# Point 3: designated xAI pin read fresh in a process loaded before designation
# --------------------------------------------------------------------------- #

def test_xai_pin_read_fresh_by_process_loaded_without_brain_posture_block(posture_home, monkeypatch):
    """source: spec speak-easy #32 posture brief 2026-12-14 20:20 CST (point 3: GlobalConfig._posture_xai_pin drops its empty-block early return so a process booted before designation reads an xAI pin from disk, and tracks pin changes)"""
    pfile, _cfile = posture_home

    # Running process booted with no brain_posture block at all
    running = C.GlobalConfig()
    assert running.brain_posture == {}

    # Disk designates xAI with a pinned model and house flips to one
    disk = _designate(C.GlobalConfig(), bp.ONE, "xai", model="grok-pinned-1")
    _save_cfg(disk)
    pfile.write_text("one\n", encoding="utf-8")

    assert running.get_model_for_role("chat") == "grok-pinned-1"
    assert running.get_model_for_role("orchestrator") == "grok-pinned-1"
    assert running.get_model_for_worker_role("general") == "grok-pinned-1"

    # Changing the pin on disk is picked up at the next call
    disk2 = _designate(C.GlobalConfig(), bp.ONE, "xai", model="grok-pinned-2")
    _save_cfg(disk2)
    assert running.get_model_for_role("chat") == "grok-pinned-2"

    # Under multi-brain, no config read occurs and normal role model is returned
    pfile.write_text("multi\n", encoding="utf-8")
    reads = []
    monkeypatch.setattr(C.GlobalConfig, "load", classmethod(lambda cls, *a, **k: reads.append(1) or disk2))
    assert running.get_model_for_role("chat") != "grok-pinned-2"
    assert reads == []


# --------------------------------------------------------------------------- #
# Point 7 guards on current(): usability, missing row on disk, readers
# --------------------------------------------------------------------------- #

def test_current_reloads_when_in_memory_row_is_missing_and_updates_home_readers(posture_home):
    """source: spec speak-easy #32 posture brief 2026-12-14 20:20 CST (point 7: a designation whose row the process lacks is not counted as usable; forced_home_name and moves both follow disk changes)"""
    pfile, _cfile = posture_home
    pfile.write_text("one\n", encoding="utf-8")

    disk = _designate(_cfg_with_every_kind(), bp.ONE, "openai_compat")
    _save_cfg(disk)

    # Copy has the brain_posture block naming openai_compat, but lacks its provider row
    running = C.GlobalConfig.load()
    del running.gigwork["providers"]["openai_compat"]
    assert bp.current(running, bp.ONE).provider == "openai_compat"
    assert "openai_compat" in running.gigwork["providers"]

    # When disk changes to anthropic_native, forced_home_name and moves follow it too
    _save_cfg(_designate(_cfg_with_every_kind(), bp.ONE, "anthropic_native"))
    assert bp.forced_home_name(running) == "anthropic_native"
    assert bp.moves(running, "gig:openai_compat") is True
    assert bp.moves(running, "gig:anthropic_native") is False


# --------------------------------------------------------------------------- #
# Review / Posture mends (2026-12-15): way (a) & /brain + /home write-back
# --------------------------------------------------------------------------- #

def test_one_run_seat_agent_keeps_backend_on_flip_to_multi_and_moves_on_tighten(posture_home, tmp_path, monkeypatch):
    """source: owner 2026-12-15 "yes to all" (speak-easy #32, way (a): a seat's run in flight finishes on the provider it was given when flipped back to multi-brain, while a tightening flip to paranoid still moves its next pass)"""
    from tests.helpers import make_agent, make_msg
    from xlii.chat_backend import resolve_gig_backend

    pfile, _cfile = posture_home
    pfile.write_text("one\n", encoding="utf-8")

    # Home is anthropic_native; seat wants gemini_native; one-brain is openai_compat; paranoid is bedrock_native.
    cfg = _designate(
        _designate(_cfg_with_every_kind(home="anthropic_native"), bp.ONE, "openai_compat"),
        bp.PARANOID,
        "bedrock_native",
    )
    _save_cfg(cfg)
    running = C.GlobalConfig.load()

    # Build a one-run agent as a seat run does (not bound via session_boot)
    agent = make_agent(tmp_path, cfg=running)
    agent.chat_backend = resolve_gig_backend(running, "gemini_native")
    assert agent.chat_backend.label == "openai_compat"
    seen: list[str] = []
    monkeypatch.setattr(
        agent,
        "_stream_orchestrator_iteration",
        lambda *a, **k: (seen.append(agent.chat_backend.label), (make_msg("ok", None), None, False))[1],
    )

    # Flip back to multi-brain: one-run agent keeps openai_compat (never jumps to home's anthropic_native)
    pfile.write_text("multi\n", encoding="utf-8")
    agent.run_turn("pass 1 after flip to multi")
    assert seen == ["openai_compat"]
    assert agent.chat_backend.label == "openai_compat"

    # Even if home cannot boot (no xAI keys), flipping to multi-brain must not fail the in-flight run
    running.home = {}
    running.keys = []
    agent.run_turn("pass 2 with unbootable home")
    assert seen == ["openai_compat", "openai_compat"]

    # Tightening flip to paranoid MUST still move the one-run agent at its next pass
    pfile.write_text("paranoid\n", encoding="utf-8")
    agent.run_turn("pass 3 after flip to paranoid")
    assert seen == ["openai_compat", "openai_compat", "bedrock_native"]
    assert agent.chat_backend.label == "bedrock_native"

    # Flipping back to multi-brain again still keeps the one-run agent where it is (not promoted to a session)
    pfile.write_text("multi\n", encoding="utf-8")
    agent.run_turn("pass 4 back to multi")
    assert seen == ["openai_compat", "openai_compat", "bedrock_native", "bedrock_native"]


def test_one_run_agent_on_xai_plane_keeps_plane_on_flip_to_multi(posture_home, tmp_path, monkeypatch):
    """source: owner 2026-12-15 "yes to all" (speak-easy #32, way (a): a one-run agent started under one-brain -> xai stays on xAI's plane when flipped back to multi-brain rather than rebinding to a foreign home)"""
    import xlii.session_boot as sb
    from tests.helpers import make_agent, make_msg

    pfile, _cfile = posture_home
    pfile.write_text("one\n", encoding="utf-8")
    cfg = _designate(_cfg_with_every_kind(home="anthropic_native"), bp.ONE, "xai")
    cfg.keys = [{"api_key": "xai-test-key", "label": "primary"}]
    _save_cfg(cfg)
    running = C.GlobalConfig.load()
    boot = sb.boot_session_pool(running)

    agent = make_agent(tmp_path, cfg=running)
    agent.pool, agent.chat_backend = boot.pool, None
    monkeypatch.setattr(agent, "_stream_orchestrator_iteration", lambda *a, **k: (make_msg("ok", None), None, False))

    agent.run_turn("pass 1 under one->xai")
    assert agent.chat_backend is None

    # Flip back to multi-brain: one-run agent stays on xAI's plane, does NOT rebind to anthropic_native
    pfile.write_text("multi\n", encoding="utf-8")
    agent.run_turn("pass 2 after flip to multi")
    assert agent.chat_backend is None and agent.pool is boot.pool


def test_slash_brain_handler_does_not_write_older_designation_or_unrelated_provider_row_back(posture_home, tmp_path, monkeypatch):
    """source: spec speak-easy #32 posture brief 2026-12-15 06:40 CST (section B: /brain uses flip_session with no copy lines, so another process's later designation and unrelated provider row survive a session save)"""
    import json

    from xlii.repl_cmds import brain as brain_cmd

    pfile, cfile = posture_home
    monkeypatch.setattr("xlii.power.audit", lambda actor, decision: None)

    initial = _designate(_cfg_with_every_kind(home="anthropic_native"), bp.ONE, "openai_compat")
    _save_cfg(initial)
    live = C.GlobalConfig.load()
    state, agent, printed = _make_turn_state(tmp_path, live)
    console = SimpleNamespace(print=lambda *a, **k: printed.append(str(a[0])))

    # Another process designates anthropic_native and updates an unrelated provider row (gemini_native)
    other1 = C.GlobalConfig.load()
    _designate(other1, bp.ONE, "anthropic_native")
    other1.gigwork["providers"]["gemini_native"]["model"] = "gemini-disk-v2"
    other1.save()

    # Session flips via the real /brain handler -> moves to anthropic_native without dirtying its merge base
    brain_cmd.h_brain("/brain one", {"console": console, "state": state})
    assert agent.chat_backend is not None and agent.chat_backend.label == "anthropic_native"

    # Another process now designates gemini_native and updates gemini_native again
    other2 = C.GlobalConfig.load()
    _designate(other2, bp.ONE, "gemini_native")
    other2.gigwork["providers"]["gemini_native"]["model"] = "gemini-disk-v3"
    other2.save()

    # Session saves an unrelated setting: neither the designation nor gemini_native's row is written back
    live.model = "session-unrelated-setting"
    live.save()
    on_disk = json.loads(cfile.read_text(encoding="utf-8"))
    assert on_disk["brain_posture"] == {"one": {"provider": "gemini_native"}}
    assert on_disk["gigwork"]["providers"]["gemini_native"]["model"] == "gemini-disk-v3"
    assert on_disk["model"] == "session-unrelated-setting"

    # flip_session(..., busy=True) flips the file without rebinding the live session
    before_backend = agent.chat_backend
    lines = bp.flip_session(bp.MULTI, agent=agent, state=state, actor="human", busy=True)
    assert bp.brain_posture() == bp.MULTI
    assert agent.chat_backend is before_backend
    assert lines and "multi-brain" in lines[0]


def test_slash_home_handler_adopts_into_merge_base_so_later_save_does_not_clobber_gigwork(posture_home, tmp_path):
    """source: spec speak-easy #32 posture brief 2026-12-15 06:40 CST (section B: /home uses GlobalConfig.adopt_from so a later session save keeps another process's gigwork row and posture changes)"""
    import copy
    import json

    from xlii.repl_cmds import file_tab

    _pfile, cfile = posture_home
    initial = _cfg_with_every_kind(home="openai_compat")
    _save_cfg(initial)
    live = C.GlobalConfig.load()
    shallow = copy.copy(live)
    state, agent, printed = _make_turn_state(tmp_path, live)
    console = SimpleNamespace(print=lambda *a, **k: printed.append(str(a[0])))

    # Drive the real /home handler to switch home from openai_compat to anthropic_native
    file_tab._cmd_home("/home anthropic_native --yes", {"console": console, "state": state})
    assert agent.chat_backend is not None and agent.chat_backend.label == "anthropic_native"
    # Shallow copy's merge base was not mutated in place
    assert shallow._loaded_snapshot is not live._loaded_snapshot

    # Another process edits a gigwork row and designates one-brain
    other = C.GlobalConfig.load()
    other.gigwork["providers"]["gemini_native"]["model"] = "gemini-after-home"
    _designate(other, bp.ONE, "openai_compat")
    other.save()

    # Session saves an unrelated setting: /home's adopted gigwork must NOT overwrite other's changes
    live.model = "unrelated-after-home"
    live.save()
    on_disk = json.loads(cfile.read_text(encoding="utf-8"))
    assert on_disk["home"]["provider"] == "anthropic_native"
    assert on_disk["gigwork"]["providers"]["gemini_native"]["model"] == "gemini-after-home"
    assert on_disk["brain_posture"] == {"one": {"provider": "openai_compat"}}
    assert on_disk["model"] == "unrelated-after-home"


def test_slash_home_then_does_not_write_an_older_home_back(posture_home, tmp_path):
    """source: spec speak-easy #32 posture brief 2026-12-15 06:40 CST (rule 3: "A process follows the file, and never writes back what it only read.") — ``/home --then`` brings the file's whole home block into the session, a home switched in a terminal since the session opened with it. Left a plain copy, the session's next save took that home for a change of its own and wrote it back over a later switch."""
    import json

    from xlii.repl_cmds import file_tab

    _pfile, cfile = posture_home
    _save_cfg(_cfg_with_every_kind(home="openai_compat"))
    live = C.GlobalConfig.load()
    state, _agent, printed = _make_turn_state(tmp_path, live)
    console = SimpleNamespace(print=lambda *a, **k: printed.append(str(a[0])))

    def switch_home_elsewhere(provider):
        other = C.GlobalConfig.load()
        other.home = {**other.home, "provider": provider}
        other.save()

    switch_home_elsewhere("anthropic_native")           # a terminal, after the session opened
    file_tab._cmd_home("/home --then gemini_native", {"console": console, "state": state})
    assert live.home == {"provider": "anthropic_native", "then": ["gemini_native"]}, printed

    switch_home_elsewhere("bedrock_native")             # a terminal again, after the command
    live.model = "unrelated-after-then"
    live.save()
    on_disk = json.loads(cfile.read_text(encoding="utf-8"))
    assert on_disk["home"] == {"provider": "bedrock_native", "then": ["gemini_native"]}
    assert on_disk["model"] == "unrelated-after-then"


def test_a_flip_whose_move_fails_says_so_and_the_next_turn_tries_again(posture_home, tmp_path, monkeypatch):
    """source: invariant a line the house says to its owner at a flip is true — when the session cannot start on the brain the flip names, the flip stands and the line says the session has not moved and why. It does not say the session keeps its brain until restarted: the check where its next turn starts tries again, refuses the turn while it still cannot, and moves the session once it can."""
    import xlii.home_brain as hb
    from xlii.repl_cmds import brain as brain_cmd

    _pfile, _cfile = posture_home
    monkeypatch.setattr("xlii.power.audit", lambda actor, decision: None)
    _save_cfg(_designate(_cfg_with_every_kind(home="anthropic_native"), bp.ONE, "openai_compat"))
    live = C.GlobalConfig.load()
    state, agent, printed = _make_turn_state(tmp_path, live)
    console = SimpleNamespace(print=lambda *a, **k: printed.append(str(a[0])))
    real_rebind = hb.rebind_session

    def no_boot(agent, cfg, state=None):
        raise RuntimeError("no boot")

    monkeypatch.setattr(hb, "rebind_session", no_boot)
    brain_cmd.h_brain("/brain one", {"console": console, "state": state})
    assert bp.brain_posture() == bp.ONE                         # the flip stands
    assert agent.chat_backend.label == "anthropic_native"       # the session has not moved
    said = printed[-1]
    assert "has not moved" in said and "RuntimeError: no boot" in said
    assert "tries again" in said and "until restarted" not in said

    with pytest.raises(RuntimeError, match="no boot"):          # its next turn: tried again, and refused
        bp.sync_session(agent, live, state=state, console=console)
    assert agent.chat_backend.label == "anthropic_native"

    monkeypatch.setattr(hb, "rebind_session", real_rebind)      # the turn after, with a boot that works
    bp.sync_session(agent, live, state=state, console=console)
    assert agent.chat_backend.label == "openai_compat"


def test_slash_home_takes_a_row_added_elsewhere_and_writes_neither_it_nor_the_home_back(posture_home, tmp_path):
    """source: spec speak-easy #32 posture brief 2026-12-15 06:40 CST (section B: /home sets the values and the merge base together; its test: "another process designates B after the command, the session saves an unrelated setting, and the file still names B") — the home is switched to a provider whose row was added in a terminal after the session opened, so the session starts on it only by taking the file's rows. A terminal then switches the home again and changes that row, and the session's next save, with a row of its own changed, writes its own row and nothing else. With the merge base left out of adopt_from, or the rows left out of what /home adopts, every other test passed."""
    import json

    from xlii.repl_cmds import file_tab

    _pfile, cfile = posture_home
    _save_cfg(_cfg_with_every_kind(home="openai_compat"))
    live = C.GlobalConfig.load()
    state, agent, printed = _make_turn_state(tmp_path, live)
    console = SimpleNamespace(print=lambda *a, **k: printed.append(str(a[0])))

    def elsewhere(change):
        other = C.GlobalConfig.load()
        change(other)
        other.save()

    def add_row(other):                                 # a terminal, after the session opened
        rows = other.gigwork["providers"]
        rows["late_row"] = {**rows["anthropic_native"], "model": "late-v1"}

    elsewhere(add_row)
    file_tab._cmd_home("/home late_row --yes", {"console": console, "state": state})
    assert agent.chat_backend is not None and agent.chat_backend.model == "late-v1", printed
    assert live.home["provider"] == "late_row"

    def switch_and_edit(other):                         # a terminal again, after the command
        other.home = {**other.home, "provider": "bedrock_native"}
        other.gigwork["providers"]["late_row"]["model"] = "late-v2"

    elsewhere(switch_and_edit)
    live.gigwork["providers"]["gemini_native"]["model"] = "set-in-the-session"   # the session's own change
    live.save()
    on_disk = json.loads(cfile.read_text(encoding="utf-8"))
    assert on_disk["home"]["provider"] == "bedrock_native"
    assert on_disk["gigwork"]["providers"]["late_row"]["model"] == "late-v2"
    assert on_disk["gigwork"]["providers"]["gemini_native"]["model"] == "set-in-the-session"


def test_slash_home_undone_leaves_the_file_and_the_session_on_the_old_home_and_writes_nothing_back(posture_home, tmp_path, monkeypatch):
    """source: spec speak-easy #32 posture brief 2026-12-15 06:40 CST (section B: /home sets the values and the merge base together) — the undo of a switch the session could not start on goes the same way: the file and the session's copy are back on the old home and the old row, and the session's next save writes nothing over what a terminal changed since. Nothing ran the undo: with its adoption taken out every test passed, and the session's copy went on naming the home it could not start on."""
    import json

    import xlii.home_brain as hb
    from xlii.repl_cmds import file_tab

    _pfile, cfile = posture_home
    _save_cfg(_cfg_with_every_kind(home="openai_compat"))
    live = C.GlobalConfig.load()
    old_model = live.gigwork["providers"]["anthropic_native"]["model"]
    state, agent, printed = _make_turn_state(tmp_path, live)
    console = SimpleNamespace(print=lambda *a, **k: printed.append(str(a[0])))

    def no_boot(agent, cfg, state=None):
        raise RuntimeError("no boot")

    monkeypatch.setattr(hb, "rebind_session", no_boot)
    file_tab._cmd_home("/home anthropic_native --model tried-model --yes", {"console": console, "state": state})
    assert "switch undone" in printed[-1], printed
    on_disk = json.loads(cfile.read_text(encoding="utf-8"))
    assert on_disk["home"] == {"provider": "openai_compat"}
    assert on_disk["gigwork"]["providers"]["anthropic_native"]["model"] == old_model
    assert live.home == {"provider": "openai_compat"}                           # the session's copy too
    assert live.gigwork["providers"]["anthropic_native"]["model"] == old_model
    assert agent.chat_backend.label == "openai_compat"

    other = C.GlobalConfig.load()                                               # a terminal, afterwards
    other.home = {"provider": "bedrock_native"}
    other.gigwork["providers"]["anthropic_native"]["model"] = "set-in-a-terminal"
    other.save()
    live.model = "unrelated-after-undo"
    live.save()
    on_disk = json.loads(cfile.read_text(encoding="utf-8"))
    assert on_disk["home"] == {"provider": "bedrock_native"}
    assert on_disk["gigwork"]["providers"]["anthropic_native"]["model"] == "set-in-a-terminal"
    assert on_disk["model"] == "unrelated-after-undo"
