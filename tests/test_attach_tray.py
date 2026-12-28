"""The attachment tray (owner, 2026-09-30: "a very clear visual clue when a
file is attached").

Dropping (or now pasting) a file onto the face already uploaded it — staged
for the next ask in talk, onto the attachment list in lab — but the only sign
was one line on the tape that scrolled away. The face now keeps a tray above
the input: a chip per file the next turn carries, with a thumbnail for an
image and ✕ to take it off."""

from __future__ import annotations

import base64
from pathlib import Path
from types import SimpleNamespace

from tests.test_face_assets import ASSETS
from tests.test_serve_face import _fake_state

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


def _server(tmp_path):
    from xlii.serve_face import FaceServer

    state = _fake_state(tmp_path)
    server = FaceServer(boot=SimpleNamespace(state=state))
    server.sent = []
    server.send = server.sent.append
    return server


def _trays(server):
    return [e["items"] for e in server.sent if isinstance(e, dict) and e.get("type") == "attach_state"]


def test_an_upload_in_talk_shows_as_a_staged_chip_with_a_thumbnail(tmp_path):
    """source: shape"""
    server = _server(tmp_path)
    server.posture = "chat"
    server.handle_upload({"name": "shot.png", "b64": base64.b64encode(PNG).decode()})
    items = _trays(server)[-1]
    assert len(items) == 1
    chip = items[0]
    assert chip["name"] == "shot.png"                 # the upload's timestamp is not shown
    assert chip["staged"] is True and chip["kind"] == "image"
    assert chip["thumb"].startswith("data:image/png;base64,")
    assert Path(chip["path"]).parent.name == "uploads"


def test_the_attachment_list_shows_too_and_a_staged_chip_leaves_with_its_ask(tmp_path):
    """source: shape"""
    server = _server(tmp_path)
    doc = tmp_path / "notes.txt"
    doc.write_text("hi")
    server.state.attached_files = [{"name": "notes.txt", "path": str(doc), "kind": "text",
                                    "enabled": True, "once": True},
                                   {"name": "off.txt", "path": str(tmp_path / "off.txt"), "kind": "text",
                                    "enabled": False, "once": False}]
    server.pending_uploads = [str(tmp_path / "uploads" / "20260930T010203Z-a.pdf")]
    items = server._attach_items()
    assert [(i["name"], i["staged"], i["once"]) for i in items] == [("a.pdf", True, False),
                                                                   ("notes.txt", False, True)]
    assert items[1]["thumb"] == ""                    # not an image: the paperclip glyph
    server._chat_attachments()                       # the ask takes the staged upload
    assert [i["name"] for i in _trays(server)[-1]] == ["notes.txt"]


def test_the_x_unstages_or_removes(tmp_path):
    """source: shape"""
    server = _server(tmp_path)
    removed: list[str] = []
    server.state.attached_files = []
    server.state.remove_file = lambda p: removed.append(p) or True
    staged = str(tmp_path / "uploads" / "x.png")
    server.pending_uploads = [staged]
    send = lambda msg: server._dispatch_client_message(msg["type"], msg, conn_glass=False, mode="full")
    send({"type": "unattach", "path": staged})
    assert server.pending_uploads == [] and removed == []
    send({"type": "unattach", "path": "/some/listed.txt"})
    assert removed == ["/some/listed.txt"]
    assert any(e.get("text") == "detached: listed.txt" for e in server.sent if isinstance(e, dict))


def test_the_face_draws_the_tray_and_takes_a_paste():
    """source: shape"""
    html = (ASSETS / "index.html").read_text()
    app = (ASSETS / "js/app.js").read_text()
    inp = (ASSETS / "js/input.js").read_text()
    css = (ASSETS / "css/face.css").read_text()
    assert html.index('id="attachtray"') < html.index('id="inputbar"')
    assert 'case "attach_state":' in app and "paintAttachTray(ev.items);" in app
    assert 'wire.send({ type: "unattach", path: it.path })' in app
    assert 'it.staged ? "next ask"' in app
    assert 'input.addEventListener("paste"' in inp and "this._upload(" in inp
    assert '#shell.dragging #inputbar::after { content: "drop to attach";' in css
    assert ".attach-chip[data-staged=\"1\"] { border-style: dashed; }" in css


def test_a_desktop_drop_attaches_by_path(tmp_path):
    """source: spec proposals/done/menu-families-and-attach-cleanup.md (the attachment tray, owner 2026-09-30)
    The desktop window (Tauri) catches an OS file drop itself — the page
    never gets an HTML drop, so drag-and-drop did nothing there (owner,
    2026-09-30). Tauri's own drop event hands the page the paths; the sidecar
    is on the same machine and stages each file like an upload."""
    server = _server(tmp_path)
    server.posture = "chat"
    pic = tmp_path / "sunset.png"
    pic.write_bytes(PNG)
    send = lambda msg: server._dispatch_client_message(msg["type"], msg, conn_glass=False, mode="full")
    send({"type": "attach_paths", "paths": [str(pic), "relative.txt", str(tmp_path / "missing.png"), str(tmp_path)]})
    items = _trays(server)[-1]
    assert [(i["name"], i["staged"]) for i in items] == [("sunset.png", True)]
    assert Path(items[0]["path"]).read_bytes() == PNG            # a copy in uploads/, the original untouched
    warns = [e["text"] for e in server.sent if isinstance(e, dict) and e.get("level") == "warn"]
    assert sum("not attached" in w for w in warns) == 3


def test_attach_paths_is_not_a_glass_verb():
    """source: spec proposals/done/menu-families-and-attach-cleanup.md (the attachment tray, owner 2026-09-30)"""
    from xlii.serve_face.glass import glass_verb_allowed

    assert glass_verb_allowed("attach_paths", mode="full")[0] is False
    assert glass_verb_allowed("attach_paths", mode="preview")[0] is False


def test_the_face_listens_for_the_desktop_drop():
    """source: shape"""
    inp = (ASSETS / "js/input.js").read_text()
    arm = inp.split("_armTauriDrop(shell) {", 1)[1].split("\n  }\n", 1)[0]
    for name in ("tauri://drag-enter", "tauri://drag-leave", "tauri://drag-drop"):
        assert f'ev.listen("{name}"' in arm
    assert 'this.wire.send({ type: "attach_paths", paths });' in arm
    assert "this._armTauriDrop(shell);" in inp
