"""daemon_lifecycle — pidfile + status snapshot."""

from __future__ import annotations


from xlii.daemon_lifecycle import (
    is_running,
    pidfile_path,
    read_pid,
    status_snapshot,
)


def test_pidfile_roundtrip(tmp_path, monkeypatch):
    """source: property pidfile roundtrip"""
    monkeypatch.setattr("xlii.daemon_lifecycle.runtime_dir", lambda: tmp_path)
    path = pidfile_path()
    path.write_text("4242\n", encoding="utf-8")
    assert read_pid() == 4242
    monkeypatch.setattr("xlii.daemon_lifecycle.pid_alive", lambda pid: pid == 4242)
    assert is_running() is True


def test_status_snapshot_shape(monkeypatch):
    """source: shape"""
    monkeypatch.setattr("xlii.daemon_lifecycle.is_running", lambda: False)
    snap = status_snapshot()
    assert "daemon_running" in snap
    assert "face_running" in snap
    assert "glass_url" in snap


def test_parse_fabric_env(tmp_path):
    """source: spec proposals/done/lifecycle-and-journal.md (the daemon's pidfile and status)"""
    from xlii.daemon_lifecycle import parse_export_env_file

    p = tmp_path / "fabric.env"
    p.write_text(
        "export XMPP_THRONE_PASSWORD='secret'\n"
        "export XLII_DAEMON_KEY='admin-pass'\n",
        encoding="utf-8",
    )
    parsed = parse_export_env_file(p)
    assert parsed["XMPP_THRONE_PASSWORD"] == "secret"
    assert parsed["XLII_DAEMON_KEY"] == "admin-pass"


def test_resolve_launch_key_from_env_file(tmp_path, monkeypatch):
    """source: spec proposals/done/lifecycle-and-journal.md (the daemon's pidfile and status)"""
    from xlii.daemon_lifecycle import resolve_launch_key

    monkeypatch.delenv("XLII_DAEMON_KEY", raising=False)
    fab = tmp_path / "fabric.env"
    fab.write_text("export XLII_DAEMON_KEY='from-file'\n", encoding="utf-8")
    monkeypatch.setattr(
        "xlii.daemon_lifecycle.env_file_candidates",
        lambda: (fab,),
    )
    assert resolve_launch_key() == "from-file"


def test_daemon_xmpp_status_auth_failed(tmp_path, monkeypatch):
    """source: shape"""
    from xlii.daemon_lifecycle import daemon_xmpp_status

    log = tmp_path / "xmpp-daemon.log"
    log.write_text(
        "Authentication failed: not-authorized\n",
        encoding="utf-8",
    )
    monkeypatch.setattr("xlii.daemon_lifecycle.log_path", lambda: log)
    assert daemon_xmpp_status() == "auth_failed"


def test_form_spec_renders_html():
    """source: shape"""
    from xlii.daemon_setup_form import form_spec

    spec = form_spec({"daemon_running": False, "jid": "throne@home.example"})
    assert spec["plugin"] == "daemonsetup"
    assert "Remote &amp; phone" in spec["html"]
    assert "throne@home.example" in spec["html"]


def test_a_fresh_pairing_window_changes_the_form_rev_so_the_face_repaints_the_qr():
    """source: owner 2026-11-01 "the show pairing QR on the xmpp pane isn working either" """
    from xlii.daemon_setup_form import form_spec

    snap = {"daemon_running": True, "jid": "throne@home.example"}
    before = form_spec(snap)
    pair = {"code": "ABCD1234", "code_grouped": "ABCD-1234", "qr_b64": "iVBORw0KGgo=",
            "jid": "throne@home.example"}
    after = form_spec(snap, pair)
    assert after["rev"] != before["rev"]
    assert "data:image/png;base64,iVBORw0KGgo=" in after["html"]
    again = form_spec(snap, dict(pair, code="WXYZ9876", code_grouped="WXYZ-9876"))
    assert again["rev"] != after["rev"]
    failed = form_spec(snap, {"error": "no daemon.toml"})
    assert failed["rev"] != before["rev"] and "no daemon.toml" in failed["html"]
