"""Takes on the tape (proposals/productions.md P2): a video lands as a card
that plays, from a route that serves only the file the server holds for that
card, with Range so the player seeks; a take's question lands with its clip."""

from __future__ import annotations

from types import SimpleNamespace

from tests.test_face_save import _Conn, _face, home  # noqa: F401 — the fixture

CLIP = bytes(range(256)) * 40          # 10 240 bytes standing in for an .mp4


def _made_video(tmp_path, name="take.mp4"):
    out = tmp_path / "desk" / ".xlii" / "agents" / "iris" / "film" / "one" / "renders"
    out.mkdir(parents=True, exist_ok=True)
    p = out / name
    p.write_bytes(CLIP)
    return p


def _card(server, sent, path):
    server.note_made_file(path)
    return [m for m in sent if m.get("type") == "file_out"][-1]


def _local_get(server, path, headers=None):
    from xlii.serve_face import http as H

    c = _Conn()
    assert H._serve_media(c, path, server, dict(headers or {}))
    head, _, body = c.out.partition(b"\r\n\r\n")
    return head.decode(errors="replace"), body


def test_a_video_card_plays_from_the_media_route_and_is_never_inlined(home, tmp_path):  # noqa: F811
    """source: spec proposals/productions.md P2 (a video kind in _file_card, capped, never inlined; a <video controls> on the tape card)"""
    server, sent = _face(tmp_path)
    card = _card(server, sent, _made_video(tmp_path))
    assert card["kind"] == "video" and card["b64"] == ""
    assert card["media"] == f"/media/{card['save_id']}"
    head, body = _local_get(server, card["media"])
    assert head.startswith("HTTP/1.1 200 OK") and "Content-Type: video/mp4" in head
    assert "Accept-Ranges: bytes" in head and "Content-Disposition: inline" in head and body == CLIP


def test_the_player_seeks_with_one_range(home, tmp_path):  # noqa: F811
    """source: spec proposals/productions.md P2 (served video/mp4 with Range support so the player can seek)"""
    server, sent = _face(tmp_path)
    media = _card(server, sent, _made_video(tmp_path))["media"]
    head, body = _local_get(server, media, {"range": "bytes=100-199"})
    assert head.startswith("HTTP/1.1 206") and f"Content-Range: bytes 100-199/{len(CLIP)}" in head
    assert body == CLIP[100:200]
    head, body = _local_get(server, media, {"range": "bytes=-16"})
    assert body == CLIP[-16:] and f"bytes {len(CLIP) - 16}-{len(CLIP) - 1}/" in head
    head, body = _local_get(server, media, {"range": f"bytes={len(CLIP)}-"})
    assert head.startswith("HTTP/1.1 416") and f"bytes */{len(CLIP)}" in head and body == b""
    head, _ = _local_get(server, media, {"range": "bytes=0-1,5-9"})
    assert head.startswith("HTTP/1.1 416")


def test_only_a_held_video_is_played(home, tmp_path):  # noqa: F811
    """source: invariant the media route takes no path from the request: only a regular video file this server put on a card, never a link"""
    server, sent = _face(tmp_path)
    assert _local_get(server, "/media/not-an-id")[0].startswith("HTTP/1.1 404")
    assert _local_get(server, "/media/../../etc/passwd")[0].startswith("HTTP/1.1 404")
    picture = tmp_path / "desk" / "p.png"
    picture.parent.mkdir(parents=True, exist_ok=True)
    picture.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)
    sid = _card(server, sent, picture)["save_id"]
    assert _local_get(server, f"/media/{sid}")[0].startswith("HTTP/1.1 404")       # not a video
    take = _made_video(tmp_path, "swap.mp4")
    media = _card(server, sent, take)["media"]
    secret = tmp_path / "secret.mp4"
    secret.write_bytes(b"not yours")
    take.unlink()
    take.symlink_to(secret)
    assert _local_get(server, media)[0].startswith("HTTP/1.1 404")


def test_a_preview_grant_does_not_watch(home, tmp_path, monkeypatch):  # noqa: F811
    """source: spec proposals/productions.md P2 open question (may a preview grant watch a take?) — decided as /delivered/ decides: no, disputed: owner has not ruled"""
    from xlii.serve_face import http as H

    server, sent = _face(tmp_path, glass=True)
    server.glass_grant_mode = "full"
    media = _card(server, sent, _made_video(tmp_path))["media"]
    monkeypatch.setattr("xlii.face_remote.auth_tailnet_peer", lambda peer, rate_limit=False: ("phone", None))
    for mode, status in (("full", "200 OK"), ("preview", "403 Forbidden")):
        grants = SimpleNamespace(valid=lambda cookie, device="", sitting_id="", m=mode: SimpleNamespace(mode=m))
        c = _Conn()
        H._handle_glass_http(c, method="GET", path=media, headers={}, request=b"",
                             peer=("100.64.0.2", 1), server=server, grants=grants)
        assert c.out.startswith(f"HTTP/1.1 {status}".encode()), (mode, c.out[:60])


def test_a_takes_question_lands_with_its_clip_first(home, tmp_path):  # noqa: F811
    """source: spec proposals/productions.md P2 gate (a rendered take is watchable on the tape before keep/reroll is answered)"""
    server, sent = _face(tmp_path)
    take = _made_video(tmp_path, "req-2.mp4")
    rec = {"project_root": str(tmp_path / "desk")}
    event = {"question": True, "show": "done renders/req-2.mp4 (8 s)\n.xlii/agents/iris/film/one/renders/req-2.mp4\n\n"
                                      "The fox orders; the barman turns."}
    assert server._send_ask_clips(rec, event) == 1
    card = [m for m in sent if m.get("type") == "file_out"][-1]
    assert card["kind"] == "video" and card["path"] == str(take.resolve()) and card["media"]
    assert server._send_ask_clips(rec, dict(event, question=False)) == 0       # a gate's ask is not a take
