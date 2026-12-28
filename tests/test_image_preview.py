"""The image preview (proposals/image-preview.md, 2026-10-07).

Owner: stray third panels "around images/canvas/and or attachments/artifact
stuff … popups to show images when those panels are opened — the popup acts as
a preview, and a user can preview images in a folder before sending it to the
tape as opened or focused on"; "lets do clicks". K0: a made picture lands as a
card, never as a panel. K1/K2: the card over the tape with the folder under it,
on a click. K3: the Artifacts View, /preview, the pad's refusal.
"""

from __future__ import annotations

import base64
import io
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from xlii import image_preview as IP


def _png(w=48, h=32, rgba=(200, 30, 30, 255)):
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGBA", (w, h), rgba).save(buf, format="PNG")
    return buf.getvalue()


def _folder(tmp_path, n=3, name="pics"):
    d = tmp_path / name
    d.mkdir()
    for i in range(n):
        (d / f"p{i}.png").write_bytes(_png(40 + i, 30))
    (d / "notes.txt").write_text("not a picture")
    (d / ".hidden.png").write_bytes(_png())
    return d


# ── K2: the resolver and the state ──


def test_resolve_a_folder_a_file_the_store_the_tray_and_the_problems(tmp_path):
    """source: spec proposals/image-preview.md (the image preview, 2026-10-07)"""
    from xlii.artifacts import artifacts_dir, write_artifact

    d = _folder(tmp_path)
    files, i, where, why = IP.resolve_preview(f"file://{d}", None)
    assert [p.name for p in files] == ["p0.png", "p1.png", "p2.png"] and (i, where, why) == (0, str(d), "")
    files, i, where, why = IP.resolve_preview(str(d / "p2.png"), None)
    assert i == 2 and where == str(d) and not why                                  # a file among its folder's
    assert IP.resolve_preview(str(d / "notes.txt"), None)[3] == "notes.txt: not a picture"
    assert IP.resolve_preview(str(d / "gone.png"), None)[3].startswith("no such file")
    assert IP.resolve_preview("pics/p1.png", None)[3].endswith("need a full path here")   # no desk to anchor to
    assert IP.resolve_preview("pics/p1.png", tmp_path)[1] == 1                     # relative: the project root
    assert IP.resolve_preview("p1.png", None, base=d)[1] == 1                      # … or the desk's cwd
    empty = tmp_path / "empty"
    empty.mkdir()
    assert IP.resolve_preview(str(empty), None)[3] == f"no pictures in {empty}"
    # the store: newest first, '' = the latest; artifacts://name finds its place
    root = tmp_path / "proj"
    root.mkdir()
    older = write_artifact(root, _png(), ext="png").rsplit("/", 1)[-1]
    import os
    import time

    then = time.time() - 60
    os.utime(artifacts_dir(root) / older, (then, then))
    newer = write_artifact(root, _png(), ext="png").rsplit("/", 1)[-1]
    files, i, where, why = IP.resolve_preview("", root)
    assert [p.name for p in files] == [newer, older] and (i, where) == (0, "made pictures")
    assert IP.resolve_preview(f"artifacts://{older}", root)[1] == 1
    assert IP.resolve_preview(f"canvas://{older}", root)[1] == 1
    assert IP.resolve_preview("artifacts://nope.png", root)[3] == "no picture named nope.png"
    # the tray: '' falls to it when nothing was made; attachments:// names it
    state = SimpleNamespace(attached_files=[{"path": str(d / "p1.png"), "name": "p1.png"}, {"path": str(d / "notes.txt")}, "junk"])
    bare = tmp_path / "bare"
    bare.mkdir()
    files, i, where, why = IP.resolve_preview("", bare, state)
    assert [p.name for p in files] == ["p1.png"] and where == "attachments"
    assert IP.resolve_preview("attachments://", bare, state)[2] == "attachments"
    assert IP.resolve_preview("attachments://", bare, SimpleNamespace(attached_files=[]))[3] == "nothing attached"
    assert IP.resolve_preview("", bare, None)[3].startswith("nothing to preview yet")


def test_the_state_carries_the_picture_inline_and_its_company_as_thumbnails(tmp_path):
    """source: spec proposals/image-preview.md (the image preview, 2026-10-07)"""
    from PIL import Image

    d = _folder(tmp_path, n=5)
    st = IP.preview_state(None, None, address=str(d / "p3.png"))
    assert st["type"] == "preview" and st["index"] == 3 and st["count"] == 5 and st["folder"] == str(d)
    it = st["item"]
    assert it["name"] == "p3.png" and it["address"] == f"file://{d / 'p3.png'}" and it["mime"] == "image/png"
    assert base64.b64decode(it["b64"]) == (d / "p3.png").read_bytes() and it["problem"] == "" and it["size"].endswith("KB")
    assert [s["name"] for s in st["siblings"]] == ["p0.png", "p1.png", "p2.png", "p3.png", "p4.png"]
    with Image.open(io.BytesIO(base64.b64decode(st["siblings"][0]["thumb"]))) as im:
        assert im.format == "JPEG" and max(im.size) <= IP.THUMB_PX
    # a made picture: the store's address and label
    root = tmp_path / "proj"
    root.mkdir()
    from xlii.artifacts import write_artifact

    name = write_artifact(root, _png(), ext="png").rsplit("/", 1)[-1]
    st = IP.preview_state(root, None, address=f"artifacts://{name}")
    assert st["item"]["address"] == f"artifacts://{name}" and st["item"]["saved"] == f".xlii/artifacts/{name}"
    # a problem: no item, the reason
    st = IP.preview_state(None, None, address=str(d / "nope.png"))
    assert st["item"] is None and st["problem"].startswith("no such file") and st["siblings"] == []
    # over the inline cap: the item without bytes says why; the thumbnails still come
    monkey_cap = IP.MAX_INLINE_BYTES
    try:
        IP.MAX_INLINE_BYTES = 16
        st = IP.preview_state(None, None, address=str(d / "p0.png"))
        assert st["item"]["b64"] == "" and st["item"]["problem"].startswith("too large to show inline")
    finally:
        IP.MAX_INLINE_BYTES = monkey_cap


def test_a_big_folder_names_eighty_and_draws_a_window_of_thumbnails(tmp_path):
    """source: spec proposals/image-preview.md (the image preview, 2026-10-07)"""
    d = tmp_path / "many"
    d.mkdir()
    for i in range(130):
        (d / f"i{i:03d}.png").write_bytes(_png(8, 8))
    st = IP.preview_state(None, None, address=str(d / "i100.png"))
    names = [s["name"] for s in st["siblings"]]
    assert len(names) == IP.MAX_SIBLINGS and st["count"] == 130 and names[st["index"]] == "i100.png"
    drawn = [s["name"] for s in st["siblings"] if s["thumb"]]
    assert len(drawn) == IP.THUMB_WINDOW + 1 and "i100.png" in drawn and "i088.png" in drawn and "i112.png" in drawn
    assert not st["siblings"][0]["thumb"]                                          # named, not drawn
    assert st["offset"] + st["index"] == 100                                       # the label counts the whole folder


def test_a_sibling_pages_the_list_it_came_from(tmp_path):
    """source: shape"""
    d = _folder(tmp_path)
    state = SimpleNamespace(attached_files=[{"path": str(d / "p2.png")}, {"path": str(d / "p0.png")}])
    bare = tmp_path / "bare"
    bare.mkdir()
    st = IP.preview_state(bare, state, address="attachments://")
    assert st["folder"] == "attachments" and [s["address"] for s in st["siblings"]] == ["attachments://0", "attachments://1"]
    assert st["item"]["name"] == "p2.png" and st["item"]["canvas"] is True
    st = IP.preview_state(bare, state, address="attachments://1")                 # the tray's second, not p0's folder
    assert st["folder"] == "attachments" and st["item"]["name"] == "p0.png" and st["index"] == 1
    assert IP.resolve_preview("attachments://p2.png", bare, state)[1] == 0
    assert IP.resolve_preview("attachments://9", bare, state)[3] == "no attached picture 9"
    st = IP.preview_state(None, None, address=str(d))
    assert [s["address"] for s in st["siblings"]] == [f"file://{d / n}" for n in ("p0.png", "p1.png", "p2.png")]


def test_thumbnails_are_cached_by_the_file_and_refuse_what_pillow_should_not_open(tmp_path, monkeypatch):
    """source: invariant thumbnails are cached by the file and refuse what pillow should not open"""
    d = tmp_path / "t"
    d.mkdir()
    p = d / "a.png"
    p.write_bytes(_png(300, 200, (10, 10, 200, 255)))
    calls: list = []
    real = IP._make_thumb
    monkeypatch.setattr(IP, "_make_thumb", lambda path, size: (calls.append(1), real(path, size))[1])
    IP._thumbs.clear()
    t1 = IP.thumb_b64(p)
    assert t1 and IP.thumb_b64(p) == t1 and calls == [1]                            # the second read is the cache
    p.write_bytes(_png(200, 300, (10, 10, 200, 255)))
    import os
    import time

    later = time.time() + 5
    os.utime(p, (later, later))
    assert IP.thumb_b64(p) != t1 and calls == [1, 1]                               # changed: made again
    eps = d / "b.png"
    eps.write_bytes(b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 64 64\n" + b"\n" * 40)
    import PIL.EpsImagePlugin as EPS

    monkeypatch.setattr(EPS, "Ghostscript", lambda *a, **k: (_ for _ in ()).throw(AssertionError("gs reached")))
    assert IP.thumb_b64(eps) == ""                                                 # not one of the four: no decoder
    assert IP.thumb_b64(d / "missing.png") == ""
    # the cache is bounded: a miss on a full cache lets a quarter go
    for i in range(IP._THUMB_CACHE + 10):
        IP._thumbs[f"k{i}"] = ((0, 0), "x")
    assert IP.thumb_b64(p) and len(IP._thumbs) > IP._THUMB_CACHE                  # a hit evicts nothing
    c = d / "c.png"
    c.write_bytes(_png(12, 12))
    assert IP.thumb_b64(c) and len(IP._thumbs) <= IP._THUMB_CACHE


# ── K0: a made picture lands as a card, never as a panel ──


def _server(tmp_path, *, client=True):
    from tests.test_face_prefs_persist import _server as mk

    server = mk(tmp_path)
    sent: list = []
    server.send = lambda obj: sent.append(obj)
    if client:
        server._client = object()                     # a client on the wire: cards go out (none: they wait)
        server._hello_pending = False
    return server, sent


def _answered(server):
    t = getattr(server, "_preview_thread", None)
    if t is not None:
        t.join(timeout=10)


def test_a_written_artifact_sends_a_card_and_moves_no_slot(tmp_path):
    """source: spec proposals/image-preview.md (the image preview, 2026-10-07)"""
    from xlii.artifacts import write_artifact

    server, sent = _server(tmp_path)
    deck = server.deck                                                             # installs the hook
    assert callable(server.state.on_artifact_written) and server.state.made_files_to_tape is True
    before = deck.slot_tuple()
    rel = write_artifact(tmp_path, _png(), ext="png")
    name = rel.rsplit("/", 1)[-1]
    # the hook fires through active_session in production; here the state is handed to it directly
    server.state.on_artifact_written(tmp_path / rel)
    cards = [m for m in sent if m.get("type") == "file_out"]
    assert len(cards) == 1 and cards[0]["name"] == name and cards[0]["kind"] == "image"
    assert cards[0]["address"] == f"artifacts://{name}" and base64.b64decode(cards[0]["b64"]) == _png()
    assert deck.slot_tuple() == before and not [m for m in sent if m.get("type") in ("slot_state", "pane_deck")]
    # the same file queued twice in one turn is one card at the drain; a later, deliberate send is its own card
    server._agent_running.set()
    server.state.on_artifact_written(tmp_path / rel)
    server.state.on_artifact_written(tmp_path / rel)
    server._agent_running.clear()
    assert server.drain_outbox_to_wire() == 1 and len([m for m in sent if m.get("type") == "file_out"]) == 2
    # a held canvas pin moves on to the new make (an edit's "--from latest" reads it); none held: nothing pinned
    pinned: list = []
    server.pin_canvas_work = lambda addr: pinned.append(addr)
    server.state.on_artifact_written(tmp_path / rel)
    assert pinned == []
    server._focus = [{"address": "canvas://old.png"}]
    server.state.on_artifact_written(tmp_path / rel)
    assert pinned == [f"canvas://{name}"]
    doc = write_artifact(tmp_path, b"%PDF-1.4", ext="pdf")
    server.state.on_artifact_written(tmp_path / doc)
    assert pinned == [f"canvas://{name}"]                                          # a PDF is not canvas work


def test_cards_wait_for_a_client_and_go_out_with_the_drain_even_without_an_outbox(tmp_path):
    """source: spec proposals/image-preview.md (the image preview, 2026-10-07)"""
    from xlii.artifacts import write_artifact

    server, sent = _server(tmp_path, client=False)
    server.deck
    rel = write_artifact(tmp_path, _png(), ext="png")
    server.state.on_artifact_written(tmp_path / rel)
    assert not sent and [q.name for q in server._made_files] == [rel.rsplit("/", 1)[-1]]   # no client: kept
    assert server._send_made_cards() == 0 and len(server._made_files) == 1
    server._client = object()
    server._hello_pending = False
    assert server._send_made_cards() == 1 and sent[-1]["type"] == "file_out" and not server._made_files
    # mid-turn, no local outbox on the session: the drain still sends the made cards
    server._agent_running.set()
    rel2 = write_artifact(tmp_path, _png(20, 20), ext="png")
    server.state.on_artifact_written(tmp_path / rel2)
    server._agent_running.clear()
    assert not getattr(server.state.agent.session, "_local_outbox", False)
    assert server.drain_outbox_to_wire() == 1 and sent[-1]["name"] == rel2.rsplit("/", 1)[-1]
    # the resend after a hello flushes what waited
    server._client = None
    rel3 = write_artifact(tmp_path, _png(21, 21), ext="png")
    server.state.on_artifact_written(tmp_path / rel3)
    assert sent[-1]["name"] != rel3.rsplit("/", 1)[-1]
    server._client = object()
    server.mode_state = lambda: {"type": "mode_state"}
    server.chrome_state = lambda: {"type": "chrome_state"}
    server.apply_view_posture(client_view="desk", resend=True)
    assert [m["name"] for m in sent if m.get("type") == "file_out"][-1] == rel3.rsplit("/", 1)[-1]


def test_a_project_file_that_shares_a_store_name_is_shown_as_itself(tmp_path):
    """source: spec proposals/image-preview.md (the image preview, 2026-10-07)"""
    from xlii.artifacts import artifacts_dir, write_artifact

    server, sent = _server(tmp_path)
    server.deck
    rel = write_artifact(tmp_path, _png(10, 10, (200, 30, 30, 255)), ext="png")
    name = rel.rsplit("/", 1)[-1]
    assets = tmp_path / "assets"
    assets.mkdir()
    edited = assets / name
    edited.write_bytes(_png(40, 40, (20, 200, 20, 255)))                            # Save into project…, then edited
    outbox = tmp_path / "outbox"
    outbox.mkdir()
    shutil.copy2(edited, outbox / name)
    server.state.agent.session._local_outbox = True
    server.state.agent.session.outbox_dir = outbox
    assert server.drain_outbox_to_wire() == 1
    card = [m for m in sent if m.get("type") == "file_out"][-1]
    assert base64.b64decode(card["b64"]) == edited.read_bytes() and card["address"].startswith("file://")
    assert card["path"].endswith(f"delivered/{name}") and not card["path"].startswith(str(artifacts_dir(tmp_path)))
    # the same bytes: the store's copy is the card
    shutil.copy2(artifacts_dir(tmp_path) / name, outbox / name)
    assert server.drain_outbox_to_wire() == 1
    card = [m for m in sent if m.get("type") == "file_out"][-1]
    assert card["address"] == f"artifacts://{name}" and card["path"] == str(artifacts_dir(tmp_path) / name)
    # the kernel's resolver says the same: artifacts:// only for a file that lives in the store
    st = IP.preview_state(tmp_path, None, address=str(edited))
    assert st["item"]["address"] == f"file://{edited}" and base64.b64decode(st["item"]["b64"]) == edited.read_bytes()
    assert st["item"]["canvas"] is False and st["siblings"][0]["address"] == f"file://{edited}"
    st = IP.preview_state(tmp_path, None, address=f"artifacts://{name}")
    assert st["item"]["canvas"] is True and st["siblings"][0]["address"] == f"artifacts://{name}"


def test_mid_turn_the_card_waits_for_the_drain_and_the_outbox_copy_is_the_same_card(tmp_path):
    """source: spec proposals/image-preview.md (the image preview, 2026-10-07)"""
    from xlii.artifacts import write_artifact

    server, sent = _server(tmp_path)
    server.deck
    server._agent_running.set()
    rel = write_artifact(tmp_path, _png(), ext="png")
    name = rel.rsplit("/", 1)[-1]
    server.state.on_artifact_written(tmp_path / rel)
    assert not [m for m in sent if m.get("type") == "file_out"]                    # waits for the turn's end
    # the seat also send_file'd it: a copy in the outbox
    outbox = tmp_path / "outbox"
    outbox.mkdir()
    shutil.copy2(tmp_path / rel, outbox / name)
    server.state.agent.session._local_outbox = True
    server.state.agent.session.outbox_dir = outbox
    server._agent_running.clear()
    assert server.drain_outbox_to_wire() == 1
    cards = [m for m in sent if m.get("type") == "file_out"]
    assert len(cards) == 1 and cards[0]["name"] == name and cards[0]["path"].endswith(f".xlii/artifacts/{name}")
    assert (outbox / "delivered" / name).is_file() and not (outbox / name).exists()   # delivered-first, as before
    # a second picture, no outbox copy: its own card at the drain
    rel2 = write_artifact(tmp_path, _png(20, 20), ext="png")
    server._agent_running.set()
    server.state.on_artifact_written(tmp_path / rel2)
    server._agent_running.clear()
    assert server.drain_outbox_to_wire() == 1
    assert [m["name"] for m in sent if m.get("type") == "file_out"] == [name, rel2.rsplit("/", 1)[-1]]
    # a later turn that sends the same picture on purpose gets its card again
    shutil.copy2(tmp_path / rel, outbox / name)
    assert server.drain_outbox_to_wire() == 1
    assert [m["name"] for m in sent if m.get("type") == "file_out"][-1] == name


def test_the_image_tools_tell_the_model_the_picture_is_on_the_tape(monkeypatch):
    """source: spec proposals/image-preview.md (the image preview, 2026-10-07)"""
    from xlii.tool_handlers.media import _made_tail

    monkeypatch.setattr("xlii.active_session.active_session", lambda: SimpleNamespace(made_files_to_tape=True))
    assert _made_tail(False).startswith("The image lands on the user's tape as a card") and "do not send_file" in _made_tail(True)
    monkeypatch.setattr("xlii.active_session.active_session", lambda: SimpleNamespace())
    assert _made_tail(True).startswith("The image is already shown")
    assert _made_tail(False).startswith("The user has NOT seen it yet")
    monkeypatch.setattr("xlii.active_session.active_session", lambda: (_ for _ in ()).throw(RuntimeError("x")))
    assert _made_tail(False).startswith("The user has NOT seen it yet")


# ── K1/K3: the wire, the doors, the sink, the pad ──


def test_the_preview_wire_the_command_the_glass_and_the_sink(tmp_path, monkeypatch):
    """source: spec proposals/image-preview.md (the image preview, 2026-10-07)"""
    from xlii.face_panes.sinks import _FaceMediaSink
    from xlii.serve_face import glass as G

    server, sent = _server(tmp_path)
    d = _folder(tmp_path)
    def dispatch(kind, msg, *, glass=False):
        server._dispatch_client_message(kind, {"type": kind, **msg}, conn_glass=glass, mode="full")
        _answered(server)                                                          # the preview builds off the reader

    dispatch("preview", {"address": str(d / "p1.png"), "seq": 7})
    assert sent[-1]["type"] == "preview" and sent[-1]["item"]["name"] == "p1.png" and sent[-1]["index"] == 1
    assert sent[-1]["seq"] == 7 and sent[-1]["offset"] == 0                       # the ask's number rides back
    dispatch("preview", {"address": str(d / "nope.png")})
    assert sent[-1]["type"] == "meta_message" and sent[-1]["level"] == "warn" and sent[-1]["text"].startswith("preview: no such file")
    dispatch("preview", {"address": "p2.png"})                                     # relative: the desk's cwd (shell_cwd = tmp_path) … not there
    assert sent[-1]["type"] == "meta_message"
    server.state.shell_cwd = d
    dispatch("preview", {"address": "p2.png"})
    assert sent[-1]["type"] == "preview" and sent[-1]["item"]["name"] == "p2.png" and "seq" not in sent[-1]
    # the glass sees made pictures and attachments only — never a folder of the desk
    n_before = len(sent)
    dispatch("preview", {"address": str(d / "p1.png")}, glass=True)
    assert sent[-1]["type"] == "meta_message" and sent[-1]["text"] == "preview: the glass shows made pictures and attachments only"
    dispatch("preview", {"address": "~/x.png"}, glass=True)
    assert sent[-1]["text"].startswith("preview: the glass shows") and len(sent) == n_before + 2
    from xlii.artifacts import write_artifact

    made = write_artifact(tmp_path, _png(), ext="png").rsplit("/", 1)[-1]
    dispatch("preview", {"address": f"artifacts://{made}"}, glass=True)
    assert sent[-1]["type"] == "preview" and sent[-1]["item"]["name"] == made
    dispatch("preview", {"address": ""}, glass=True)
    assert sent[-1]["type"] == "preview"
    # /preview on the face is the same wire; the terminal's command is registered for every face
    assert server._try_face_preview_command(f"/preview {d}") is True
    _answered(server)
    assert sent[-1]["item"]["name"] == "p0.png"
    assert server._try_face_preview_command("/previewer") is False
    assert "preview" in G.GLASS_FULL_VERBS and "preview" in G.GLASS_PREVIEW_VERBS
    from xlii.repl_cmds import file_tab as FT

    lines: list = []
    ctx = {"console": SimpleNamespace(print=lambda *a, **k: lines.append(" ".join(str(x) for x in a))),
           "state": SimpleNamespace(project=SimpleNamespace(project_root=tmp_path), shell_cwd=d)}
    monkeypatch.setattr("xlii.terminal_image.has_local_preview", lambda: False)
    assert FT._cmd_preview("/preview p1.png", ctx) is True and lines[-1].startswith(f"{d / 'p1.png'}") and "(2/3 in" in lines[-1]
    assert FT._cmd_preview("/preview nope.png", ctx) is True and "preview: no such file" in lines[-1]
    from xlii.commands import find_repl_command
    from xlii.repl_cmds import register_all

    register_all()
    for repl in ("code", "chat"):
        cmd = find_repl_command("/preview", repl=repl)
        assert cmd is not None and cmd.name == "preview" and cmd.usage == "/preview [file|folder]"
    # Artifacts → View: a picture is the preview (nothing written); a PDF is still the card
    sink = _FaceMediaSink(server)
    sink.show(f"file://{d / 'p0.png'}")
    assert sent[-1]["type"] == "preview" and sent[-1]["item"]["name"] == "p0.png"
    pdf = d / "doc.pdf"
    pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
    sink.show(f"file://{pdf}")
    assert sent[-1]["type"] == "file_out" and sent[-1]["kind"] == "pdf" and sent[-1]["b64"] == ""


def test_the_pad_refuses_a_name_it_cannot_show_and_the_door_says_so(tmp_path):
    """source: invariant the pad refuses a name it cannot show and the door says so"""
    from tests.test_face_panes import _deck
    from xlii.artifacts import write_artifact

    deck, server, state = _deck(tmp_path)
    before = deck.slot_tuple()
    assert deck.reveal_canvas("not-here.png") is False and deck.slot_tuple() == before
    assert "canvas" not in (getattr(deck, "_sticky_panes", None) or [])            # nothing changed: not sticky, not mounted
    rel = write_artifact(state.project.project_root, _png(), ext="png")
    name = rel.rsplit("/", 1)[-1]
    assert deck.reveal_canvas(str(state.project.project_root / rel)) is True and "canvas" in deck.slot_tuple()
    pad = deck._dock.slots.get("canvas")
    assert pad.selection().node.name == name
    # a refusal leaves what the owner put on the pad
    assert deck.reveal_canvas("/elsewhere/.xlii/artifacts/img-ghost.png") is False
    assert deck._dock.slots.get("canvas").selection().node.name == name
    # a short name must not pick a made picture by its tail
    from xlii.panes.canvas import CanvasPane

    tail = name[-5:]
    assert CanvasPane(f"canvas://{tail}").selection().node is None and CanvasPane(f"canvas://{name}").selection().node.name == name
    # a pane's canvas road says so too (Attachments Open, Artifacts On canvas)
    from xlii.panes import RETARGET_SLOT, Outcome

    deck._dispatch("a", Outcome(RETARGET_SLOT, "canvas://ghost.png"))
    warn = server.events("meta_message")[-1]
    assert warn["level"] == "warn" and warn["text"].startswith("canvas: ghost.png is not in this desk's store")
    # the Artifacts panel offers View on a picture: the sink's road, nothing moves
    from xlii.panes import SHOW_MEDIA
    from xlii.panes.artifacts import ArtifactsPane

    pane = ArtifactsPane()
    pane.mount("artifacts://")
    acts = pane.actions()
    assert [a.name for a in acts][:2] == ["open", "view"] and acts[1].outcome.kind == SHOW_MEDIA
    assert acts[1].outcome.address == f"file://{state.project.project_root / rel}"
    # through the face's door: the warn names the preview
    face, sent = _server(tmp_path)
    face._dispatch_client_message("open_pane", {"type": "open_pane", "pane": "canvas", "select": "ghost.png"},
                                  conn_glass=False, mode="full")
    warn = [m for m in sent if m.get("type") == "meta_message"][-1]
    assert warn["level"] == "warn" and warn["text"] == "canvas: ghost.png is not in this desk's store or attachments — preview it from its card"
    assert "canvas" not in face.deck.slot_tuple()


def test_the_face_carries_the_preview_card_and_opens_it_only_on_a_click():
    """source: invariant the face carries the preview card and opens it only on a click"""
    from tests.test_face_assets import ASSETS

    html = (ASSETS / "index.html").read_text()
    css = (ASSETS / "css" / "face.css").read_text()
    app = (ASSETS / "js" / "app.js").read_text()
    js = (ASSETS / "js" / "preview.js").read_text()
    transcript = (ASSETS / "js" / "transcript.js").read_text()
    menubar = (ASSETS / "js" / "menubar.js").read_text()
    assert '<div id="preview" hidden>' in html and 'role="dialog"' in html.split('id="preview"')[1][:200]
    for el in ("preview-img", "preview-strip", "preview-prev", "preview-next", "preview-focus", "preview-canvas", "preview-save", "preview-close"):
        assert f'id="{el}"' in html, el
    assert "#preview {" in css and "z-index: 3900" in css.split("#preview {")[1][:200] and ".preview-thumb.current" in css
    assert 'href="css/face.css?v=flipret1"' in html and 'src="js/app.js?v=marks1"' in html
    assert 'from "./preview.js?v=prev1"' in app and 'case "preview":' in app and "applyPreview(ev);" in app
    assert "installPreview(wire);" in app and "window.__xliiOpenPreview = openPreview;" in app and "previewOnGlass(" in app
    assert '_wire.send({ type: "preview", address: String(address || ""), seq: _want });' in js
    assert "if (ev.seq != null && ev.seq !== _want) return;" in js                 # a late reply to a closed card stays shut
    assert "`${(ev.offset || 0) + ev.index + 1} / ${ev.count}`" in js
    assert 'if (e.key === "Escape")' in js and '"ArrowLeft"' in js and '"ArrowRight"' in js
    for arrow in ("ArrowLeft", "ArrowRight"):
        assert f'e.key === "{arrow}") {{ e.preventDefault(); e.stopPropagation();' in js   # the open panel never sees them
    assert "if (!s || s.address === _asking) return;" in js                        # a held key asks once
    assert "cv.hidden = !it.canvas;" in js                                          # On canvas only where the pad can hold it
    assert js.index("closePreview();                                   // first") < js.index("bar.seed(`/imagine --from")
    assert "if (e.target === p) closePreview();" in js
    inp = (ASSETS / "js" / "input.js").read_text()
    assert 'const pv = document.getElementById("preview");\n        if (pv && !pv.hidden) return;' in inp   # a desktop drop never attaches under the card
    assert 'from "./input.js?v=marks1"' in app
    assert 'wire.send({ type: "open_pane", pane: "canvas", select: it.name || it.path || "" })' in js.replace("_wire", "wire")
    assert "startsWith(\"artifacts://\")" in js                                      # Save only for a made picture
    assert "applyPreview" in js and "openPreview(" not in js.split("export function applyPreview")[1].split("function _step")[0].replace("openPreview(s.address)", "")
    # the doors: the card's picture and its Preview button; Tools → Preview; nothing raises it on arrival
    assert 'previewBtn.textContent = "Preview";' in transcript and "img.addEventListener(\"click\", preview);" in transcript
    assert "window.__xliiOpenPreview(address || ev.path || \"\")" in transcript
    assert '{ id: "tools:preview", label: "  Preview", enabled: true,' in menubar and 'case "tools:preview":' in menubar
    # no auto-open on a card: the only call in the card builder is the click closure
    body = transcript.split("  _on_file_out(ev) {")[1].split("\n  _", 1)[0]
    closure = body.split("const preview = (e) => {")[1].split("};", 1)[0]
    assert body.count("__xliiOpenPreview(") == closure.count("__xliiOpenPreview(") == 1
    assert "__xliiOpenPreview" not in app.split("case \"file_out\"")[1].split("case ")[0] if 'case "file_out"' in app else True
    node = shutil.which("node")
    if node:
        chk = subprocess.run([node, "--input-type=module", "--check"], input=js, capture_output=True, text=True)
        assert chk.returncode == 0, chk.stderr
    else:
        pytest.skip("node not on PATH: the module check is skipped")
