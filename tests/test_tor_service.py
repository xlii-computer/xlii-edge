"""xlii's tor as a systemd user unit (proposals/onion-rung.md follow-up 4).
Every systemctl call is a fake: the real service manager is never touched."""

from __future__ import annotations

import subprocess

import pytest

from xlii import onion_setup, tor, tor_service


class FakeSystemctl:
    def __init__(self, *, active: bool = False, fail: tuple[str, ...] = ()):
        self.calls: list[list[str]] = []
        self.active, self.fail = active, fail

    def __call__(self, argv, **kw):
        self.calls.append(list(argv))
        verb = argv[2] if len(argv) > 2 else ""
        if verb == "is-active":
            return subprocess.CompletedProcess(argv, 0 if self.active else 3, "", "")
        if verb in self.fail:
            return subprocess.CompletedProcess(argv, 1, "", f"{verb} broke")
        return subprocess.CompletedProcess(argv, 0, "", "")


def _which(name):
    return {"systemctl": "/usr/bin/systemctl", "tor": "/usr/sbin/tor"}.get(name)


@pytest.fixture
def box(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(onion_setup, "instance_dir", lambda: tmp_path / "tor")
    monkeypatch.setattr(tor, "daemon_status", lambda: None)
    return tmp_path


def test_install_writes_the_unit_and_starts_it(box):
    """source: owner 2026-11-03 "that order works, go ahead" — xlii's tor was a detached process and would not survive a reboot"""
    onion_setup.write_torrc(8780)
    run = FakeSystemctl()
    res = tor_service.install(platform="linux", run=run, which=_which)
    assert res.rc == 0
    unit = tor_service.service_path().read_text()
    assert f'ExecStart="/usr/sbin/tor" -f "{box / "tor" / "torrc"}" --RunAsDaemon 0' in unit
    assert "Restart=on-failure" in unit and "WantedBy=default.target" in unit
    assert ["systemctl", "--user", "daemon-reload"] in run.calls
    assert ["systemctl", "--user", "enable", "--now", "xlii-tor.service"] in run.calls
    assert any("loginctl enable-linger" in ln for ln in res.lines)


def test_install_refuses_a_second_tor_on_the_same_folder_and_writes_nothing(box, monkeypatch):
    """source: invariant two tors on one DataDirectory: the second dies on the lock — install names the running one instead"""
    onion_setup.write_torrc(8780)
    monkeypatch.setattr(tor, "daemon_status", lambda: tor.TorStatus("0.4.9.12", 100, "Done"))
    res = tor_service.install(platform="linux", run=FakeSystemctl(active=False), which=_which)
    assert res.rc == 1 and "already running outside the unit" in res.lines[0] and "pkill -f" in res.lines[0]
    assert not tor_service.service_path().exists()
    again = tor_service.install(platform="linux", run=FakeSystemctl(active=True), which=_which)
    assert again.rc == 0                                         # the running tor IS the unit: fine


def test_install_refuses_by_name_and_rolls_back_a_failed_start(box):
    """source: invariant install leaves nothing behind when it cannot finish"""
    assert "Linux only" in tor_service.install(platform="darwin").lines[0]
    assert "xlii tor setup" in tor_service.install(platform="linux", run=FakeSystemctl(), which=_which).lines[0]
    onion_setup.write_torrc(8780)
    assert "tor is not installed" in tor_service.install(
        platform="linux", run=FakeSystemctl(), which=lambda n: "/usr/bin/systemctl" if n == "systemctl" else None).lines[0]
    res = tor_service.install(platform="linux", run=FakeSystemctl(fail=("enable",)), which=_which)
    assert res.rc == 1 and "enable broke" in " ".join(res.lines)
    assert not tor_service.service_path().exists()
    with pytest.raises(ValueError, match="newline or a quote"):
        tor_service.unit_text('/usr/sbin/tor"; rm -rf ~', box / "torrc")


def test_uninstall_stops_and_removes_and_status_says_which(box):
    """source: spec proposals/onion-rung.md (follow-up 4: a systemd user unit for xlii's tor)"""
    run = FakeSystemctl()
    assert tor_service.status(run=run).lines == ["tor service: not installed (xlii tor service install)"]
    onion_setup.write_torrc(8780)
    tor_service.install(platform="linux", run=run, which=_which)
    assert "active" in tor_service.status(run=FakeSystemctl(active=True)).lines[0]
    res = tor_service.uninstall(run=run)
    assert ["systemctl", "--user", "disable", "--now", "xlii-tor.service"] in run.calls
    assert not tor_service.service_path().exists() and "keeps its address" in res.lines[-1]
    assert tor_service.uninstall(run=run).lines[0].startswith("tor service: no ")
