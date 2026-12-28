"""doctor — the core seat that keeps xlii itself healthy (2026-09-23).

Scope is xlii's own health (install + house roster + optional account
probe); projects are Mojo's job. health_check is read-only: it names the
exact fix command and never applies one."""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from xlii.roster import RosterError, load_roster, seat_rm


@pytest.fixture
def cfg_env(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setattr("xlii.persona.PERSONAS_DIR", cfg_dir / "personas")
    return cfg_dir


def test_doctor_is_core_and_irremovable(cfg_env):
    """source: shape"""
    from xlii.stock_seats import CORE_SEATS, STOCK_SEATS, ensure_core_seats

    assert "doctor" in CORE_SEATS and "doctor" not in STOCK_SEATS
    ensure_core_seats()
    seat = load_roster().seats["doctor"]
    assert seat.doctor is True and seat.hire == "read"
    with pytest.raises(RosterError, match="core seat"):
        seat_rm("doctor")


def test_health_check_skips_projects_and_never_applies_fixes(cfg_env, monkeypatch, tmp_path):
    """source: invariant health check skips projects and never applies fixes"""
    from xlii.tool_handlers.health import t_health_check

    monkeypatch.setattr("xlii.doctor.apply_doctor_fix",
                        lambda *a, **k: pytest.fail("doctor must never apply a fix"))
    # stand inside a project: its checks must still be skipped
    (tmp_path / ".xlii").mkdir()
    monkeypatch.chdir(tmp_path)
    res = t_health_check(SimpleNamespace(), {})
    assert not res.is_error
    assert res.content.startswith("xlii health: ")
    assert "project:" not in res.content
    assert "online checks skipped" in res.content


def test_collector_include_project_false_stops_before_projects(tmp_path):
    """source: shape"""
    import xlii.doctor as doc

    events = []
    doc.collect_doctor_findings(project_root=tmp_path, include_project=False,
                            emit=lambda k, p: events.append((k, p)))
    headers = [p for k, p in events if k == "header"]
    assert "install" in headers and not any(str(h).startswith("project") for h in headers)
    assert not any("project checks skipped" in str(p) for _, p in events)


def test_online_probe_names_a_rejected_key(cfg_env, monkeypatch):
    """source: shape"""
    from xlii import xai_mgmt
    from xlii.tool_handlers.health import _account_probe

    monkeypatch.setenv("XAI_MANAGEMENT_API_KEY", "k")

    def rejected(*a, **k):
        raise xai_mgmt.AccountError("GET /auth/... → 401: Invalid bearer token")
    monkeypatch.setattr(xai_mgmt, "resolve_active_team", rejected)
    sev, msg, fix = _account_probe()
    assert sev == "bad" and "401" in msg and "Management Key" in fix
    assert "k" not in msg.split()  # never echoes the key


def test_online_probe_without_a_key_is_ok(cfg_env, monkeypatch):
    """source: shape"""
    from xlii.tool_handlers.health import _account_probe

    monkeypatch.delenv("XAI_MANAGEMENT_API_KEY", raising=False)
    assert _account_probe()[0] == "ok"


def test_path_shim_version_ignores_the_zodiac_tail(monkeypatch, tmp_path):
    # `xlii --version` ends in "year of the horse"; split()[-1] read "horse".
    """source: spec proposals/house-team.md (the doctor seat, 2026-09-23)"""
    import xlii.doctor as doc

    shim = tmp_path / "xlii"
    shim.write_text("")
    monkeypatch.setattr("shutil.which", lambda name: str(shim))
    monkeypatch.setattr(sys, "argv", [str(tmp_path / "other")])
    monkeypatch.setattr(doc.subprocess, "run", lambda *a, **k: SimpleNamespace(
        stdout=f"xlii {doc.__version__} virgo · year of the horse\n"))
    report = doc.collect_doctor_findings(include_project=False)
    msgs = [f.message for f in report.findings if "PATH" in f.message]
    assert msgs and msgs[0].startswith("PATH xlii matches")


def test_only_a_doctor_room_gets_health_check(cfg_env):
    """source: shape"""
    from xlii.door_tools import register
    from xlii.seat_room import mark_session, resolve_seat_room, seat_room_schemas
    from xlii.stock_seats import ensure_core_seats
    from xlii.tool_schemas import tool_schemas

    register()
    assert "health_check" not in {s["function"]["name"] for s in tool_schemas()}
    ensure_core_seats()

    def names(seat):
        s = SimpleNamespace()
        mark_session(s, resolve_seat_room(seat))
        return {x["function"]["name"] for x in seat_room_schemas(s)}

    assert "health_check" in names("doctor")
    assert "health_check" not in names("stork")
    assert "write_file" not in names("doctor")


def test_doctor_role_scope():
    """source: shape"""
    from xlii.stock_seats import CORE_SEATS

    role = CORE_SEATS["doctor"].role
    assert "Projects are not yours" in role
    assert "NEVER apply a fix" in role
    assert "TALK" in role and "CHECK" in role
