"""Brain posture F2 — honesty (proposals/one-provider.md, speak-easy #32):
the m · 1 · p face pill, status line and chrome across faces, Point 4 room
label fix, Mojo's house map and seat [house] block, forced receipts, daily
brain test for designations + paranoid background skip, and the Config
settings picker for one-brain and paranoid providers."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.test_brain_posture import _cfg_with_every_kind, _designate
from xlii import brain_posture as bp
from xlii import config as C

ROOT = Path(__file__).resolve().parent.parent


def _cfg(home: str = "") -> C.GlobalConfig:
    cfg = _cfg_with_every_kind(home=home)
    cfg.gigwork["providers"]["ollama"] = {
        "kind": "openai_compat",
        "base_url": "http://127.0.0.1:11434/v1",
        "api_key_env": "OLLAMA_API_KEY",
        "model": "llama3",
        "key_optional": True,
    }
    return cfg


@pytest.fixture()
def f2_home(tmp_path, monkeypatch):
    pfile = tmp_path / "brain_posture"
    cfile = tmp_path / "config.json"
    monkeypatch.setattr(bp, "_posture_path", lambda: pfile)
    monkeypatch.setattr(C, "GLOBAL_CONFIG_DIR", tmp_path)
    monkeypatch.setattr(C, "GLOBAL_CONFIG_FILE", cfile)
    monkeypatch.setenv("KIMI_TEST_KEY", "test-key")
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    return pfile, cfile


# --------------------------------------------------------------------------- #
# 1. status line, chrome & Point 4 room label
# --------------------------------------------------------------------------- #

def test_status_line_and_profile_bar_show_posture_while_forced_and_hide_on_multi(f2_home):
    """source: spec proposals/one-provider.md (F2 gate: the status line reads the posture for as long as the state file exists, in every face; multi-brain is unmarked)"""
    from xlii import status as st

    pfile, _ = f2_home
    cfg = _designate(_designate(_cfg(), bp.ONE, "openai_compat"), bp.PARANOID, "ollama")
    state = SimpleNamespace(cfg=cfg, agent=None, persona=None, scratch=False, no_sync=False,
                            howto_mode=False, freeball=False, yolo=False)

    # multi-brain: unmarked
    assert st.brain_posture_segment(cfg) == ""
    assert not any("one-brain" in s["text"] or "paranoid" in s["text"] for s in st.profile_bar_segments(state))

    # one-brain: visible in segment and profile bar
    pfile.write_text("one\n", encoding="utf-8")
    assert st.brain_posture_segment(cfg) == "one-brain → openai_compat"
    texts = [s["text"] for s in st.profile_bar_segments(state)]
    assert "one-brain → openai_compat" in texts

    # paranoid: visible with error/warning emphasis
    pfile.write_text("paranoid\n", encoding="utf-8")
    assert st.brain_posture_segment(cfg) == "paranoid → ollama"
    segs = {s["text"]: s["style"] for s in st.profile_bar_segments(state)}
    assert segs["paranoid → ollama"] == "cost_over"

    # forced with nothing designated
    cfg_none = _cfg_with_every_kind()
    assert st.brain_posture_segment(cfg_none) == "paranoid → undesignated"


def test_point4_model_seat_room_drops_pin_on_label_after_brain_one(f2_home, monkeypatch):
    """source: spec speak-easy #32 posture brief 2026-12-14 20:20 CST (point 4: /brain one in a model:<id> seat's room drops the seat's model pin and shows the designated model that answers)"""
    from xlii import status as st
    from xlii.repl_cmds import switch
    from xlii.roster import Seat

    pfile, _ = f2_home
    cfg = _designate(_cfg(), bp.ONE, "openai_compat")
    cfg.gigwork["providers"]["openai_compat"]["model"] = "kimi-k2-forced"
    seat = Seat(name="scout", role="scout", brain="model:grok-4-pinned")
    monkeypatch.setattr("xlii.roster.load_roster", lambda: SimpleNamespace(seats={"scout": seat}))

    agent = SimpleNamespace(chat_backend=None, model_override=None, cfg=cfg, session=SimpleNamespace(conversational=True))
    state = SimpleNamespace(persona=SimpleNamespace(name="scout"), cfg=cfg, agent=agent, _home_chat_backend=None)

    # Under multi-brain: entering scout's room pins grok-4-pinned
    switch._apply_seat_brain(state, agent, state.persona)
    assert agent.model_override == "grok-4-pinned"
    assert st.model(state) == "grok-4-pinned"

    # Flip to one-brain and reseat: old model pin clears, label shows designated model
    pfile.write_text("one\n", encoding="utf-8")
    switch.reseat_after_rebind(state, agent)
    assert agent.model_override is None
    assert agent.chat_backend is not None and agent.chat_backend.label == "openai_compat"
    assert st.model(state) == "kimi-k2-forced"


def test_a_rebind_in_a_room_clears_only_the_pin_the_seats_own_brain_set(f2_home, monkeypatch):
    """source: spec speak-easy #32 posture brief 2026-12-14 20:20 CST (point 4: /brain one in a model:<id> seat's room keeps the pin on the label) — review 2026-12-15: the clearing was wider than point 4, and a pin set by a persona's own loadout was lost at any /brain, /home or pill press in its room, under multi-brain as well"""
    from xlii.repl_cmds import switch
    from xlii.roster import Seat

    pfile, _ = f2_home
    cfg = _designate(_cfg(home="anthropic_native"), bp.ONE, "openai_compat")
    seats = {"scout": Seat(name="scout", role="scout", brain="model:grok-4-pinned"),
             "clerk": Seat(name="clerk", role="clerk", brain="gig:gemini_native")}
    monkeypatch.setattr("xlii.roster.load_roster", lambda: SimpleNamespace(seats=seats))

    def room(who: str, *, loadout_pin: str, flip_to: str):
        pfile.write_text("multi\n", encoding="utf-8")
        agent = SimpleNamespace(chat_backend=None, model_override=None, cfg=cfg,
                                session=SimpleNamespace(conversational=True))
        state = SimpleNamespace(persona=SimpleNamespace(name=who), cfg=cfg, agent=agent, _home_chat_backend=None)
        switch._apply_seat_brain(state, agent, state.persona)      # entering the room
        if loadout_pin:
            agent.model_override = loadout_pin                     # the persona's loadout pins its model, after the brain step
        pfile.write_text(flip_to + "\n", encoding="utf-8")
        switch.reseat_after_rebind(state, agent)                   # what /brain, /home and the pill call after their rebind
        return agent.model_override

    # a persona that is not a seat: the pin is its loadout's, whatever the house does
    assert room("muse", loadout_pin="grok-loadout-pin", flip_to="multi") == "grok-loadout-pin"
    assert room("muse", loadout_pin="grok-loadout-pin", flip_to="one") == "grok-loadout-pin"
    # a seat on a gig brain whose persona pins a model
    assert room("clerk", loadout_pin="grok-loadout-pin", flip_to="multi") == "grok-loadout-pin"
    # point 4 itself: the pin the seat's own brain set goes while the posture moves the room, and comes back
    assert room("scout", loadout_pin="", flip_to="one") is None
    assert room("scout", loadout_pin="", flip_to="multi") == "grok-4-pinned"


def test_single_model_designated_provider_says_every_rung_is_that_model(f2_home):
    """source: spec proposals/one-provider.md (F2 gate: a run on a single-model provider says every rung is that model)"""
    pfile, _ = f2_home
    cfg = _designate(_cfg(), bp.ONE, "openai_compat")
    cfg.gigwork["providers"]["openai_compat"]["model"] = "solo-model-7b"
    cfg.gigwork["providers"]["openai_compat"].pop("models", None)
    pfile.write_text("one\n", encoding="utf-8")

    lines = bp.status_lines(cfg)
    assert lines[0] == "brain posture: one-brain → openai_compat"
    assert any("every rung: solo-model-7b" in ln for ln in lines)


# --------------------------------------------------------------------------- #
# 2. receipts: forced + asked beside provider/model/spec
# --------------------------------------------------------------------------- #

def test_receipt_of_forced_run_names_both_brains_and_keeps_core_keys(f2_home):
    """source: spec proposals/one-provider.md (F2 gate: a receipt of a forced run names both brains; forced and asked sit beside farm.JobResult.brain's three keys; atlas destinations never enter)"""
    from xlii.brains import backend_brain, receipt_brain_for
    from xlii.chat_backend import resolve_gig_backend
    from xlii.farm import JobResult, brain_line, receipt_brain

    pfile, _ = f2_home
    cfg = _designate(_designate(_cfg(), bp.ONE, "openai_compat"), bp.PARANOID, "ollama")
    cfg.gigwork["providers"]["openai_compat"]["model"] = "kimi-k2"

    # Under multi-brain: core three keys only
    b_multi = resolve_gig_backend(cfg, "anthropic_native")
    rec_multi = receipt_brain_for(backend_brain(b_multi, cfg, b_multi.model), b_multi.model, cfg, backend=b_multi)
    assert "forced" not in rec_multi and "asked" not in rec_multi
    assert rec_multi["provider"] and rec_multi["model"]

    # Under one-brain: gig:anthropic_native moves to openai_compat; receipt carries both brains
    pfile.write_text("one\n", encoding="utf-8")
    b_one = resolve_gig_backend(cfg, "anthropic_native")
    rec_one = receipt_brain_for(backend_brain(b_one, cfg, b_one.model), b_one.model, cfg, backend=b_one)
    assert rec_one["model"] == "kimi-k2"
    assert rec_one["forced"] == "one-provider"
    assert rec_one["asked"] == "gig:anthropic_native"

    # Round-trip through farm.JobResult & receipt_brain drops stray/private keys like destinations
    wire_clean = receipt_brain({**rec_one, "destination": "123 Secret St"})
    assert wire_clean == rec_one and "destination" not in wire_clean
    jr = JobResult.from_dict({"id": "job-1", "status": "done", "node": "desk", "job": "ask", "brain": wire_clean})
    assert jr.brain == rec_one
    rendered = brain_line(jr)
    assert "kimi-k2" in rendered and "forced: one-provider" in rendered and "asked gig:anthropic_native" in rendered

    # Under paranoid: forced reads "paranoid"
    pfile.write_text("paranoid\n", encoding="utf-8")
    b_par = resolve_gig_backend(cfg, "anthropic_native")
    rec_par = receipt_brain_for(backend_brain(b_par, cfg, b_par.model), b_par.model, cfg, backend=b_par)
    assert rec_par["forced"] == "paranoid" and rec_par["asked"] == "gig:anthropic_native"


@pytest.fixture()
def seat_house(tmp_path, monkeypatch):
    """A scratch house for whole seat runs: the roster, the posture file and the boards under tmp_path."""
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("KIMI_TEST_KEY", "test-key")
    monkeypatch.delenv("XLII_BRAIN_POSTURE", raising=False)
    monkeypatch.delenv("XLII_HOUSE_METER", raising=False)
    return tmp_path


def _seat_cfg(tmp_path, *, home: str = "anthropic_native"):
    """A house whose home is *home* ("" for xAI), one-brain designated to openai_compat."""
    from tests.test_brain_posture import _KIND_ROWS
    from tests.test_seat_run import _cfg as _run_cfg

    cfg = _run_cfg(tmp_path)
    cfg.gigwork = {"providers": {name: dict(row) for name, row in _KIND_ROWS.items()}}
    cfg.home = {"provider": home} if home else {}
    cfg.brain_posture = {}
    return _designate(cfg, bp.ONE, "openai_compat")


def _seat_run_receipt(tmp_path, monkeypatch, cfg, seat: str, *, during=None):
    """One real ``run_seat_ticket`` for *seat*. The one-shot is a stand-in that picks the seat's backend
    with the calls the real one makes (``cmds/sessions/ask.run_persona_oneshot``), and the real ledger
    hook reports the turn. *during* runs while the turn is on its way. Returns the receipt's brain and
    the ledger's line for the turn."""
    from tests.test_seat_run import _ticket
    from xlii import brain_ledger
    from xlii.chat_backend import home_is_xai, resolve_home_backend
    from xlii.job_board import JobBoard
    from xlii.roster import seat_brain_backend, seat_brain_model
    from xlii.seat_run import run_seat_ticket

    ledger: list = []
    monkeypatch.setattr(brain_ledger, "append_lines", lambda lines, **kw: ledger.extend(lines) or len(lines))
    board = JobBoard(tmp_path / f"board-{seat}-{len(list(tmp_path.glob('board-*')))}")
    board.ensure()
    ticket = _ticket(assignee=seat, task="say hello")
    board.post(ticket)

    def oneshot(persona, task, **kw):
        backend = seat_brain_backend(seat, cfg)
        seat_model = seat_brain_model(seat, cfg) if backend is None else None
        if backend is None and not home_is_xai(cfg) and not seat_model:
            backend = resolve_home_backend(cfg)
        agent = SimpleNamespace(session=SimpleNamespace(seat_name=seat, door_surface="repl"),
                                chat_backend=backend, cfg=cfg, project=None, lab_project=None)
        kw["on_agent"](agent)
        if during is not None:
            during()
        model = str(getattr(backend, "model", "") or seat_model or "")
        stats = SimpleNamespace(orch=SimpleNamespace(model=model, prompt_tokens=10, completion_tokens=5),
                                workers=None, judges=None, tier="", effort=None)
        brain_ledger.record_agent_turn(agent, stats)
        return "Hello. Done."

    result = run_seat_ticket(ticket, cfg, board=board, oneshot=oneshot)
    assert result.status == "done"
    return result.brain, next(ln for ln in ledger if ln.get("role") == "orch")


_SEAT = {"cap": "worker", "hire": "read"}


def test_a_forced_receipt_of_a_seat_on_the_homes_brain_names_the_home_it_asked_for(seat_house, monkeypatch):
    """source: spec proposals/one-provider.md (F2 gate: a receipt of a forced run names both brains; decision 4: it keeps the brain the seat asked for beside it) — review 2026-12-15 (speak-easy #32): for a seat on the home's brain, and for a session's own turn in the ledger, the designated provider was named as the brain asked for"""
    from tests.test_seat_run import _roster

    _roster({"writer": {**_SEAT, "brain": "home"}, "scout": {**_SEAT, "brain": "gig:gemini_native"},
             "clerk": {**_SEAT, "brain": "gig:openai_compat"}})
    cfg = _seat_cfg(seat_house)
    bp._posture_path().write_text("one\n", encoding="utf-8")

    brain, line = _seat_run_receipt(seat_house, monkeypatch, cfg, "writer")
    assert brain["provider"] == "openai_compat" and brain["forced"] == "one-provider"
    assert brain["asked"] == "gig:anthropic_native"            # the home it asked for, by name
    assert line["forced"] == "one-provider" and line["asked"] == "gig:anthropic_native"

    brain, _line = _seat_run_receipt(seat_house, monkeypatch, cfg, "scout")
    assert brain["asked"] == "gig:gemini_native"               # a seat with a brain of its own: as it was
    brain, _line = _seat_run_receipt(seat_house, monkeypatch, cfg, "clerk")
    assert brain["asked"] == "gig:openai_compat"               # a seat that names the designated provider did ask for it

    xai_home = _seat_cfg(seat_house, home="")
    brain, line = _seat_run_receipt(seat_house, monkeypatch, xai_home, "writer")
    assert brain["provider"] == "openai_compat" and brain["asked"] == "xai" and line["asked"] == "xai"


def test_a_run_that_left_before_the_house_was_forced_is_not_stamped_forced(seat_house, monkeypatch):
    """source: invariant a receipt says a run was forced only when the posture chose its brain: a run already on its way when the house is flipped finishes on the brain it was given, and its receipt says no more than that — review 2026-12-15 (speak-easy #32): such a run was filed as "served by gemini_native (forced: one-provider)" """
    from tests.test_seat_run import _roster

    _roster({"scout": {**_SEAT, "brain": "gig:gemini_native"}, "pinned": {**_SEAT, "brain": "model:grok-4"}})
    cfg = _seat_cfg(seat_house)
    pfile = bp._posture_path()

    # the run leaves under multi-brain; the owner flips to one-brain before it is filed
    pfile.write_text("multi\n", encoding="utf-8")
    brain, line = _seat_run_receipt(seat_house, monkeypatch, cfg, "scout",
                                    during=lambda: pfile.write_text("one\n", encoding="utf-8"))
    assert brain == {"provider": "gemini_native", "model": "gemini-3-pro", "spec": "gig:gemini_native"}
    assert "forced" not in line and "asked" not in line

    # the same for a run on xAI's own plane, which holds no backend to carry a mark
    pfile.write_text("multi\n", encoding="utf-8")
    brain, line = _seat_run_receipt(seat_house, monkeypatch, cfg, "pinned",
                                    during=lambda: pfile.write_text("one\n", encoding="utf-8"))
    assert brain["provider"] == "xai" and "forced" not in brain and "forced" not in line

    # a run the posture did move goes on saying so after the house is flipped back
    pfile.write_text("one\n", encoding="utf-8")
    brain, line = _seat_run_receipt(seat_house, monkeypatch, cfg, "scout",
                                    during=lambda: pfile.write_text("multi\n", encoding="utf-8"))
    assert (brain["provider"], brain["forced"], brain["asked"]) == ("openai_compat", "one-provider", "gig:gemini_native")
    assert line["forced"] == "one-provider"

    # and a house forced to xAI itself: a run on xAI's plane is on the designated provider, and says so
    xai_house = _designate(_seat_cfg(seat_house), bp.ONE, "xai")
    pfile.write_text("one\n", encoding="utf-8")
    brain, line = _seat_run_receipt(seat_house, monkeypatch, xai_house, "pinned")
    assert (brain["provider"], brain["forced"], brain["asked"]) == ("xai", "one-provider", "model:grok-4")
    assert line["forced"] == "one-provider"

    # while a run that left on a provider of its own, before the house was forced to xAI, is not
    pfile.write_text("multi\n", encoding="utf-8")
    brain, line = _seat_run_receipt(seat_house, monkeypatch, xai_house, "scout",
                                    during=lambda: pfile.write_text("one\n", encoding="utf-8"))
    assert brain == {"provider": "gemini_native", "model": "gemini-3-pro", "spec": "gig:gemini_native"}
    assert "forced" not in line and "asked" not in line


def test_a_lent_seats_receipt_under_a_forced_house_names_both_brains(seat_house, monkeypatch):
    """source: spec proposals/one-provider.md (F2 gate: a receipt of a forced run names both brains) — review 2026-12-15 (speak-easy #32): a lent seat's run writes its receipt in a place of its own, and no test reached it; built without the run's backend it lost both, and every test passed"""
    from tests.test_seat_run import _roster, _ticket
    from xlii.farm import KIND_MARKET
    from xlii.job_board import JobBoard
    from xlii.seat_run import run_seat_ticket

    _roster({"writer": {"persona": "writer", **_SEAT, "brain": "pool"}})
    cfg = _seat_cfg(seat_house)
    bp._posture_path().write_text("one\n", encoding="utf-8")
    board = JobBoard(seat_house / "board-lent")
    board.ensure()
    ticket = _ticket(borrowed=True, kind=KIND_MARKET)
    board.post(ticket)
    given: list = []

    class Worker:
        def run(self, task, extra_messages=None, should_stop=None, max_iterations=None):
            return "lent-ok", SimpleNamespace(model=given[0].model)

    def factory(cfg, project, backend):
        given.append(backend)
        return Worker()

    result = run_seat_ticket(ticket, cfg, oneshot=lambda *a, **k: "", worker_factory=factory, board=board)
    assert result.status == "done" and given[0].label == "openai_compat"
    assert (result.brain["provider"], result.brain["forced"], result.brain["asked"]) == (
        "openai_compat", "one-provider", "gig:anthropic_native")


# --------------------------------------------------------------------------- #
# 3. Mojo's house_map and seat run [house] block
# --------------------------------------------------------------------------- #

def test_house_map_and_seat_ask_include_brain_posture_and_invalidate_on_flip(f2_home):
    """source: spec proposals/one-provider.md (F2: Mojo's own picture — house_map and each seat run's [house] block — reflects the active brain posture)"""
    from xlii import house_map as hm
    from xlii.farm import Ticket
    from xlii.seat_run import seat_ask

    pfile, _ = f2_home
    cfg = _designate(_cfg(), bp.ONE, "openai_compat")
    cfg.gigwork["providers"]["openai_compat"]["model"] = "kimi-solo"
    cfg.save()
    hm._CACHE.clear()

    # Multi-brain: no brain posture line
    m_multi = hm.current()
    assert m_multi.brain_posture == ""
    assert "brain posture:" not in hm.compact(m_multi)
    ticket = Ticket(id="t1", job="ask", task="check the inbox")
    assert "brain posture" not in seat_ask(ticket)

    # Flip to one-brain: house_map.current() invalidates, compact and seat_ask both name posture
    pfile.write_text("one\n", encoding="utf-8")
    m_one = hm.current()
    assert "one-brain → openai_compat" in m_one.brain_posture
    assert "every rung: kimi-solo" in m_one.brain_posture
    assert "brain posture: one-brain → openai_compat" in hm.compact(m_one)
    asked = seat_ask(ticket)
    assert "[house] brain posture is one-brain → openai_compat" in asked


# --------------------------------------------------------------------------- #
# 4. Daily brain test for designations + paranoid background skip
# --------------------------------------------------------------------------- #

def test_daily_brain_test_checks_designations_and_reports_failing_failsafe_in_sitting_note(f2_home, monkeypatch, tmp_path):
    """source: spec proposals/one-provider.md (F2 gate: a designated provider that stops answering is said by the brain test before any flip needs it)"""
    from xlii import brain_test as bt

    pfile, _ = f2_home
    monkeypatch.setattr(bt, "_house_dir", lambda: tmp_path / "house")
    cfg = _designate(_designate(_cfg(home="anthropic_native"), bp.ONE, "openai_compat"), bp.PARANOID, "ollama")

    tested: list[str] = []

    def fake_send_home(c, m):
        tested.append("home")

    def fake_send_prov(c, provider, model):
        tested.append(provider)
        if provider == "openai_compat":
            raise RuntimeError("key refused: 401")
        return "llama3"

    res = bt.tick(cfg, now=1_800_000_000.0, send=fake_send_home, send_provider=fake_send_prov)
    assert res is not None and res.cls == bt.OK
    assert tested == ["home", "openai_compat", "ollama"]
    des = bt.designation_results()
    assert des["one"].provider == "openai_compat" and des["one"].cls != bt.OK
    assert des["paranoid"].provider == "ollama" and des["paranoid"].cls == bt.OK

    # Failing designated provider surfaces in failing() and sitting_note() before any flip
    fails = [who for who, _ in bt.failing(now=1_800_000_010.0)]
    assert "one-brain (openai_compat)" in fails
    note = bt.sitting_note(now=1_800_000_010.0, mark=True)
    assert "one-brain (openai_compat)" in note


def test_paranoid_skips_background_brain_tests_to_other_providers_while_manual_run_still_goes_out(f2_home, monkeypatch, tmp_path):
    """source: owner 2026-12-13 (proposals/one-provider.md settled #5: paranoid skips background brain tests to other providers with a line saying so; a run a person starts still goes out)"""
    from xlii import brain_test as bt

    pfile, _ = f2_home
    monkeypatch.setattr(bt, "_house_dir", lambda: tmp_path / "house")
    cfg = _designate(_designate(_cfg(home="anthropic_native"), bp.ONE, "openai_compat"), bp.PARANOID, "ollama")
    pfile.write_text("paranoid\n", encoding="utf-8")

    tested: list[str] = []
    logs: list[str] = []
    res = bt.tick(
        cfg,
        now=1_800_000_000.0,
        send=lambda c, m: tested.append("home"),
        send_provider=lambda c, p, m: (tested.append(p), "llama3")[1],
        log=logs.append,
    )
    assert res is not None and res.provider == "ollama" and res.cls == bt.OK
    assert tested == ["ollama"]
    assert any("skipping background test of home (anthropic_native)" in ln for ln in logs)
    assert any("skipping background test of one-brain (openai_compat)" in ln for ln in logs)

    # Person-started run_test() still goes out under paranoid
    manual: list[str] = []
    mres = bt.run_test(cfg, send=lambda c, m: manual.append("home"), now=1_800_000_020.0)
    assert mres is not None and mres.cls == bt.OK and manual == ["home"]


def test_under_paranoid_the_daily_brain_test_is_asked_once_a_day_not_at_every_pass(f2_home, monkeypatch, tmp_path):
    """source: spec proposals/one-provider.md (decision 7: both designations ride the daily brain test) — review 2026-12-15 (speak-easy #32): under paranoid, with a paranoid provider that is not the home, the daemon's hourly pass asked the provider at every pass: whether a test is owed was read from the home's kept result, which paranoid never writes"""
    from xlii import brain_test as bt

    pfile, _ = f2_home
    monkeypatch.setattr(bt, "_house_dir", lambda: tmp_path / "house")
    cfg = _designate(_designate(_cfg(home="anthropic_native"), bp.ONE, "openai_compat"), bp.PARANOID, "ollama")
    pfile.write_text("paranoid\n", encoding="utf-8")
    t0 = 1_800_000_000.0
    asked: list[str] = []
    logs: list[str] = []
    down: set[str] = set()

    def an_hourly_pass(hour: float):
        def send_provider(c, provider, model):
            asked.append(provider)
            if provider in down:
                raise ConnectionRefusedError("refused")
            return "a-model"

        return bt.tick(cfg, now=t0 + 3600.0 * hour, send=lambda c, m: asked.append("home"),
                       send_provider=send_provider, log=logs.append)

    for hour in range(24):                     # the daemon's loop, a day of it
        an_hourly_pass(hour)
    assert asked == ["ollama"]                 # asked once, at the day's first pass
    assert len(logs) == 2                      # and the two skips said with it, not at every pass
    assert an_hourly_pass(24) is not None and asked == ["ollama", "ollama"]     # owed again a day on

    # another provider designated: tested at the next pass, not a day later
    _designate(cfg, bp.PARANOID, "openai_native")
    an_hourly_pass(25)
    assert asked[-1] == "openai_native" and bt.designation_results()["paranoid"].cls == bt.OK

    # one that did not answer is asked again at the next pass, as an unreachable home is
    down.add("openai_native")
    an_hourly_pass(49)
    assert bt.designation_results()["paranoid"].cls == bt.UNREACHABLE
    before = len(asked)
    an_hourly_pass(50)
    assert len(asked) == before + 1


# --------------------------------------------------------------------------- #
# 5. Face pill (m · 1 · p) + WS wire
# --------------------------------------------------------------------------- #

def test_face_chrome_and_ws_set_brain_posture_pill_contract(f2_home, monkeypatch):
    """source: spec proposals/one-provider.md (F2: three-stop m · 1 · p pill beside LIVE/DARK in menubar.js, ChromeState carries posture + designations, WS handler flips or refuses cleanly)"""
    from xlii.serve_face.input_mixin import FaceInputMixin
    from xlii.turn_events import ChromeState
    from xlii.ws_protocol import serialize_event

    pfile, _ = f2_home
    cfg = _designate(_cfg(), bp.ONE, "openai_compat")
    cfg.save()
    monkeypatch.setattr("xlii.power.audit", lambda actor, decision: None)

    # ChromeState carries the F2 posture fields
    fields = bp.chrome_fields(cfg)
    ev = serialize_event(ChromeState(**fields))
    assert ev["brain_posture"] == "multi"
    assert ev["brain_posture_one"] == "openai_compat"
    assert ev["brain_posture_paranoid"] == ""
    assert ev["brain_posture_label"] == ""

    # Drive FaceInputMixin.set_brain_posture
    sent: list[dict] = []

    class FakeSession(FaceInputMixin):
        state = None

        def send(self, payload):
            sent.append(payload)

        def chrome_state(self):
            return serialize_event(ChromeState(**bp.chrome_fields(C.GlobalConfig.load())))

    fs = FakeSession()
    fs.set_brain_posture("one")
    assert bp.brain_posture() == bp.ONE
    assert sent[-1]["brain_posture"] == "one"
    assert sent[-1]["brain_posture_label"] == "one-brain → openai_compat"

    # Phone glass gets the posture label only, never provider names
    phone_fields = bp.chrome_fields(cfg, include_providers=False)
    assert phone_fields["brain_posture"] == "one"
    assert phone_fields["brain_posture_label"] == "one-brain"
    assert phone_fields["brain_posture_one"] == "" and phone_fields["brain_posture_paranoid"] == ""

    # Clicking paranoid when undesignated refuses with a warning and snaps pill back to one
    sent.clear()
    fs.set_brain_posture("paranoid")
    assert bp.brain_posture() == bp.ONE
    assert sent[0]["type"] == "meta_message" and sent[0]["level"] == "warn"
    assert "no paranoid provider is designated" in sent[0]["text"]
    assert sent[-1]["brain_posture"] == "one"

    # Verify menubar.js and face.css carry the m · 1 · p pill beside .house-switch
    js = (ROOT / "xlii" / "face_assets" / "js" / "menubar.js").read_text(encoding="utf-8")
    css = (ROOT / "xlii" / "face_assets" / "css" / "face.css").read_text(encoding="utf-8")
    assert "brain-posture-pill" in js and "set_brain_posture" in js
    assert '["multi", "m", "multi-brain"]' in js
    assert '["one", "1", "one-brain"]' in js
    assert '["paranoid", "p", "paranoid"]' in js
    assert ".brain-posture-pill" in css and ".brain-posture-stop" in css


def test_only_the_desk_flips_the_houses_brain_from_the_face():
    """source: spec proposals/one-provider.md (decision 2: flipping is the human's at the desk, like /dark and /live) — review 2026-12-15 (speak-easy #32): the face's guard on the pill's verb had no test; with it taken out every test passed"""
    from xlii.serve_face import FaceServer
    from xlii.serve_face.glass import glass_verb_allowed

    # a phone or a preview sitting through the glass: the verb is not on its list, which fails closed
    assert glass_verb_allowed("set_brain_posture", mode="full")[0] is False
    assert glass_verb_allowed("set_brain_posture", mode="preview")[0] is False

    def face(*, phone_dress: bool):
        flips: list = []
        sent: list = []
        double = type("S", (), {
            "_phone_glass": lambda self: phone_dress,
            "set_brain_posture": lambda self, position: flips.append(position),
            "send": lambda self, msg: sent.append(msg),
            "chrome_state": lambda self: {"type": "chrome_state"},
        })()
        msg = {"type": "set_brain_posture", "position": "multi"}
        FaceServer._dispatch_client_message(double, "set_brain_posture", msg, conn_glass=False, mode="full")
        return flips, sent

    # this machine's own face in phone dress: refused where the verb lands, and the pill is put back
    flips, sent = face(phone_dress=True)
    assert flips == [] and sent[0]["type"] == "error" and "desk-only" in sent[0]["message"]
    assert sent[-1] == {"type": "chrome_state"}
    # the desk's face: the flip goes through
    flips, sent = face(phone_dress=False)
    assert flips == ["multi"] and sent == []


def test_the_pills_flip_moves_the_live_session(f2_home, monkeypatch, tmp_path):
    """source: spec proposals/one-provider.md (F1: a flip does to a running session what /home does; F2: the face pill) — review 2026-12-15 (speak-easy #32): the pill's test drove a face with no session, so nothing held the handler to moving one; with its rebind taken out every test passed"""
    from tests.helpers import make_agent, make_msg
    from xlii import home_brain
    from xlii.chat_backend import resolve_home_backend
    from xlii.serve_face.input_mixin import FaceInputMixin

    _pfile, _cfile = f2_home
    _designate(_cfg(home="anthropic_native"), bp.ONE, "openai_compat").save()
    cfg = C.GlobalConfig.load()
    monkeypatch.setattr("xlii.power.audit", lambda actor, decision: None)
    agent = make_agent(tmp_path, cfg=cfg)
    agent.chat_backend = resolve_home_backend(cfg)
    assert agent.chat_backend.label == "anthropic_native"
    sent_to: list = []
    agent._stream_orchestrator_iteration = lambda *a, **k: (
        sent_to.append(k["backend"].label), (make_msg("ok", None), None, False))[1]
    said: list = []

    class Face(FaceInputMixin):
        state = SimpleNamespace(cfg=cfg, agent=agent, project=None, persona=None, pool=None,
                                _home_chat_backend=agent.chat_backend)

        def send(self, payload):
            said.append(payload)

        def chrome_state(self):
            return {"type": "chrome_state"}

    face = Face()
    face.set_brain_posture("one")
    agent.run_turn("hello")
    face.set_brain_posture("multi")
    agent.run_turn("hello")
    assert sent_to == ["openai_compat", "anthropic_native"]   # each turn went where the pill had been put

    # a session that could not be moved is said beside the flip, which stands
    def refuses(agent, cfg, state=None):
        raise RuntimeError("no pool")

    monkeypatch.setattr(home_brain, "rebind_session", refuses)
    said.clear()
    face.set_brain_posture("one")
    assert bp.brain_posture() == bp.ONE
    assert "this session has not moved" in said[0]["text"] and "no pool" in said[0]["text"]


def test_a_face_in_phone_dress_is_sent_the_posture_and_never_a_providers_name(f2_home, tmp_path):
    """source: invariant a face in phone dress is sent the posture and its bare label, never a provider's name, and under multi-brain no label at all (speak-easy #32, the phone's side: "the label only, never the provider's name") — review 2026-12-15: only the helper was tested, never what the server sends; with the phone's dress sent both providers' names every test passed"""
    from tests.test_serve_face import _fake_state
    from xlii.serve_face import FaceServer

    pfile, _ = f2_home
    cfg = _designate(_designate(_cfg(home="anthropic_native"), bp.ONE, "openai_compat"), bp.PARANOID, "ollama")
    server = FaceServer(boot=SimpleNamespace(state=_fake_state(tmp_path)))
    server.send = lambda obj: None
    server.state.cfg = cfg

    def chrome(dress: str, position: str) -> tuple:
        pfile.write_text(position + "\n", encoding="utf-8")
        server.view_posture = dress
        ev = server.chrome_state()
        return ev["brain_posture"], ev["brain_posture_label"], ev["brain_posture_one"], ev["brain_posture_paranoid"]

    assert chrome("desk", "one") == ("one", "one-brain → openai_compat", "openai_compat", "ollama")
    assert chrome("phone", "one") == ("one", "one-brain", "", "")
    assert chrome("phone", "paranoid") == ("paranoid", "paranoid", "", "")
    assert chrome("phone", "multi") == ("multi", "", "", "")      # nothing to show: the badge stays off


# --------------------------------------------------------------------------- #
# 6. Settings picker in FaceConfigPane (Options -> Config...)
# --------------------------------------------------------------------------- #

def test_face_config_pane_picks_one_brain_and_paranoid_providers_and_renders_in_brains_section(f2_home, monkeypatch):
    """source: owner 2026-12-14 (speak-easy #32: 'the one provider will be chosen in the config settings' — FaceConfigPane exposes one-brain provider, strict/lenient mode, and paranoid provider under the Brains section with key validation and audit)"""
    from xlii.config_form import rows_from_pane, sections
    from xlii.panes.face_config import FaceConfigPane

    _pfile, _cfile = f2_home
    cfg = _cfg()
    cfg.save()
    audits: list[str] = []
    monkeypatch.setattr("xlii.power.audit", lambda actor, decision: audits.append(decision))
    monkeypatch.setattr("xlii.panes.face_config._state", lambda: SimpleNamespace(cfg=cfg, agent=None, project=None))

    pane = FaceConfigPane()
    monkeypatch.setattr("xlii.brain_test.test_designation", lambda c, p: "tested: answered")
    rendered = pane.render()
    by_addr = {r.address: r for r in rendered.rows}
    assert "faceconfig://posture_one" in by_addr
    assert "faceconfig://posture_paranoid" in by_addr
    assert ("openai_compat", "openai_compat") in by_addr["faceconfig://posture_one"].choices

    # Appears in the modern Config page under the Brains section
    grouped = dict(sections(rows_from_pane(pane)))
    brain_rids = {r.rid for r in grouped["Brains"]}
    assert {"posture_one", "posture_paranoid"} <= brain_rids

    # Pick openai_compat for one-brain via Face dropdown value
    pane._set("posture:one", "openai_compat")
    if pane._posture_test_thread is not None:
        pane._posture_test_thread.join(timeout=5)
    assert bp.designation(cfg, bp.ONE).provider == "openai_compat"
    assert bp.designation(cfg, bp.ONE).strict is True
    assert C.GlobalConfig.load().brain_posture["one"]["provider"] == "openai_compat"
    assert any("designate one openai_compat" in a for a in audits)

    # Toggle one-brain mode to lenient
    pane._set("posture:one_strict", "lenient")
    assert bp.designation(cfg, bp.ONE).strict is False

    # Pick ollama (keyless local) for paranoid
    pane._set("posture:paranoid", "ollama")
    if pane._posture_test_thread is not None:
        pane._posture_test_thread.join(timeout=5)
    assert bp.designation(cfg, bp.PARANOID).provider == "ollama"

    # Unkeyed provider refuses cleanly with a posture note and leaves designation intact
    monkeypatch.delenv("KIMI_TEST_KEY", raising=False)
    pane._set("posture:one", "anthropic_native")
    assert bp.designation(cfg, bp.ONE).provider == "openai_compat"
    assert "KIMI_TEST_KEY" in pane._posture_notice

    # Clearing one-brain designation via empty value removes it from config (under multi-brain)
    pane._set("posture:one", "")
    assert bp.designation(cfg, bp.ONE) is None
    assert "one" not in C.GlobalConfig.load().brain_posture


def test_enter_on_the_pickers_row_cycles_pending_choice_past_unkeyed_providers_until_confirmed(f2_home, monkeypatch):
    """source: owner 2026-12-14 "the one provider will be chosen in the config settings and onboarding too would be a good place." (speak-easy #32, C c: terminal Enter cycles a pending choice skipping unkeyed providers with zero writes/audits until the designate confirm row beneath is entered)"""
    from xlii.panes.face_config import FaceConfigPane, _posture_choices

    _pfile, _cfile = f2_home
    cfg = _cfg(home="anthropic_native")                      # no xAI keys in this house
    cfg.gigwork["providers"]["bedrock_native"]["api_key_env"] = "NO_SUCH_KEY_FOR_THIS_TEST"
    monkeypatch.delenv("NO_SUCH_KEY_FOR_THIS_TEST", raising=False)
    cfg.save()
    audits: list[str] = []
    monkeypatch.setattr("xlii.power.audit", lambda actor, decision: audits.append(decision))
    monkeypatch.setattr("xlii.brain_test.test_designation", lambda c, p: "tested: answered")
    monkeypatch.setattr("xlii.panes.face_config._state", lambda: SimpleNamespace(cfg=cfg, agent=None, project=None))

    pane = FaceConfigPane()
    pane.render()
    ring = [v for v, _ in _posture_choices(cfg, "posture:one")[0]]
    assert ring[:4] == ["", "xai", "anthropic_native", "bedrock_native"]
    seen = []
    for _ in ring:                                           # Enter cycles pending choice only, never designates
        pane._cycle("posture:one")
        seen.append(pane._posture_pending.get(bp.ONE, ""))
    assert bp.designation(C.GlobalConfig.load(), bp.ONE) is None
    assert audits == []                                      # zero audits during intermediate presses
    can_be = [p for p in ring if p not in ("xai", "bedrock_native")]
    assert seen[: len(can_be)] == can_be[1:] + [""]          # skips unkeyed xai & bedrock_native
    assert "xai" not in seen and "bedrock_native" not in seen

    # Cycling from anthropic_native passes over bedrock_native -> pending gemini_native, with confirm row beneath
    pane._set("posture:one", "anthropic_native")
    if pane._posture_test_thread is not None:
        pane._posture_test_thread.join(timeout=5)
    audits.clear()
    pane._cycle("posture:one")
    assert pane._posture_pending[bp.ONE] == "gemini_native"
    assert "bedrock_native" in pane._posture_notice and "passed over" in pane._posture_notice
    assert bp.designation(C.GlobalConfig.load(), bp.ONE).provider == "anthropic_native"
    assert audits == []

    # Render shows pending arrow and a confirm row directly beneath; entering it designates ONCE
    rendered = pane.render()
    by_addr = {r.address: r for r in rendered.rows}
    assert "anthropic_native → gemini_native" in by_addr["faceconfig://posture_one"].text
    assert "faceconfig://posture_one_confirm" in by_addr
    assert "designate gemini_native as one-brain" in by_addr["faceconfig://posture_one_confirm"].text
    idx = [i for i, r in enumerate(pane._rows) if r[0] == "posture_one_confirm"][0]
    pane._sel = idx
    assert pane.apply_selection() is True
    if pane._posture_test_thread is not None:
        pane._posture_test_thread.join(timeout=5)
    assert bp.designation(C.GlobalConfig.load(), bp.ONE).provider == "gemini_native"
    assert len(audits) == 1 and "designate one gemini_native" in audits[0]
    assert bp.ONE not in pane._posture_pending


def test_the_picker_moves_the_live_session_when_the_house_is_forced(f2_home, monkeypatch, tmp_path):
    """source: spec proposals/one-provider.md (decision 4: the status line names the posture's provider for as long as it holds) — review 2026-12-15 (speak-easy #32): the picker's rebind moves the live session immediately and reports honestly if it cannot"""
    from tests.helpers import make_agent, make_msg
    from xlii import home_brain
    from xlii import status as st
    from xlii.chat_backend import resolve_home_backend
    from xlii.panes.face_config import FaceConfigPane

    pfile, _cfile = f2_home
    _designate(_cfg(home="anthropic_native"), bp.ONE, "openai_compat").save()
    cfg = C.GlobalConfig.load()
    pfile.write_text("one\n", encoding="utf-8")
    monkeypatch.setattr("xlii.power.audit", lambda actor, decision: None)
    monkeypatch.setattr("xlii.brain_test.test_designation", lambda c, p: "tested: answered")
    agent = make_agent(tmp_path, cfg=cfg)
    agent.chat_backend = resolve_home_backend(cfg)
    state = SimpleNamespace(cfg=cfg, agent=agent, project=None, persona=None, pool=None,
                            _home_chat_backend=agent.chat_backend)
    monkeypatch.setattr("xlii.panes.face_config._state", lambda: state)
    assert agent.chat_backend.label == "openai_compat"

    pane = FaceConfigPane()
    pane.render()
    pane._set("posture:one", "gemini_native")
    if pane._posture_test_thread is not None:
        pane._posture_test_thread.join(timeout=5)
    assert st.brain_posture_segment(cfg) == "one-brain → gemini_native"
    assert agent.chat_backend.label == "gemini_native"          # the session went where the status line says
    sent: list = []
    agent._stream_orchestrator_iteration = lambda *a, **k: (
        sent.append(k["backend"].label), (make_msg("ok", None), None, False))[1]
    agent.run_turn("hello")
    assert sent == ["gemini_native"] and pane._posture_notice == "tested: answered"

    # a session that could not be moved is said on the pane, never passed over in silence
    def refuses(agent, cfg, state=None):
        raise RuntimeError("no pool")

    monkeypatch.setattr(home_brain, "rebind_session", refuses)
    pane._set("posture:one", "openai_compat")
    if pane._posture_test_thread is not None:
        pane._posture_test_thread.join(timeout=5)
    assert bp.designation(cfg, bp.ONE).provider == "openai_compat"          # the designation stands
    assert "this session has not moved" in pane._posture_notice and "no pool" in pane._posture_notice


# --------------------------------------------------------------------------- #
# 7. F2 mends A–D + review notes (2026-12-15)
# --------------------------------------------------------------------------- #

def test_mend_a_pill_and_slash_brain_while_busy_stop_on_paranoid_only(f2_home, monkeypatch, tmp_path):
    """source: owner 2026-12-15 "Stop it" (speak-easy #32, mend A: a flip TO paranoid stops the running turn at once from the pill and /brain paranoid alike; a flip to one-brain or multi-brain stops nothing, lets the turn finish on its backend with a true ledger line, and moves the next turn)"""
    import threading

    from tests.helpers import make_agent, make_msg
    from xlii.brain_ledger import record_agent_turn
    from xlii.chat_backend import resolve_home_backend
    from xlii.repl_cmds import brain as brain_cmd
    from xlii.serve_face.input_mixin import FaceInputMixin

    pfile, _cfile = f2_home
    cfg = _designate(
        _designate(_cfg(home="anthropic_native"), bp.ONE, "openai_compat"),
        bp.PARANOID,
        "ollama",
    )
    cfg.save()
    live = C.GlobalConfig.load()
    monkeypatch.setattr("xlii.power.audit", lambda actor, decision: None)

    agent = make_agent(tmp_path, cfg=live)
    agent.chat_backend = resolve_home_backend(live)
    bp.note_session_bound(agent, live)
    start_backend = agent.chat_backend
    assert start_backend.label == "anthropic_native"

    entered = threading.Event()
    release = threading.Event()
    seen_backends: list = []

    def blocking_stream(*a, **k):
        seen_backends.append(k["backend"])
        if len(seen_backends) == 1:
            entered.set()
            release.wait(timeout=5)
        return make_msg("done", None), None, False

    agent._stream_orchestrator_iteration = blocking_stream
    stops: list[str] = []
    sent: list[dict] = []

    class BusyFace(FaceInputMixin):
        def __init__(self):
            self._busy = threading.Event()
            self._agent_running = threading.Event()
            self._turn_cancelled = threading.Event()
            self._seat_turns = {}
            self._oneshot_agent = None
            self.state = SimpleNamespace(cfg=live, agent=agent, project=None, persona=None, pool=None,
                                         _home_chat_backend=start_backend)

        def send(self, payload):
            sent.append(payload)

        def chrome_state(self):
            return {"type": "chrome_state", **bp.chrome_fields(live)}

        def cancel(self):
            stops.append("face-cancel")

    face = BusyFace()
    # Face allows /brain while an agent turn is running (and TUI does when textual is installed)
    assert face._allowed_while_agent("/brain paranoid") is True
    try:
        import xlii.tui.app  # noqa: F401
        from xlii.tui.app_turn_mixin import AppTurnMixin

        assert AppTurnMixin._allowed_while_agent(SimpleNamespace(_bare_is_shell=lambda: False), "/brain paranoid") is True
    except ImportError:
        pass  # extras-blind CI hides textual

    # 1. Turn running under multi-brain; flip pill to ONE -> NOT stopped, backend untouched, ledger stays unforced
    face._agent_running.set()
    t = threading.Thread(target=lambda: agent.run_turn("in-flight"))
    t.start()
    assert entered.wait(timeout=5)

    face.set_brain_posture("one")
    assert bp.brain_posture() == bp.ONE
    assert stops == []                                       # one-brain stops nothing
    assert agent.chat_backend is start_backend               # not rebound underneath the running turn
    assert "The turn running now finishes on anthropic_native; the next goes to openai_compat." in sent[0]["text"]

    # Record ledger line for the turn that started under multi-brain: MUST be written and MUST NOT be marked forced
    from xlii.agent_stats import CallStats, TurnStats

    ldir = tmp_path / "ledger"
    ldir.mkdir()
    monkeypatch.setattr("xlii.brain_ledger.ledger_dir", lambda: ldir)
    stats = TurnStats(orch=CallStats(model=start_backend.model, prompt_tokens=10, completion_tokens=5))
    record_agent_turn(agent, stats)
    written = list(ldir.glob("*.jsonl"))
    assert len(written) == 1
    body = written[0].read_text(encoding="utf-8")
    assert start_backend.model in body and '"forced"' not in body

    release.set()
    t.join(timeout=5)
    face._agent_running.clear()

    # Next turn moves to openai_compat automatically via sync_session
    agent.run_turn("next-turn")
    assert seen_backends[-1].label == "openai_compat"

    # 2. Flip pill to PARANOID while busy -> STOPS running turn at once (including off-screen seat turns)
    offscreen_cancel = threading.Event()
    offscreen_agent_stops: list[str] = []
    face._seat_turns["dj"] = SimpleNamespace(
        cancelled=offscreen_cancel, user_row="x", pending_land="y",
        agent=SimpleNamespace(request_cancel=lambda: offscreen_agent_stops.append("dj")),
    )
    face._agent_running.set()
    sent.clear()
    face.set_brain_posture("paranoid")
    assert bp.brain_posture() == bp.PARANOID
    assert stops == []                                       # never calls shell-killing self.cancel() (point 3)
    assert offscreen_cancel.is_set() and offscreen_agent_stops == ["dj"]
    assert "Stopped the running turn; the next goes to ollama." in sent[0]["text"]
    face._agent_running.clear()
    face._seat_turns.clear()

    # Next turn runs on paranoid provider (ollama)
    agent.run_turn("after-paranoid")
    assert seen_backends[-1].label == "ollama"

    # 3. /brain paranoid typed while busy on another provider stops it via state._stop_running_turn; /brain one does not
    pfile.write_text("multi\n", encoding="utf-8")
    agent.chat_backend = start_backend                       # simulate a turn running on anthropic_native
    slash_stops: list[str] = []
    printed: list[str] = []
    console = SimpleNamespace(print=lambda *a, **k: printed.append(str(a[0])))
    busy_state = SimpleNamespace(
        agent=agent, cfg=live, persona=None, pool=None,
        _turn_busy=lambda: True,
        _stop_running_turn=lambda: slash_stops.append("stopped"),
    )
    brain_cmd.h_brain("/brain one", {"console": console, "state": busy_state})
    assert slash_stops == [] and "The turn running now finishes on" in printed[0]
    printed.clear()
    brain_cmd.h_brain("/brain paranoid", {"console": console, "state": busy_state})
    assert slash_stops == ["stopped"] and "Stopped the running turn" in printed[0]


def test_mend_b_pill_gigwork_onboard_and_consult_do_not_write_older_config_back(f2_home, monkeypatch, tmp_path):
    """source: spec speak-easy #32 (posture section B & review 2026-12-15 15:26 CST: the pill uses flip_session with no copy lines, and /gigwork, /onboard and /consult --set-to use adopt_from so later session saves never overwrite newer changes on disk)"""
    import json

    from tests.helpers import make_agent
    from xlii.chat_backend import resolve_home_backend
    from xlii.repl_cmds import consult as consult_cmd
    from xlii.repl_cmds import gigwork as gig_cmd
    from xlii.repl_cmds import onboard as onboard_cmd
    from xlii.serve_face.input_mixin import FaceInputMixin

    _pfile, cfile = f2_home
    monkeypatch.setattr("xlii.power.audit", lambda actor, decision: None)

    def disk():
        return json.loads(cfile.read_text(encoding="utf-8"))

    # 1. Pill flip: terminal designates A, pill flips, terminal designates B + edits unrelated row, session saves
    _designate(_cfg(home="anthropic_native"), bp.ONE, "openai_compat").save()
    live = C.GlobalConfig.load()
    agent = make_agent(tmp_path, cfg=live)
    agent.chat_backend = resolve_home_backend(live)
    other1 = C.GlobalConfig.load()
    _designate(other1, bp.ONE, "gemini_native")
    other1.gigwork["providers"]["openai_native"]["model"] = "disk-gpt-v2"
    other1.save()

    class Face(FaceInputMixin):
        state = SimpleNamespace(cfg=live, agent=agent, project=None, persona=None, pool=None)
        send = lambda self, p: None
        chrome_state = lambda self: {"type": "chrome_state"}

    Face().set_brain_posture("one")
    assert agent.chat_backend.label == "gemini_native"
    other2 = C.GlobalConfig.load()
    _designate(other2, bp.ONE, "ollama")
    other2.gigwork["providers"]["openai_native"]["model"] = "disk-gpt-v3"
    other2.save()
    live.model = "face-edit"
    live.save()
    assert disk()["brain_posture"]["one"]["provider"] == "ollama"
    assert disk()["gigwork"]["providers"]["openai_native"]["model"] == "disk-gpt-v3"

    # 2. /gigwork: session persists a change, terminal removes/edits it, session saves -> terminal's change survives
    _cfg(home="anthropic_native").save()
    live_g = C.GlobalConfig.load()
    agent_g = SimpleNamespace(cfg=live_g)
    gig_cmd._persist_gigwork(agent_g, lambda c: c.gigwork["providers"]["openai_compat"].update(model="from-session"))
    other_g = C.GlobalConfig.load()
    other_g.gigwork["providers"].pop("openai_compat")
    other_g.save()
    live_g.model = "after-gigwork"
    live_g.save()
    assert "openai_compat" not in disk()["gigwork"]["providers"]

    # 3. /onboard: interview moves session home, terminal switches home afterwards, session saves -> terminal's home survives
    _cfg(home="openai_compat").save()
    live_o = C.GlobalConfig.load()
    agent_o = make_agent(tmp_path, cfg=live_o)
    state_o = SimpleNamespace(cfg=live_o, agent=agent_o, persona=None, pool=None)
    on_disk_o = C.GlobalConfig.load()
    on_disk_o.home = {"provider": "anthropic_native"}
    on_disk_o.save()
    onboard_cmd._move_session(
        {"state": state_o, "console": SimpleNamespace(print=lambda *a, **k: None)},
        before={"provider": "openai_compat"},
    )
    other_o = C.GlobalConfig.load()
    other_o.home = {"provider": "gemini_native"}
    other_o.save()
    live_o.model = "after-onboard"
    live_o.save()
    assert disk()["home"]["provider"] == "gemini_native"

    # 4. /consult --set-to: session sets judge, terminal updates consult afterwards, session saves -> terminal's survives
    _cfg(home="anthropic_native").save()
    live_c = C.GlobalConfig.load()
    agent_c = SimpleNamespace(cfg=live_c)
    consult_cmd._set_to_gig(SimpleNamespace(print=lambda *a, **k: None), agent_c, "openai_compat")
    other_c = C.GlobalConfig.load()
    other_c.judges["consult"]["gig"] = "gemini_native"
    other_c.save()
    live_c.model = "after-consult"
    live_c.save()
    assert disk()["judges"]["consult"]["gig"] == "gemini_native"


def test_mend_c_picker_async_test_no_clear_while_forced_and_fresh_file_reads(f2_home, monkeypatch):
    """source: spec speak-easy #32 (posture section C: C a async designation test that never blocks or undoes on failure, C b 'not set' omitted for posture in force with clear hint, C d picker and pill read fresh from config.json under multi/one/paranoid)"""
    import threading

    from xlii import brain_test as bt
    from xlii.panes.face_config import FaceConfigPane, _posture_choices

    pfile, _cfile = f2_home
    cfg = _designate(_cfg(), bp.ONE, "openai_compat")
    cfg.save()
    stale = C.GlobalConfig.load()
    monkeypatch.setattr("xlii.power.audit", lambda actor, decision: None)
    monkeypatch.setattr("xlii.panes.face_config._state", lambda: SimpleNamespace(cfg=stale, agent=None, project=None))

    # C(d): another process designates gemini_native while under multi-brain -> pane AND chrome_fields show it
    other = C.GlobalConfig.load()
    _designate(other, bp.ONE, "gemini_native")
    _designate(other, bp.PARANOID, "ollama")
    other.save()
    for pos in ("multi", "one", "paranoid"):
        pfile.write_text(pos + "\n", encoding="utf-8")
        fields = bp.chrome_fields(stale)
        assert fields["brain_posture_one"] == "gemini_native"
        assert fields["brain_posture_paranoid"] == "ollama"
        pane_fresh = FaceConfigPane()
        rows_by_id = {r.address: r for r in pane_fresh.render().rows}
        assert "gemini_native" in rows_by_id["faceconfig://posture_one"].text
        assert "ollama" in rows_by_id["faceconfig://posture_paranoid"].text

    # C(b): while in one-brain, "not set" is omitted for one-brain (still offered for paranoid) and clearing refuses
    pfile.write_text("one\n", encoding="utf-8")
    one_vals = [v for v, _ in _posture_choices(stale, "posture:one")[0]]
    par_vals = [v for v, _ in _posture_choices(stale, "posture:paranoid")[0]]
    assert "" not in one_vals and "" in par_vals
    pane = FaceConfigPane()
    rendered = pane.render()
    assert any("flip to multi-brain first to clear it" in r.text for r in rendered.rows)
    pane._set("posture:one", "")
    assert bp.designation(C.GlobalConfig.load(), bp.ONE).provider == "gemini_native"
    assert "flip to multi-brain first to clear it" in pane._posture_notice

    # C(a): designating runs brain_test.test_designation on a background thread without blocking,
    # pushes pane refresh when done, and keeps the designation even when the probe fails
    gate = threading.Event()
    pushes: list[str] = []
    monkeypatch.setattr(bt, "test_designation", lambda c, p: (gate.wait(timeout=5), "tested: unreachable (TimeoutError)")[1])
    pane._on_async_update = lambda: pushes.append(pane._posture_notice)
    pane._set("posture:one", "openai_compat")
    assert "testing openai_compat…" in pane._posture_notice   # returns immediately without waiting for probe
    assert bp.designation(C.GlobalConfig.load(), bp.ONE).provider == "openai_compat"
    gate.set()
    pane._posture_test_thread.join(timeout=5)
    assert "tested: unreachable (TimeoutError)" in pane._posture_notice
    assert pushes and "tested: unreachable" in pushes[-1]
    assert bp.designation(C.GlobalConfig.load(), bp.ONE).provider == "openai_compat"  # failed test never undoes

    # Shared test_designation says DARK when house is dark
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: True)
    from xlii.cmds import brain as brain_cli

    monkeypatch.undo()  # restore test_designation before dark check
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: True)
    assert brain_cli._test_once(cfg, "openai_compat") == "not tested: the house is DARK"


def test_mend_d_mojo_turn_prompt_carries_brain_posture_and_rebuilds_on_flip(f2_home, tmp_path):
    """source: spec speak-easy #32 (posture section D: Mojo's turn prompt carries posture_line from house_map under one-brain and paranoid, adds nothing under multi-brain, and rebuilds when the posture file flips)"""
    from xlii import house_map as hm
    from xlii.turn_prompt import house_assigner_addendum

    pfile, _cfile = f2_home
    cfg = _designate(_designate(_cfg(), bp.ONE, "openai_compat"), bp.PARANOID, "ollama")
    cfg.save()
    hm._CACHE.clear()

    # Multi-brain: nothing added
    pfile.write_text("multi\n", encoding="utf-8")
    p_multi = house_assigner_addendum(tmp_path)
    assert "Brain posture:" not in p_multi

    # One-brain: plain sentence naming provider and strictness, no paranoid-only caveat
    pfile.write_text("one\n", encoding="utf-8")
    p_one = house_assigner_addendum(tmp_path)
    assert "Brain posture: one-brain, designated to openai_compat" in p_one
    assert "Every seat's brain goes to openai_compat" in p_one
    assert "Some things cannot move to it yet" not in p_one

    # Paranoid: names paranoid provider AND adds the "some things cannot move yet" sentence
    pfile.write_text("paranoid\n", encoding="utf-8")
    p_par = house_assigner_addendum(tmp_path)
    assert "Brain posture: paranoid, designated to ollama" in p_par
    assert "Some things cannot move to it yet (pictures, voices, xAI's own web search)" in p_par


def test_talk_thread_clears_stale_forced_mark_when_reusing_backend_under_multi_brain(f2_home):
    """source: review 2026-12-15 15:26 CST (speak-easy #32: a talk thread keeping the same backend instance across a flip back to multi-brain must clear posture_forced so F2's ledger line does not file a multi-brain turn as forced)"""
    from xlii.chat_backend import resolve_gig_backend
    from xlii.talk_thread import TalkThread

    pfile, _cfile = f2_home
    cfg = _designate(_cfg(), bp.ONE, "openai_compat")
    cfg.save()

    thread = TalkThread("scribe")
    pfile.write_text("one\n", encoding="utf-8")
    forced_b = resolve_gig_backend(cfg, "openai_compat")
    bp.mark(forced_b, bp.designation(cfg, bp.ONE), "gig:openai_compat", moved=False)
    kept1 = thread.adopt_backend(forced_b)
    assert bp.receipt_fields(kept1)["forced"] == "one-provider"

    # Flip back to multi-brain: fresh pick is the same provider/model with no forced mark
    pfile.write_text("multi\n", encoding="utf-8")
    multi_b = resolve_gig_backend(cfg, "openai_compat")
    assert not hasattr(multi_b, "posture_forced")
    kept2 = thread.adopt_backend(multi_b)
    assert kept2 is kept1                                    # thread reused its instance (no re-seed)
    assert bp.receipt_fields(kept2) == {}                    # stale forced mark cleared!


# --------------------------------------------------------------------------- #
# 8. review of the mends (2026-12-15, speak-easy #32)
# --------------------------------------------------------------------------- #

def test_a_flip_to_one_brain_or_multi_brain_stops_nothing_where_the_environment_holds_the_process_at_paranoid(f2_home, monkeypatch, tmp_path):
    """source: spec speak-easy #32 (posture 2026-12-15 14:49 CST, the owner's last word: "Other flips stop nothing: a flip to one-brain, or back to multi-brain, stops no turn") — review 2026-12-15: the stop was taken whenever the house came out paranoid, so in a process $XLII_BRAIN_POSTURE holds at paranoid a flip to one-brain or multi-brain stopped a turn that was already on the paranoid provider"""
    from tests.helpers import make_agent
    from xlii import home_brain
    from xlii.chat_backend import resolve_home_backend

    pfile, _cfile = f2_home
    _designate(_designate(_cfg(home="anthropic_native"), bp.ONE, "openai_compat"), bp.PARANOID, "ollama").save()
    live = C.GlobalConfig.load()
    monkeypatch.setattr("xlii.power.audit", lambda actor, decision: None)
    monkeypatch.setenv("XLII_BRAIN_POSTURE", "paranoid")
    agent = make_agent(tmp_path, cfg=live)
    agent.chat_backend = resolve_home_backend(live)
    state = SimpleNamespace(cfg=live, agent=agent, project=None, persona=None, pool=None,
                            _home_chat_backend=agent.chat_backend)
    home_brain.rebind_session(agent, live, state)
    held = agent.chat_backend
    assert held.label == "ollama"                            # the turn that is running is on the paranoid provider

    for asked in ("one", "multi"):
        stops: list[str] = []
        lines = bp.flip_session(asked, agent=agent, state=state, actor="t", busy=True,
                                stop_turn=lambda: stops.append("stop"))
        assert pfile.read_text(encoding="utf-8").strip() == asked     # the flip is written all the same
        assert bp.brain_posture() == bp.PARANOID                      # and the environment still holds the process
        assert stops == [] and agent.chat_backend is held             # nothing is stopped, nothing moved under the turn
        assert "The turn running now finishes on ollama; the next goes to ollama." in lines[0]
        assert "held at paranoid by $XLII_BRAIN_POSTURE" in lines[1]

    # Already on the paranoid provider (ollama): asking paranoid again stops nothing (posture point 2)
    stops = []
    lines = bp.flip_session("paranoid", agent=agent, state=state, actor="t", busy=True,
                            stop_turn=lambda: stops.append("stop"))
    assert stops == [] and "already paranoid (ollama)" in lines[0]

    # A running turn on another provider under env-held paranoid IS stopped
    agent.chat_backend = SimpleNamespace(label="anthropic_native")
    lines = bp.flip_session("paranoid", agent=agent, state=state, actor="t", busy=True,
                            stop_turn=lambda: stops.append("stop"))
    assert stops == ["stop"] and "Stopped the running turn" in lines[0]


def test_the_stop_for_a_flip_to_paranoid_leaves_no_cancelled_mark_on_the_face_when_only_seats_were_working(tmp_path):
    """source: invariant the face-wide cancelled flag is set only where there is a face-wide turn to stop (FaceInputMixin.cancel: "With seat turns running off screen there is no face-wide turn to stop, and the flag would outlive this Stop and drop the next queued land") — review 2026-12-15 (speak-easy #32): the stop for a flip to paranoid set it whatever was running, and the desk switch the next seat's turn asked for was dropped as stopped"""
    from tests.test_serve_face import _fake_state
    from xlii.serve_face import FaceServer
    from xlii.serve_face.seat_turns import SeatTurn

    server = FaceServer(boot=SimpleNamespace(state=_fake_state(tmp_path)))
    server.send = lambda obj: None
    applied: list[str] = []
    server._apply_door_land = lambda name: applied.append(name)

    # dj works off screen; the house is flipped to paranoid and everything running is stopped
    asked_to_stop: list[str] = []
    dj = SeatTurn("dj", "play something slow")
    dj.agent = SimpleNamespace(request_cancel=lambda: asked_to_stop.append("dj"))
    server._seat_turns["dj"] = dj
    server._agent_running.set()
    server._cancel_all_turns()
    assert dj.cancelled.is_set() and asked_to_stop == ["dj"]      # the seat's turn is stopped
    assert not server._turn_cancelled.is_set()                    # and no face-wide mark is left behind

    # before dj's turn has unwound the owner asks mojo, whose turn asks for a desk switch and ends
    assert server.submit("go to the garden desk") is True
    server._inputs.get_nowait()
    server._seat_turns.pop("dj")
    mojo = SeatTurn("mojo", "go to the garden desk")
    mojo.pending_land = "garden"
    server._busy.set()                                            # the worker still holds mojo's unit
    server._flush_seat_turn_land(mojo, True)
    assert server._pending_door_land == "garden"
    server._busy.clear()
    server._agent_running.clear()
    server._flush_deferred_door_land()
    assert applied == ["garden"]                                  # the switch is applied, not dropped as stopped

    # a turn of the session's own agent (no seat working) is a face-wide turn: the mark is set for it
    server._agent_running.set()
    server._cancel_all_turns()
    assert server._turn_cancelled.is_set()


def test_in_the_terminal_face_the_picker_and_slash_brain_find_the_running_turn_before_slash_brain_was_ever_typed(f2_home, monkeypatch, tmp_path):
    """source: spec speak-easy #32 (posture 2026-12-15 06:40 CST, A: the session is moved at its next turn, not under the running one; 14:49 CST: "`/brain paranoid` typed while a turn runs does the same") — review 2026-12-15: the terminal face put its busy check and its stop on the session state only when /brain was typed, so until then the Config pane's picker moved the session under a running turn; and nothing held the terminal face's half of the stop at all"""
    import threading

    from tests.test_tui_textual import XliiApp, _fake_stats, _log_text, _routed_state, _run
    from xlii import home_brain
    from xlii.panes.face_config import FaceConfigPane
    from xlii.repl_cmds import register_all

    register_all()                                           # /brain is typed below
    pfile, _cfile = f2_home
    _designate(_designate(_cfg(home="anthropic_native"), bp.ONE, "openai_compat"), bp.PARANOID, "ollama").save()
    pfile.write_text("one\n", encoding="utf-8")
    monkeypatch.setattr("xlii.power.audit", lambda actor, decision: None)
    monkeypatch.setattr("xlii.brain_test.test_designation", lambda c, p: "tested: answered")
    moved: list[str] = []
    monkeypatch.setattr(home_brain, "rebind_session", lambda agent, cfg, state=None: moved.append("rebound"))

    async def body():
        entered, gate = threading.Event(), threading.Event()

        def slow_run_turn(q, **kw):
            entered.set()
            gate.wait(timeout=10)
            return ("slow answer", set(), _fake_stats())

        st = _routed_state(tmp_path)
        st.job_registry = None                               # a real registry slot: the turn runs as a job
        st.cfg = C.GlobalConfig.load()
        st.elevated = True                                   # as /admin unlock leaves it: /brain is an admin command
        asked_to_stop: list[str] = []
        st.agent.request_cancel = lambda: asked_to_stop.append("stop")
        monkeypatch.setattr("xlii.panes.face_config._state", lambda: st)
        app = XliiApp(project_name="proj", agent=st.agent, run_turn=slow_run_turn, state=st)
        assert callable(st._turn_busy) and callable(st._stop_running_turn)      # there before any /brain
        async with app.run_test(size=(100, 30)) as pilot:
            from xlii.tui_textual import _PromptInput

            async def type_line(text, until):
                app.query_one("#input", _PromptInput).text = text
                await pilot.pause()
                await pilot.press("enter")
                for _ in range(200):                         # the turn is held: never wait for the workers
                    await pilot.pause()
                    if until():
                        return

            await pilot.pause()
            assert st._turn_busy() is False
            await type_line("?do the long thing", entered.is_set)
            assert entered.is_set() and st._turn_busy() is True
            moved.clear()            # the turn's own start may move the session; held here: nothing moves it after

            # the picker designates another provider for the posture in force while that turn runs:
            # the designation stands, and the session is left for its next turn's check to move
            pane = FaceConfigPane()
            pane.render()
            pane._set("posture:one", "gemini_native")
            if pane._posture_test_thread is not None:
                pane._posture_test_thread.join(timeout=5)
            assert bp.designation(C.GlobalConfig.load(), bp.ONE).provider == "gemini_native"
            assert moved == []

            # /brain multi typed while it runs stops nothing; /brain paranoid stops it
            await type_line("/brain multi", lambda: "The turn running now finishes on" in _log_text(app))
            assert "The turn running now finishes on" in _log_text(app)
            assert asked_to_stop == [] and moved == []
            await type_line("/brain paranoid", lambda: "Stopped the running turn" in _log_text(app))
            assert "Stopped the running turn; the next goes to ollama." in _log_text(app)
            assert asked_to_stop == ["stop"] and moved == []
            assert pfile.read_text(encoding="utf-8").strip() == "paranoid"

            gate.set()
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert st._turn_busy() is False

    _run(body)


def test_the_busy_line_names_the_provider_the_running_turn_is_on_which_on_the_face_is_the_seats_own(f2_home, monkeypatch, tmp_path):
    """source: spec speak-easy #32 (posture 2026-12-15 06:40 CST, A: "The turn running now finishes on <provider it started on>; the next goes to <new>.") — review 2026-12-15: the line read the session's own agent, and on the face the turn that is running is a seat's, on the seat's own agent and brain; a clerk on gemini_native was said to finish on the home provider"""
    from tests.test_serve_face import _fake_state
    from xlii.chat_backend import resolve_gig_backend, resolve_home_backend
    from xlii.repl_cmds import brain as brain_cmd
    from xlii.serve_face import FaceServer
    from xlii.serve_face.seat_turns import SeatTurn

    _pfile, _cfile = f2_home
    _designate(_designate(_cfg(home="anthropic_native"), bp.ONE, "openai_compat"), bp.PARANOID, "ollama").save()
    live = C.GlobalConfig.load()
    monkeypatch.setattr("xlii.power.audit", lambda actor, decision: None)
    state = _fake_state(tmp_path)
    state.cfg = live
    state.agent.cfg = live
    state.agent.chat_backend = resolve_home_backend(live)    # the session's own agent is on the home brain
    assert state.agent.chat_backend.label == "anthropic_native"
    server = FaceServer(boot=SimpleNamespace(state=state))
    sent: list[dict] = []
    server.send = sent.append

    def said() -> str:
        return [m["text"] for m in sent if m.get("type") == "meta_message"][-1]

    # the clerk's seat works on its own brain, as a seat with brain gig:gemini_native does under multi-brain
    clerk = SeatTurn("clerk", "file this")
    clerk.agent = SimpleNamespace(chat_backend=resolve_gig_backend(live, "gemini_native"))
    server._seat_turns["clerk"] = clerk
    server._agent_running.set()
    server.set_brain_posture("one")
    assert "The turn running now finishes on gemini_native; the next goes to openai_compat." in said()

    # /brain typed on the same face reads the same turns, through the session state the server set up
    printed: list[str] = []
    console = SimpleNamespace(print=lambda *a, **k: printed.append(str(a[0])))
    brain_cmd.h_brain("/brain multi", {"console": console, "state": server.state})
    assert "The turn running now finishes on gemini_native;" in printed[0]

    # two seats at work on two providers: both are named, each once
    dj = SeatTurn("dj", "play something")
    dj.agent = SimpleNamespace(chat_backend=resolve_gig_backend(live, "openai_native"))
    server._seat_turns["dj"] = dj
    server.set_brain_posture("one")
    assert "The turns running now finish on gemini_native and openai_native; the next goes to openai_compat." in said()

    # a seat that has no agent yet is passed over; with no seat's agent known, the session's own is the one
    server._seat_turns.clear()
    waiting = SeatTurn("mason", "build it")
    server._seat_turns["mason"] = waiting
    server.set_brain_posture("multi")
    assert "The turn running now finishes on anthropic_native;" in said()

    # a turn on a tier row's own backend is named by that backend, as its ledger line will be
    server._seat_turns.clear()
    state.agent._tier_turn_backend = resolve_gig_backend(live, "gemini_native")
    server.set_brain_posture("one")
    assert "The turn running now finishes on gemini_native;" in said()


def test_slash_brain_paranoid_typed_on_a_real_face_server_stops_the_seat_that_is_working(f2_home, monkeypatch, tmp_path):
    """source: spec speak-easy #32 (posture 2026-12-15 14:49 CST: "`/brain paranoid` typed while a turn runs does the same") — review 2026-12-15: the mend's test gave /brain a session state it had built itself, with a stop of its own on it; with the line that puts the server's stop on the session state taken out, every test passed"""
    from tests.test_serve_face import _fake_state
    from xlii.repl_cmds import brain as brain_cmd
    from xlii.serve_face import FaceServer
    from xlii.serve_face.seat_turns import SeatTurn

    pfile, _cfile = f2_home
    _designate(_designate(_cfg(home="anthropic_native"), bp.ONE, "openai_compat"), bp.PARANOID, "ollama").save()
    live = C.GlobalConfig.load()
    monkeypatch.setattr("xlii.power.audit", lambda actor, decision: None)
    state = _fake_state(tmp_path)
    state.cfg = live
    state.agent.cfg = live
    asked: list[str] = []
    state.agent.request_cancel = lambda: asked.append("the session's own agent")
    server = FaceServer(boot=SimpleNamespace(state=state))
    server.send = lambda obj: None

    # while a turn of the session's own agent runs the face takes /brain, and still refuses /home
    server._agent_running.set()
    assert server.submit("/home anthropic_native") is False
    assert server.submit("/brain paranoid") is True
    server._inputs.get_nowait()

    # a seat works off screen; /brain reaches the handler with the session state the server set up
    dj = SeatTurn("dj", "play something slow")
    dj.agent = SimpleNamespace(chat_backend=None, request_cancel=lambda: asked.append("dj"))
    server._seat_turns["dj"] = dj
    printed: list[str] = []
    ctx = {**server.state.as_context_dict(), "console": SimpleNamespace(print=lambda *a, **k: printed.append(str(a[0])))}
    brain_cmd.h_brain("/brain one", ctx)
    assert "The turn running now finishes on" in printed[0]
    assert asked == [] and not dj.cancelled.is_set()         # one-brain stops nothing
    printed.clear()
    brain_cmd.h_brain("/brain paranoid", ctx)
    assert "Stopped the running turn; the next goes to ollama." in printed[0]
    assert dj.cancelled.is_set() and "dj" in asked           # the seat's turn is stopped, off screen as it is
    assert pfile.read_text(encoding="utf-8").strip() == "paranoid"
