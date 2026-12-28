"""Google Drive on the node network (proposals/node-network.md N3, 2026-09-29).

Owner: never assume this desk's setup — an install without rclone signs in with
Google's own desktop method (loopback redirect + PKCE), with an OAuth client
the owner pastes into the stock gdrive card. These tests fake Google: a stand-in
browser follows the consent URL back to the local listener, and the token and
Drive endpoints answer from a table. No network, no real keyring."""

from __future__ import annotations

import json
import threading
import urllib.parse
import urllib.request

import pytest
from cryptography.fernet import Fernet

from xlii import gdrive as G
from xlii.addressing import Address
from xlii.addressing.builtins.gdrive import GdriveProvider

FOLDER = G.FOLDER_MIME


@pytest.fixture
def vault(tmp_path, monkeypatch):
    import xlii.vault as V

    monkeypatch.setattr(V, "VAULT_FILE", tmp_path / "vault.enc")
    monkeypatch.setattr(V, "KEY_FILE", tmp_path / ".vault-key")
    monkeypatch.setenv(V.ENV_VAR, Fernet.generate_key().decode())
    monkeypatch.setattr(G, "_marker", lambda: tmp_path / "gdrive.json")   # per-test marker
    G._ACCESS.clear()
    v = V.Vault.unlock(create_if_missing=True)
    v.set("gdrive", G.CLIENT_ID_VAR, "cid.apps.googleusercontent.com")
    v.set("gdrive", G.CLIENT_SECRET_VAR, "shh")
    yield V
    G._ACCESS.clear()


# a tiny fake Drive: root → Notes/ (folder) → plan.txt, a Google Doc, and a pdf
DRIVE = {
    "root": [("f-notes", "Notes", FOLDER, None), ("f-pdf", "scan.pdf", "application/pdf", 12)],
    "f-notes": [("f-plan", "plan.txt", "text/plain", 5),
                ("f-doc", "Story", "application/vnd.google-apps.document", None)],
}
BYTES = {"f-plan": b"hello", "f-pdf": b"%PDF-fake"}


def _fake_http(calls):
    def http(method, url, *, data=None, headers=None, timeout=30.0):
        calls.append((method, url.split("?")[0], dict(data or {}), dict(headers or {})))
        if url.startswith(G.TOKEN_URL):
            if data.get("grant_type") == "authorization_code":
                assert data["code"] == "the-code" and data["code_verifier"]
                return 200, json.dumps({"access_token": "a1", "expires_in": 3600,
                                        "refresh_token": "r1"}).encode()
            if data.get("grant_type") == "refresh_token":
                assert data["refresh_token"] == "r1"
                return 200, json.dumps({"access_token": "a2", "expires_in": 3600}).encode()
        assert headers and headers.get("Authorization", "").startswith("Bearer ")
        path = urllib.parse.urlparse(url).path
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        if path.endswith("/files") and "q" in q:
            parent = q["q"][0].split("'")[1]
            files = [{"id": i, "name": n, "mimeType": m, **({"size": str(s)} if s else {})}
                     for i, n, m, s in DRIVE.get(parent, [])]
            return 200, json.dumps({"files": files}).encode()
        if path.endswith("/export"):
            return 200, b"Once upon a time"
        fid = path.rsplit("/", 1)[-1]
        if q.get("alt") == ["media"] and fid in BYTES:
            return 200, BYTES[fid]
        return 404, b'{"error": {"message": "not found"}}'
    return http


def _browser(code="the-code", state_override=None):
    """A stand-in browser: read redirect_uri + state off the consent URL and
    hit the local listener the way Google's redirect would."""
    def open_url(url):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        assert q["scope"] == [G.SCOPE] and q["code_challenge_method"] == ["S256"]
        assert q["access_type"] == ["offline"] and q["client_id"] == ["cid.apps.googleusercontent.com"]
        state = state_override or q["state"][0]
        back = f"{q['redirect_uri'][0]}/?code={code}&state={state}"
        def hit():
            try:
                urllib.request.urlopen(back, timeout=5).read()
            except OSError:
                pass                       # a refused reply (400) is the listener's answer, not the test's
        threading.Thread(target=hit, daemon=True).start()
    return open_url


def test_connect_runs_googles_loopback_flow_and_stores_the_refresh_token(vault, monkeypatch):
    """source: spec proposals/node-network.md N3 (Google Drive on the node network)"""
    calls: list = []
    monkeypatch.setattr(G, "_http", _fake_http(calls))
    assert not G.is_connected()
    msg = G.connect(open_url=_browser(), timeout=10)
    assert "connected (read-only)" in msg and G.is_connected()
    # G3 (google-ecosphere §5.3): Drive's grant is its own reserved slot, never the card's
    assert vault.Vault.unlock().get("xlii:google:drive")["REFRESH_TOKEN"] == "r1"
    assert G.REFRESH_VAR not in vault.Vault.unlock().get("gdrive")
    marker = json.loads(G._marker().read_text())
    assert marker["connected"] is True and marker["scope"] == G.SCOPE
    assert "r1" not in G._marker().read_text()              # the marker holds no secret
    exch = [c for c in calls if c[2].get("grant_type") == "authorization_code"][0]
    assert exch[2]["redirect_uri"].startswith("http://127.0.0.1:")


def test_a_mismatched_state_is_refused(vault, monkeypatch):
    """source: invariant a mismatched state is refused"""
    monkeypatch.setattr(G, "_http", _fake_http([]))
    # G3 review M1: a reply under another state is answered 400 and the wait goes on — it never signs in
    with pytest.raises(G.GdriveError, match="no answer from Google within 2s"):
        G.connect(open_url=_browser(state_override="forged"), timeout=2)
    assert not G.is_connected()


def test_oauth_error_is_escaped_in_the_loopback_response():
    """source: spec proposals/node-network.md N3 (Google Drive on the node network)"""
    error = '<script>alert("x")</script>'
    response: list[str] = []

    def redirect(uri):
        url = f"{uri}/?" + urllib.parse.urlencode({"error": error, "state": "expected"})
        with urllib.request.urlopen(url, timeout=5) as r:
            response.append(r.read().decode())

    with pytest.raises(G.GdriveError, match="Google refused"):
        G._wait_for_code("expected", 5, redirect)
    assert response and "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;" in response[0]
    assert "<script>" not in response[0]


def test_no_client_says_what_to_do(vault, monkeypatch):
    """source: spec proposals/node-network.md N3 (Google Drive on the node network)"""
    vault.Vault.unlock().unset("gdrive")
    with pytest.raises(G.GdriveError, match="gdrive.set"):
        G.connect(open_url=lambda u: None, timeout=1)


def test_the_provider_lists_reads_exports_and_refuses_writes(vault, monkeypatch):
    """source: invariant the provider lists reads exports and refuses writes"""
    calls: list = []
    monkeypatch.setattr(G, "_http", _fake_http(calls))
    G.connect(open_url=_browser(), timeout=10)
    G._ACCESS.clear()                                          # force a refresh-token round trip
    p = GdriveProvider()
    root = p.list(Address.parse("gdrive://"))
    assert [(n.name, n.kind, n.address) for n in root] == [
        ("Notes", "container", "gdrive://Notes"), ("scan.pdf", "leaf", "gdrive://scan.pdf")]
    assert [n.address for n in p.list(Address.parse("gdrive://Notes"))] == [
        "gdrive://Notes/plan.txt", "gdrive://Notes/Story"]
    assert p.read(Address.parse("gdrive://Notes/plan.txt")) == b"hello"
    assert p.read(Address.parse("gdrive://Notes/Story")) == b"Once upon a time"   # a Doc exports
    assert any(c[2].get("grant_type") == "refresh_token" for c in calls)
    assert p.exists(Address.parse("gdrive://Notes/plan.txt"))
    assert not p.exists(Address.parse("gdrive://Notes/missing.txt"))
    with pytest.raises(PermissionError):
        p.write(Address.parse("gdrive://Notes/x.txt"), b"no")
    with pytest.raises(G.GdriveError):
        G.resolve_path("Notes/../scan.pdf")


def test_drive_names_with_query_and_fragment_chars_round_trip(vault, monkeypatch):
    """source: spec proposals/node-network.md N3 (Google Drive on the node network)"""
    monkeypatch.setitem(DRIVE, "f-notes", [("f-special", "plans?#.txt", "text/plain", 5)])
    monkeypatch.setitem(BYTES, "f-special", b"found")
    monkeypatch.setattr(G, "_http", _fake_http([]))
    G.connect(open_url=_browser(), timeout=10)
    p = GdriveProvider()
    row = p.list(Address.parse("gdrive://Notes"))[0]
    assert row.address == "gdrive://Notes/plans%3F%23.txt"
    assert p.read(Address.parse(row.address)) == b"found"


def test_drive_names_with_slashes_round_trip(vault, monkeypatch):
    """source: spec proposals/node-network.md N3 (Google Drive on the node network)"""
    monkeypatch.setitem(DRIVE, "f-notes", [("f-slash", "plans/2026.txt", "text/plain", 5)])
    monkeypatch.setitem(BYTES, "f-slash", b"found")
    monkeypatch.setattr(G, "_http", _fake_http([]))
    G.connect(open_url=_browser(), timeout=10)
    p = GdriveProvider()
    row = p.list(Address.parse("gdrive://Notes"))[0]
    assert row.address == "gdrive://Notes/plans%2F2026.txt"
    assert p.read(Address.parse(row.address)) == b"found"


def test_disconnect_forgets_it_and_the_provider_says_so(vault, monkeypatch):
    """source: spec proposals/node-network.md N3 (Google Drive on the node network)"""
    monkeypatch.setattr(G, "_http", _fake_http([]))
    G.connect(open_url=_browser(), timeout=10)
    assert "disconnected" in G.disconnect()
    assert not G.is_connected() and G.REFRESH_VAR not in vault.Vault.unlock().get("gdrive")
    r = GdriveProvider().resolve(Address.parse("gdrive://"))
    assert not r.ok and "/remote gdrive connect" in r.reason


def test_remote_root_shows_a_cloud_group_only_when_connected(vault, monkeypatch):
    """source: invariant remote root shows a cloud group only when connected"""
    from types import SimpleNamespace

    from xlii.addressing.builtins import remote as R
    from xlii.panes.explorer import ExplorerPane

    fake = SimpleNamespace(names=lambda: ["laptop"], spec=lambda n: {"protocol": "sftp", "host": "h"})
    monkeypatch.setattr(R.RemoteFsProvider, "_manager", staticmethod(lambda: fake))
    monkeypatch.setattr("xlii.addressing.builtins._network.fabric_node_remotes", lambda: {})
    assert [n.name for n in R.RemoteFsProvider("remote").list(Address.parse("remote://"))] == ["laptop"]
    monkeypatch.setattr(G, "_http", _fake_http([]))
    G.connect(open_url=_browser(), timeout=10)
    rows = ExplorerPane("remote://").render().rows
    assert [(r.kind, r.text.split("   · ")[0]) for r in rows] == [
        ("caption", "── cloud"), ("container", "Google Drive/"),
        ("caption", "── remotes"), ("container", "laptop/")]
    assert rows[1].text.endswith("connected · read-only")
    # back from My Drive's root lands on the node network
    assert str(ExplorerPane._parent(Address.parse("gdrive://"))) == "remote://"
    assert str(ExplorerPane._parent(Address.parse("gdrive://Notes"))) == "gdrive://"


def test_listing_remote_never_unlocks_the_vault(monkeypatch):
    """source: invariant listing remote never unlocks the vault
    is_connected reads a plain marker — no vault, so no keyring prompt on
    every remote:// listing (the Doctor-ledger lesson)."""
    import xlii.vault as V

    def boom(*a, **k):
        raise AssertionError("vault touched")

    monkeypatch.setattr(V.Vault, "unlock", classmethod(boom))
    assert G.is_connected() in (True, False)


def test_the_stock_card_carries_the_console_steps():
    """source: spec proposals/node-network.md N3 (Google Drive on the node network)"""
    from xlii.plugin import Plugin
    from xlii.plugin_manifest import parse_manifest

    raw = Plugin(id="gdrive").read_raw()
    m = parse_manifest(raw)
    set_ = m.get_action("set")
    assert set_.params["GDRIVE_CLIENT_SECRET"].secret and set_.params["GDRIVE_CLIENT_ID"].store
    for step in ("Google Drive API", "Desktop app", "Test users", "/remote gdrive connect"):
        assert step in raw
