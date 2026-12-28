"""howie — the xlii nerd, a stock seat whose desk is xlii's OWN install
(2026-09-23). "This project" means xlii itself, wherever it lives."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from xlii.roster import save_roster, validate


@pytest.fixture
def cfg_env(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setattr("xlii.persona.PERSONAS_DIR", cfg_dir / "personas")
    return cfg_dir


def _seats(**seats):
    save_roster(validate({"v": 1, "seats": seats}))


def _fake_install(tmp_path, monkeypatch, *, source: bool):
    base = tmp_path / ("src" if source else "site-packages")
    pkg = base / "xlii"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    if source:
        (base / "pyproject.toml").write_text('[project]\nname = "xlii"\n')
    import xlii

    monkeypatch.setattr(xlii, "__file__", str(pkg / "__init__.py"))
    return base, pkg


def test_source_install_root_is_the_repo(tmp_path, monkeypatch):
    """source: shape"""
    from xlii.seat_room import xlii_install_root

    base, _pkg = _fake_install(tmp_path, monkeypatch, source=True)
    assert xlii_install_root() == base.resolve()


def test_wheel_install_root_is_the_package_not_site_packages(tmp_path, monkeypatch):
    """source: shape"""
    from xlii.seat_room import xlii_install_root

    _base, pkg = _fake_install(tmp_path, monkeypatch, source=False)
    assert xlii_install_root() == pkg.resolve()


def test_self_desk_stand_in_is_never_saved(tmp_path, monkeypatch):
    """source: invariant self desk stand in is never saved"""
    from xlii.project_paths import hole_tape_dir
    from xlii.seat_room import xlii_self_desk

    _base, pkg = _fake_install(tmp_path, monkeypatch, source=False)
    desk = xlii_self_desk()
    assert desk.project_root == pkg.resolve() and desk.name == "xlii (self)"
    assert not (pkg / ".xlii").exists()
    assert hole_tape_dir(desk) is None     # turns never land in the install


def test_only_the_self_desk_stand_in_is_tapeless(tmp_path):
    """source: invariant only the self desk stand in is tapeless"""
    from xlii.project_paths import hole_tape_dir

    plain = SimpleNamespace(project_root=tmp_path / "p", name="p")
    assert hole_tape_dir(plain) == (tmp_path / "p" / ".xlii" / "turns").resolve()
    stand_in = SimpleNamespace(project_root=tmp_path / "p", name="p", self_desk=True)
    assert hole_tape_dir(stand_in) is None


def test_howie_room_desk_is_xlii_not_the_owner_desk(cfg_env, tmp_path, monkeypatch):
    """source: shape"""
    from xlii.seat_room import resolve_seat_room

    _base, pkg = _fake_install(tmp_path, monkeypatch, source=False)
    _seats(howie={"cap": "worker", "hire": "read", "brain": "pool", "selfdesk": True})
    owner_desk = SimpleNamespace(project_root=tmp_path / "work", name="work")
    (tmp_path / "work").mkdir()
    room = resolve_seat_room("howie", desk=owner_desk)
    assert room.selfdesk is True
    assert room.desk.project_root == pkg.resolve()
    assert "xlii's OWN install" in room.desk_line


def test_howie_palette_reads_and_knows_commands_but_never_writes(cfg_env):
    """source: invariant howie palette reads and knows commands but never writes"""
    from xlii.seat_room import mark_session, resolve_seat_room, seat_room_schemas

    _seats(howie={"cap": "worker", "hire": "read", "brain": "pool", "selfdesk": True},
           sarah={"cap": "worker", "hire": "read", "brain": "pool"})

    def names(seat):
        s = SimpleNamespace()
        mark_session(s, resolve_seat_room(seat))
        return {x["function"]["name"] for x in seat_room_schemas(s)}

    howie, sarah = names("howie"), names("sarah")
    assert {"command_help", "read_file", "grep"} <= howie
    assert "write_file" not in howie and "edit_file" not in howie
    assert "command_help" not in sarah


def test_howie_ticket_works_on_the_self_desk(tmp_path, monkeypatch):
    """source: shape"""
    from xlii.seat_run import resolve_seat_workplace

    _base, pkg = _fake_install(tmp_path, monkeypatch, source=False)
    seat = SimpleNamespace(name="howie", selfdesk=True, desk="session", hire="read")
    ticket = SimpleNamespace(borrowed=False, kind="house")
    desk = resolve_seat_workplace(ticket, seat, cfg=None)
    assert Path(desk.project_root) == pkg.resolve()


def test_howie_is_a_system_agent_and_its_role_keeps_its_lane():
    """source: spec proposals/house-team.md (howie, the stock seat whose desk is xlii's own install)"""
    from xlii.stock_seats import CORE_SEATS, STOCK_SEATS

    assert "howie" in CORE_SEATS and "howie" not in STOCK_SEATS
    assert CORE_SEATS["howie"].selfdesk is True and CORE_SEATS["howie"].hire == "read"
    role = CORE_SEATS["howie"].role
    assert "TALK" in role and "HOW" in role and "command_help" in role
    assert "read-only" in role and "Doctor" in role and "Mojo" in role
    assert "file:line" in role
