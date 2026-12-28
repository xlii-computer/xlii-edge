"""Moving a project's memory to the drive store and restoring one from Drive
(proposals/drive-memory.md D2). The Collection is a stand-in (its document
list and the files API's ``content``), Drive is tests/drive_fakes.FakeDrive;
nothing reaches xAI or Google."""

from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests import test_google_workspace as tw
from tests.drive_fakes import FOLDER, FakeDrive
from xlii import google_oauth as go

google = tw.google            # the fake-Google fixture: vault, client, markers


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


@pytest.fixture
def world(google, tmp_path, monkeypatch):
    """A Collections project on disk, its Collection, a fake Drive signed in."""
    from xlii.config import GlobalConfig
    from xlii.sync import init_project

    root = tmp_path / "chat-scribe"
    (root / "notes").mkdir(parents=True)
    (root / "notes" / "a.md").write_text("alpha")
    (root / "b.md").write_text("bravo, edited here")
    project = init_project(None, root, name="scribe", existing_collection_id="col-scribe", cfg=GlobalConfig())
    collection = {
        "notes/a.md": {"file_id": "f-a", "sha256": _sha(b"alpha"), "name": "notes/a.md"},
        "b.md": {"file_id": "f-b", "sha256": _sha(b"bravo"), "name": "b.md"},
        "archive/2026-11-01.md": {"file_id": "f-arch", "sha256": _sha(b"an old talk"), "name": "x"},
    }
    content = {"f-a": b"alpha", "f-b": b"bravo", "f-arch": b"an old talk"}
    monkeypatch.setattr("xlii.sync.fetch_collection_state", lambda clients, cid: dict(collection))
    clients = SimpleNamespace(xai=SimpleNamespace(files=SimpleNamespace(content=lambda fid: content[fid])))
    drive = FakeDrive()
    monkeypatch.setattr(go, "_http", drive)
    tw.connected(google, "drive_files")
    return SimpleNamespace(root=root, project=project, clients=clients, drive=drive,
                           collection=collection, cfg=GlobalConfig())


def test_the_plan_matches_every_document_to_a_project_file(world):
    """source: spec proposals/drive-memory.md D2 ("every document in the project's Collection is matched to a local file (relpath and sha)")"""
    from xlii.memory_move import plan_move

    plan = plan_move(world.clients, world.project, world.cfg)
    assert plan.only_remote == ["archive/2026-11-01.md"] and plan.differs == ["b.md"]
    lines = plan.lines()
    assert lines[0] == "Collection col-scribe: 3 documents · the project: 2 files"
    assert "1 differ from the project's file — the project's file is kept" in lines
    assert "1 only in the Collection: archive/2026-11-01.md" in lines


def test_a_document_only_in_the_collection_stops_the_move_by_name(world):
    """source: spec proposals/drive-memory.md D2 gate ("a document with no local file stops the move by name")"""
    from xlii.config import ProjectConfig
    from xlii.memory_move import MoveError, move_to_drive

    with pytest.raises(MoveError, match="1 documents are only in the Collection — nothing was changed"):
        move_to_drive(world.clients, world.project, world.cfg)
    again = ProjectConfig.load(world.root)
    assert again.collection_id == "col-scribe" and (again.storage or "") != "drive"
    assert world.drive.calls == []


def test_fetch_saves_them_into_the_project_and_the_move_finishes_on_drive(world):
    """source: spec proposals/drive-memory.md D2 ("Then storage = drive, a full sync, and the old collection_id is kept as previous_collection_id")"""
    from xlii.config import ProjectConfig
    from xlii.memory_move import move_to_drive
    from xlii.registry import Registry

    said: list[str] = []
    stats = move_to_drive(world.clients, world.project, world.cfg, fetch=True, say=said.append)
    assert (world.root / "collection-only" / "archive" / "2026-11-01.md").read_bytes() == b"an old talk"
    assert "fetched: collection-only/archive/2026-11-01.md" in said
    p = ProjectConfig.load(world.root)
    assert p.storage == "drive" and p.collection_id == ""
    assert p.storage_meta["previous_collection_id"] == "col-scribe"
    assert Registry.load().find_by_path(world.root).collection_id == ""   # gc sees the Collection as unclaimed
    assert stats.uploaded == 3 and stats.failed == 0 and stats.waiting == 0
    names = sorted(world.drive.path_of(i) for i, f in world.drive.live().items() if f["mimeType"] != FOLDER)
    assert names == [f"{p.storage_ref}/{r}" for r in ("b.md", "collection-only/archive/2026-11-01.md", "notes/a.md")]
    assert world.drive.by_path(f"{p.storage_ref}/b.md")["data"] == b"bravo, edited here"   # the project's file


def test_a_nodes_project_moves_on_its_node(world):
    """source: spec proposals/drive-memory.md D2 gate ("node1's three moved from node1")"""
    from xlii.memory_move import MoveError, move_to_drive
    from xlii.registry import Registry

    reg = Registry.load()
    reg.find_by_path(world.root).node = "node1"
    reg.save()
    with pytest.raises(MoveError, match="node1's project — run the move on node1"):
        move_to_drive(world.clients, world.project, world.cfg, fetch=True)


@pytest.mark.parametrize("rel", ["../escape.md", "/etc/passwd", "a\\..\\b"])
def test_a_fetched_name_never_leaves_the_project(rel):
    """source: invariant a Collection document's name is never a path outside the project"""
    from xlii.memory_move import MoveError, _safe_rel

    with pytest.raises(MoveError, match="not a path inside a project"):
        _safe_rel(rel)


def _moved(world):
    from xlii.memory_move import move_to_drive

    move_to_drive(world.clients, world.project, world.cfg, fetch=True)
    from xlii.config import ProjectConfig

    return ProjectConfig.load(world.root)


def test_restore_brings_a_project_back_on_the_same_drive_folder(world, tmp_path):
    """source: spec proposals/drive-memory.md D2 ("A new machine or a node gets a project's memory without the old box")"""
    from xlii.config import ProjectConfig
    from xlii.memory_move import restore

    src = _moved(world)
    before = {i: dict(f) for i, f in world.drive.files.items()}
    world.drive.calls.clear()
    dest = tmp_path / "elsewhere"
    stats = restore(src.storage_ref, dest, world.cfg)
    assert (dest / "notes" / "a.md").read_text() == "alpha"
    assert (dest / "collection-only" / "archive" / "2026-11-01.md").read_text() == "an old talk"
    p = ProjectConfig.load(dest)
    assert p.storage == "drive" and p.storage_ref == src.storage_ref and p.name == "scribe"
    assert stats.failed == 0 and stats.waiting == 0
    assert [h.source for h in __import__("xlii.storage_drive", fromlist=["x"]).DriveBackend(p).search("alpha")] \
        == ["notes/a.md"]
    assert set(world.drive.files) == set(before)                        # no new copy on Drive
    assert not [c for c in world.drive.calls if c.method in ("POST", "PATCH")]


def test_restore_keeps_a_different_file_already_there(world, tmp_path):
    """source: invariant a restore never writes over a different file; it names it"""
    from xlii.memory_move import restore

    src = _moved(world)
    dest = tmp_path / "elsewhere"
    dest.mkdir()
    (dest / "b.md").write_text("mine")
    said: list[str] = []
    restore(src.storage_ref, dest, world.cfg, say=said.append)
    assert (dest / "b.md").read_text() == "mine"
    assert "kept: b.md is already there with other content — not written" in said


def test_restore_with_no_ref_lists_the_projects_and_pages_through_big_folders(world, tmp_path):
    """source: spec proposals/drive-memory.md D2 (`xlii memory restore` lists; Drive answers in pages)"""
    from xlii.memory_move import drive_projects, restore

    src = _moved(world)
    assert drive_projects() == [src.storage_ref]
    world.drive.page_size = 1
    restore(src.storage_ref, tmp_path / "paged", world.cfg)
    assert sorted(p.relative_to(tmp_path / "paged").as_posix() for p in (tmp_path / "paged").rglob("*.md")) == [
        "b.md", "collection-only/archive/2026-11-01.md", "notes/a.md"]


def test_the_owner_moves_and_restores_from_the_command_line():
    """source: spec proposals/drive-memory.md D2 (`xlii memory move <project> --to drive`, `xlii memory restore`)"""
    from xlii.cli import build_parser

    a = build_parser().parse_args(["memory", "move", "~/chat/scribe", "--to", "drive", "--fetch", "--yes"])
    assert (a.path, a.to, a.fetch, a.yes) == ("~/chat/scribe", "drive", True, True)
    a = build_parser().parse_args(["memory", "restore", "xlii/scribe-0123456789ab", "--into", "/tmp/x"])
    assert (a.ref, a.into) == ("xlii/scribe-0123456789ab", "/tmp/x")
    assert build_parser().parse_args(["memory", "restore"]).ref == ""


def test_restore_refuses_a_folder_outside_xliis_own(world, tmp_path):
    """source: invariant a restore names a folder under xlii/ and nothing else"""
    from xlii.memory_move import MoveError, restore

    with pytest.raises(MoveError, match="names a folder under xlii/"):
        restore("Photos/2026", tmp_path / "x", world.cfg)
    assert Path(tmp_path / "x").exists() is False


def test_a_collection_that_cannot_be_read_stops_the_move_and_names_from_files(world, monkeypatch):
    """source: live 2026-11-22 the desk's xAI key saw 0 Collections; plan_move died on grpc NOT_FOUND ("Cannot find collection")"""
    from xlii.config import ProjectConfig
    from xlii.memory_move import MoveError, move_to_drive

    class NotFound(Exception):
        def details(self):
            return "Cannot find collection with ID files db."

    def gone(clients, cid):
        raise NotFound()

    monkeypatch.setattr("xlii.sync.fetch_collection_state", gone)
    with pytest.raises(MoveError, match=r"could not be read \(NotFound: Cannot find collection.*`--from-files`"):
        move_to_drive(world.clients, world.project, world.cfg)
    assert ProjectConfig.load(world.root).collection_id == "col-scribe"


def test_from_files_moves_without_reading_the_collection(world, monkeypatch):
    """source: owner 2026-11-22 (the 16 Collections unreachable from the desk; the files are all on disk)"""
    from xlii.config import ProjectConfig
    from xlii.memory_move import move_to_drive

    monkeypatch.setattr("xlii.sync.fetch_collection_state",
                        lambda *a: pytest.fail("--from-files never reads the Collection"))
    stats = move_to_drive(None, world.project, world.cfg, from_files=True)
    p = ProjectConfig.load(world.root)
    assert p.storage == "drive" and p.storage_meta["previous_collection_id"] == "col-scribe"
    assert stats.uploaded == 2 and stats.failed == 0
    assert world.drive.by_path(f"{p.storage_ref}/notes/a.md")["data"] == b"alpha"


def test_the_command_line_takes_from_files():
    """source: shape"""
    from xlii.cli import build_parser

    assert build_parser().parse_args(["memory", "move", "--from-files", "--yes"]).from_files is True
