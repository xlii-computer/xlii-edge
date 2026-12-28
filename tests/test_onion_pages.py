"""Onion pages OP0 (proposals/onion-pages.md): publish a snapshot, serve it
read-only, nothing else."""

from __future__ import annotations

import argparse
import http.client
import os
import shutil
import subprocess
import threading

import pytest

from tests.helpers import make_cfg
from xlii import onion_setup, pages
from xlii.pages_serve import CSP, make_server
from xlii.project_paths import user_home


@pytest.fixture
def site(tmp_path):
    src = tmp_path / "proposal"
    (src / "img").mkdir(parents=True)
    (src / "index.html").write_text("<h1>The plan</h1><img src='img/a.png'>")
    (src / "img" / "a.png").write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(range(256)))
    return src


@pytest.fixture
def server(tmp_path):
    store = tmp_path / "store"
    srv = make_server(0, base=store)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield store, srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def _get(port, path, method="GET"):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    c.putrequest(method, path, skip_accept_encoding=True)       # sent raw: no client-side normalising
    c.endheaders()
    r = c.getresponse()
    body = r.read()
    c.close()
    return r.status, dict(r.getheaders()), body


def test_a_published_folder_is_served_byte_for_byte_and_nothing_else(site, server):
    """source: spec proposals/onion-pages.md (OP0 gate: served byte for byte at its link and nothing else — ../, a symlink out, a listing, a POST all refused)"""
    store, port = server
    pub = pages.publish(site, base=store, allow_identity=True)
    assert pages.is_slug(pub.slug) and pub.version == 1 and pub.files == 2
    status, headers, body = _get(port, f"/{pub.slug}/")
    assert status == 200 and body == (site / "index.html").read_bytes()
    assert headers["Content-Type"].startswith("text/html")
    assert _get(port, f"/{pub.slug}/img/a.png")[2] == (site / "img" / "a.png").read_bytes()
    assert _get(port, f"/{pub.slug}")[0] == 301                                  # to the trailing slash
    for bad in ("/", f"/{pub.slug}/img/", f"/{pub.slug}/../../etc/passwd", f"/{pub.slug}/%2e%2e/%2e%2e/x",
                f"/{pub.slug}/.hidden", "/" + "A" * 22 + "/", f"/{pub.slug}/v9/"):
        assert _get(port, bad)[0] == 404, bad
    (store / pub.slug / "v1" / "out").symlink_to("/etc/hostname")                 # planted after publish
    assert _get(port, f"/{pub.slug}/out")[0] == 404
    for method in ("POST", "PUT", "DELETE"):
        status, headers, _b = _get(port, f"/{pub.slug}/", method)
        assert status == 405 and headers["Allow"] == "GET, HEAD"


def test_every_answer_carries_the_strict_policy(site, server):
    """source: spec proposals/onion-pages.md (OP0 gate: the CSP header is on every answer — a page cannot phone home or be framed)"""
    store, port = server
    pub = pages.publish(site, base=store, allow_identity=True)
    for path, method in ((f"/{pub.slug}/", "GET"), ("/nope", "GET"), (f"/{pub.slug}", "GET"), (f"/{pub.slug}/", "POST")):
        _s, headers, _b = _get(port, path, method)
        assert headers["Content-Security-Policy"] == CSP, path
        assert headers["Referrer-Policy"] == "no-referrer" and headers["X-Frame-Options"] == "DENY"
    assert "connect-src 'self'" in CSP and "frame-ancestors 'none'" in CSP and "object-src 'none'" in CSP


def test_a_page_that_names_you_stops_before_anything_is_copied(site, tmp_path):
    """source: spec proposals/onion-pages.md (OP0 gate: a page holding the home path or a JID stops the publish naming it)"""
    cfg = make_cfg()
    cfg.xmpp = {"accounts": {"me": {"jid": "me@home.example.org"}}}
    (site / "notes.txt").write_text(f"draft kept in {user_home()}/drafts — reply to me@home.example.org")
    store = tmp_path / "store"
    with pytest.raises(pages.PageError) as e:
        pages.publish(site, base=store, cfg=cfg)
    assert "notes.txt: <home>" in str(e.value) and "me@home.example.org" in str(e.value)
    assert not store.exists() or not any(store.iterdir())
    assert pages.publish(site, base=store, cfg=cfg, allow_identity=True).version == 1     # the owner's yes


def test_republishing_keeps_the_link_adds_a_version_and_unpublish_ends_it(site, server):
    """source: spec proposals/onion-pages.md (OP0 gate: republishing keeps the slug and adds a version; unpublish makes the link 404)"""
    store, port = server
    v1 = pages.publish(site, base=store, allow_identity=True)
    (site / "index.html").write_text("<h1>The plan, revised</h1>")
    v2 = pages.publish(site, update=v1.slug, base=store, allow_identity=True)
    assert v2.slug == v1.slug and v2.version == 2 and v2.fingerprint != v1.fingerprint
    assert b"revised" in _get(port, f"/{v1.slug}/")[2]
    assert b"revised" not in _get(port, f"/{v1.slug}/v1/")[2]                     # the old version stays
    man = pages.manifest(v1.slug, 2, store)
    assert pages.fingerprint(man) == man["fingerprint"] == v2.fingerprint
    assert [r["versions"] for r in pages.list_pages(store)] == [[1, 2]]
    assert pages.unpublish(v1.slug, store) and _get(port, f"/{v1.slug}/")[0] == 404
    with pytest.raises(pages.PageError, match="no page"):
        pages.publish(site, update=v1.slug, base=store, allow_identity=True)


def test_a_symlink_in_the_source_refuses_the_publish(site, tmp_path):
    """source: invariant a page holds its own files only — nothing it holds points outside it"""
    (site / "secret").symlink_to(tmp_path)
    with pytest.raises(pages.PageError, match="secret is a symlink"):
        pages.publish(site, base=tmp_path / "store", allow_identity=True)


def test_the_pages_onion_is_a_second_address_never_the_door(tmp_path, monkeypatch):
    """source: spec proposals/onion-pages.md (design 1: a second onion, never the door — a shared link never reveals the face's door)"""
    monkeypatch.setattr(onion_setup, "instance_dir", lambda: tmp_path / "tor")
    text = onion_setup.torrc_text(8780, pages_port=8790)
    assert text.count("HiddenServiceDir") == 2 and "hs/pages" in text and "127.0.0.1:8790" in text
    assert "hs/door" in onion_setup.torrc_text(8780) and "hs/pages" not in onion_setup.torrc_text(8780)
    with pytest.raises(onion_setup.OnionError, match="must differ"):
        onion_setup.torrc_text(8780, pages_port=8780)
    onion_setup.write_torrc(8780, pages_port=8790)
    assert (tmp_path / "tor" / "hs" / "pages").is_dir()


def test_two_clients_see_one_version_and_a_revoked_link_404s(site, server):
    """source: spec proposals/onion-pages.md (OP1 gate: two clients see the same version through different links; a revoked link 404s while the other still works; the fingerprint shown equals the manifest's)"""
    store, port = server
    pub = pages.publish(site, base=store, allow_identity=True)
    org_tok, org2_tok = pages.add_client(pub.slug, "sample-org", store), pages.add_client(pub.slug, "Sample-Org-2", store)
    assert org_tok != org2_tok and pages.is_slug(org_tok) and sorted(pages.clients(pub.slug, store)) == ["sample-org", "sample-org-2"]
    fp = pages.manifest(pub.slug, 1, store)["fingerprint"]
    pages_seen = []
    for token in (org_tok, org2_tok):
        status, headers, body = _get(port, f"/c/{token}/")
        assert status == 200 and headers["X-Page-Version"] == "v1" and headers["X-Page-Fingerprint"] == fp
        assert f"version v1 &#183; fingerprint sha256 {fp}".encode() in body
        pages_seen.append(body.replace(token.encode(), b"<token>"))          # the footer links each one's form
        assert _get(port, f"/c/{token}/img/a.png")[2] == (site / "img" / "a.png").read_bytes()   # no note in a png
        assert _get(port, f"/c/{token}")[0] == 301
    assert pages_seen[0] == pages_seen[1]
    with pytest.raises(pages.PageError, match="already holds"):
        pages.add_client(pub.slug, "sample-org", store)
    assert pages.revoke_client(pub.slug, "sample-org", store)
    assert _get(port, f"/c/{org_tok}/")[0] == 404 and _get(port, f"/c/{org2_tok}/")[0] == 200
    assert not pages.revoke_client(pub.slug, "sample-org", store)


def test_a_deal_is_reached_only_through_its_client_links(site, server):
    """source: invariant a client link holds no slug and a deal's bare link is closed — a revoked client cannot walk back in"""
    store, port = server
    pub = pages.publish(site, base=store, allow_identity=True)
    assert _get(port, f"/{pub.slug}/")[0] == 200                                   # not a deal yet
    token = pages.add_client(pub.slug, "sample-org", store)
    assert pub.slug not in pages.client_link(token)
    for closed in (f"/{pub.slug}/", f"/{pub.slug}/v1/", f"/{pub.slug}/clients.json", f"/c/{token}/../clients.json",
                   f"/c/{token}/v1/../../clients.json", "/c/", "/c/" + "A" * 22 + "/", f"/c/{pub.slug}/"):
        assert _get(port, closed)[0] == 404, closed
    (site / "index.html").write_text("<html><body><h1>v2</h1></body></html>")
    pages.publish(site, update=pub.slug, base=store, allow_identity=True)
    status, headers, body = _get(port, f"/c/{token}/")
    assert headers["X-Page-Version"] == "v2" and body.index(b"version v2") < body.index(b"</body>")
    assert _get(port, f"/c/{token}/v1/")[1]["X-Page-Version"] == "v1"
    pages.revoke_client(pub.slug, "sample-org", store)
    assert pages.is_deal(pub.slug, store) and _get(port, f"/{pub.slug}/")[0] == 404   # stays closed
    assert [r["clients"] for r in pages.list_pages(store)] == [[]]


def _git(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True,
                   env={"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "PATH": os.environ["PATH"]})


def test_hidden_and_git_ignored_files_are_left_out_not_refused(site, tmp_path):
    """source: live owner's `xlii page publish ~/Projects/pfplineup` refused on node_modules/.bin/opencollective-postinstall (a symlink), 2026-11-04"""
    if not shutil.which("git"):
        pytest.skip("no git")
    _git(site, "init", "-q")
    (site / ".gitignore").write_text("node_modules/\n*.log\n")
    (site / "node_modules" / ".bin").mkdir(parents=True)
    (site / "node_modules" / ".bin" / "tool").symlink_to("/usr/bin/env")
    (site / ".env").write_text("TOKEN=not-for-the-page\n")
    (site / "debug.log").write_text("noise\n")
    store = tmp_path / "store"
    pub = pages.publish(site, base=store, allow_identity=True)
    assert [f["path"] for f in pages.manifest(pub.slug, 1, store)["files"]] == ["img/a.png", "index.html"]
    assert {".git/", ".gitignore", ".env", "node_modules/", "debug.log"} <= set(pub.skipped)
    (site / "app.js").symlink_to("/etc/hostname")                                 # one the page would take
    with pytest.raises(pages.PageError, match="app.js is a symlink"):
        pages.publish(site, base=store, allow_identity=True)


def test_preflight_names_what_breaks_on_the_onion_and_leaves_clicks_alone(tmp_path):
    """source: live owner's mugshots.bot index.html, 2026-11-04 — /app.js and /favicon.ico 404 under /<slug>/, Google Fonts and cdnjs blocked by the CSP"""
    src = tmp_path / "site"
    (src / "css").mkdir(parents=True)
    (src / "index.html").write_text(
        '<link rel="canonical" href="https://example.com/"><link rel="preconnect" href="https://fonts.gstatic.com">'
        '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=X"><link rel="icon" href="/favicon.ico">'
        '<script src="/app.js"></script><img src="img/ok.png"><a href="https://x.com/sample_X_acct">x</a>'
        '<a href="/">home</a><style>body{background:url(//cdn.example.net/bg.png)}</style>')
    (src / "css" / "site.css").write_text("@import 'https://fonts.example.org/f.css'; .a{background:url(/img/b.png)}")
    pre = pages.preflight(src, scan_identity=False)
    text = "\n".join(pre.warnings)
    assert "/app.js starts with /" in text and "write app.js (index.html)" in text
    assert "/favicon.ico starts with /" in text
    assert "/ starts with / — a page lives under /<slug>/, so it 404s; write index.html" in text
    assert "/img/b.png starts with /" in text and "write a path relative to the file (css/site.css)" in text
    for host in ("fonts.googleapis.com", "cdn.example.net", "fonts.example.org"):
        assert f"{host} is outside the page" in text, host
    for quiet in ("example.com", "fonts.gstatic.com", "x.com", "img/ok.png"):
        assert quiet not in text, quiet
    assert "no index.html" not in text
    (src / "index.html").rename(src / "home.html")
    assert pages.preflight(src, scan_identity=False).warnings[0].startswith("no index.html at the top")


def test_check_publishes_nothing_and_the_cap_names_the_heaviest_folder(site, tmp_path, monkeypatch, capsys):
    """source: invariant `xlii page publish --check` copies nothing; a page over the cap says which folder weighs it down"""
    from xlii.cmds.page import cmd_page_publish

    store = tmp_path / "store"
    monkeypatch.setattr(pages, "store_dir", lambda: store)
    args = argparse.Namespace(source=str(site), update=None, yes=True, check=True)
    assert cmd_page_publish(args) == 0
    assert "would publish 2 file(s)" in capsys.readouterr().out and not store.exists()
    monkeypatch.setattr(pages, "MAX_BYTES", 100)
    with pytest.raises(pages.PageError, match=r"largest: img/ 0 MB, index.html 0 MB"):
        pages.preflight(site, scan_identity=False)
