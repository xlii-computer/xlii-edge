"""The archivebox card reads back what it stored: what was captured for a
snapshot, snapshots narrowed by tag and date, and the stored base URL shown
to the agent so it can open an archived copy (and tell the owner when the
address is wrong).

The HTTP tests talk to a fake ArchiveBox on 127.0.0.1; nothing leaves the box."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest
from cryptography.fernet import Fernet

import xlii.plugin as plugin_mod
from xlii.plugin import Plugin
from xlii.plugin_call import invoke_action, render_schema_output
from xlii.plugin_manifest import parse_manifest
from xlii.tool_handlers.plugins import t_plugin_get

TOKEN = "tok-0123456789abcdef"

SNAPSHOTS = {"total_items": 2, "items": [
    {"id": "aaaa-1", "url": "https://example.com/story", "title": None, "tags": ["news"],
     "created_at": "2026-12-07T19:04:53.575Z", "archive_path": "archive/1796670293.569922",
     "num_archiveresults": 0},
    {"id": "bbbb-2", "url": "https://sample.example/", "title": "sample", "tags": [],
     "created_at": "2026-12-07T19:16:49.528Z", "archive_path": "archive/1796671009.521619",
     "num_archiveresults": 13},
]}
RESULTS = {"total_items": 3, "items": [
    {"extractor": "singlefile", "status": "succeeded", "output": "singlefile.html",
     "pwd": "/data/archive/1796671009.521619", "cmd": ["single-file", "--browser"]},
    {"extractor": "pdf", "status": "succeeded", "output": "output.pdf"},
    {"extractor": "archive_org", "status": "failed", "output": "Failed to find content-location"},
]}


def _card():
    raw = Plugin(id="archivebox").read_raw()
    return raw, parse_manifest(raw)


@pytest.fixture
def fake_archivebox():
    seen: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 — the http.server name
            parsed = urlparse(self.path)
            seen.append({"path": parsed.path, "query": parse_qs(parsed.query),
                         "auth": self.headers.get("Authorization", "")})
            body = RESULTS if parsed.path.endswith("/archiveresults") else SNAPSHOTS
            data = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):  # noqa: N802 — the http.server name
            parsed = urlparse(self.path)
            sent = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            seen.append({"path": parsed.path, "body": sent,
                         "auth": self.headers.get("Authorization", "")})
            if parsed.path.endswith("/check_api_token"):
                body = {"success": sent.get("token") == TOKEN, "user_id": "1"}
            else:
                body = {"success": True, "errors": [], "result": [], "stdout": "archived 1", "stderr": ""}
            data = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):  # quiet
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", seen
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def vault(monkeypatch, tmp_path):
    import xlii.vault as vault_mod

    monkeypatch.setattr(vault_mod, "VAULT_FILE", tmp_path / "vault.enc")
    monkeypatch.setattr(vault_mod, "KEY_FILE", tmp_path / ".vault-key")
    monkeypatch.setenv(vault_mod.ENV_VAR, Fernet.generate_key().decode())
    return vault_mod


def _get_card(name: str = "archivebox"):
    ctx = SimpleNamespace(subscribed_plugins=[name], project=None, cfg=None)
    return t_plugin_get(ctx, {"name": name})


# --- reading back ---------------------------------------------------------- #


def test_results_asks_for_one_snapshots_captures(fake_archivebox):
    """source: owner 2026-12-07 "reading back first. build it\""""
    base, seen = fake_archivebox
    raw, _ = _card()
    res = invoke_action("archivebox", raw, "results", {"snapshot_id": "bbbb-2"},
                        env={"ARCHIVEBOX_BASE": base, "ARCHIVEBOX_API_TOKEN": TOKEN})
    assert res.ok, res.error
    (call,) = seen
    assert call["path"] == "/api/v1/core/archiveresults"
    assert call["query"]["snapshot_id"] == ["bbbb-2"]
    assert call["auth"] == f"Bearer {TOKEN}"
    assert "status" not in call["query"] and "extractor" not in call["query"]


def test_results_shows_each_capture_with_its_file_and_its_failure(fake_archivebox):
    """source: owner 2026-12-07 "reading back first. build it\""""
    base, _ = fake_archivebox
    raw, _ = _card()
    res = invoke_action("archivebox", raw, "results", {"snapshot_id": "bbbb-2"},
                        env={"ARCHIVEBOX_BASE": base, "ARCHIVEBOX_API_TOKEN": TOKEN})
    assert "singlefile: succeeded — singlefile.html" in res.user_text
    assert "pdf: succeeded — output.pdf" in res.user_text
    assert "archive_org: failed — Failed to find content-location" in res.user_text
    assert TOKEN not in res.user_text and TOKEN not in res.model_text


def test_results_narrows_by_status_and_extractor(fake_archivebox):
    """source: spec ArchiveBox 0.8.5 /api/v1/openapi.json (GET /core/archiveresults: snapshot_id, status, extractor)"""
    base, seen = fake_archivebox
    raw, _ = _card()
    invoke_action("archivebox", raw, "results",
                  {"snapshot_id": "bbbb-2", "status": "failed", "extractor": "pdf"},
                  env={"ARCHIVEBOX_BASE": base, "ARCHIVEBOX_API_TOKEN": TOKEN})
    assert seen[0]["query"]["status"] == ["failed"]
    assert seen[0]["query"]["extractor"] == ["pdf"]


def test_snapshots_narrow_by_tag_and_date(fake_archivebox):
    """source: live 2026-12-07 the local server lists oldest first; tag= and created_at__gte= narrowed 14 snapshots to 1 and 2"""
    base, seen = fake_archivebox
    raw, _ = _card()
    invoke_action("archivebox", raw, "list_snapshots",
                  {"tag": "news", "created_at__gte": "2026-12-01"},
                  env={"ARCHIVEBOX_BASE": base, "ARCHIVEBOX_API_TOKEN": TOKEN})
    query = seen[0]["query"]
    assert query["tag"] == ["news"] and query["created_at__gte"] == ["2026-12-01"]
    assert "created_at__lt" not in query and "url" not in query


def test_a_snapshot_line_carries_what_reading_back_needs():
    """source: invariant a listed snapshot shows where its archived copy is and whether anything was captured"""
    _, manifest = _card()
    out = render_schema_output(manifest.get_action("list_snapshots"), json.dumps(SNAPSHOTS))
    assert "archive/1796671009.521619" in out
    assert "13 captured" in out and "0 captured" in out
    assert "id=bbbb-2" in out


def test_an_untitled_snapshot_is_named_by_its_url():
    """source: live 2026-12-07 an index-only snapshot has no title and its line began with a blank"""
    _, manifest = _card()
    for action in ("list_snapshots", "search"):
        out = render_schema_output(manifest.get_action(action), json.dumps(SNAPSHOTS))
        assert "  · https://example.com/story" in out
        assert "  · \n" not in out


def test_the_card_says_how_to_open_and_read_an_archived_copy():
    """source: owner 2026-12-07 "reading back first. build it\""""
    raw, _ = _card()
    assert "<ARCHIVEBOX_BASE>/<archive_path>/index.html" in raw
    assert "htmltotext.txt" in raw
    assert "`browser` `open`" in raw and "`browser` `dump`" in raw


# --- what cost the owner an afternoon -------------------------------------- #


def test_the_form_names_plain_http_for_a_local_install():
    """source: live 2026-12-07 the form's example read https://archive.example:8000; https was stored against an http server and every call timed out"""
    _, manifest = _card()
    label = manifest.get_action("set").params["ARCHIVEBOX_BASE"].description
    assert "http://127.0.0.1:8000" in label
    assert "https://" not in label


def test_the_card_names_the_token_with_no_expiry():
    """source: live 2026-12-07 ArchiveBox 0.8.5rc51 answered 503 'NoneType' object has no attribute 'isoformat' for both tokens with no expiry"""
    raw, _ = _card()
    assert "isoformat" in raw
    assert "expiry" in raw


# --- a stored address the agent may read ----------------------------------- #


def test_plugin_get_shows_the_stored_base_and_never_the_token(vault):
    """source: live 2026-12-07 Mojo turn 0241: "Tell me the base URL you entered, exactly as typed" (it was stored, https, and she could not see it)"""
    v = vault.Vault.unlock()
    v.set("archivebox", "ARCHIVEBOX_BASE", "https://127.0.0.1:8000")
    v.set("archivebox", "ARCHIVEBOX_API_TOKEN", TOKEN)
    v.save()
    got = _get_card()
    assert not got.is_error
    assert "ARCHIVEBOX_BASE = https://127.0.0.1:8000" in got.content
    assert TOKEN not in got.content
    assert "ARCHIVEBOX_API_TOKEN =" not in got.content


def test_plugin_get_says_when_the_base_is_not_set(vault):
    """source: invariant a visible setting with nothing stored reads as not set, never as blank"""
    got = _get_card()
    assert "ARCHIVEBOX_BASE = (not set)" in got.content


def test_a_card_with_no_visible_setting_gets_no_settings_lines(vault):
    """source: invariant only a value its card marks visible is shown to the agent"""
    v = vault.Vault.unlock()
    v.set("cloudflare", "CLOUDFLARE_ACCOUNT_ID", "acct-123")
    v.save()
    got = _get_card("cloudflare")
    assert not got.is_error
    assert "settings on this box" not in got.content
    assert "acct-123" not in got.content


_VISIBLE_CARD = """---
id: demo
name: Demo
description: demo
effect: read-only
trust: subscription
auth_type: token
auth_env_vars: [DEMO_BASE, DEMO_KEY]
actions:
  - id: set
    description: store
    params:
      DEMO_BASE: {store: true, visible: true, required: true}
      DEMO_KEY: {store: true, secret: true, visible: true, required: true}
      DEMO_OTHER: {store: "other.OTHER_BASE", visible: true}
      DEMO_LOOSE: {visible: true}
---
"""


def test_visible_holds_only_on_a_stored_plain_value_in_the_cards_own_slot():
    """source: invariant a secret is never shown to the agent, whatever its card says"""
    params = parse_manifest(_VISIBLE_CARD).get_action("set").params
    assert params["DEMO_BASE"].visible is True
    assert params["DEMO_KEY"].visible is False
    assert params["DEMO_OTHER"].visible is False
    assert params["DEMO_LOOSE"].visible is False


def test_the_lint_names_a_visible_secret():
    """source: invariant a secret is never shown to the agent, whatever its card says"""
    import yaml

    meta = yaml.safe_load(_VISIBLE_CARD.split("---")[1])
    problems = plugin_mod._lint_visible(meta)
    assert any("DEMO_KEY" in p and "secret is never visible" in p for p in problems)
    assert any("DEMO_OTHER" in p and "own slot" in p for p in problems)
    assert any("DEMO_LOOSE" in p and "stored value" in p for p in problems)
    assert not any("DEMO_BASE" in p for p in problems)


# --- archive in full, pick the captures, check the token -------------------- #


def test_rearchive_runs_the_captures_for_a_url_already_archived(fake_archivebox):
    """source: live 2026-12-07 ArchiveBox 0.8.5rc51: /cli/update answered 503 after its work; /cli/add with update=true archived an index-only snapshot"""
    base, seen = fake_archivebox
    raw, _ = _card()
    res = invoke_action("archivebox", raw, "rearchive", {"urls": ["https://example.org"]},
                        env={"ARCHIVEBOX_BASE": base, "ARCHIVEBOX_API_TOKEN": TOKEN})
    assert res.ok, res.error
    (call,) = seen
    assert call["path"] == "/api/v1/cli/add"
    assert call["body"]["urls"] == ["https://example.org"]
    assert call["body"]["update"] == "true" and call["body"]["index_only"] == "false"
    assert call["body"]["overwrite"] == "false"
    assert call["auth"] == f"Bearer {TOKEN}"
    assert "success=true" in res.user_text


def test_rearchive_never_takes_index_only_or_update_from_the_caller(fake_archivebox):
    """source: invariant rearchive always runs captures: its update and index_only are the card's, not the caller's"""
    base, seen = fake_archivebox
    raw, _ = _card()
    invoke_action("archivebox", raw, "rearchive",
                  {"urls": ["https://example.org"], "index_only": "true", "update": "false"},
                  env={"ARCHIVEBOX_BASE": base, "ARCHIVEBOX_API_TOKEN": TOKEN})
    assert seen[0]["body"]["index_only"] == "false" and seen[0]["body"]["update"] == "true"


def test_add_and_rearchive_pass_the_captures_wanted(fake_archivebox):
    """source: spec ArchiveBox 0.8.5 /api/v1/openapi.json (AddCommandSchema.extractors: a comma list)"""
    base, seen = fake_archivebox
    raw, _ = _card()
    env = {"ARCHIVEBOX_BASE": base, "ARCHIVEBOX_API_TOKEN": TOKEN}
    invoke_action("archivebox", raw, "add", {"urls": ["https://example.org"], "extractors": "singlefile,pdf"}, env=env)
    invoke_action("archivebox", raw, "rearchive", {"urls": ["https://example.org"], "extractors": "title"}, env=env)
    invoke_action("archivebox", raw, "add", {"urls": ["https://example.org"]}, env=env)
    assert [c["body"]["extractors"] for c in seen] == ["singlefile,pdf", "title", ""]


def test_check_token_asks_the_server_and_shows_no_token(fake_archivebox):
    """source: live 2026-12-07 Mojo turn 0241: three failed rounds before anyone could say whether the key was the problem"""
    base, seen = fake_archivebox
    raw, _ = _card()
    good = invoke_action("archivebox", raw, "check_token", {},
                         env={"ARCHIVEBOX_BASE": base, "ARCHIVEBOX_API_TOKEN": TOKEN})
    bad = invoke_action("archivebox", raw, "check_token", {},
                        env={"ARCHIVEBOX_BASE": base, "ARCHIVEBOX_API_TOKEN": "wrong-token-000000"})
    assert seen[0]["path"] == "/api/v1/auth/check_api_token" and seen[0]["body"] == {"token": TOKEN}
    assert "known to the server: true" in good.user_text
    assert "known to the server: false" in bad.user_text
    for res in (good, bad):
        assert TOKEN not in res.user_text and TOKEN not in res.model_text and TOKEN not in res.body
        assert "wrong-token-000000" not in res.user_text


def test_check_token_sends_no_bearer_header(fake_archivebox):
    """source: live 2026-12-07 a no-expiry token in the Authorization header crashes every 0.8.5rc51 response; the check must still answer"""
    base, seen = fake_archivebox
    raw, _ = _card()
    invoke_action("archivebox", raw, "check_token", {},
                  env={"ARCHIVEBOX_BASE": base, "ARCHIVEBOX_API_TOKEN": TOKEN})
    assert seen[0]["auth"] == ""


def test_the_card_offers_no_delete_and_no_broken_route():
    """source: live 2026-12-07 ArchiveBox 0.8.5rc51: /cli/schedule fails on every call, /cli/update answers 503, /cli/remove deletes with no confirmation"""
    _, manifest = _card()
    urls = " ".join(a.url for a in manifest.actions)
    assert "/cli/remove" not in urls and "/cli/schedule" not in urls and "/cli/update" not in urls
    assert not any(a.method == "DELETE" for a in manifest.actions)
