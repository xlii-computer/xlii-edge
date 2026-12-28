"""Google Drive on the node network — N3 of proposals/node-network.md.

Owner, 2026-09-29: never assume this desk's setup ("the next install may not
have it installed like this computer"). A drive rclone already mounts lists
through ``remote://`` as a mounted drive; an install without rclone signs in
here, with Google's own method for desktop apps:

* The owner creates an OAuth client (type **Desktop app**) in Google Cloud
  Console and pastes its id + secret into the stock ``gdrive`` card
  (``gdrive.set``) — both land in the vault under the ``gdrive`` slot.
* ``/remote gdrive connect`` opens Google's consent page in the browser,
  catches the reply on a one-shot listener at ``127.0.0.1:<random port>``
  (the loopback redirect + PKCE flow Google documents for installed apps), and
  stores the refresh token in the vault. Since G3 (proposals/google-ecosphere.md
  §5.3) the flow is :mod:`xlii.google_oauth`'s, shared by the gmail and gcal
  cards: one client, one grant per card — Drive's token sits in its own
  reserved slot (``xlii:google:drive``; the pre-G3 ``gdrive`` ·
  ``GDRIVE_REFRESH_TOKEN`` is moved there the first time it is read), and
  ``xlii auth google drive`` is the same sign-in as ``/remote gdrive connect``.
* ``gdrive://<path>`` then lists and reads the drive (read-only scope:
  agents read by default, a write scope is a later decision).

Whether Drive is connected is a NON-secret marker file in the config dir, so
listing ``remote://`` never unlocks the vault (a vault read can pop the OS
keyring prompt). All network I/O goes through :func:`_http` so tests fake it.
"""

from __future__ import annotations

import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from xlii import google_oauth as _go

__all__ = [
    "GdriveError",
    "DriveItem",
    "SCOPE",
    "connect",
    "disconnect",
    "is_connected",
    "list_folder",
    "resolve_parts",
    "read_path",
    "read_parts",
    "resolve_path",
    "status",
]

COMPARTMENT = "drive"                             # google_oauth's compartment for this card
SLOT = _go.CLIENT_NS                              # the vault slot holding the owner's OAuth client
CLIENT_ID_VAR = _go.CLIENT_ID_VAR
CLIENT_SECRET_VAR = _go.CLIENT_SECRET_VAR
REFRESH_VAR = _go.LEGACY_DRIVE_VAR                # where the token lived before G3 (moved on first read)
SCOPE = _go.DRIVE_READONLY
AUTH_URL = _go.AUTH_URL
TOKEN_URL = _go.TOKEN_URL
API = "https://www.googleapis.com/drive/v3"
FOLDER_MIME = "application/vnd.google-apps.folder"
# Google's own formats have no bytes — they export. Plain text / CSV keep them
# readable by a seat and viewable in a pane.
EXPORT_AS = {
    "application/vnd.google-apps.document": "text/plain",
    "application/vnd.google-apps.spreadsheet": "text/csv",
    "application/vnd.google-apps.presentation": "text/plain",
    "application/vnd.google-apps.drawing": "image/svg+xml",
}
CONNECT_TIMEOUT_S = _go.CONNECT_TIMEOUT_S

GdriveError = _go.GoogleAuthError                 # one error type for every Google step


@dataclass
class DriveItem:
    id: str
    name: str
    mime: str
    size: Optional[int] = None

    @property
    def is_folder(self) -> bool:
        return self.mime == FOLDER_MIME


# --------------------------------------------------------------------------- #
#  the wire (one seam — tests replace it) and the sign-in, both google_oauth's
# --------------------------------------------------------------------------- #

def _http(method: str, url: str, **kw: Any) -> tuple[int, bytes]:
    return _go._http(method, url, **kw)


def _wire(method: str, url: str, **kw: Any) -> tuple[int, bytes]:
    return _http(method, url, **kw)               # looked up at call time: the seam tests replace


def _marker() -> Path:
    return _go.marker_path(COMPARTMENT)


def is_connected() -> bool:
    """True when a sign-in completed on this install. Reads a plain marker —
    safe to call on every ``remote://`` listing (no vault, no keyring)."""
    return _go.is_connected(COMPARTMENT, marker=_marker())


def consent_url(client_id: str, redirect: str, state: str, challenge: str) -> str:
    return _go.consent_url(client_id, redirect, state, challenge, (SCOPE,))


def _wait_for_code(expect_state: str, timeout: float, on_listen: Callable[[str], None]) -> str:
    return _go.wait_for_code(expect_state, timeout, on_listen, label="Google Drive")


def connect(*, open_url: Optional[Callable[[str], Any]] = None,
            say: Callable[[str], None] = lambda s: None,
            timeout: float = CONNECT_TIMEOUT_S) -> str:
    """Run the sign-in for Drive alone (``drive.readonly``); store its refresh
    token in its own vault slot; mark it connected. Returns a one-line result.
    ``open_url`` defaults to the system browser."""
    return _go.connect(COMPARTMENT, open_url=open_url, say=say, timeout=timeout, http=_wire, marker=_marker())


def disconnect() -> str:
    return _go.disconnect(COMPARTMENT, marker=_marker())


def status() -> str:
    if is_connected():
        return "Google Drive: connected (read-only) — gdrive:// · listed under remote://"
    return ("Google Drive: not connected — add your OAuth client with gdrive.set, then "
            "/remote gdrive connect (or `xlii auth google drive`)")


_ACCESS: dict[str, Any] = _go._ACCESS[COMPARTMENT]     # this compartment's cached access token


def _access_token() -> str:
    return _go.access_token(COMPARTMENT, http=_wire, marker=_marker())


def _get(url: str) -> tuple[int, bytes]:
    return _go.request(COMPARTMENT, "GET", url, http=_wire, marker=_marker())


def _json(status: int, raw: bytes, what: str) -> dict:
    return _go._json(status, raw, what)


# --------------------------------------------------------------------------- #
#  the drive
# --------------------------------------------------------------------------- #

def _q(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


def list_folder(folder_id: str = "root") -> list[DriveItem]:
    items: list[DriveItem] = []
    token = ""
    while True:
        params = {
            "q": f"'{_q(folder_id)}' in parents and trashed = false",
            "fields": "nextPageToken, files(id, name, mimeType, size)",
            "pageSize": "1000", "orderBy": "folder,name_natural",
        }
        if token:
            params["pageToken"] = token
        doc = _json(*_get(f"{API}/files?{urllib.parse.urlencode(params)}"), "list")
        for f in doc.get("files") or []:
            size = f.get("size")
            items.append(DriveItem(id=str(f.get("id") or ""), name=str(f.get("name") or ""),
                                   mime=str(f.get("mimeType") or ""),
                                   size=int(size) if str(size or "").isdigit() else None))
        token = str(doc.get("nextPageToken") or "")
        if not token:
            return items


def resolve_path(path: str) -> DriveItem:
    """Walk ``a/b/c`` from the root by name. Two items with the same name in a
    folder: the first (Drive allows duplicates; the address picks one)."""
    parts = [p for p in (path or "").strip("/").split("/") if p]
    return resolve_parts(parts)


def resolve_parts(parts: list[str]) -> DriveItem:
    """Walk explicit name components, allowing a Drive item's name to contain '/'."""
    if any(p == ".." for p in parts):
        raise GdriveError(f"gdrive path may not contain '..': {'/'.join(parts)!r}")
    cur = DriveItem(id="root", name="", mime=FOLDER_MIME)
    for part in parts:
        if not cur.is_folder:
            raise GdriveError(f"{part!r}: {cur.name!r} is a file, not a folder")
        match = next((i for i in list_folder(cur.id) if i.name == part), None)
        if match is None:
            raise FileNotFoundError(
                f"gdrive://{'/'.join(parts)}: no {part!r} in {cur.name or 'My Drive'}"
            )
        cur = match
    return cur


def read_path(path: str) -> bytes:
    return read_parts([p for p in (path or "").strip("/").split("/") if p])


def read_parts(parts: list[str]) -> bytes:
    """Read an item addressed by explicit name components."""
    path = "/".join(parts)
    item = resolve_parts(parts)
    if item.is_folder:
        raise IsADirectoryError(f"gdrive://{path}: a folder — use ls")
    if item.mime in EXPORT_AS:
        url = f"{API}/files/{urllib.parse.quote(item.id)}/export?" + urllib.parse.urlencode(
            {"mimeType": EXPORT_AS[item.mime]})
    elif item.mime.startswith("application/vnd.google-apps."):
        raise GdriveError(f"gdrive://{path}: a Google {item.mime.rsplit('.', 1)[-1]} has no readable export")
    else:
        url = f"{API}/files/{urllib.parse.quote(item.id)}?alt=media"
    status_code, raw = _get(url)
    if status_code >= 400:
        _json(status_code, raw, "read")
    return raw
