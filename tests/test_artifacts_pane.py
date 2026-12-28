"""artifacts:// + ArtifactsPane — the gallery door (tui-media-delivery P2).

The Tray/Artifacts split kept crisp: locker = files YOU staged to send
(session state); artifacts = things XLII made (.xlii/artifacts/ on disk).
Provider is newest-first, media-only, containment-checked, and degrades to an
empty container on a bare seat.
"""

from __future__ import annotations

import os
import time
from types import SimpleNamespace

from xlii.addressing import Address
from xlii.addressing.builtins.artifacts import ArtifactsProvider
from xlii.panes import PREFILL, RETARGET_SLOT, SHOW_MEDIA
from xlii.panes.artifacts import ArtifactsPane


def _store(tmp_path, monkeypatch, files=()):
    """A fake ambient session whose project owns tmp_path; seed artifact files."""
    art = tmp_path / ".xlii" / "artifacts"
    art.mkdir(parents=True, exist_ok=True)
    now = time.time()
    for i, name in enumerate(files):
        p = art / name
        p.write_bytes(b"data-" + name.encode())
        os.utime(p, (now - i * 60, now - i * 60))   # earlier in the list = newer
    sess = SimpleNamespace(project=SimpleNamespace(project_root=tmp_path))
    monkeypatch.setattr("xlii.active_session.active_session", lambda: sess)
    return art


def test_provider_lists_media_newest_first_excluding_bookkeeping(tmp_path, monkeypatch):
    """source: shape"""
    _store(tmp_path, monkeypatch,
           files=("new.png", "older.jpg", "oldest.webp"))
    (tmp_path / ".xlii" / "artifacts" / "last-session.json").write_text("{}")
    (tmp_path / ".xlii" / "artifacts" / "video-abc.json").write_text("{}")

    nodes = ArtifactsProvider().list(Address(scheme="artifacts"))
    assert [n.name for n in nodes] == ["new.png", "older.jpg", "oldest.webp"]
    assert all(n.extra.get("path") for n in nodes)
    assert nodes[0].extra["type"] == "image"


def test_provider_read_and_containment(tmp_path, monkeypatch):
    """source: invariant provider read and containment"""
    _store(tmp_path, monkeypatch, files=("a.png",))
    prov = ArtifactsProvider()
    assert prov.read(Address.parse("artifacts://a.png")) == b"data-a.png"
    assert prov.exists(Address.parse("artifacts://a.png")) is True
    # Escapes resolve to nothing — never to a file outside the store.
    assert prov.exists(Address.parse("artifacts://../secret.png")) is False
    assert prov.resolve(Address.parse("artifacts://../secret.png")).ok is False


def test_provider_bare_seat_degrades_to_empty(monkeypatch):
    """source: shape"""
    monkeypatch.setattr("xlii.active_session.active_session", lambda: None)
    prov = ArtifactsProvider()
    assert prov.list(Address(scheme="artifacts")) == []
    assert prov.resolve(Address(scheme="artifacts")).ok is True   # empty container


def test_pane_rows_actions_and_selection(tmp_path, monkeypatch):
    """source: shape"""
    _store(tmp_path, monkeypatch, files=("new.png", "old.pdf"))
    pane = ArtifactsPane("artifacts://")
    r = pane.render()
    assert not r.empty and len(r.rows) == 2
    assert r.rows[0].accent is True                 # newest leads
    assert "new.png" in r.rows[0].text
    assert ".xlii/artifacts/new.png" in r.rows[0].text

    from xlii.panes import ATTACH

    acts = {a.name: a for a in pane.actions()}
    assert acts["open"].label == "On canvas"
    assert acts["open"].outcome.kind == RETARGET_SLOT
    assert acts["open"].outcome.address == "canvas://new.png"
    from xlii.panes import SHOW_MEDIA

    assert acts["view"].outcome.kind == SHOW_MEDIA                   # image-preview K3: a glance — the preview on the face
    assert acts["view"].outcome.address.startswith("file://") and acts["view"].outcome.address.endswith("/new.png")
    assert acts["focus"].outcome.kind == ATTACH
    assert acts["focus"].outcome.address == "artifacts://new.png"
    assert "describe" not in acts
    assert acts["edit"].outcome.kind == PREFILL
    assert acts["edit"].outcome.text == '/image edit "…" --ref new.png'
    assert acts["save"].outcome.kind == PREFILL
    assert "--from new.png" in acts["save"].outcome.text
    assert "assets/new.png" in acts["save"].outcome.text

    # The PDF row: no edit (image-only); open puts it on the canvas.
    assert pane.handle("down") is True
    acts2 = {a.name: a for a in pane.actions()}
    assert "edit" not in acts2 and "open" in acts2
    assert acts2["open"].outcome.kind == RETARGET_SLOT
    assert acts2["open"].outcome.address == "canvas://old.pdf"


def test_video_is_not_canvas_worthy(tmp_path, monkeypatch):
    """source: shape"""
    _store(tmp_path, monkeypatch, files=("clip.mp4",))
    acts = {a.name: a for a in ArtifactsPane("artifacts://").actions()}
    assert acts["view"].outcome.kind == SHOW_MEDIA
    assert "open" not in acts


def test_artifacts_pane_restores_selection_from_full_address(tmp_path, monkeypatch):
    """source: shape"""
    _store(tmp_path, monkeypatch, files=("new.png", "old.pdf"))
    pane = ArtifactsPane("artifacts://")
    assert pane.select_index(1)
    assert pane.selection().node.name == "old.pdf"
    pane.mount("artifacts://", select="artifacts://old.pdf")
    assert pane.selection().node.name == "old.pdf"


def test_dock_routes_artifacts_root_to_the_pane(tmp_path, monkeypatch):
    """source: spec proposals/done/tui-media-delivery.md P2 (artifacts:// and the gallery door)"""
    _store(tmp_path, monkeypatch, files=("a.png",))
    from xlii.panes.dock import Dock

    dock = Dock(slots=("A",))                 # defaults register in __init__
    pane = dock.open_address("artifacts://", slot="A", focus=True)
    assert isinstance(pane, ArtifactsPane)


def test_tui_chrome_has_the_door_but_no_hotkey_letter(tmp_path):
    """source: shape"""
    from xlii.tui.app import _DOORWAY_LETTERS, XliiApp

    assert XliiApp._DOORWAY_SCHEMES.get("a") == "artifacts"
    # 'a' stays OUT of the hotkey letters — Artifacts is a pane, not a menu accel.
    assert "a" not in _DOORWAY_LETTERS


def test_home_catalog_attachments_not_engine_piles():
    """source: spec proposals/done/tui-media-delivery.md P2 (artifacts:// and the gallery door)"""
    from xlii.home_catalog import HOME_CATALOG

    labels = [e.label for e in HOME_CATALOG]
    assert "Attachments" in labels and "Canvas" in labels
    assert "Artifacts" in labels  # the made-things gallery (.xlii/artifacts/)
    assert "Locker" not in labels


# --- one place to look (owner 2026-10-11): what each seat made, read in place ------------


def _seat_file(tmp_path, seat, rel, age_s=0, data=b"ID3"):
    p = tmp_path / ".xlii" / "agents" / seat / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    t = time.time() - age_s
    os.utime(p, (t, t))
    return p


def test_the_gallery_lists_what_each_seat_made_labelled_and_in_place(tmp_path, monkeypatch):
    """source: owner 2026-10-11 "do the labeled gallery. as long as its not growing. i dont want another place to look" """
    _store(tmp_path, monkeypatch, files=("iris-sheet.png",))
    clip = _seat_file(tmp_path, "dj", "clips/Belocca-1m30-1m50.mp3", age_s=-5)       # newest
    _seat_file(tmp_path, "dj", "look/icon@32.png")                                   # its portrait: not made
    _seat_file(tmp_path, "dj", "setlist/friday.m3u")                                  # not media
    nodes = ArtifactsProvider().list(Address(scheme="artifacts"))
    assert [n.name for n in nodes] == ["dj/clips/Belocca-1m30-1m50.mp3", "iris-sheet.png"]
    top = nodes[0]
    assert top.address == "artifacts://dj/clips/Belocca-1m30-1m50.mp3"
    assert top.extra["maker"] == "dj" and top.extra["type"] == "audio" and top.extra["path"] == str(clip)
    assert ArtifactsProvider().read(Address.parse("artifacts://dj/clips/Belocca-1m30-1m50.mp3")) == b"ID3"
    # nothing copied or linked into the store: one folder of the house's own, read where it lies
    assert sorted(p.name for p in (tmp_path / ".xlii" / "artifacts").iterdir()) == ["iris-sheet.png"]
    pane = ArtifactsPane("artifacts://")
    assert pane.render().rows[0].text.startswith("dj · clips/Belocca-1m30-1m50.mp3")


def test_a_seat_path_cannot_leave_its_area(tmp_path, monkeypatch):
    """source: invariant a seat-area name that escapes the agents folder resolves to nothing"""
    _store(tmp_path, monkeypatch)
    _seat_file(tmp_path, "dj", "clips/a.mp3")
    (tmp_path / "secret.mp3").write_bytes(b"x")
    prov = ArtifactsProvider()
    for bad in ("dj/../../secret.mp3", "dj/clips/../../../secret.mp3", "/etc/passwd", "dj/look/x.png", "../x.mp3"):
        assert not prov.exists(Address.parse(f"artifacts://{bad}")), bad
    assert prov.exists(Address.parse("artifacts://dj/clips/a.mp3"))


def test_an_audio_row_plays_and_a_seat_row_never_takes_the_canvas(tmp_path, monkeypatch):
    """source: owner 2026-10-11 screenshot — the DJ's clip card offered only Focus"""
    _store(tmp_path, monkeypatch)
    clip = _seat_file(tmp_path, "dj", "clips/a.mp3", age_s=-5)
    _seat_file(tmp_path, "iris", "made/face.png")
    pane = ArtifactsPane("artifacts://")
    acts = {a.name: a for a in pane.actions()}
    assert acts["view"].label == "Play" and acts["view"].outcome.kind == SHOW_MEDIA
    assert acts["view"].outcome.address == f"file://{clip}"
    assert "open" not in acts and "edit" not in acts
    pane.handle("down")
    acts = {a.name: a for a in pane.actions()}
    assert acts["view"].label == "View" and "open" not in acts and "edit" not in acts


def test_a_sent_clip_lands_as_a_card_that_plays(tmp_path):
    """source: owner 2026-10-11 screenshot — the DJ's clip card offered only Focus"""
    import base64

    from xlii.serve_face.focus_mixin import FaceFocusMixin

    clip = tmp_path / "clip.mp3"
    clip.write_bytes(b"ID3fake-mp3")
    host = SimpleNamespace(state=SimpleNamespace(project=SimpleNamespace(project_root=tmp_path)))
    event, _key = FaceFocusMixin._file_card(host, clip)
    assert event["kind"] == "audio" and base64.b64decode(event["b64"]) == b"ID3fake-mp3"
    big = tmp_path / "set.wav"
    with big.open("wb") as fh:
        fh.truncate(13 * 1024 * 1024)                                   # over the inline cap
    event, _key = FaceFocusMixin._file_card(host, big)
    assert event["kind"] == "audio" and event["b64"] == ""             # named, Focus still works
    from tests.test_face_assets import ASSETS

    js = (ASSETS / "js/transcript.js").read_text()
    assert 'ev.kind === "audio" && ev.b64' in js and "audio.controls = true" in js
