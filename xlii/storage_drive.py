"""The drive store — proposals/drive-memory.md.

Project memory searched on the local index and kept on the owner's Google
Drive, in xlii's own folder. The grant is google_oauth's ``drive_files``
compartment (``drive.file``: only the files xlii itself makes), so the store
can never see or touch anything else in the Drive.

D0: the account line — which Google account the grant is on and how much room
it has, so the owner can tell the 20 TB account from a 15 GB one.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
import threading
import urllib.parse
from pathlib import Path
from typing import Any, Callable, Optional

from xlii import google_oauth as go

COMPARTMENT = "drive_files"
API = "https://www.googleapis.com/drive/v3"
ABOUT_URL = f"{API}/about?fields=user(emailAddress,displayName),storageQuota(limit,usage)"

_UNITS = ("B", "KB", "MB", "GB", "TB", "PB")


def human_bytes(n: Any) -> str:
    """Google's own way of saying storage: 1024-based, named GB/TB (a
    15 GiB account reads "15 GB", a 20 TiB plan "20 TB")."""
    try:
        size = float(n)
    except (TypeError, ValueError):
        return "?"
    unit = 0
    while size >= 1024 and unit < len(_UNITS) - 1:
        size /= 1024
        unit += 1
    text = f"{size:.1f}".rstrip("0").rstrip(".") if unit else str(int(size))
    return f"{text} {_UNITS[unit]}"


def about(*, http: Optional[Callable[..., tuple[int, bytes]]] = None) -> dict:
    """Drive's ``about`` for the signed-in account: user and storage quota."""
    return go.request_json(COMPARTMENT, "GET", ABOUT_URL, "Drive about", http=http)


def account_line(*, http: Optional[Callable[..., tuple[int, bytes]]] = None) -> str:
    """One line: the account the drive store writes to, its size and use.
    Never raises — a failure is said on the line."""
    try:
        doc = about(http=http)
    except go.GoogleAuthError as e:
        return f"drive-files: the account was not read — {e}"
    user = doc.get("user") or {}
    who = str(user.get("emailAddress") or user.get("displayName") or "an unnamed account")
    quota = doc.get("storageQuota") or {}
    used = human_bytes(quota.get("usage") or 0)
    if not quota.get("limit"):
        return f"drive-files: {who} · unlimited storage, {used} used"
    return f"drive-files: {who} · {human_bytes(quota['limit'])} total, {used} used"


# --------------------------------------------------------------------------- #
#  D1 — the store: the local index searches, Drive keeps the copies
# --------------------------------------------------------------------------- #

UPLOAD = "https://www.googleapis.com/upload/drive/v3"
FOLDER_MIME = "application/vnd.google-apps.folder"
LEDGER_DB = "drive_ledger.db"
TOP_FOLDER = "xlii"
PUSH, TRASH = "push", "trash"


def allocate_ref(name: str, conversation_id: str) -> str:
    """A project's folder on Drive, as a path under xlii's own top folder:
    ``xlii/<name>-<id>``. The folder's Drive id is learned on first write and
    kept in the ledger, so ``xlii init`` needs no network."""
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "-", (name or "project").strip()).strip("-") or "project"
    return f"{TOP_FOLDER}/{safe}-{(conversation_id or '')[:12] or '000000000000'}"


def _q(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


class DriveBackend:
    """``StorageBackend``: :class:`~xlii.storage_backend.LocalBackend` answers
    ``list`` and ``search`` (no network: memory answers offline); every write
    is also copied to the project's folder on Drive. A copy that fails never
    fails the write — it waits in ``.xlii/drive_ledger.db`` and the next sync
    sends it (:meth:`flush`). A removed file goes to Drive's trash."""

    def __init__(self, project: Any, cfg: Any = None, *,
                 http: Optional[Callable[..., tuple[int, bytes]]] = None, local: Any = None) -> None:
        from xlii.storage_backend import LocalBackend

        self.project = project
        self.cfg = cfg
        self._http = http
        self.local = local if local is not None else LocalBackend(project, cfg=cfg)
        self.ref = (getattr(project, "storage_ref", "") or "").strip() or allocate_ref(
            getattr(project, "name", ""), getattr(project, "conversation_id", "") or "")
        self._lock = threading.RLock()

    # -- the ledger ---------------------------------------------------------
    def _db(self) -> sqlite3.Connection:
        path = Path(self.project.xli_dir) / LEDGER_DB
        path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(str(path), timeout=30)
        con.execute("CREATE TABLE IF NOT EXISTS files (rel TEXT PRIMARY KEY, drive_id TEXT NOT NULL, "
                    "sha256 TEXT NOT NULL, waiting TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '')")
        con.execute("CREATE TABLE IF NOT EXISTS folders (path TEXT PRIMARY KEY, drive_id TEXT NOT NULL)")
        return con

    def _row(self, rel: str) -> Optional[tuple[str, str, str]]:
        con = self._db()
        try:
            return con.execute("SELECT drive_id, sha256, waiting FROM files WHERE rel = ?", (rel,)).fetchone()
        finally:
            con.close()

    def _put(self, rel: str, drive_id: str, sha: str, waiting: str = "", error: str = "") -> None:
        con = self._db()
        try:
            with con:
                con.execute("INSERT OR REPLACE INTO files(rel, drive_id, sha256, waiting, error) "
                            "VALUES (?, ?, ?, ?, ?)", (rel, drive_id, sha, waiting, error[:300]))
        finally:
            con.close()

    def _drop(self, rel: str) -> None:
        con = self._db()
        try:
            with con:
                con.execute("DELETE FROM files WHERE rel = ?", (rel,))
        finally:
            con.close()

    def waiting(self) -> tuple[int, str]:
        """How many copies wait for Drive, and the newest reason."""
        con = self._db()
        try:
            rows = con.execute("SELECT error FROM files WHERE waiting != '' ORDER BY rowid DESC").fetchall()
        finally:
            con.close()
        return len(rows), (rows[0][0] if rows else "")

    # -- Drive --------------------------------------------------------------
    def _call(self, method: str, url: str, what: str, **kw: Any) -> dict:
        return go.request_json(COMPARTMENT, method, url, what, http=self._http, **kw)

    def _folder(self, path: str) -> str:
        """The Drive id of folder *path* (``xlii/<project>/<dirs>``), found or
        made, one level at a time; ids are kept in the ledger."""
        with self._lock:
            con = self._db()
            try:
                hit = con.execute("SELECT drive_id FROM folders WHERE path = ?", (path,)).fetchone()
            finally:
                con.close()
            if hit:
                return hit[0]
            parent_path, _, name = path.rpartition("/")
            parent = self._folder(parent_path) if parent_path else "root"
            q = (f"name = '{_q(name)}' and '{parent}' in parents and mimeType = '{FOLDER_MIME}' "
                 "and trashed = false")
            found = self._call("GET", f"{API}/files?" + urllib.parse.urlencode(
                {"q": q, "fields": "files(id)", "spaces": "drive"}), "Drive folder lookup").get("files") or []
            if found:
                fid = str(found[0]["id"])
            else:
                fid = str(self._call("POST", f"{API}/files?fields=id", "Drive folder create",
                                     json_body={"name": name, "mimeType": FOLDER_MIME,
                                                "parents": [parent]})["id"])
            con = self._db()
            try:
                with con:
                    con.execute("INSERT OR REPLACE INTO folders(path, drive_id) VALUES (?, ?)", (path, fid))
            finally:
                con.close()
            return fid

    def _send(self, rel: str, data: bytes, sha: str) -> None:
        """Copy one file to Drive: a new file, or new content on the one it
        has. A failure is kept as waiting, never raised."""
        row = self._row(rel)
        drive_id = row[0] if row else ""
        if drive_id and row[1] == sha and not row[2]:
            return                         # Drive already has these bytes (a rebuilt index, a restore)
        try:
            if drive_id:
                try:
                    self._call("PATCH", f"{UPLOAD}/files/{drive_id}?uploadType=multipart&fields=id",
                               "Drive update", upload=({"appProperties": {"xlii_sha256": sha}}, data))
                    self._put(rel, drive_id, sha)
                    return
                except go.GoogleAuthError as e:
                    if "HTTP 404" not in str(e):
                        raise
                    drive_id = ""          # the owner removed it on Drive: send it anew
            folder, _, name = f"{self.ref}/{rel}".rpartition("/")
            meta = {"name": name, "parents": [self._folder(folder)],
                    "appProperties": {"xlii_ref": self.ref, "xlii_relpath": rel, "xlii_sha256": sha}}
            new_id = str(self._call("POST", f"{UPLOAD}/files?uploadType=multipart&fields=id",
                                    "Drive upload", upload=(meta, data))["id"])
            self._put(rel, new_id, sha)
        except go.GoogleAuthError as e:
            self._put(rel, drive_id, sha, waiting=PUSH, error=str(e))

    def _trash(self, rel: str) -> None:
        row = self._row(rel)
        if not row or not row[0]:
            self._drop(rel)
            return
        try:
            self._call("PATCH", f"{API}/files/{row[0]}?fields=id", "Drive trash", json_body={"trashed": True})
            self._drop(rel)
        except go.GoogleAuthError as e:
            if "HTTP 404" in str(e):
                self._drop(rel)
            else:
                self._put(rel, row[0], row[1], waiting=TRASH, error=str(e))

    # -- the protocol -------------------------------------------------------
    @staticmethod
    def _sha(data: bytes, fields: dict) -> str:
        f = fields or {}
        return f.get("sha256") or f.get("xli_sha256") or hashlib.sha256(data).hexdigest()

    def upload(self, relpath: str, data: bytes, fields: dict[str, str]) -> str:
        doc_id = self.local.upload(relpath, data, fields)
        self._send(relpath, data, self._sha(data, fields))
        return doc_id

    def update(self, doc_id: str, relpath: str, data: bytes, fields: dict[str, str]) -> str:
        out = self.local.update(doc_id, relpath, data, fields)
        self._send(relpath, data, self._sha(data, fields))
        return out

    def delete(self, doc_id: str) -> None:
        rel = next((r for r, d in self.local.list().items() if d.get("doc_id") == doc_id), "")
        self.local.delete(doc_id)
        if rel:
            self._trash(rel)

    def list(self) -> dict[str, dict]:
        return self.local.list()

    def search(self, query: str, *, limit: int = 10, retrieval_mode: Optional[str] = None) -> list:
        return self.local.search(query, limit=limit, retrieval_mode=retrieval_mode)

    # -- the retry ----------------------------------------------------------
    def flush(self, read: Optional[Callable[[str], Optional[bytes]]] = None) -> tuple[int, str]:
        """Send what waits: each waiting copy again (its bytes from *read*, the
        project tree by default; a file gone since is trashed instead), each
        waiting trash again. *read* returns None only for a file that is gone;
        a read that fails otherwise leaves its copy waiting. Returns
        :meth:`waiting` after."""
        def _tree(rel: str) -> Optional[bytes]:
            try:
                return (Path(self.project.project_root) / rel).read_bytes()
            except FileNotFoundError:
                return None

        read = read or _tree
        con = self._db()
        try:
            rows = con.execute("SELECT rel, waiting FROM files WHERE waiting != ''").fetchall()
        finally:
            con.close()
        for rel, what in rows:
            try:
                data = read(rel) if what == PUSH else None
            except Exception:  # noqa: BLE001 — unreadable now is not gone: it keeps waiting
                continue
            if data is None:
                self._trash(rel)
            else:
                self._send(rel, data, hashlib.sha256(data).hexdigest())
        return self.waiting()
