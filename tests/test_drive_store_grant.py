"""The drive store's grant (proposals/drive-memory.md D0): google_oauth's
``drive_files`` compartment — drive.file, xlii's own folder, no delete, no
sharing — and the account line that names the Google account and its room.

Reuses the fake Google of test_google_workspace (nothing reaches Google)."""

from __future__ import annotations

import pytest

from xlii import google_oauth as go
from tests import test_google_workspace as tw

browser, connected = tw.browser, tw.connected
google = tw.google            # the fake-Google fixture, shared

FID = "1DriveFileIdForTheTestOnly0123456789"
API = "https://www.googleapis.com/drive/v3"
UP = "https://www.googleapis.com/upload/drive/v3"


def test_drive_files_asks_only_for_drive_file_and_says_what_it_allows(google):
    """source: spec proposals/drive-memory.md D0 ("drive.file: Google's scope for only the files this app created or opened")"""
    c = go.compartment("drive-files")
    assert c.name == "drive_files" and c.scopes == (go.DRIVE_FILE,)
    assert go.connect_command("drive_files") == "xlii auth google drive-files"
    (line,) = go.scope_lines("drive_files")
    assert line.startswith("drive.file") and "nothing else in your Drive" in line
    assert go.card_compartment("") == ""          # a compartment with no card claims no card


@pytest.mark.parametrize("method, url", [
    ("GET", f"{API}/files?q=appProperties%20has%20x"),
    ("GET", f"{API}/files/{FID}?alt=media"),
    ("GET", f"{API}/about?fields=user(emailAddress),storageQuota(limit,usage)"),
    ("POST", f"{API}/files?fields=id"),
    ("POST", f"{UP}/files?uploadType=multipart&fields=id"),
    ("PATCH", f"{API}/files/{FID}"),
    ("PATCH", f"{UP}/files/{FID}?uploadType=multipart"),
])
def test_the_wall_lets_the_store_reach_its_own_files(method, url):
    """source: spec proposals/drive-memory.md D0 (the wall's allow list)"""
    assert go.wall("drive_files", method, url) == ""


@pytest.mark.parametrize("method, url", [
    ("DELETE", f"{API}/files/{FID}"),
    ("POST", f"{API}/files/{FID}/permissions"),
    ("GET", f"{API}/files/{FID}/permissions"),
    ("POST", f"{UP}/files?uploadType=resumable"),
    ("PATCH", f"{API}/files/{FID}/revisions/1"),
    ("GET", "https://gmail.googleapis.com/gmail/v1/users/me/threads"),
    ("POST", f"{API}/files/{FID}/copy"),
])
def test_the_wall_refuses_delete_sharing_and_everything_else(google, method, url):
    """source: spec proposals/drive-memory.md D0 ("No DELETE, no permissions, no sharing")"""
    connected(google, "drive_files")
    with pytest.raises(go.GoogleAuthError, match="nothing was sent"):
        go.request("drive_files", method, url)
    assert google.calls == []


def test_the_read_only_drive_grant_still_cannot_write():
    """source: invariant the read-only drive compartment stays read-only when drive_files exists"""
    assert go.wall("drive", "POST", f"{API}/files?fields=id").startswith("refused")
    assert go.wall("drive", "PATCH", f"{API}/files/{FID}").startswith("refused")


@pytest.mark.parametrize("body, ok", [
    ({"name": "notes.md", "parents": ["abc"], "mimeType": "text/markdown",
      "appProperties": {"xlii_ref": "r", "xlii_relpath": "notes.md", "xlii_sha256": "00"}}, True),
    ({"trashed": True}, True),
    ({"parents": "abc"}, False),
    ({"parents": ["abc", 3]}, False),
    ({"appProperties": {"owner": "someone"}}, False),
    ({"permissions": [{"role": "reader"}]}, False),
    ({"writersCanShare": True}, False),
])
def test_a_request_body_carries_only_the_stores_keys(body, ok):
    """source: spec proposals/drive-memory.md D0 (body keys: name, parents, mimeType, appProperties, trashed)"""
    assert (go.body_refusal("drive_files", body) == "") is ok


def test_status_names_the_account_and_its_room(google):
    """source: spec proposals/drive-memory.md D0 gate ("drive-files connected · <account> · 20 TB, <used> used")"""
    from xlii.storage_drive import account_line, human_bytes

    connected(google, "drive_files")
    google.routes[("GET", "/drive/v3/about")] = (200, {
        "user": {"emailAddress": "owner@example.com"},
        "storageQuota": {"limit": str(20 * 1024 ** 4), "usage": str(108 * 1024 ** 2)}})
    assert account_line() == "drive-files: owner@example.com · 20 TB total, 108 MB used"
    assert human_bytes(15 * 1024 ** 3) == "15 GB" and human_bytes(1536) == "1.5 KB"


def test_status_says_when_the_account_cannot_be_read(google):
    """source: invariant the account line never raises; a failure is said on the line"""
    from xlii.storage_drive import account_line

    assert "the account was not read" in account_line()      # not connected
    connected(google, "drive_files")
    google.routes[("GET", "/drive/v3/about")] = (403, {"error": {"message": "insufficient scope"}})
    assert "HTTP 403" in account_line()


def test_the_owner_signs_drive_files_in_from_the_command_line(google, capsys):
    """source: spec proposals/drive-memory.md D0 (`xlii auth google drive-files`)"""
    from xlii.cli import build_parser
    from xlii.cmds.provision.auth import cmd_auth_google

    google.routes[("GET", "/drive/v3/about")] = (200, {
        "user": {"emailAddress": "owner@example.com"}, "storageQuota": {"limit": str(20 * 1024 ** 4), "usage": "0"}})
    urls: list[str] = []
    args = build_parser().parse_args(["auth", "google", "drive-files"])
    assert cmd_auth_google(args, open_url=browser(urls)) == 0
    out = capsys.readouterr().out
    assert "drive.file" in out and "connected" in out and "owner@example.com · 20 TB total" in out
    assert cmd_auth_google(build_parser().parse_args(["auth", "google", "status"])) == 0
    out = capsys.readouterr().out
    assert "Google Drive (xlii's folder): connected (drive.file)" in out and "owner@example.com" in out
