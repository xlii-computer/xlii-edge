"""Webcode opens the glass sitting — the phone Face on a headless body
(proposals/webcode-opens-glass-sitting.md 3a–3e)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from xlii.occupancy import REMOTE_LAB_IDLE_S, SITTING_TIER_GLASS, Occupancy
from xlii.serve_gate import normalize_code
from xlii.serve_spool import append_pending, drain_pending, take_pending

NOW = 100_000.0
CODE_A = "ABCD-EFGH"


# --- 3a: Occupancy.ensure_remote_lab_glass --------------------------------------


def test_ensure_on_a_closed_body_opens_glass_for_the_phone():
    """source: spec proposals/webcode-opens-glass-sitting.md 5a (closed → opened, glass, phone, fresh id)"""
    occ = Occupancy()
    assert occ.ensure_remote_lab_glass(now=NOW) == "opened"
    rl = occ.remote_lab
    assert rl.open and not rl.locked and rl.tier == SITTING_TIER_GLASS and rl.source == "phone"
    assert rl.id


def test_ensure_on_a_live_glass_sitting_keeps_it_and_its_grants():
    """source: spec proposals/webcode-opens-glass-sitting.md 5a (live glass → kept, same id and device, idle clock refreshed)"""
    occ = Occupancy()
    occ.open_remote_lab(now=NOW, source="face", device="phone", tier=SITTING_TIER_GLASS)
    sid = occ.remote_lab.id
    assert occ.ensure_remote_lab_glass(now=NOW + 60) == "kept"
    assert occ.remote_lab.id == sid
    assert occ.remote_lab.device == "phone"
    assert occ.remote_lab.last_agent_at == NOW + 60


def test_ensure_on_a_live_door_promotes_it_and_keeps_the_device():
    """source: spec proposals/webcode-opens-glass-sitting.md 5a (live door with device=phone → promoted, glass, device kept, new id)"""
    occ = Occupancy()
    occ.open_remote_lab(now=NOW, source="face", device="phone")
    sid = occ.remote_lab.id
    assert occ.ensure_remote_lab_glass(now=NOW + 10) == "promoted"
    assert occ.remote_lab.tier == SITTING_TIER_GLASS
    assert occ.remote_lab.device == "phone"
    assert occ.remote_lab.id != sid


def test_ensure_reopens_an_idle_sitting_and_idle_still_locks_it_after():
    """source: spec proposals/webcode-opens-glass-sitting.md 5a (open but idle → opened, unlocked, device kept; tick locks it after 300 s)"""
    occ = Occupancy()
    occ.open_remote_lab(now=NOW, source="face", device="phone", tier=SITTING_TIER_GLASS)
    later = NOW + REMOTE_LAB_IDLE_S + 1
    occ.tick(now=later)
    assert occ.remote_lab.locked
    assert occ.ensure_remote_lab_glass(now=later) == "opened"
    assert not occ.remote_lab.locked and occ.remote_lab.device == "phone"
    occ.tick(now=later + REMOTE_LAB_IDLE_S)
    assert occ.remote_lab.locked


# --- 3c: spool audience ---------------------------------------------------------


def test_public_drain_leaves_glass_codes_for_the_glass(tmp_path):
    """source: spec proposals/webcode-opens-glass-sitting.md 3c (public drain_pending cannot consume a glass-scoped code first)"""
    append_pending(tmp_path, CODE_A, ttl_s=300, mode="full", now=NOW, audience="glass")
    append_pending(tmp_path, "JKLM-NPQR", ttl_s=900, mode="full", now=NOW)
    drained = drain_pending(tmp_path)
    assert [p["code"] for p in drained] == [normalize_code("JKLM-NPQR")]
    got = take_pending(tmp_path, CODE_A, now=NOW + 1)
    assert got is not None and got["audience"] == "glass"


def test_an_entry_without_audience_is_public(tmp_path):
    """source: invariant spool entries written before audience existed drain to the public serve spine as before"""
    append_pending(tmp_path, CODE_A, ttl_s=300, mode="full", now=NOW)
    assert [p["code"] for p in drain_pending(tmp_path)] == [normalize_code(CODE_A)]


# --- 3c + 3d: the daemon --------------------------------------------------------


@pytest.fixture
def daemon(monkeypatch, tmp_path):
    pytest.importorskip("slixmpp")
    from xlii import daemon as daemon_mod
    from xlii.daemon import CommandDaemon
    from xlii.daemon_gate import WebcodeMintLimiter

    monkeypatch.setenv("XLII_OCCUPANCY_PATH", str(tmp_path / "occ.json"))
    monkeypatch.setattr(daemon_mod, "_serve_public_settings", lambda: ("https://pub.example", 900))
    monkeypatch.setattr(daemon_mod, "_tailnet_glass_base_url", lambda: "http://throne:8042")

    class _D(CommandDaemon):
        def __init__(self):
            self.cfg = SimpleNamespace()
            self.webcode_mint_limiter = WebcodeMintLimiter()
            self.audit = []

        def __del__(self):
            pass

        def _audit(self, s, b, st):
            self.audit.append(st)

    d = _D()
    d.state_dir = tmp_path / "state"
    d.state_dir.mkdir()
    return d


def _glass(monkeypatch, on: bool):
    monkeypatch.setattr("xlii.face_remote.load_tailnet_allowlist", lambda path=None: ["phone"] if on else [])


def _mint(d, *, public=False):
    from xlii.daemon_gate import DispatchDecision

    dec = DispatchDecision(kind="webcode", audit="webcode: mint", webcode_action="mint", webcode_mode="full",
                           webcode_public=public)
    return d._webcode_mint("me@x", mode="full", now=NOW, state_dir=d.state_dir,
                           glass=d._webcode_opens_glass(dec))


def test_webcode_on_a_glass_body_opens_the_glass_sitting(daemon, monkeypatch):
    """source: spec proposals/webcode-opens-glass-sitting.md 5a (/admin <code> → /webcode: reply is a code and the sitting is open, unlocked, glass, phone)"""
    from xlii.occupancy_store import load_live

    _glass(monkeypatch, True)
    reply = _mint(daemon)
    assert reply.startswith("code: ") and "http://throne:8042" in reply
    rl = load_live(now=NOW).remote_lab
    assert rl.open and not rl.locked and rl.tier == "glass" and rl.source == "phone"
    assert "sitting opened (glass, phone; scoped)" in daemon.audit
    assert drain_pending(daemon.state_dir) == []          # public serve can't take it


def test_glass_codes_live_no_longer_than_the_sitting(daemon, monkeypatch):
    """source: spec proposals/webcode-opens-glass-sitting.md TASK brief (effective_ttl_s = min(code_ttl_s, remote_lab_idle_s) for phone /webcode)"""
    from xlii.webcode_mail import code_from_webcode_reply

    _glass(monkeypatch, True)
    code = code_from_webcode_reply(_mint(daemon))
    assert take_pending(daemon.state_dir, code, now=NOW + REMOTE_LAB_IDLE_S + 1) is None


def test_webcode_public_and_a_body_with_no_glass_mint_as_before(daemon, monkeypatch):
    """source: invariant a body without a tailnet glass, or `webcode public`, mints for the public serve page and leaves the sitting alone"""
    from xlii.occupancy_store import load_live

    _glass(monkeypatch, True)
    reply = _mint(daemon, public=True)
    assert "https://pub.example" in reply
    assert not load_live(now=NOW).remote_lab.open
    assert len(drain_pending(daemon.state_dir)) == 1
    _glass(monkeypatch, False)
    _mint(daemon)
    assert not load_live(now=NOW).remote_lab.open


def test_a_refused_mint_never_opens_the_sitting(daemon, monkeypatch):
    """source: spec proposals/webcode-opens-glass-sitting.md 5a (a [daemon] refusal from the mint leaves occupancy closed)"""
    from xlii.occupancy_store import load_live

    _glass(monkeypatch, True)
    monkeypatch.setattr(daemon.webcode_mint_limiter, "check", lambda jid, now: (False, "slow down"))
    assert _mint(daemon) == "[daemon] slow down"
    assert not load_live(now=NOW).remote_lab.open


def test_a_failed_open_withdraws_the_code(daemon, monkeypatch):
    """source: spec proposals/webcode-opens-glass-sitting.md 5a (ensure raises after a mint: error reported, the minted code removed from pending)"""
    _glass(monkeypatch, True)

    def boom(**_):
        raise OSError("occupancy unwritable")

    monkeypatch.setattr("xlii.repl_cmds.remote_lab.ensure_glass_sitting", boom)
    reply = _mint(daemon)
    assert reply.startswith("[daemon] could not open the glass sitting")
    from xlii.serve_spool import _read, spool_path

    assert _read(spool_path(daemon.state_dir))["pending"] == []


def test_phone_reopen_of_an_idle_glass_sitting_stays_glass(daemon, monkeypatch):
    """source: spec proposals/webcode-opens-glass-sitting.md 5a (idle-locked glass sitting, /admin <code> + /remote-control → tier stays glass, device kept)"""
    from xlii.occupancy_store import load_live, mutate

    mutate(lambda o: o.open_remote_lab(now=NOW - REMOTE_LAB_IDLE_S - 1, source="face",
                                       device="phone", tier="glass"), now=NOW - REMOTE_LAB_IDLE_S - 1)
    monkeypatch.setattr(daemon, "_sitting_live", lambda now: False)
    monkeypatch.setattr(daemon, "_elevated_or_refuse", lambda s, v: None)  # None = may run
    monkeypatch.setattr("xlii.daemon.time.time", lambda: NOW)
    reply = daemon._run_remote_lab("me@x", SimpleNamespace(remote_lab_action="open", reply=None))
    rl = load_live(now=NOW).remote_lab
    assert rl.tier == "glass" and rl.device == "phone" and not rl.locked
    assert "sitting open" in reply


def test_phone_open_on_a_closed_body_is_still_a_door(daemon, monkeypatch):
    """source: spec proposals/webcode-opens-glass-sitting.md 3d (bare phone /remote-control on a closed body stays door-tier)"""
    from xlii.occupancy_store import load_live

    monkeypatch.setattr(daemon, "_sitting_live", lambda now: False)
    monkeypatch.setattr(daemon, "_elevated_or_refuse", lambda s, v: None)  # None = may run
    monkeypatch.setattr("xlii.daemon.time.time", lambda: NOW)
    daemon._run_remote_lab("me@x", SimpleNamespace(remote_lab_action="open", reply=None))
    rl = load_live(now=NOW).remote_lab
    assert rl.open and rl.tier == "door" and rl.device == ""


# --- 3e: the phone-facing hint -------------------------------------------------


def test_the_glass_hint_sends_the_phone_to_its_own_ceremony(monkeypatch):
    """source: spec proposals/webcode-opens-glass-sitting.md 3e (the glass hint contains sitting and /webcode, not desk; the default text is unchanged)"""
    from xlii import face_remote

    monkeypatch.setattr(face_remote, "sitting_allows_remote", lambda: False)
    glass = face_remote.ingest_face_turn(object(), "hi", claim_mouth=False,
                                         closed_hint=face_remote.GLASS_CLOSED_HINT)
    assert "sitting closed" in glass and "/webcode" in glass and "desk" not in glass
    default = face_remote.ingest_face_turn(object(), "hi")
    assert default == "[face] sitting closed — desk /remote-control open then text this window"


def test_classify_webcode_public():
    """source: shape"""
    from xlii.daemon_gate import _classify_webcode

    d = _classify_webcode("webcode public")
    assert d.webcode_action == "mint" and d.webcode_public
    assert not _classify_webcode("webcode").webcode_public
