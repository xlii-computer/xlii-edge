"""Offline tests for owner-shared location reaching atlas's brain for one turn
only and "here" surviving a daemon restart (speak-easy #83).

source: xlii/atlas_hands.py, xlii/maps_remote.py, xlii/seat_mouths.py, xlii/seat_run.py, xlii/job_steps.py
"""

from __future__ import annotations

import asyncio
import json
import stat
import time
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import pytest

from xlii import atlas_hands as AH
from xlii import job_steps as JS
from xlii import maps_remote as MR
from xlii import seat_mouths as SM
from xlii import seat_run as SR
from xlii.config import GlobalConfig
from xlii.daemon_gate import DaemonConfig
from xlii.job_board import JobBoard
from xlii.roster import Seat


class _FakeStanza:
    def __init__(self, sender: str, body: str = "", *, thread: str = "") -> None:
        self.xml = ET.Element("{jabber:client}message")
        if thread:
            ET.SubElement(self.xml, "{jabber:client}thread").text = thread
        self._vals = {"type": "chat", "from": sender, "body": body}

    def __getitem__(self, key: str) -> str:
        return self._vals[key]


class _FakeInner:
    def __init__(self, body: str) -> None:
        self._body = body
        self.xml = ET.Element("{jabber:client}message")

    def __getitem__(self, key: str) -> str:
        return self._body if key == "body" else ""


class _FakeXEP:
    def __init__(self, body: str) -> None:
        self.body = body

    def is_encrypted(self, _stanza: object) -> set[str]:
        return {"eu.siacs.conversations.axolotl"}

    async def decrypt_message(self, stanza: object):
        bare = stanza["from"].split("/")[0]
        return (
            _FakeInner(self.body),
            SimpleNamespace(trust_level_name="TRUSTED", device_id=7, bare_jid=bare, identity_key="samplekey"),
        )


def _make_mouth(tmp_path: Path, body: str, *, allowed: list[str], admins: list[str] | None, audits: list[str]):
    cfg_kwargs = dict(
        jid="throne@example.test",
        password_env="PW",
        state_file=tmp_path / "state",
        verbs_dir=tmp_path / "verbs",
        audit_log=tmp_path / "audit.log",
        allowed_jids=allowed,
        max_per_minute=30,
        lockout_threshold=5,
        lockout_duration_s=300,
        fallback_enabled=False,
        fallback_workspace=tmp_path,
    )
    if admins is not None:
        cfg = DaemonConfig(**cfg_kwargs, admin_jids=admins)
    else:
        cfg = SimpleNamespace(allowed_jids=allowed)
    house = SimpleNamespace(
        cfg=cfg,
        rate_limiter=SimpleNamespace(check=lambda _s: (True, "")),
        boundjid=SimpleNamespace(bare="throne@example.test"),
        _audit=lambda _s, _c, msg: audits.append(msg),
    )
    xep = _FakeXEP(body)

    class _Mouth:
        def __init__(self) -> None:
            self.account = SimpleNamespace(seat="atlas", jid="atlas@example.test", localpart="atlas", bench=False)
            self.house = house
            self.started_at = 0.0
            self.running = False

        def show(self, _state) -> None:
            pass

        def __getitem__(self, key: str):
            assert key == "xep_0384"
            return xep

    return _Mouth(), xep


def test_here_survives_daemon_restart_for_remaining_time_and_drops_on_expiry(tmp_path, monkeypatch):
    """source: owner 2026-12-20 "A, and make here survive restarts" (speak-easy #83: "here"
    is stored mode 0600 in a house-only file on disk, survives a daemon restart wiping RAM for
    its remaining time, drops its file when it runs out, and the reply says when it runs out)."""
    rt_dir = tmp_path / "runtime"
    rt_dir.mkdir()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(rt_dir))
    cfg_maps = tmp_path / "cfg" / "maps"
    monkeypatch.setattr(MR, "places_path", lambda: cfg_maps / "places.json")

    t0 = time.mktime((2026, 12, 20, 14, 10, 0, 0, 0, -1))
    now = [t0]
    monkeypatch.setattr(AH.time, "time", lambda: now[0])

    taken = MR.told("geo:12.345600,-56.789100;u=15")
    assert taken is not None
    reply, audit = taken
    until_s = time.strftime("%H:%M", time.localtime(t0 + AH.HERE_S))
    assert until_s in reply
    assert AH.no_numbers(reply) and AH.no_numbers(audit)

    # Stored in a 0600 file inside a 0700 house-only directory, NOT in RAM
    hp = AH.here_path()
    assert hp.is_file()
    assert stat.S_IMODE(hp.stat().st_mode) == 0o600
    assert stat.S_IMODE(hp.parent.stat().st_mode) == 0o700
    assert not (rt_dir / "xlii" / "atlas" / "here.json").exists()

    # Simulate a daemon restart wiping $XDG_RUNTIME_DIR while 5 minutes remain
    for p in list(rt_dir.rglob("*")):
        if p.is_file():
            p.unlink()
    now[0] = t0 + 600.0
    assert AH.here() == (12.3456, -56.7891)
    assert AH.here_status() == (t0, t0 + AH.HERE_S, True)

    # Once past expiry, "here" returns None AND the file on disk is dropped
    now[0] = t0 + AH.HERE_S + 1.0
    assert AH.here() is None
    assert not hp.exists()
    assert AH.here_status() is None


def test_here_stamped_ahead_of_the_clock_is_not_kept_past_its_time(tmp_path, monkeypatch):
    """source: spec speak-easy #83 (dispatch 2026-12-20 13:28 CST: "kept for its time in a file
    only the house can read (not RAM), and dropped when it runs out")"""
    monkeypatch.setattr(MR, "places_path", lambda: tmp_path / "cfg" / "maps" / "places.json")
    t0 = time.mktime((2026, 12, 20, 14, 10, 0, 0, 0, -1))
    now = [t0]
    monkeypatch.setattr(AH.time, "time", lambda: now[0])
    hp = AH.here_path()
    hp.parent.mkdir(parents=True)
    # kept while the clock was three hours ahead; the clock has been set right since
    hp.write_text(json.dumps({"lat": 12.3456, "lon": -56.7891, "at": t0 + 3 * 3600, "shared": True}), encoding="utf-8")
    assert AH.here_status() is None and not hp.exists()
    hp.write_text(json.dumps({"lat": 12.3456, "lon": -56.7891, "at": t0 + 3 * 3600, "shared": True}), encoding="utf-8")
    now[0] = t0 + 2 * 3600            # two hours on, still "before" the stamp
    assert AH.here() is None and not hp.exists()
    # a stamp a few seconds ahead (two clocks a moment apart) is still kept
    AH.set_here((12.3456, -56.7891), shared=True)
    now[0] -= 5
    assert AH.here() == (12.3456, -56.7891)

def test_here_is_dropped_when_its_time_runs_out_read_or_not(tmp_path, monkeypatch):
    """source: spec speak-easy #83 (dispatch 2026-12-20 13:28 CST: "kept for its time in a file
    only the house can read (not RAM), and dropped when it runs out")"""
    monkeypatch.setattr(MR, "places_path", lambda: tmp_path / "cfg" / "maps" / "places.json")
    t0 = time.mktime((2026, 12, 20, 14, 10, 0, 0, 0, -1))
    now = [t0]
    monkeypatch.setattr(AH.time, "time", lambda: now[0])
    assert AH.here_left() is None
    AH.set_here((12.3456, -56.7891), shared=True)
    hp = AH.here_path()
    now[0] = t0 + 600
    assert AH.here_left() == AH.HERE_S - 600 and hp.is_file()
    now[0] = t0 + AH.HERE_S + 1           # nothing has read it since: the pass drops it all the same
    assert AH.here_left() is None and not hp.exists()


def test_the_daemon_drops_here_as_its_time_runs_out(tmp_path, monkeypatch):
    """source: spec speak-easy #83 (dispatch 2026-12-20 13:28 CST: "kept for its time in a file
    only the house can read (not RAM), and dropped when it runs out")"""
    pytest.importorskip("slixmpp")
    from xlii import daemon as D

    monkeypatch.setattr(MR, "places_path", lambda: tmp_path / "cfg" / "maps" / "places.json")
    t0 = time.mktime((2026, 12, 20, 14, 10, 0, 0, 0, -1))
    now = [t0]
    monkeypatch.setattr(AH.time, "time", lambda: now[0])
    AH.set_here((12.3456, -56.7891), shared=True)
    hp = AH.here_path()
    now[0] = t0 + AH.HERE_S - 30           # half a minute left, and nothing will read it
    me = SimpleNamespace(shutdown_requested=False)
    waits: list[float] = []

    async def sleep(s: float) -> None:
        waits.append(s)
        now[0] += s
        me.shutdown_requested = len(waits) == 2

    monkeypatch.setattr(D.asyncio, "sleep", sleep)
    asyncio.run(D.CommandDaemon._here_loop(me))
    assert waits == [31.0, 60.0] and not hp.exists()


def test_shared_point_reaches_atlas_brain_for_one_turn_only_never_stored_or_logged(tmp_path, monkeypatch, caplog):
    """source: owner 2026-12-20 "A, and make here survive restarts" (speak-easy #83: the shared
    point reaches atlas's brain for that one turn only via ephemeral ambient_context with
    persist=False; never written to a log, tape, file, memory, ticket or later turn)."""
    monkeypatch.setattr(MR, "places_path", lambda: tmp_path / "maps" / "places.json")
    monkeypatch.setattr(SR, "house_is_dark", lambda: False)
    atlas_seat = Seat(name="atlas", role="geographer", persona="atlas", hire="read", desk="home")
    scribe_seat = Seat(name="scribe", role="writer", persona="scribe", hire="read", desk="home")
    monkeypatch.setattr(SR, "load_roster", lambda: SimpleNamespace(seats={"atlas": atlas_seat, "scribe": scribe_seat}))

    board = JobBoard(tmp_path / "board")
    cfg = GlobalConfig()
    t0 = time.mktime((2026, 12, 20, 14, 10, 0, 0, 0, -1))
    monkeypatch.setattr(AH.time, "time", lambda: t0)
    AH.set_here((12.3456, -56.7891), shared=True)

    seen_calls: list[dict] = []

    def _fake_oneshot(persona, ask, **kwargs):
        seen_calls.append({"ask": ask, "ambient": kwargs.get("ambient_context", ""), "persist": kwargs.get("persist")})
        return "Got your shared location."

    with caplog.at_level("DEBUG"):
        out = SR.run_seat_json(
            "atlas",
            MR.SHARED_TURN_TASK,
            cfg,
            oneshot=_fake_oneshot,
            board=board,
            shared_point=(12.3456, -56.7891),
            shared_until=t0 + AH.HERE_S,
        )

    assert out["status"] == "done"
    assert out["ticket"] == ""
    assert out["reply"] == "Got your shared location."
    assert len(seen_calls) == 1
    assert "12.345600, -56.789100" in seen_calls[0]["ambient"]
    assert "12.3456" not in seen_calls[0]["ask"]
    assert seen_calls[0]["persist"] is False

    # Zero ticket or tape files written to the job board
    assert not list((tmp_path / "board").rglob("*.json"))
    # Zero coordinates in logs
    assert "12.3456" not in caplog.text and "56.7891" not in caplog.text

    # Later turn sees NO coordinates in ambient or task, while "here" still serves map tools
    seen_calls.clear()
    out2 = SR.run_seat_json(
        "atlas",
        "What coffee shops are near here?",
        cfg,
        oneshot=_fake_oneshot,
        board=board,
    )
    assert out2["status"] == "done"
    assert len(seen_calls) == 1
    assert "12.3456" not in seen_calls[0]["ambient"] and "56.7891" not in seen_calls[0]["ambient"]
    assert AH.here() == (12.3456, -56.7891)

    # Non-maps seats refuse shared_point
    bad = SR.run_seat_json("scribe", "hi", cfg, oneshot=_fake_oneshot, board=board, shared_point=(12.3456, -56.7891))
    assert bad["status"] == "error"


def test_owner_geo_share_runs_one_turn_with_expiry_and_guest_or_stranger_changes_nothing(tmp_path, monkeypatch):
    """source: owner 2026-12-20 "A, and make here survive restarts" (speak-easy #83: owner's geo:
    saves here, runs one atlas turn with the point, replies with expiry time and coordinate-free
    audit; a guest's, stranger's, or ownerless house's geo: changes nothing)."""
    rt_dir = tmp_path / "runtime"
    rt_dir.mkdir()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(rt_dir))
    monkeypatch.setattr(MR, "places_path", lambda: tmp_path / "maps" / "places.json")
    monkeypatch.setattr("xlii.roster.lane_open", lambda _seat: True)
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)

    t0 = time.mktime((2026, 12, 20, 14, 10, 0, 0, 0, -1))
    monkeypatch.setattr(AH.time, "time", lambda: t0)
    until_s = time.strftime("%H:%M", time.localtime(t0 + AH.HERE_S))

    owner = "sample_owner@example.test"
    guest = "sample_guest@example.test"
    stranger = "sample_stranger@example.test"
    audits: list[str] = []
    mouth, xep = _make_mouth(tmp_path, "", allowed=[owner, guest], admins=[owner], audits=audits)
    sent: list[tuple[str, str]] = []
    turns: list[str] = []

    async def _fake_send(_mouth, to: str, body: str, *, dress=None):
        sent.append((to, body))
        return True

    def _fake_run(_seat: str, ask: str):
        turns.append(ask)
        return SimpleNamespace(ok=True, reply="Got it — what are you looking for nearby?", detail="")

    # 1. Owner shares geo: -> saves here, runs one turn with point, replies with expiry, clean audit
    xep.body = "geo:12.345600,-56.789100;u=10"
    asyncio.run(SM.handle_dm(
        mouth,
        _FakeStanza(f"{owner}/phone"),
        cfg_load=lambda: SimpleNamespace(xmpp={}),
        run_seat=_fake_run,
        send=_fake_send,
    ))
    assert AH.here() == (12.3456, -56.7891)
    assert len(turns) == 1 and "12.345600, -56.789100" in turns[0]
    assert len(sent) == 1 and sent[0][0] == owner
    assert "Got it — what are you looking for nearby?" in sent[0][1]
    assert until_s in sent[0][1]
    assert all("12.3456" not in a and "56.7891" not in a for a in audits)
    assert any("maps: a shared location, kept as here" in a for a in audits)

    # 2. Allowlisted guest shares geo: -> changes nothing, zero turns
    sent.clear()
    turns.clear()
    audits.clear()
    xep.body = "geo:23.456700,-67.890100"
    asyncio.run(SM.handle_dm(
        mouth,
        _FakeStanza(f"{guest}/phone"),
        cfg_load=lambda: SimpleNamespace(xmpp={}),
        run_seat=_fake_run,
        send=_fake_send,
    ))
    assert AH.here() == (12.3456, -56.7891)
    assert turns == [] and sent == []
    assert any("shared location ignored (not owner)" in a for a in audits)
    assert all("23.4567" not in a and "67.8901" not in a for a in audits)

    # 3. Stranger (not allowlisted) shares geo: -> dropped, changes nothing, zero turns
    xep.body = "geo:34.567800,-78.901200"
    asyncio.run(SM.handle_dm(
        mouth,
        _FakeStanza(f"{stranger}/phone"),
        cfg_load=lambda: SimpleNamespace(xmpp={}),
        run_seat=_fake_run,
        send=_fake_send,
    ))
    assert AH.here() == (12.3456, -56.7891)
    assert turns == [] and sent == []

    # 4. House with no admin_jids (fail closed) -> changes nothing, zero turns
    no_admin_audits: list[str] = []
    no_admin_mouth, no_admin_xep = _make_mouth(
        tmp_path, "geo:45.678900,-89.012300", allowed=[owner], admins=None, audits=no_admin_audits
    )
    asyncio.run(SM.handle_dm(
        no_admin_mouth,
        _FakeStanza(f"{owner}/phone"),
        cfg_load=lambda: SimpleNamespace(xmpp={}),
        run_seat=_fake_run,
        send=_fake_send,
    ))
    assert AH.here() == (12.3456, -56.7891)
    assert turns == [] and sent == []


def test_run_seat_process_passes_shared_point_only_via_stdin_pipe_never_argv_or_env(monkeypatch):
    """source: invariant speak-easy #83 (coordinates travel between daemon and seat subprocess
    only over stdin pipe — never in argv, environment variables, or disk files)."""
    captured: dict = {}

    class _FakeProc:
        pid = 12345
        returncode = 0

        def communicate(self, input=None):
            captured["stdin"] = input
            return json.dumps({"status": "done", "ticket": "", "reply": "ok", "reason": "", "class": ""}), ""

    def _fake_popen(argv, **kwargs):
        captured["argv"] = list(argv)
        captured["env"] = dict(kwargs.get("env") or {})
        return _FakeProc()

    monkeypatch.setattr(JS.subprocess, "Popen", _fake_popen)
    ans = JS.run_seat_process(
        "atlas",
        MR.SHARED_TURN_TASK,
        None,
        shared_point=(12.3456, -56.7891),
        shared_until=1797000900.0,
    )
    assert ans.ok and ans.reply == "ok"
    assert "--shared-point-stdin" in captured["argv"]
    assert all("12.3456" not in a and "56.7891" not in a for a in captured["argv"])
    assert all("12.3456" not in str(v) and "56.7891" not in str(v) for v in captured["env"].values())
    payload = json.loads(captured["stdin"])
    assert payload["lat"] == 12.3456 and payload["lon"] == -56.7891
    assert payload["task"] == MR.SHARED_TURN_TASK
