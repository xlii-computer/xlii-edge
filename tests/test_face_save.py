"""save-delivered on the face (owner, 2026-10-12): the card names where a
delivered file lasts, and every file card has Save.

"we should have a [download] button, so that it can be saved somewhere normal
and localler that the user chooses" — pinned here: the delivery event's
lasting source and label, the ``save_file`` wire message (copies the card's
file into a place it offered, refuses anything else), and a remote face's
download route behind the grant.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.test_save_copy import make_clip, make_home


@pytest.fixture
def home(tmp_path, monkeypatch):
    return make_home(tmp_path, monkeypatch)


@pytest.fixture
def clip(tmp_path):
    return make_clip(tmp_path)


# ── the delivery event carries the lasting source ──


def _face(tmp_path, *, glass=False):
    from tests.test_face_prefs_persist import _server as mk
    from xlii.outbox import grant_local_outbox

    server = mk(tmp_path / "desk")
    sent: list = []
    server.send = lambda obj: sent.append(obj)
    server._client = object()
    server._hello_pending = False
    server._client_glass = glass
    grant_local_outbox(server.state.agent.session)
    return server, sent


def _send_clip(server, clip):
    from xlii.tool_context import ToolContext
    from xlii.tool_handlers import t_send_file

    ctx = ToolContext(project=SimpleNamespace(project_root=clip.parents[4]), clients=SimpleNamespace(),
                      cfg=SimpleNamespace(), outbox_dir=server.state.agent.session.outbox_dir)
    res = t_send_file(ctx, {"path": str(clip)})
    assert not res.is_error, res.content


def test_the_delivery_event_carries_the_lasting_source_labelled_like_the_gallery(home, tmp_path, clip):
    """source: owner 2026-10-12 "now its weird to find" """
    server, sent = _face(tmp_path)
    _send_clip(server, clip)
    assert server.drain_outbox_to_wire() == 1
    card = [m for m in sent if m.get("type") == "file_out"][-1]
    assert card["path"].startswith(str(server.state.agent.session.outbox_dir)) and "/delivered/" in card["path"]
    assert card["source"] == str(clip.resolve()) and card["label"] == f"dj · clips/{clip.name}"
    assert card["save_id"] and card["fetch"] == ""
    assert [p["key"] for p in card["save_to"]] == ["downloads", "music", "project"]
    assert card["save_to"][-1] == {"key": "project", "label": "This project"}
    assert server.held_save_file(card["save_id"]) == Path(card["path"])      # Save copies the delivered bytes
    from xlii.outbox import release_local_outbox

    release_local_outbox(server.state.agent.session)
    assert server.held_save_file(card["save_id"]) == clip.resolve()      # the outbox went; the verified clip stands in


def test_a_card_with_no_source_keeps_the_outbox_path_and_the_repl_drain_keeps_the_record(home, tmp_path, clip):
    """source: shape"""
    from xlii import outbox as ob

    server, sent = _face(tmp_path)
    (Path(server.state.agent.session.outbox_dir) / "made.png").write_bytes(b"\x89PNG")
    server.drain_outbox_to_wire()
    card = [m for m in sent if m.get("type") == "file_out"][-1]
    assert card["source"] == "" and card["label"] == "" and card["save_id"]
    s = SimpleNamespace(outbox_dir=None)
    granted = ob.grant_local_outbox(s)
    q = granted / clip.name
    q.write_bytes(clip.read_bytes())
    ob.note_source(q, clip)
    ob.drain_outbox(s, None)
    rec = ob.read_record(granted, granted / "delivered" / clip.name)
    assert rec is not None and ob.record_source(rec) == clip.resolve() and rec["size"] == len(clip.read_bytes())
    assert sorted(p.name for p in granted.iterdir()) == [ob.RECORDS, "delivered"]
    ob.release_local_outbox(s)


# ── the face's Save ──


def test_a_save_message_copies_the_cards_file_and_answers_the_card(home, tmp_path, clip):
    """source: owner 2026-10-12 "we should have a [download] button" """
    server, sent = _face(tmp_path)
    _send_clip(server, clip)
    server.drain_outbox_to_wire()
    sid = [m for m in sent if m.get("type") == "file_out"][-1]["save_id"]
    server._dispatch_client_message("save_file", {"type": "save_file", "id": sid, "place": "music"},
                                    conn_glass=False, mode="full")
    assert sent[-1] == {"type": "file_saved", "id": sid, "ok": True, "text": f"saved · ~/Music/{clip.name}"}
    assert (home / "Music" / clip.name).read_bytes() == clip.read_bytes()
    server.handle_save_file({"id": sid, "place": "project"})
    assert sent[-1]["ok"] and (tmp_path / "desk" / clip.name).is_file()


def test_a_save_message_refuses_an_unknown_place_an_unknown_card_and_glass(home, tmp_path, clip):
    """source: invariant the face's Save copies only a file it put on a card, into a place it offered"""
    server, sent = _face(tmp_path)
    _send_clip(server, clip)
    server.drain_outbox_to_wire()
    sid = [m for m in sent if m.get("type") == "file_out"][-1]["save_id"]
    for place in ("/etc", "../..", "", "config"):
        server.handle_save_file({"id": sid, "place": place})
        assert sent[-1]["ok"] is False and "not one of your places" in sent[-1]["text"], place
    server.handle_save_file({"id": "made-up", "place": "music"})
    assert sent[-1]["ok"] is False and "no longer here" in sent[-1]["text"]
    server.handle_save_file({"id": sid, "place": "music"}, glass=True)
    assert sent[-1]["ok"] is False and "downloads the file" in sent[-1]["text"]
    assert list((home / "Music").iterdir()) == []


def test_a_glass_card_downloads_through_the_granted_route_and_nothing_else(home, tmp_path, clip, monkeypatch):
    """source: invariant a remote face's Save downloads only a file the session put on a card, behind the grant"""
    from xlii.serve_face import http as H

    server, sent = _face(tmp_path, glass=True)
    _send_clip(server, clip)
    server.drain_outbox_to_wire()
    card = [m for m in sent if m.get("type") == "file_out"][-1]
    assert card["fetch"] == f"/delivered/{card['save_id']}" and card["save_to"] == []
    monkeypatch.setattr("xlii.face_remote.auth_tailnet_peer", lambda peer, rate_limit=False: ("phone", None))
    granted = SimpleNamespace(valid=lambda cookie, device="", sitting_id="": SimpleNamespace(mode="full"))
    refused = SimpleNamespace(valid=lambda cookie, device="", sitting_id="": None)

    class Conn:
        def __init__(self):
            self.out = b""

        def sendall(self, b):
            self.out += b

    def get(path, grants=granted):
        conn = Conn()
        H._handle_glass_http(conn, method="GET", path=path, headers={}, request=b"",
                             peer=("100.64.0.2", 1), server=server, grants=grants)
        head, _, body = conn.out.partition(b"\r\n\r\n")
        return head.decode(), body

    head, body = get(card["fetch"])
    assert head.startswith("HTTP/1.1 200 OK") and body == clip.read_bytes()
    assert f'Content-Disposition: attachment; filename="{clip.name}"' in head and "no-store" in head
    assert get("/delivered/made-up")[0].startswith("HTTP/1.1 404")
    assert get(f"/delivered/{card['save_id']}/../../etc/passwd")[0].startswith("HTTP/1.1 404")
    assert get(card["fetch"], grants=refused)[0].startswith("HTTP/1.1 403")


def test_the_face_carries_save_on_every_card_and_folds_save_into_project():
    """source: shape"""
    from tests.test_face_assets import ASSETS

    js = (ASSETS / "js" / "transcript.js").read_text()
    css = (ASSETS / "css" / "face.css").read_text()
    assert "this._saveTool(ev, el, tools, titleText);" in js and 'wire.send({ type: "save_file", id: ev.save_id, place });' in js
    assert "_on_file_saved(ev)" in js and 'other.textContent = "Folder…";' in js and "bar.seed(`/save ${quoted} `)" in js
    assert "a.href = ev.fetch;" in js and "pathEl.textContent = ev.label;" in js
    assert "Save into project…" not in js                                  # folded into the menu's This project
    assert ".fileout-savemenu" in css and ".fileout-saved.bad" in css


# ── review fixes (2026-10-12): records, links, preview grants, names ──


def _secret(tmp_path):
    p = tmp_path / "fake-ssh" / "id_rsa"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"-----BEGIN OPENSSH PRIVATE KEY----- secret")
    return p


class _Conn:
    def __init__(self):
        self.out = b""

    def sendall(self, b):
        self.out += b


def _get(server, path, monkeypatch, mode="full"):
    from xlii.serve_face import http as H

    monkeypatch.setattr("xlii.face_remote.auth_tailnet_peer", lambda peer, rate_limit=False: ("phone", None))
    grants = SimpleNamespace(valid=lambda cookie, device="", sitting_id="": SimpleNamespace(mode=mode))
    c = _Conn()
    H._handle_glass_http(c, method="GET", path=path, headers={}, request=b"",
                         peer=("100.64.0.2", 1), server=server, grants=grants)
    head, _, body = c.out.partition(b"\r\n\r\n")
    return head.decode(errors="replace"), body


def test_a_planted_record_beside_a_made_file_is_never_read(home, tmp_path, clip, monkeypatch):
    """source: invariant a card's file is its own bytes; a record is read only from this session's outbox"""
    server, sent = _face(tmp_path, glass=True)
    art = tmp_path / "desk" / ".xlii" / "artifacts"
    art.mkdir(parents=True, exist_ok=True)
    for folder in (".sources", ".xlii-sources"):
        (art / folder).mkdir()
        (art / folder / "diagram.png").write_text(str(_secret(tmp_path)))
    made = art / "diagram.png"
    made.write_bytes(b"\x89PNG diagram")
    server.note_made_file(made)
    card = [m for m in sent if m.get("type") == "file_out"][-1]
    assert card["source"] == "" and card["label"] == ""
    assert _get(server, card["fetch"], monkeypatch)[1] == b"\x89PNG diagram"


def test_a_record_with_another_size_or_hash_or_outside_the_desk_never_stands_in(home, tmp_path, clip):
    """source: invariant a recorded source stands in for gone delivered bytes only when it is a regular file under the desk or a seat area with the recorded size and hash"""
    import json

    from xlii.outbox import RECORDS

    server, sent = _face(tmp_path)
    _send_clip(server, clip)
    server.drain_outbox_to_wire()
    card = [m for m in sent if m.get("type") == "file_out"][-1]
    sid, delivered = card["save_id"], Path(card["path"])
    rec_file = delivered.parent / RECORDS / delivered.name
    assert json.loads(rec_file.read_text())["source"] == str(clip.resolve())
    delivered.unlink()                                                     # the delivered bytes are gone
    assert server.held_save_file(sid) == clip.resolve()                    # the record still matches: it stands in
    clip.write_bytes(b"ID3 the island, rewritten")                         # same name, other bytes
    assert server.held_save_file(sid) is None
    server.handle_save_file({"id": sid, "place": "music"})
    assert sent[-1]["ok"] is False and list((home / "Music").iterdir()) == []
    # a record naming a file outside the desk and the seat areas, even with the right hash, is refused
    outside = tmp_path / "elsewhere" / "x.mp3"
    outside.parent.mkdir()
    outside.write_bytes(b"x")
    import hashlib

    server._save_held["planted"] = (tmp_path / "gone.mp3", {"source": str(outside), "size": 1,
                                                            "sha256": hashlib.sha256(b"x").hexdigest()})
    assert server.held_save_file("planted") is None


def test_a_link_swapped_in_after_the_card_is_never_followed(home, tmp_path, clip, monkeypatch):
    """source: invariant Save and the download open the card's file without following a link"""
    secret = _secret(tmp_path)
    server, sent = _face(tmp_path)
    _send_clip(server, clip)
    server.drain_outbox_to_wire()
    card = [m for m in sent if m.get("type") == "file_out"][-1]
    clip.unlink()
    clip.symlink_to(secret)                                                # the source swapped for a link
    server.handle_save_file({"id": card["save_id"], "place": "music"})
    assert sent[-1]["ok"] and (home / "Music" / clip.name).read_bytes() == b"ID3 the island"
    server._client_glass = True
    fetch = server._save_fields(Path(card["path"]), None)["fetch"]
    assert _get(server, fetch, monkeypatch)[1] == b"ID3 the island"
    delivered = Path(card["path"])
    delivered.unlink()
    delivered.symlink_to(secret)                                           # and then the delivered copy too
    assert server.held_save_file(card["save_id"]) is None
    server._client_glass = False
    server.handle_save_file({"id": card["save_id"], "place": "downloads"})
    assert sent[-1]["ok"] is False and list((home / "Downloads").iterdir()) == []
    assert _get(server, fetch, monkeypatch)[0].startswith("HTTP/1.1 404")


def test_a_preview_grant_gets_no_download(home, tmp_path, clip, monkeypatch):
    """source: invariant a preview glass grant shows pictures and takes no file away"""
    server, sent = _face(tmp_path, glass=True)
    server.glass_grant_mode = "preview"
    _send_clip(server, clip)
    server.drain_outbox_to_wire()
    card = [m for m in sent if m.get("type") == "file_out"][-1]
    assert card["fetch"] == "" and card["save_id"] == "" and card["save_to"] == []
    server.glass_grant_mode = "full"
    fetch = server._save_fields(Path(card["path"]), None)["fetch"]
    assert _get(server, fetch, monkeypatch, mode="preview")[0].startswith("HTTP/1.1 403")
    assert _get(server, fetch, monkeypatch, mode="full")[0].startswith("HTTP/1.1 200")


def test_a_hostile_name_cannot_split_the_download_headers(home, tmp_path, monkeypatch):
    """source: invariant the download's Content-Disposition carries a file name as one header"""
    server, _sent = _face(tmp_path, glass=True)
    p = tmp_path / 'a"b\r\nSet-Cookie: x=1;.mp3'
    p.write_bytes(b"x")
    server._save_held["h"] = (p, None)
    head, body = _get(server, "/delivered/h", monkeypatch)
    assert body == b"x"
    lines = head.split("\r\n")
    assert not any(line.startswith("Set-Cookie") for line in lines)
    disp = next(line for line in lines if line.startswith("Content-Disposition"))
    assert 'filename="a_b__Set-Cookie: x=1_.mp3"' in disp and "%0D%0A" in disp


def test_a_caller_outbox_gets_no_records_and_the_records_name_is_never_a_sent_name(home, tmp_path, clip):
    """source: invariant only a locally granted outbox carries source records, and a sent file never takes the outbox's own names"""
    from xlii import outbox as ob
    from xlii.tool_context import ToolContext
    from xlii.tool_handlers import t_send_file

    caller = tmp_path / "ask-outbox"
    ctx = ToolContext(project=SimpleNamespace(project_root=tmp_path / "desk"), clients=SimpleNamespace(),
                      cfg=SimpleNamespace(), outbox_dir=caller)
    assert not t_send_file(ctx, {"path": str(clip)}).is_error
    assert sorted(p.name for p in caller.rglob("*")) == [clip.name]
    local = SimpleNamespace(outbox_dir=None)
    box = ob.grant_local_outbox(local)
    ctx.outbox_dir = box
    for name in (ob.RECORDS, "delivered"):
        f = tmp_path / "desk" / name
        f.write_bytes(b"a file by that name")
        assert not t_send_file(ctx, {"path": str(f)}).is_error
    assert not t_send_file(ctx, {"path": str(clip)}).is_error
    assert sorted(p.name for p in box.iterdir()) == sorted([ob.RECORDS, "1-delivered", f"1-{ob.RECORDS}", clip.name])
    assert ob.read_record(box, box / clip.name)["source"] == str(clip.resolve())
    ob.release_local_outbox(local)
