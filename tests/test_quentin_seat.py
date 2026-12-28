"""Quentin producer seat, per-film off-desk spend ledger, daily stopping caps,
quentin-short stock task, and Lyria widget wire (proposals/quentin-seat.md, #65).

100% offline: zero real renders, zero real Lyria scores, zero paid calls.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from xlii import brain_budget as BB
from xlii import brain_ledger as BL
from xlii import lyria_wire as LW
from xlii import quentin_spend as QS
from xlii import widget_wire as WW
from xlii.instrument_scripts import slopcannon as SC


@pytest.fixture
def q_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Isolated config dir, HOME (agent desk), and LIVE meter."""
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir(parents=True)
    home_dir = tmp_path / "home"
    home_dir.mkdir(parents=True)
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("HOME", str(home_dir))
    monkeypatch.delenv("XLII_HOUSE_METER", raising=False)
    monkeypatch.delenv("XLII_BRAIN_POSTURE", raising=False)
    from xlii import config as C
    from xlii import power as P

    monkeypatch.setattr(C, "GLOBAL_CONFIG_DIR", cfg_dir)
    monkeypatch.setattr(C, "GLOBAL_CONFIG_FILE", cfg_dir / "config.json")
    monkeypatch.setattr(P, "house_is_dark", lambda: False)
    return SimpleNamespace(cfg_dir=cfg_dir, home_dir=home_dir, power=P, config=C)


def test_quentin_stock_seat_install_flags_and_icon(q_env):
    """source: spec speak-easy #65 (stock quentin seat ships live=False, plugins=True, agent_desk=True, with slopcannon + gemini-music + quentin cards and clapperboard mark)"""
    from xlii.roster import load_roster
    from xlii.stock_seats import STOCK_SEATS, install_stock_seat, stock_loadout

    assert "quentin" in STOCK_SEATS
    spec = STOCK_SEATS["quentin"]
    assert spec.live is False
    assert spec.plugins is True
    assert spec.agent_desk is True
    loadout = stock_loadout(spec)
    assert {"quentin", "slopcannon", "gemini-music", "mediainfo"} <= set(loadout)

    installed, note = install_stock_seat("quentin")
    assert installed is True and "seat added" in note
    seat = load_roster().seats["quentin"]
    assert seat.live is False and seat.plugins is True and seat.agent_desk is True

    # Stroke mark present in seat_marks.js
    js = (Path(__file__).resolve().parents[1] / "xlii" / "face_assets" / "js" / "seat_marks.js").read_text()
    assert "quentin:" in js


def test_quentin_daily_caps_stop_usd_and_credits_while_other_seats_remain_hints(q_env):
    """source: spec proposals/quentin-seat.md §4 (only quentin stops via stop:true + credits_day; other seats remain soft hints; USD and Cannon Credits stop independently; /seat cap raises in one line)"""
    from io import StringIO

    from rich.console import Console

    from xlii.config import GlobalConfig
    from xlii.repl_cmds.roster import _seat_handler

    cfg = GlobalConfig()
    cfg.brain_budgets = {
        "agent:quentin": {"day": 0.10, "credits_day": 150, "stop": True},
        "agent:iris": {"day": 0.05, "stop": True},  # non-quentin entries NEVER stop
    }
    cfg.save()

    # Only quentin gets hard-stop caps; parse_budgets still handles hints cleanly
    q_caps = BB.seat_stop_caps(cfg, "quentin")
    assert q_caps is not None and q_caps.day_usd == 0.10 and q_caps.credits_day == 150
    assert BB.seat_stop_caps(cfg, "iris") is None
    parsed = BB.parse_budgets(cfg)
    assert ("agent", "quentin", "day", 0.10) in parsed
    assert ("agent", "iris", "day", 0.05) in parsed

    now = time.time()
    # Quentin's own model turn in brain_ledger counts toward daily USD
    BL.append_lines(
        [{"ts": now, "surface": "job", "agent": "quentin", "brain": "home", "model": "sample", "role": "orch",
          "in": 100, "cached": 0, "cache_write": 0, "out": 50, "usd": 0.03}],
        base=q_env.cfg_dir / "ledger",
    )
    # Record one $0.04 Lyria clip + 100 Cannon Credits render on film "sample-a"
    QS.record_play_spend(
        "/play gemini-music generate-clip prompt='lofi beat' output=/tmp/s.mp3",
        film="sample-a",
        step="score",
        usd=0.04,
        credits=0,
        now=now,
    )
    QS.record_play_spend(
        "/play slopcannon run folder=/tmp/f production=production.json rights_accepted=none approve=all max_credits=100 assembly=server",
        film="sample-a",
        step="render",
        usd=0.0,
        credits=100,
        now=now,
    )

    spent = QS.daily_spend("quentin", now=now, ledger_base=q_env.cfg_dir / "ledger")
    assert spent.model_usd == pytest.approx(0.03)
    assert spent.card_usd == pytest.approx(0.04)
    assert spent.total_usd == pytest.approx(0.07)
    assert spent.credits == 100

    # Adding $0.04 pushes USD to $0.11 > $0.10 -> refused loudly
    with pytest.raises(QS.CapRefusal, match=r"daily dollar cap reached.*0\.10"):
        QS.check_daily_cap(cfg, add_usd=0.04, seat="quentin", now=now, ledger_base=q_env.cfg_dir / "ledger")

    # Adding 60 credits pushes credits to 160 > 150 -> refused loudly (even with $0 USD)
    with pytest.raises(QS.CapRefusal, match=r"daily Cannon Credits cap reached.*150"):
        QS.check_daily_cap(cfg, add_credits=60, seat="quentin", now=now, ledger_base=q_env.cfg_dir / "ledger")

    # Adding 40 credits stays <= 150 -> allowed
    QS.check_daily_cap(cfg, add_credits=40, seat="quentin", now=now, ledger_base=q_env.cfg_dir / "ledger")

    # Owner raises both caps in one line with /seat cap quentin
    buf = StringIO()
    con = Console(file=buf, force_terminal=False, width=120)
    _seat_handler("/seat cap quentin day=2.50 credits=500", {"console": con, "state": None})
    reloaded = GlobalConfig.load()
    raised = BB.seat_stop_caps(reloaded, "quentin")
    assert raised is not None and raised.day_usd == 2.50 and raised.credits_day == 500
    QS.check_daily_cap(reloaded, add_usd=0.50, add_credits=200, seat="quentin", now=now,
                       ledger_base=q_env.cfg_dir / "ledger")


def test_quentin_spend_ledger_is_off_desk_and_sealed_from_seats_and_cards(q_env):
    """source: spec proposals/quentin-seat.md §4 (no seat — not even quentin — writes the film ledger; stored under <config>/quentin/ledger/ off quentin's desk and sealed in instrument_run._seal_refusal)"""
    from xlii.agent_desk import agent_desk_root
    from xlii.instrument_run import _seal_refusal

    desk = agent_desk_root("quentin").resolve()
    ldir = QS.ledger_dir().resolve()
    assert desk not in ldir.parents and ldir != desk

    rec = QS.record_play_spend(
        "/play gemini-music generate-clip prompt='synth pulse' output=/tmp/a.mp3",
        film="sample-seal",
        usd=0.04,
    )
    assert rec is not None
    lpath = QS.film_ledger_path("sample-seal")
    assert (lpath.stat().st_mode & 0o777) == 0o600
    assert (ldir.stat().st_mode & 0o777) == 0o700

    # Sealed against cards/seats (even quentin or owner via a card)
    assert _seal_refusal(str(lpath), "file", seat="quentin") != ""
    assert _seal_refusal(str(ldir), "folder", seat="quentin") != ""
    assert _seal_refusal(f"cat {lpath}", "", seat="quentin") != ""


def test_quentin_short_task_end_to_end_and_partial_cap_refusal(q_env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """source: spec speak-easy #65 (quentin-short chains scribe -> iris -> gemini-image -> quentin -> gemini-music -> slopcannon -> quentin desk; every paid line needs owner yes; part-way cap refusal charges ONLY played lines and stops)"""
    from xlii import job_runs as R
    from xlii import job_steps as JS
    from xlii.config import GlobalConfig
    from xlii.stock_seats import install_stock_seat
    from xlii.tasks.parse import bind_task_args
    from xlii.tasks.store import load_stock_pipeline

    for seat_name in ("scribe", "iris", "quentin"):
        install_stock_seat(seat_name)

    # Clear job env vars so tests don't leak
    for var in (R.JOB_ID_VAR, R.AGENT_VAR, "XLII_SEAT"):
        monkeypatch.delenv(var, raising=False)

    # Stub seat steps (scribe, iris, quentin) without calling any real model
    seat_calls: list[str] = []

    def _fake_seat_step(step, resolved, task_args, cwd, ctx):
        who = step.seat
        seat_calls.append(who)
        if who == "scribe":
            return "Logline: A clockmaker races midnight.\nBeat 1: Brass gears.\nCue: 110 BPM synth.", True, "", None
        if who == "iris":
            return "Warm 35mm macro close-up of glowing brass clockwork in amber dusk light.", True, "", None
        if who == "quentin":
            return "110 BPM tense analog synth pulse, ticking percussion, instrumental only", True, "", None
        return "ok", True, "", None

    monkeypatch.setattr("xlii.tasks.engine._run_seat_step", _fake_seat_step)

    # Intercept ONLY the 3 paid external cards (gemini-image, gemini-music, slopcannon);
    # let the free `quentin` desk card run for real!
    paid_played: list[tuple[str, str, dict[str, Any]]] = []
    real_run_play = JS.run_play

    def _fake_run_play(template, resolved, desk, *, owner, watch=None, tainted=None):
        card, steps = JS._parse_play(resolved)
        action_id, params = steps[0]
        if card in ("gemini-image", "gemini-music", "slopcannon"):
            assert owner is True, f"paid step {card}.{action_id} must require owner approval"
            paid_played.append((card, action_id, dict(params)))
            if card == "gemini-image":
                out = Path(params["output"]).expanduser()
                out.write_bytes(b"\x89PNG\r\n\x1a\nsample-png")
                return JS.PlayAnswer(f"wrote {out}", True)
            if card == "gemini-music":
                out = Path(params["output"]).expanduser()
                out.write_bytes(b"ID3sample-lyria-mp3")
                return JS.PlayAnswer(f"wrote {out}", True)
            if card == "slopcannon":
                return JS.PlayAnswer("started detached slopcannon sample render", True)
        return real_run_play(template, resolved, desk, owner=owner, watch=watch, tainted=tainted)

    monkeypatch.setattr(JS, "run_play", _fake_run_play)

    proj = tmp_path / "proj"
    xli = proj / ".xlii"
    xli.mkdir(parents=True)
    pipe = load_stock_pipeline("quentin-reel")

    # --- Case A: cap trips part-way (day=$0.05 allows frame $0.04, stops score $0.04) ---
    cfg = GlobalConfig()
    cfg.brain_budgets = {"agent:quentin": {"day": 0.05, "credits_day": 150, "stop": True}}
    cfg.save()

    args_a = bind_task_args(pipe.params, ["name=sample-capped", "brief=a neon alley in rain", "max_credits=100"])
    rec_a = R.post(pipe, args_a, project_root=proj, xli_dir=xli, options={"yes": True})
    t = time.time()

    # Stops at paid `frame` step waiting for owner approval
    (out,) = R.run_due(now=t)
    assert out["state"] == R.WAITING and out["ask"]["step"] == "frame"
    assert out["ask"]["plan"] is True and out["ask"]["usd"] == pytest.approx(0.04)
    assert len(paid_played) == 0

    # Owner approves `frame` -> plays ($0.04 recorded), then `score` ($0.04) trips $0.05 cap BEFORE asking/sending!
    R.approve(rec_a["id"])
    (out,) = R.run_due(now=t + 1)
    assert out["state"] == R.FAILED
    assert "daily dollar cap reached" in (out.get("error") or "")
    assert [p[0] for p in paid_played] == ["gemini-image"]

    # Ledger holds ONLY the one played line ($0.04, 0 credits); refused step wrote nothing!
    rows_a = QS.read_film_ledger("sample-capped")
    assert len(rows_a) == 1
    assert rows_a[0]["card"] == "gemini-image" and rows_a[0]["usd"] == pytest.approx(0.04)
    assert rows_a[0]["credits"] == 0

    # --- Case B: raise cap -> full end-to-end short film runs cleanly ---
    BB.set_seat_stop_caps(cfg, "quentin", day_usd=1.00, credits_day=200, stop=True, save=True)
    paid_played.clear()
    seat_calls.clear()

    args_b = bind_task_args(
        pipe.params,
        ["name=sample-ok", "brief=a clockwork fox at dusk", "max_credits=100", "rights_accepted=rights-2026-10-01-v1"],
    )
    rec_b = R.post(pipe, args_b, project_root=proj, xli_dir=xli, options={"yes": True})

    # 1. Waits at frame (gemini-image)
    (out,) = R.run_due(now=t + 2)
    assert out["state"] == R.WAITING and out["ask"]["step"] == "frame"
    assert seat_calls == ["scribe", "iris"]

    # 2. Approve frame -> waits at score (gemini-music)
    R.approve(rec_b["id"])
    (out,) = R.run_due(now=t + 3)
    assert out["state"] == R.WAITING and out["ask"]["step"] == "score"
    assert out["ask"]["usd"] == pytest.approx(0.04)
    assert seat_calls == ["scribe", "iris", "quentin"]

    # 3. Approve score -> stages production.json -> waits at render (slopcannon) with preview showing max_credits
    R.approve(rec_b["id"])
    (out,) = R.run_due(now=t + 4)
    assert out["state"] == R.WAITING and out["ask"]["step"] == "render"
    assert "max_credits=100 Cannon Credits" in (out["ask"].get("preview") or "")

    # Verify production.json on quentin's desk carries zero gate keys
    film_dir = q_env.home_dir / ".xlii" / "agents" / "quentin" / "desk" / "films" / "sample-ok"
    prod = json.loads((film_dir / "production.json").read_text(encoding="utf-8"))
    assert prod["song"] == "score.mp3" and prod["references"] == ["keyframe.png"]
    assert "rightsAccepted" not in prod and "approve" not in prod

    # 4. Approve render -> delivers on quentin's desk with read-only ledger summary
    R.approve(rec_b["id"])
    (out,) = R.run_due(now=t + 5)
    assert out["state"] == R.DONE, out.get("error")
    assert [p[0] for p in paid_played] == ["gemini-image", "gemini-music", "slopcannon"]
    delivered = (out.get("run") or {}).get("carry") or ""
    assert "quentin delivered sample-ok" in delivered
    assert "film sample-ok: $0.08 · 100 Cannon Credits · 3 paid line(s)" in delivered

    rows_b = QS.read_film_ledger("sample-ok")
    assert len(rows_b) == 3
    assert sum(r["usd"] for r in rows_b) == pytest.approx(0.08)
    assert sum(r["credits"] for r in rows_b) == 100

    # --- Case C: owner denies at render -> only frame + score ($0.08, 0 credits) on ledger ---
    paid_played.clear()
    args_c = bind_task_args(pipe.params, ["name=sample-denied", "brief=a rain-soaked diner", "max_credits=80"])
    rec_c = R.post(pipe, args_c, project_root=proj, xli_dir=xli, options={"yes": True})
    (out,) = R.run_due(now=t + 6)
    assert out["ask"]["step"] == "frame"
    R.approve(rec_c["id"])
    (out,) = R.run_due(now=t + 7)
    assert out["ask"]["step"] == "score"
    R.approve(rec_c["id"])
    (out,) = R.run_due(now=t + 8)
    assert out["ask"]["step"] == "render"
    R.deny(rec_c["id"])
    (out,) = R.run_due(now=t + 9)
    assert out["state"] == R.FAILED
    assert [p[0] for p in paid_played] == ["gemini-image", "gemini-music"]
    rows_c = QS.read_film_ledger("sample-denied")
    assert len(rows_c) == 2 and sum(r["credits"] for r in rows_c) == 0

    # --- Case D: slopcannon preview hook sanity ---
    prev = SC.preview_line("run", {"folder": "/tmp/f", "max_credits": "250", "approve": "all"})
    assert "max_credits=250 Cannon Credits" in prev


def test_lyria_widget_wire_two_step_yes_caps_and_dark(q_env, monkeypatch: pytest.MonkeyPatch):
    """source: spec speak-easy #65 + review2 build notes (lyria wire lives on quentin only; preview shows card price and mints single-use token; make records to _widget ledger under the day; DARK and cap stop before sending)"""
    from xlii.config import GlobalConfig

    # Service discovery: lyria widget ONLY on quentin
    assert WW.widgets_of("quentin") == ["lyria"]
    assert WW.features_of("quentin") == ["urn:xlii:seat:0", "urn:xlii:widget:lyria"]
    for other in ("dj", "iris", "scribe", "atlas"):
        assert "lyria" not in WW.widgets_of(other)

    cfg = GlobalConfig()
    cfg.brain_budgets = {"agent:quentin": {"day": 0.05, "credits_day": 100, "stop": True}}
    cfg.save()

    # Wrong seat refused
    ans, _w = LW.run("dj", {"lyria": 1, "cmd": "hello"})
    assert ans["no"] == "wrong-seat"

    # Hello & caps work purely by code
    ans, _w = LW.run("quentin", {"lyria": 1, "cmd": "hello", "id": "h1"})
    assert ans["ack"] == "hello" and ans["seat"] == "quentin" and ans["can"] == ["preview", "make", "caps"]
    assert ans["caps"]["cap_usd"] == 0.05

    # Make without preview token is refused
    ans, _w = LW.run("quentin", {"lyria": 1, "cmd": "make", "id": "m0"})
    assert ans["no"] == "needs-preview"

    # DARK refuses preview before anything runs
    monkeypatch.setattr(q_env.power, "house_is_dark", lambda: True)
    ans, _w = LW.run("quentin", {"lyria": 1, "cmd": "preview", "id": "p0", "kind": "clip", "prompt": "lofi loop"})
    assert ans["no"] == "dark"
    monkeypatch.setattr(q_env.power, "house_is_dark", lambda: False)

    # Preview returns exact card price ($0.04) and single-use token
    ans, _w = LW.run("quentin", {"lyria": 1, "cmd": "preview", "id": "p1", "kind": "clip", "prompt": "warm vinyl loop"})
    assert ans["ack"] == "preview" and ans["usd"] == pytest.approx(0.04)
    token = ans["token"]
    assert token and "$0.04" in ans["preview"]

    # Make consumes single-use token, runs stubbed gemini-music, and records into _widget ledger
    played: list[tuple[str, dict[str, Any]]] = []

    def _fake_play(action_id: str, params: dict[str, Any]):
        played.append((action_id, dict(params)))
        Path(params["output"]).write_bytes(b"ID3sample-widget-mp3")
        return True, f"wrote {params['output']}"

    monkeypatch.setattr(LW, "_play_gemini_music", _fake_play)
    ans2, _w = LW.run("quentin", {"lyria": 1, "cmd": "make", "id": "m1", "token": token})
    assert ans2["ack"] == "make" and ans2["usd"] == pytest.approx(0.04)
    assert len(played) == 1 and Path(ans2["path"]).is_file()
    assert len(QS.read_film_ledger("")) == 1
    assert QS.daily_spend("quentin").total_usd == pytest.approx(0.04)

    # Reusing the same token is refused (single-use)
    ans_dup, _w = LW.run("quentin", {"lyria": 1, "cmd": "make", "id": "m2", "token": token})
    assert ans_dup["no"] == "expired" and len(played) == 1

    # Second preview ($0.04 + $0.04 = $0.08 > $0.05 cap) is stopped before sending
    ans_cap, _w = LW.run("quentin", {"lyria": 1, "cmd": "preview", "id": "p2", "kind": "clip", "prompt": "another loop"})
    assert ans_cap["no"] == "capped" and "daily dollar cap" in ans_cap["line"]


def test_quentin_propose_play_and_repl_play_enforce_daily_cap(q_env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """source: spec proposals/quentin-seat.md §4 (propose_play and /play in quentin's chat stop at daily cap and record spend when played)"""
    from io import StringIO

    from rich.console import Console

    from xlii.config import GlobalConfig
    from xlii.repl_cmds.play import _play_handler
    from xlii.tool_handlers.instruments import t_propose_play

    cfg = GlobalConfig()
    cfg.brain_budgets = {"agent:quentin": {"day": 0.05, "credits_day": 100, "stop": True}}
    cfg.save()

    out_mp3 = tmp_path / "loop.mp3"
    # 1. Under cap: propose_play allows $0.04 clip
    ctx_q = SimpleNamespace(seat_name="quentin", traffic=False, emit_door=None)
    res_ok = t_propose_play(
        ctx_q,
        {"instrument": "gemini-music", "steps": [{"action": "generate-clip", "params": {"prompt": "8-bit loop", "output": str(out_mp3)}}]},
    )
    assert not res_ok.is_error

    # 2. Over credits cap: propose_play refuses 200 Cannon Credits render loudly
    film_dir = tmp_path / "f"
    film_dir.mkdir()
    res_over = t_propose_play(
        ctx_q,
        {"instrument": "slopcannon", "steps": [{"action": "run", "params": {"folder": str(film_dir), "approve": "all", "max_credits": "200"}}]},
    )
    assert res_over.is_error and "daily Cannon Credits cap" in res_over.content

    # 3. /play in quentin's chat records spend when played, then blocks a second $0.04 clip
    called = 0

    def _fake_invoke(instrument, raw, action_id, params, **kw):
        nonlocal called
        called += 1
        return SimpleNamespace(body=f"ok {action_id}", error="")

    monkeypatch.setattr("xlii.plugin_call.invoke_action", _fake_invoke)
    buf = StringIO()
    con = Console(file=buf, force_terminal=False, width=120)
    line = f"/play gemini-music generate-clip prompt='sample groove' output={out_mp3}"
    _play_handler(line, {"console": con, "seat": "quentin", "film": "sample-chat"})
    assert called == 1
    assert QS.daily_spend("quentin").total_usd == pytest.approx(0.04)

    # Second clip hits $0.05 daily dollar cap BEFORE invoke_action!
    buf2 = StringIO()
    con2 = Console(file=buf2, force_terminal=False, width=120)
    _play_handler(line, {"console": con2, "seat": "quentin", "film": "sample-chat"})
    assert called == 1
    assert "daily dollar cap" in buf2.getvalue()


def test_play_in_quentins_room_meets_the_cap_and_the_ledger_on_the_ctx_the_repl_hands_it(
    q_env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """source: spec proposals/quentin-seat.md §4 (card spend is counted by code when the owner's yes plays a paid line, whichever seat's step plays it; the caps stop) — the REPL hands /play no "seat": /chat quentin stamps the room on the session (seat_room.mark_session)"""
    from io import StringIO

    from rich.console import Console

    from xlii.config import GlobalConfig
    from xlii.repl_cmds.play import _play_handler
    from xlii.seat_room import mark_session, resolve_seat_room
    from xlii.stock_seats import install_stock_seat

    install_stock_seat("quentin")
    cfg = GlobalConfig()
    cfg.brain_budgets = {"agent:quentin": {"day": 0.05, "credits_day": 100, "stop": True}}
    cfg.save()

    # the owner in quentin's room, as /chat quentin (and the face's seat strip) leaves the session
    session = SimpleNamespace()
    mark_session(session, resolve_seat_room("quentin"))
    con = Console(file=StringIO(), force_terminal=False, width=120)
    state = SimpleNamespace(console=con, agent=SimpleNamespace(session=session), project=None, cfg=cfg)
    # the keys repl_state.as_context_dict hands every handler: no "seat", no "film"
    ctx = {"console": con, "agent": state.agent, "project": None, "cfg": cfg, "pool": None, "state": state,
           "persona": None, "command_scope": None, "yolo": False, "active_role": None}

    called: list[str] = []

    def _fake_invoke(instrument, raw, action_id, params, **kw):
        called.append(action_id)
        return SimpleNamespace(body=f"ok {action_id}", error="")

    monkeypatch.setattr("xlii.plugin_call.invoke_action", _fake_invoke)
    line = f"/play gemini-music generate-clip prompt='sample groove' output={tmp_path / 'loop.mp3'}"

    _play_handler(line, ctx)   # $0.04 under the $0.05 cap: it plays, and code writes its ledger line
    assert called == ["generate-clip"]
    assert [r["usd"] for r in QS.read_film_ledger("")] == [pytest.approx(0.04)]

    _play_handler(line, ctx)   # $0.08 would pass the cap: stopped before anything is sent
    assert called == ["generate-clip"]
    assert "daily dollar cap" in con.file.getvalue()


def test_quentin_reel_off_the_durable_door_plays_nothing(q_env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """source: spec proposals/quentin-seat.md §4 (the caps stop; card spend is counted on the film's ledger when the owner's yes plays a paid line) — /tasks run quentin-reel, --background and a boot task ask at the console and play through the session's /play, past the durable door that checks the caps and writes the ledger"""
    from xlii.config import GlobalConfig
    from xlii.tasks import engine as E
    from xlii.tasks import run_pipeline
    from xlii.tasks.parse import bind_task_args
    from xlii.tasks.store import load_stock_pipeline

    cfg = GlobalConfig()
    cfg.brain_budgets = {"agent:quentin": {"day": 0.01, "credits_day": 10, "stop": True}}
    cfg.save()

    def _fake_seat_step(step, resolved, task_args, cwd, ctx):
        return f"sample reply from {step.seat}", True, "", None

    asked: list[str] = []
    played: list[str] = []

    def _yes_at_the_console(console, prompt):
        asked.append(prompt)
        return True

    def _session_play(line, ctx):
        played.append(line)
        return "played", True, ""

    monkeypatch.setattr(E, "_run_seat_step", _fake_seat_step)
    monkeypatch.setattr(E, "_confirm_step", _yes_at_the_console)
    monkeypatch.setattr(E, "_scrape_slash_output_step", _session_play)

    pipe = load_stock_pipeline("quentin-reel")
    args = bind_task_args(pipe.params, ["name=sample-console", "brief=a sample brief", "max_credits=100"])
    out = run_pipeline(pipe, {"console": None}, yes=True, confirm_shell=True, args=args)

    paid = [line for line in played if line.split()[1] in ("gemini-image", "gemini-music", "slopcannon")]
    assert paid == []
    assert played == [] and asked == []
    assert out.ok is False and out.steps[-1].blocked
    assert "/tasks --durable quentin-reel" in out.steps[-1].detail
    assert QS.read_film_ledger("sample-console") == []


def test_the_quentin_card_names_its_stock_task_by_the_name_it_loads_under():
    """source: invariant a task the producer's card names to its seat is one /tasks can load (plugin_read hands the seat the card's text)"""
    import re

    from xlii.tasks.store import load_stock_pipeline

    text = (Path(__file__).resolve().parents[1] / "xlii" / "stock_plugins" / "quentin.md").read_text(encoding="utf-8")
    named = set(re.findall(r"`(quentin-[a-z-]+)`", text))
    assert named == {"quentin-reel"}
    assert load_stock_pipeline("quentin-reel").name == "quentin-reel"


def test_quentin_proposal_approved_in_another_room_or_from_ticket_meets_cap_and_ledger(
    q_env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """source: spec speak-easy #65 follow-up (a quentin proposal approved outside quentin's room — after switching seats, from a house ticket's approve rows, or edited on quentin's desk — still meets quentin's daily cap and writes the ledger; non-quentin plays in other rooms stay unaffected)"""
    from io import StringIO

    from rich.console import Console

    from xlii.agent_desk import agent_desk_root
    from xlii.config import GlobalConfig
    from xlii.instrument_run import _seal_refusal
    from xlii.repl_cmds.play import _play_handler
    from xlii.seat_room import mark_session, resolve_seat_room
    from xlii.stock_seats import install_stock_seat
    from xlii.tool_handlers.instruments import t_propose_play

    install_stock_seat("quentin")
    install_stock_seat("iris")

    cfg = GlobalConfig()
    cfg.brain_budgets = {"agent:quentin": {"day": 0.05, "credits_day": 100, "stop": True}}
    cfg.save()

    # 1. Quentin proposes a paid Lyria clip; proposal registry is house-owned and sealed
    out_mp3 = tmp_path / "sample-cross-room.mp3"
    ctx_q = SimpleNamespace(seat_name="quentin", traffic=False, emit_door=None)
    res = t_propose_play(
        ctx_q,
        {"instrument": "gemini-music",
         "steps": [{"action": "generate-clip", "params": {"prompt": "warm vinyl beat", "output": str(out_mp3)}}]},
    )
    assert not res.is_error
    proposed_line = next(ln for ln in res.content.splitlines() if ln.startswith("/play "))
    assert QS.proposals_path().is_file()
    assert (QS.proposals_path().stat().st_mode & 0o777) == 0o600
    assert _seal_refusal(str(QS.proposals_path()), "file", seat="quentin") != ""

    # 2. Owner switches to Iris's room (NOT quentin's) and approves Quentin's proposal there
    session_iris = SimpleNamespace()
    mark_session(session_iris, resolve_seat_room("iris"))
    con = Console(file=StringIO(), force_terminal=False, width=120)
    state_iris = SimpleNamespace(console=con, agent=SimpleNamespace(session=session_iris), project=None, cfg=cfg)
    ctx_iris = {"console": con, "agent": state_iris.agent, "project": None, "cfg": cfg, "pool": None,
                "state": state_iris, "persona": None, "command_scope": None, "yolo": False, "active_role": None}

    called: list[str] = []

    def _fake_invoke(instrument, raw, action_id, params, **kw):
        called.append(f"{instrument}.{action_id}")
        return SimpleNamespace(body=f"ok {action_id}", error="")

    monkeypatch.setattr("xlii.plugin_call.invoke_action", _fake_invoke)

    # First approval ($0.04 <= $0.05): plays and writes to Quentin's house ledger
    _play_handler(proposed_line, ctx_iris)
    assert called == ["gemini-music.generate-clip"]
    assert QS.daily_spend("quentin").total_usd == pytest.approx(0.04)

    # Second approval of a house-ticket proposal from Quentin (registered via jobs_mixin/server) in Mojo's room:
    ticket_line = f"/play gemini-music generate-clip prompt='ticket groove' output={tmp_path / 't2.mp3'}"
    QS.register_proposal(ticket_line)
    con_mojo = Console(file=StringIO(), force_terminal=False, width=120)
    ctx_mojo = {"console": con_mojo, "agent": None, "project": None, "cfg": cfg, "state": None}
    _play_handler(ticket_line, ctx_mojo)
    assert called == ["gemini-music.generate-clip"]  # refused before invoke_action!
    assert "daily dollar cap" in con_mojo.file.getvalue()

    # 3. Edited line in Iris's room targeting quentin's desk film folder still meets cap & film attribution
    q_film_dir = agent_desk_root("quentin") / "films" / "sample-edit"
    q_film_dir.mkdir(parents=True, exist_ok=True)
    edited_line = f"/play gemini-music generate-clip prompt='edited groove' output={q_film_dir / 'score.mp3'}"
    con_edit = Console(file=StringIO(), force_terminal=False, width=120)
    _play_handler(edited_line, {**ctx_iris, "console": con_edit})
    assert called == ["gemini-music.generate-clip"]
    assert "daily dollar cap" in con_edit.file.getvalue()

    # Raise cap -> edited line on quentin's desk records directly onto sample-edit's film ledger
    BB.set_seat_stop_caps(cfg, "quentin", day_usd=0.50, credits_day=100, stop=True, save=True)
    _play_handler(edited_line, ctx_iris)
    assert len(called) == 2
    assert len(QS.read_film_ledger("sample-edit")) == 1
    assert QS.read_film_ledger("sample-edit")[0]["usd"] == pytest.approx(0.04)

    # 4. Non-Quentin line in Iris's room (not proposed by Quentin, not targeting Quentin's desk) is unaffected
    BB.set_seat_stop_caps(cfg, "quentin", day_usd=0.05, credits_day=100, stop=True, save=True)
    iris_line = f"/play gemini-music generate-clip prompt='iris own track' output={tmp_path / 'iris.mp3'}"
    _play_handler(iris_line, ctx_iris)
    assert len(called) == 3
    assert QS.daily_spend("quentin").total_usd == pytest.approx(0.08)


def test_quentin_ticket_under_spend_grant_meets_cap_and_writes_ledger(
    q_env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """source: spec speak-easy #65 follow-up (a quentin house ticket running a paid card under an owner spend grant checks quentin's daily cap before sending, releases the grant hold if capped or pre-send failed, and writes the house spend ledger when played; non-quentin grants stay unaffected)"""
    from xlii import spend_grants as SG
    from xlii.agent_desk import agent_desk_root
    from xlii.config import GlobalConfig
    from xlii.plugin_call import ActionResult
    from xlii.stock_seats import install_stock_seat
    from xlii.tool_handlers.plugins import t_plugin_call

    install_stock_seat("quentin")
    install_stock_seat("iris")

    cfg = GlobalConfig()
    cfg.brain_budgets = {"agent:quentin": {"day": 0.05, "credits_day": 100, "stop": True}}
    cfg.save()

    SG.reset()
    # Mint a generous $1.00 spend grant for quentin (higher than quentin's $0.05 daily cap)
    grant = SG.mint(
        SG.GrantRequest(
            seat="quentin",
            scope=["gemini-music:generate-clip"],
            cap_usd=1.00,
            task_line="score the sample reel",
        ),
        "t-sample-q",
        "approved by the owner (test)",
    )

    q_film_dir = agent_desk_root("quentin") / "films" / "sample-grant"
    q_film_dir.mkdir(parents=True, exist_ok=True)

    calls: list[dict[str, Any]] = []
    mode = {"fail_presend": False}

    def _fake_invoke(plugin_id, raw, action_id, params, **kw):
        calls.append({"plugin_id": plugin_id, "action_id": action_id, "params": dict(params), **kw})
        if mode["fail_presend"]:
            return ActionResult(plugin_id=plugin_id, action_id=action_id, mode="interpret", code=0,
                                body="", user_text="", model_text="",
                                error="exited 1: bad api key", played=True)
        out_msg = f"wrote {params['output']}"
        return ActionResult(plugin_id=plugin_id, action_id=action_id, mode="interpret", code=200,
                            body=out_msg, user_text=out_msg, model_text=out_msg, played=True)

    monkeypatch.setattr("xlii.plugin_call.invoke_action", _fake_invoke)
    monkeypatch.setattr("xlii.plugin_form.auth_form_target", lambda _p: None)

    def _ticket_ctx(seat: str, gid: str, tid: str):
        return SimpleNamespace(
            seat_name=seat,
            seat_room="",
            subscribed_plugins=["gemini-music"],
            plan_mode=False,
            open_plugin_form=None,
            project=None,
            cfg=cfg,
            spend_grant=gid,
            spend_ticket=tid,
            spend_away="",
            spend_lines=[],
            traffic=False,
            yolo=False,
        )

    # 1. Pre-send failure (exit 1, no body): releases grant hold AND writes nothing to quentin's ledger
    mode["fail_presend"] = True
    ctx_q = _ticket_ctx("quentin", grant.id, "t-sample-q")
    r_fail = t_plugin_call(
        ctx_q,
        {"plugin": "gemini-music", "action": "generate-clip",
         "params": {"prompt": "sample fail", "output": str(q_film_dir / "fail.mp3")}},
    )
    assert r_fail.is_error, r_fail.content
    assert len(calls) == 1, r_fail.content
    assert QS.read_film_ledger("sample-grant") == []
    assert SG.load(grant.id).spent_usd == pytest.approx(0.0)

    # 2. Succeeding call ($0.04 <= $0.05 cap): plays, settles grant, writes $0.04 onto sample-grant ledger
    mode["fail_presend"] = False
    r_ok = t_plugin_call(
        ctx_q,
        {"plugin": "gemini-music", "action": "generate-clip",
         "params": {"prompt": "sample synth pulse", "output": str(q_film_dir / "score1.mp3")}},
    )
    assert not r_ok.is_error
    assert len(calls) == 2
    rows = QS.read_film_ledger("sample-grant")
    assert len(rows) == 1 and rows[0]["usd"] == pytest.approx(0.04) and rows[0]["step"] == "grant"
    assert SG.load(grant.id).spent_usd == pytest.approx(0.04)

    # 3. Second call ($0.04 -> $0.08 > $0.05 daily cap, even though grant still has $0.96 left!):
    #    refused BEFORE invoke_action, grant hold released, nothing written to ledger
    r_cap = t_plugin_call(
        ctx_q,
        {"plugin": "gemini-music", "action": "generate-clip",
         "params": {"prompt": "sample second pulse", "output": str(q_film_dir / "score2.mp3")}},
    )
    assert r_cap.is_error and "daily dollar cap reached" in r_cap.content
    assert len(calls) == 2  # NOT called!
    assert len(QS.read_film_ledger("sample-grant")) == 1
    g_after = SG.load(grant.id)
    assert g_after.spent_usd == pytest.approx(0.04) and g_after.held_usd == pytest.approx(0.0)

    # 4. Iris ticket under her own spend grant is NOT stopped by Quentin's daily cap
    grant_iris = SG.mint(
        SG.GrantRequest(
            seat="iris",
            scope=["gemini-music:generate-clip"],
            cap_usd=0.50,
            task_line="iris sample clip",
        ),
        "t-sample-i",
        "approved by the owner (test)",
    )
    r_iris = t_plugin_call(
        _ticket_ctx("iris", grant_iris.id, "t-sample-i"),
        {"plugin": "gemini-music", "action": "generate-clip",
         "params": {"prompt": "iris sample", "output": str(tmp_path / "iris-g.mp3")}},
    )
    assert not r_iris.is_error
    assert len(calls) == 3
    assert QS.daily_spend("quentin").total_usd == pytest.approx(0.04)
    SG.reset()


def test_a_damaged_row_in_the_proposal_list_stops_no_paid_play_and_counts_for_no_one(
    q_env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """source: invariant a damaged row in the producer's proposal list is no proposal, and never stops another seat's paid /play (speak-easy #65 review)"""
    from io import StringIO

    from rich.console import Console

    from xlii.config import GlobalConfig
    from xlii.repl_cmds.play import _play_handler
    from xlii.seat_room import mark_session, resolve_seat_room
    from xlii.stock_seats import install_stock_seat

    install_stock_seat("quentin")
    install_stock_seat("iris")
    cfg = GlobalConfig()
    cfg.brain_budgets = {"agent:quentin": {"day": 5.0, "credits_day": 100, "stop": True}}
    cfg.save()
    kept = f"/play gemini-music generate-clip prompt='sample kept beat' output={tmp_path / 'kept.mp3'}"
    QS.register_proposal(kept)
    rows = json.loads(QS.proposals_path().read_text(encoding="utf-8"))
    rows["sample-damaged-row"] = {"ts": "not a time", "film": ""}
    QS.proposals_path().write_text(json.dumps(rows), encoding="utf-8")

    called: list[str] = []

    def _fake_invoke(instrument, raw, action_id, params, **kw):
        called.append(action_id)
        return SimpleNamespace(body="ok", error="")

    monkeypatch.setattr("xlii.plugin_call.invoke_action", _fake_invoke)
    session = SimpleNamespace()
    mark_session(session, resolve_seat_room("iris"))
    con = Console(file=StringIO(), force_terminal=False, width=120)
    state = SimpleNamespace(console=con, agent=SimpleNamespace(session=session), project=None, cfg=cfg)
    ctx = {"console": con, "agent": state.agent, "project": None, "cfg": cfg, "pool": None,
           "state": state, "persona": None, "command_scope": None, "yolo": False, "active_role": None}

    # iris's own paid line plays, and is not the producer's
    _play_handler(f"/play gemini-music generate-clip prompt='sample iris beat' output={tmp_path / 'iris.mp3'}", ctx)
    assert called == ["generate-clip"]
    assert QS.daily_spend("quentin").total_usd == pytest.approx(0.0)
    # the producer's recorded proposal, approved in iris's room, still counts
    _play_handler(kept, ctx)
    assert called == ["generate-clip", "generate-clip"]
    assert QS.daily_spend("quentin").total_usd == pytest.approx(0.04)


def test_a_producer_line_the_house_cannot_record_is_not_proposed(
    q_env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """source: invariant a producer proposal the house cannot record is not proposed, or its approve in another room would meet neither the cap nor the ledger (speak-easy #65 review)"""
    import errno

    import xlii.atomicio as atomicio
    from xlii.stock_seats import install_stock_seat
    from xlii.tool_handlers.instruments import t_propose_play

    install_stock_seat("quentin")
    emitted: list[dict[str, Any]] = []
    ctx_q = SimpleNamespace(seat_name="quentin", traffic=False, emit_door=emitted.append)

    tried: list[str] = []

    def _disk_full(path, text, **kw):
        tried.append(Path(path).name)
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(atomicio, "write_text_atomic", _disk_full)
    res = t_propose_play(
        ctx_q,
        {"instrument": "gemini-music",
         "steps": [{"action": "generate-clip",
                    "params": {"prompt": "sample unrecorded beat", "output": str(tmp_path / "unrecorded.mp3")}}]},
    )
    assert tried == ["proposals.json"]  # the house tried to record it, and could not
    assert res.is_error and "nothing was proposed" in res.content
    assert emitted == []
    assert not QS.proposals_path().exists()


def test_a_granted_producer_call_that_may_have_been_sent_is_written_in_its_ledger(
    q_env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """source: invariant a granted producer call that may have been sent (it died mid-way, or its card said so) is written in quentin's ledger, as its grant counts it spent (speak-easy #65 review)"""
    from xlii import spend_grants as SG
    from xlii.agent_desk import agent_desk_root
    from xlii.config import GlobalConfig
    from xlii.instrument_scripts import MAY_HAVE_BEEN_SENT
    from xlii.plugin_call import ActionResult
    from xlii.stock_seats import install_stock_seat
    from xlii.tool_handlers.plugins import t_plugin_call

    install_stock_seat("quentin")
    cfg = GlobalConfig()
    cfg.brain_budgets = {"agent:quentin": {"day": 5.0, "credits_day": 100, "stop": True}}
    cfg.save()
    SG.reset()
    grant = SG.mint(
        SG.GrantRequest(seat="quentin", scope=["gemini-music:generate-clip"], cap_usd=1.00,
                        task_line="score the sample reel"),
        "t-sample-q",
        "approved by the owner (test)",
    )
    film_dir = agent_desk_root("quentin") / "films" / "sample-uncertain"
    film_dir.mkdir(parents=True, exist_ok=True)
    mode = {"how": "died"}

    def _fake_invoke(plugin_id, raw, action_id, params, **kw):
        if mode["how"] == "died":
            raise RuntimeError("sample connection dropped mid-way")
        return ActionResult(plugin_id=plugin_id, action_id=action_id, mode="interpret", code=3,
                            body="", user_text="", model_text="",
                            error=f"exit 3: {MAY_HAVE_BEEN_SENT}", played=True)

    monkeypatch.setattr("xlii.plugin_call.invoke_action", _fake_invoke)
    monkeypatch.setattr("xlii.plugin_form.auth_form_target", lambda _p: None)
    ctx_q = SimpleNamespace(seat_name="quentin", seat_room="", subscribed_plugins=["gemini-music"],
                            plan_mode=False, open_plugin_form=None, project=None, cfg=cfg,
                            spend_grant=grant.id, spend_ticket="t-sample-q", spend_away="",
                            spend_lines=[], traffic=False, yolo=False)

    def call(prompt: str, name: str):
        return t_plugin_call(ctx_q, {"plugin": "gemini-music", "action": "generate-clip",
                                     "params": {"prompt": prompt, "output": str(film_dir / name)}})

    with pytest.raises(RuntimeError):
        call("sample pulse one", "died.mp3")
    rows = QS.read_film_ledger("sample-uncertain")
    assert len(rows) == 1 and rows[0]["usd"] == pytest.approx(0.04) and rows[0]["step"] == "grant"
    assert SG.load(grant.id).spent_usd == pytest.approx(0.04)

    mode["how"] = "said so"
    r = call("sample pulse two", "said.mp3")
    assert r.is_error, r.content
    assert len(QS.read_film_ledger("sample-uncertain")) == 2
    assert SG.load(grant.id).spent_usd == pytest.approx(0.08)
    assert QS.daily_spend("quentin").total_usd == pytest.approx(0.08)
    SG.reset()
