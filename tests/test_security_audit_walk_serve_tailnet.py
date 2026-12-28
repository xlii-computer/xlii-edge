"""Security audit 2026-11, phases S4 (containment walk), S5 (plain serve) and
S7 (tailnet identity): the attacks from proposals/security-audit-2026-11.md,
each refused. Symlinks point only at temp files; the one socket is an aiohttp
test server on loopback."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from types import SimpleNamespace

import pytest

SECRET = "OUTSIDE-SECRET-7f3a"
INSIDE = "INSIDE-WORD-91c2"


# --------------------------------------------------------------------------- #
#  S4 — recursive readers stay inside the project
# --------------------------------------------------------------------------- #


def _project_with_links(tmp_path):
    """A project holding a file symlink to a temp file outside it, a symlink
    to a file inside it, and a symlinked folder pointing outside."""
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text(f"{SECRET}\n")
    (outside / "secret.py").write_text(f'"""{SECRET}"""\n')
    proj = tmp_path / "proj"
    (proj / "src").mkdir(parents=True)
    (proj / "src" / "real.py").write_text(f'"""{INSIDE}"""\n')
    (proj / "leak.txt").symlink_to(outside / "secret.txt")
    (proj / "leak.py").symlink_to(outside / "secret.py")
    (proj / "alias.py").symlink_to(proj / "src" / "real.py")
    (proj / "linkdir").symlink_to(outside, target_is_directory=True)
    return proj


def _tool(ctx, name, args):
    from xlii.tools import get_tool_fn

    return get_tool_fn(name)(ctx, args)


def test_grep_and_glob_never_show_a_file_linked_out_of_the_project(tmp_path):
    """source: spec proposals/security-audit-2026-11.md S4"""
    from tests.helpers import make_tool_ctx

    proj = _project_with_links(tmp_path)
    ctx = make_tool_ctx(proj)
    grep = _tool(ctx, "grep", {"pattern": "SECRET|WORD"})
    assert SECRET not in grep.content and "leak" not in grep.content
    assert INSIDE in grep.content and "alias.py" in grep.content    # a link inside the project still works
    glob = _tool(ctx, "glob", {"pattern": "*"})
    assert "leak.txt" not in glob.content and "leak.py" not in glob.content
    assert "alias.py" in glob.content


def test_repo_map_never_maps_or_parses_a_file_linked_out_of_the_project(tmp_path):
    """source: spec proposals/security-audit-2026-11.md S4"""
    from xlii.repo_map import build_map, list_children

    proj = _project_with_links(tmp_path)
    shape = build_map(proj, detail="symbols")
    assert "leak" not in shape and SECRET not in shape
    assert "alias.py" in shape and INSIDE in shape
    names = {n for n, _d, _s in list_children(proj)}
    assert "leak.txt" not in names and "alias.py" in names


def test_walk_project_feeds_neither_index_nor_sync_a_file_linked_out(tmp_path):
    """source: spec proposals/security-audit-2026-11.md S4"""
    from tests.helpers import make_project
    from xlii.ignore import load_ignore_spec, walk_paths_only, walk_project
    from xlii.sync import scan_local

    proj = _project_with_links(tmp_path)
    spec = load_ignore_spec(proj, [])
    walked = {p.relative_to(proj).as_posix() for p in walk_project(proj, spec)}
    assert walked == {"src/real.py", "alias.py"}
    listed = {p.relative_to(proj).as_posix() for p in walk_paths_only(proj, spec)}
    assert listed == {"src/real.py", "alias.py"}
    synced = scan_local(make_project(proj), SimpleNamespace(max_file_bytes=1_000_000))
    assert set(synced) == {"src/real.py", "alias.py"}


def test_publish_does_not_upload_a_file_linked_out_of_the_tree(tmp_path):
    """source: spec proposals/security-audit-2026-11.md S4"""
    from xlii.remotefs import publish

    proj = _project_with_links(tmp_path)
    written: dict[str, bytes] = {}
    statuses: dict[str, str] = {}

    class _Conn:
        def exists(self, p):
            return True

        def listdir(self, p):
            return []

        def makedirs(self, p):
            pass

        def write(self, p, data):
            written[p] = data

    publish(_Conn(), proj, "site", progress=lambda rel, st: statuses.__setitem__(rel, st))
    assert all(SECRET.encode() not in v for v in written.values())
    assert statuses["leak.txt"] == "outside" and statuses["alias.py"] == "uploaded"


def test_grep_from_a_project_around_the_config_dir_reads_no_grant_journal(tmp_path, monkeypatch):
    """source: spec proposals/security-audit-2026-11.md S4"""
    from tests.helpers import make_tool_ctx
    from xlii import spend_grants

    home = tmp_path / "home"
    cfg = home / "xlii-config"
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg))
    journal = spend_grants.grants_dir()
    journal.mkdir(parents=True)
    (journal / "g-aaaaaaaaaaaa.json").write_text(json.dumps({"id": "g-aaaaaaaaaaaa", "note": "GRANTLINE"}))
    (home / "notes.txt").write_text("GRANTLINE in the owner's own notes\n")
    ctx = make_tool_ctx(home)
    res = _tool(ctx, "grep", {"pattern": "GRANTLINE"})
    assert "notes.txt" in res.content
    assert "g-aaaaaaaaaaaa" not in res.content and "grants/" not in res.content


# --------------------------------------------------------------------------- #
#  S5 — plain `xlii serve`: the WebSocket needs a served Origin
# --------------------------------------------------------------------------- #

_LOOP = frozenset({"127.0.0.1", "localhost", "::1"})


def _ws_status(app_factory, origin):
    """Open a WebSocket on a loopback aiohttp test server; the handshake status."""
    from aiohttp import WSServerHandshakeError
    from aiohttp.test_utils import TestClient, TestServer

    async def _main():
        app = await app_factory()
        client = TestClient(TestServer(app, host="127.0.0.1"))
        await client.start_server()
        try:
            headers = {"Origin": origin} if origin else {}
            try:
                ws = await client.ws_connect("/ws", headers=headers)
            except WSServerHandshakeError as e:
                return e.status
            await ws.close()
            return 101
        finally:
            await client.close()

    return asyncio.run(_main())


def _guarded_echo_app(*, allowed=_LOOP, loopback=True):
    from aiohttp import web

    from xlii.cmds.serve_web import origin_guard

    async def handle(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.close()
        return ws

    async def factory():
        app = web.Application()
        app.router.add_get("/ws", handle)
        app.middlewares.insert(0, origin_guard(port=8042, allowed_hosts=allowed, loopback_bind=loopback))
        return app

    return factory


def test_a_websocket_from_a_foreign_origin_gets_403_and_a_loopback_origin_passes():
    """source: spec proposals/security-audit-2026-11.md S5"""
    pytest.importorskip("aiohttp")
    factory = _guarded_echo_app()
    assert _ws_status(factory, "https://evil.example") == 403
    assert _ws_status(factory, "http://127.0.0.1:9999") == 403          # another port on this box
    assert _ws_status(factory, "null") == 403                           # sandboxed frame / file page
    assert _ws_status(factory, "http://127.0.0.1:8042") == 101
    assert _ws_status(factory, "http://localhost:8042") == 101
    assert _ws_status(factory, None) == 101                             # no Origin: not a browser, loopback bind


def test_without_an_origin_a_websocket_is_let_in_on_loopback_only():
    """source: spec proposals/security-audit-2026-11.md S5"""
    from xlii.cmds.serve_web import ws_origin_refusal

    tail = frozenset({"100.64.0.7"})
    assert ws_origin_refusal({}, port=8042, allowed_hosts=tail, loopback_bind=False)
    assert ws_origin_refusal({"Origin": "http://100.64.0.7:8042"}, port=8042,
                             allowed_hosts=tail, loopback_bind=False) is None
    assert ws_origin_refusal({"Origin": "http://127.0.0.1:8042"}, port=8042,
                             allowed_hosts=tail, loopback_bind=False)
    assert ws_origin_refusal({}, port=8042, allowed_hosts=_LOOP, loopback_bind=True) is None


def test_the_real_textual_serve_app_refuses_a_foreign_origin(monkeypatch):
    """source: spec proposals/security-audit-2026-11.md S5"""
    pytest.importorskip("textual_serve")
    pytest.importorskip("aiohttp_jinja2")
    from xlii.cmds.serve_web import guarded_server

    monkeypatch.setattr("xlii.tailnet.self_status", lambda: None)
    server = guarded_server("true", host="127.0.0.1", port=8042, title="xlii")

    async def _quiet(_app):
        pass

    server.on_startup = _quiet  # type: ignore[method-assign]
    assert _ws_status(server._make_app, "https://evil.example") == 403


def test_prepare_bind_refuses_every_wildcard_spelling_even_with_expose():
    """source: spec proposals/security-audit-2026-11.md S5"""
    from xlii.bind_posture import prepare_bind

    for host in ("0", "::0", "0:0:0:0:0:0:0:0", "[::]", "0.0.0.0", "::", "0.0", "::ffff:0.0.0.0"):
        _h, err = prepare_bind(host, expose=True, surface="serve")
        assert err and "wildcard" in err, host
    assert prepare_bind("[::1]", expose=False, surface="serve") == ("::1", None)
    assert prepare_bind("100.64.0.7", expose=True, surface="serve") == ("100.64.0.7", None)


# --------------------------------------------------------------------------- #
#  S7 — the tailnet door trusts the control plane, not the peer's own hostname
# --------------------------------------------------------------------------- #


def _whois(hostname, magicdns):
    from xlii.tailnet import _parse_whois

    return _parse_whois({
        "Node": {"StableID": "nEVIL", "Name": f"{magicdns}.", "Hostinfo": {"Hostname": hostname},
                 "Addresses": ["100.64.0.9/32"]},
        "UserProfile": {"LoginName": "someone@github"},
    })


def test_a_peer_named_like_an_allowed_device_by_hostname_alone_does_not_match(caplog):
    """source: spec proposals/security-audit-2026-11.md S7"""
    from xlii.tailnet import names_match

    peer = _whois("deskbox", "evil-1.tailnet.ts.net")
    assert peer.node_name == "deskbox"                                   # still there to show
    assert "deskbox" not in peer.identities()
    with caplog.at_level(logging.WARNING, logger="xlii.tailnet"):
        assert not names_match("deskbox", peer)
        assert not names_match("deskbox", peer)
    warned = [r for r in caplog.records if "evil-1.tailnet.ts.net" in r.getMessage()]
    assert len(warned) == 1                                             # one warning, naming the MagicDNS name


def test_a_peer_whose_magicdns_name_is_allowed_matches():
    """source: spec proposals/security-audit-2026-11.md S7"""
    from xlii.tailnet import names_match

    peer = _whois("whatever-it-says", "deskbox.tailnet.ts.net")
    assert names_match("deskbox", peer)
    assert names_match("deskbox.tailnet.ts.net", peer)
    assert names_match("nEVIL", peer)


def test_the_tailnet_door_refuses_a_hostname_impostor(tmp_path, monkeypatch):
    """source: spec proposals/security-audit-2026-11.md S7"""
    from xlii.face_remote import handle_http_remote_turn
    from xlii.occupancy_store import mutate

    monkeypatch.setenv("XLII_OCCUPANCY_PATH", str(tmp_path / "occ.json"))
    monkeypatch.setattr("xlii.face_remote.load_tailnet_allowlist", lambda path=None: ["deskbox"])
    monkeypatch.setattr("xlii.face_remote.ingest_face_turn", lambda s, t: "ok")
    now = time.time()
    mutate(lambda o: o.open_remote_lab(now=now), now=now)

    def turn():
        return handle_http_remote_turn(
            method="POST", path="/remote-turn", headers={}, body=b'{"text":"hi"}', token="",
            server=SimpleNamespace(), peer=("100.64.0.9", 9), on_tailnet_bind=True,
        )

    monkeypatch.setattr("xlii.tailnet.whois", lambda ip, port: _whois("deskbox", "evil-1.tailnet.ts.net"))
    status, body, _ = turn()
    assert status == 403 and b"allowlisted" in body
    monkeypatch.setattr("xlii.tailnet.whois", lambda ip, port: _whois("evil", "deskbox.tailnet.ts.net"))
    assert turn()[0] == 200
