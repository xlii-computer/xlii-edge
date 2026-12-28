"""The drive store as the house default (proposals/drive-memory.md D3):
onboarding offers it once Drive is signed in, and the doctor names every
project whose memory cannot be read here — on xAI Collections with no xAI
key, or on Drive with Drive not signed in or copies waiting."""

from __future__ import annotations

from types import SimpleNamespace

from tests import test_google_workspace as tw
from tests.drive_fakes import FakeDrive
from xlii import google_oauth as go

google = tw.google            # the fake-Google fixture: vault, client, markers


def _ctx():
    from xlii.config import GlobalConfig

    return SimpleNamespace(look=SimpleNamespace(mgmt_key=False, gig_keys={}, keys=[]), cfg_load=GlobalConfig.load)


def test_onboarding_offers_drive_only_once_it_is_signed_in(google):
    """source: spec proposals/drive-memory.md D3 ("Once drive_files is connected, memory.store = drive is offered by the onboarding house plan")"""
    from xlii.onboard_interview import STORES, _store_ready

    assert "drive" in dict(STORES)
    assert _store_ready(_ctx(), "drive") is False
    tw.connected(google, "drive_files")
    assert _store_ready(_ctx(), "drive") is True


def test_doctor_names_every_collections_project_when_there_is_no_xai_key(google, tmp_path):
    """source: spec proposals/drive-memory.md D3 gate ("with no xAI key, xlii doctor names every project still on collections with its move line")"""
    import xlii.doctor as doc
    from xlii.config import GlobalConfig
    from xlii.registry import Registry, RegistryEntry

    cfg = GlobalConfig()
    cfg.keys = []
    cfg.save()
    reg = Registry.load()
    reg.upsert(RegistryEntry(path=str(tmp_path / "scribe"), collection_id="col-1", name="chat/scribe",
                             created_at="2026-11-22"))
    reg.upsert(RegistryEntry(path=str(tmp_path / "XLI"), collection_id="col-2", name="XLI",
                             created_at="2026-11-22", node="node1", remote_path="/home/n/XLI"))
    reg.upsert(RegistryEntry(path=str(tmp_path / "local"), collection_id="", name="plain",
                             created_at="2026-11-22"))
    reg.save()
    report = doc.collect_doctor_findings(include_project=False)
    warned = {f.message: f for f in report.findings if f.severity == "warn"}
    scribe = warned["project chat/scribe: its memory is in xAI Collections and this machine has no xAI key"]
    assert f"xlii memory move {tmp_path / 'scribe'} --to drive" in scribe.fix
    xli = warned["project XLI: its memory is in xAI Collections and this machine has no xAI key"]
    assert "xlii memory move /home/n/XLI --to drive  (on node1)" in xli.fix
    assert not any("project plain" in m for m in warned)


def test_doctor_says_when_the_house_default_is_drive_but_drive_is_not_signed_in(google):
    """source: invariant a house default that cannot answer here is said with its fix"""
    import xlii.doctor as doc
    from xlii.config import GlobalConfig

    cfg = GlobalConfig()
    cfg.memory = {"store": "drive"}
    cfg.save()
    bad = [f for f in doc.collect_doctor_findings(include_project=False).findings if f.severity == "bad"]
    assert any(f.message.startswith("new projects remember on Google Drive, but Drive is not signed in")
               and f.fix == "xlii auth google drive-files" for f in bad)


def test_doctor_names_copies_waiting_for_drive_in_a_drive_project(google, tmp_path, monkeypatch):
    """source: spec proposals/drive-memory.md D3 ("about a drive project with pending copies")"""
    import xlii.doctor as doc
    from xlii.config import GlobalConfig
    from xlii.storage_drive import DriveBackend
    from xlii.sync import init_project

    root = tmp_path / "notes"
    root.mkdir()
    (root / "a.md").write_text("alpha")
    drive = FakeDrive()
    monkeypatch.setattr(go, "_http", drive)
    project = init_project(None, root, storage="drive", cfg=GlobalConfig())
    tw.connected(google, "drive_files")
    drive.down = True
    DriveBackend(project).upload("a.md", b"alpha", {})
    report = doc.collect_doctor_findings(project_root=root)
    warned = [f for f in report.findings if f.severity == "warn"]
    assert any(f.message.startswith("1 file waiting for Drive — ") and "HTTP 503" in f.message for f in warned)
