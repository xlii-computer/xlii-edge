"""The drive store (proposals/drive-memory.md D1): the local index answers,
the owner's Drive keeps the copies — folders kept, appProperties on each
file, a removed file trashed, a copy that fails waits and the next sync sends
it. Google is the fake in tests/drive_fakes.py; nothing reaches Google."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests import test_google_workspace as tw
from tests.drive_fakes import FOLDER, FakeDrive
from xlii import google_oauth as go

google = tw.google            # the fake-Google fixture: vault, client, markers


def _project(root: Path, name: str = "notes"):
    from xlii.config import ProjectConfig

    d = root / ".xlii"
    d.mkdir(parents=True, exist_ok=True)
    (d / "project.json").write_text(json.dumps({
        "name": name, "root": str(root.resolve()), "collection_id": "", "created_at": "2026-11-22",
        "conversation_id": "abc123def456", "local_only": False, "storage": "drive",
        "storage_ref": f"xlii/{name}-abc123def456"}))
    return ProjectConfig.load(root)


@pytest.fixture
def store(google, tmp_path):
    from xlii.storage_drive import DriveBackend

    tw.connected(google, "drive_files")
    drive = FakeDrive()
    return DriveBackend(_project(tmp_path / "proj"), http=drive), drive


def test_a_write_is_searched_here_and_copied_into_the_projects_folder(store):
    """source: spec proposals/drive-memory.md ("Copies go to the owner's Drive, one folder per project: xlii/<project-name>-<id>/<relpath>")"""
    b, drive = store
    b.upload("docs/plan.md", b"the harvest plan", {"sha256": "s1"})
    b.upload("docs/later.md", b"later notes", {})
    f = drive.by_path("xlii/notes-abc123def456/docs/plan.md")
    assert f["data"] == b"the harvest plan"
    assert f["appProperties"] == {"xlii_ref": "xlii/notes-abc123def456", "xlii_relpath": "docs/plan.md",
                                  "xlii_sha256": "s1"}
    folders = [x for x in drive.files.values() if x["mimeType"] == FOLDER]
    assert sorted(x["name"] for x in folders) == ["docs", "notes-abc123def456", "xlii"]   # each made once
    assert [h.source for h in b.search("harvest")] == ["docs/plan.md"]


def test_an_update_changes_the_same_drive_file(store):
    """source: invariant an update replaces the copy's content in place — never a second file"""
    b, drive = store
    doc = b.upload("a.txt", b"one", {})
    b.update(doc, "a.txt", b"two", {})
    files = [f for f in drive.live().values() if f["mimeType"] != FOLDER]
    assert len(files) == 1 and files[0]["data"] == b"two"
    assert files[0]["appProperties"]["xlii_sha256"] == __import__("hashlib").sha256(b"two").hexdigest()


def test_a_removed_file_goes_to_drives_trash_never_a_delete(store):
    """source: spec proposals/drive-memory.md ("A file deleted locally goes to Drive's trash (trashed: true), never a hard delete")"""
    b, drive = store
    doc = b.upload("gone.txt", b"bye", {})
    b.delete(doc)
    (f,) = [f for f in drive.files.values() if f["name"] == "gone.txt"]
    assert f["trashed"] is True
    assert not [c for c in drive.calls if c.method == "DELETE"]
    assert b.list() == {} and b.search("bye") == []


def test_drive_down_never_fails_the_write_and_the_next_flush_sends_it(store):
    """source: spec proposals/drive-memory.md ("A Drive failure never fails a sync: the file is marked pending … the next sync retries")"""
    b, drive = store
    drive.down = True
    b.upload("a.txt", b"kept here", {})
    assert [h.source for h in b.search("kept")] == ["a.txt"]          # the index has it
    n, why = b.waiting()
    assert n == 1 and "HTTP 503" in why
    drive.down = False
    assert b.flush(lambda rel: b"kept here") == (0, "")
    assert drive.by_path("xlii/notes-abc123def456/a.txt")["data"] == b"kept here"


def test_a_waiting_copy_whose_file_is_gone_is_dropped_and_an_unreadable_one_keeps_waiting(store):
    """source: invariant flush trashes only a file that is gone; a read that fails otherwise leaves the copy waiting"""
    b, drive = store
    drive.down = True
    b.upload("gone.txt", b"x", {})
    b.upload("locked.txt", b"y", {})
    drive.down = False

    def read(rel):
        if rel == "gone.txt":
            return None
        raise PermissionError("the remote box is asleep")

    n, _ = b.flush(read)
    assert n == 1                                                     # locked.txt still waits
    assert not [f for f in drive.live().values() if f["name"] in ("gone.txt", "locked.txt")]


def test_a_copy_the_owner_removed_on_drive_is_sent_anew(store):
    """source: invariant an update whose Drive file is gone (404) sends a new copy instead of failing"""
    b, drive = store
    doc = b.upload("a.txt", b"one", {})
    for f in drive.files.values():
        if f["name"] == "a.txt":
            f["trashed"] = True
    b.update(doc, "a.txt", b"two", {})
    assert b.waiting() == (0, "")
    assert drive.by_path("xlii/notes-abc123def456/a.txt")["data"] == b"two"


def test_search_and_list_never_touch_the_network(store):
    """source: spec proposals/drive-memory.md ("Search is the LocalBackend index … It never touches the network, so memory answers with the cable pulled")"""
    b, drive = store
    b.upload("a.txt", b"offline answer", {})
    before = len(drive.calls)
    drive.down = True
    assert [h.source for h in b.search("offline")] == ["a.txt"] and "a.txt" in b.list()
    assert len(drive.calls) == before


def test_a_folder_name_with_a_quote_is_found_again_not_made_twice(store):
    """source: invariant a folder lookup escapes quotes, so a name like o'brien is found on the next write"""
    b, drive = store
    b.upload("o'brien/one.txt", b"1", {})
    from xlii.storage_drive import DriveBackend

    again = DriveBackend(b.project, http=drive)          # a fresh process: no folder ids in memory
    (Path(b.project.xli_dir) / "drive_ledger.db").unlink()
    again.upload("o'brien/two.txt", b"2", {})
    assert sum(1 for f in drive.live().values() if f["name"] == "o'brien") == 1


def test_init_needs_no_network_and_sync_copies_the_tree(google, tmp_path, monkeypatch):
    """source: spec proposals/drive-memory.md D1 gate ("a scratch project syncs and its files appear in Drive under xlii/")"""
    from xlii.config import GlobalConfig
    from xlii.storage_backend import get_backend, project_storage_kind
    from xlii.storage_drive import DriveBackend
    from xlii.sync import init_project, sync_project

    root = tmp_path / "scratch"
    (root / "notes").mkdir(parents=True)
    (root / "notes" / "todo.md").write_text("plant the garlic\n")
    (root / "readme.txt").write_text("scratch project\n")
    drive = FakeDrive()
    monkeypatch.setattr(go, "_http", drive)
    project = init_project(None, root, storage="drive", cfg=GlobalConfig())
    assert drive.calls == []                                           # init: no network
    assert project.storage == "drive" and project.storage_ref.startswith("xlii/scratch-")
    assert project_storage_kind(project) == "drive"
    assert isinstance(get_backend(None, project, cfg=GlobalConfig()), DriveBackend)

    tw.connected(google, "drive_files")
    stats = sync_project(None, project, GlobalConfig())
    assert stats.uploaded == 2 and stats.failed == 0 and stats.waiting == 0
    assert drive.by_path(f"{project.storage_ref}/notes/todo.md")["data"] == b"plant the garlic\n"


def test_sync_says_how_many_copies_wait_for_drive(google, tmp_path, monkeypatch):
    """source: spec proposals/drive-memory.md ("/sync ends with one line (3 files waiting for Drive — <reason>)")"""
    from xlii.config import GlobalConfig
    from xlii.sync import init_project, sync_project

    root = tmp_path / "scratch"
    root.mkdir()
    for n in ("a", "b", "c"):
        (root / f"{n}.txt").write_text(n)
    drive = FakeDrive()
    monkeypatch.setattr(go, "_http", drive)
    project = init_project(None, root, storage="drive", cfg=GlobalConfig())
    tw.connected(google, "drive_files")
    drive.down = True
    stats = sync_project(None, project, GlobalConfig())
    assert stats.uploaded == 3 and stats.failed == 0
    assert "3 files waiting for Drive — " in stats.summary() and "HTTP 503" in stats.summary()
    drive.down = False
    stats = sync_project(None, project, GlobalConfig())               # nothing changed; the copies go
    assert stats.waiting == 0 and "waiting" not in stats.summary()
    assert len([f for f in drive.live().values() if f["mimeType"] != FOLDER]) == 3


def test_init_and_new_offer_drive():
    """source: spec proposals/drive-memory.md D1 (`xlii init --storage drive`)"""
    from xlii.cli import build_parser

    assert build_parser().parse_args(["init", "--storage", "drive"]).storage == "drive"
    assert build_parser().parse_args(["new", "x", "--storage", "drive"]).storage == "drive"
