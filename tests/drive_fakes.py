"""A stand-in for Google Drive's v3 API (proposals/drive-memory.md D1).

``FakeDrive`` is called the way ``google_oauth._http`` is: it mints access
tokens from a refresh token, answers folder lookups (``q=`` with a name and a
parent), folder creates, multipart uploads and updates, trash, ``alt=media``
downloads and ``about``. Every request is kept in ``calls``. ``down`` makes
every Drive call answer 503 (Google having a bad minute). Nothing reaches
Google."""

from __future__ import annotations

import json
import re
import urllib.parse
from types import SimpleNamespace

from xlii import google_oauth as go

FOLDER = "application/vnd.google-apps.folder"


class FakeDrive:
    def __init__(self) -> None:
        self.files: dict[str, dict] = {}
        self.calls: list[SimpleNamespace] = []
        self.down = False
        self.page_size = 1000
        self._n = 0

    # -- helpers ------------------------------------------------------------
    def _id(self) -> str:
        self._n += 1
        return f"fid{self._n:04d}"

    def live(self) -> dict[str, dict]:
        return {i: f for i, f in self.files.items() if not f["trashed"]}

    def path_of(self, fid: str) -> str:
        f = self.files[fid]
        parent = (f["parents"] or ["root"])[0]
        return f["name"] if parent == "root" else f"{self.path_of(parent)}/{f['name']}"

    def by_path(self, path: str) -> dict:
        hits = [f for i, f in self.live().items() if self.path_of(i) == path]
        assert len(hits) == 1, f"{len(hits)} live files at {path}"
        return hits[0]

    @staticmethod
    def _multipart(headers: dict, body: bytes) -> tuple[dict, bytes]:
        boundary = re.search(r"boundary=(\S+)", headers["Content-Type"]).group(1).encode()
        parts = body.split(b"--" + boundary)
        meta = json.loads(parts[1].split(b"\r\n\r\n", 1)[1].rsplit(b"\r\n", 1)[0])
        data = parts[2].split(b"\r\n\r\n", 1)[1].rsplit(b"\r\n", 1)[0]
        return meta, data

    # -- the wire -----------------------------------------------------------
    def __call__(self, method, url, *, data=None, headers=None, timeout=30.0, body=None, max_bytes=0):
        headers = dict(headers or {})
        self.calls.append(SimpleNamespace(method=method, url=url, headers=headers, body=body))
        if url == go.TOKEN_URL:
            return 200, json.dumps({"access_token": "acc-drive", "expires_in": 3600}).encode()
        if self.down:
            return 503, b'{"error": {"message": "backend error"}}'
        u = urllib.parse.urlsplit(url)
        q = urllib.parse.parse_qs(u.query)
        path = u.path
        if method == "GET" and path == "/drive/v3/about":
            return 200, json.dumps({"user": {"emailAddress": "owner@example.com"},
                                    "storageQuota": {"limit": str(20 * 1024 ** 4), "usage": "0"}}).encode()
        if method == "GET" and path == "/drive/v3/files":
            text = q.get("q", [""])[0]
            if "appProperties has" in text:
                m = re.search(r"key='([^']+)' and value='((?:[^'\\]|\\.)*)'", text)
                key, val = m.group(1), m.group(2).replace("\\'", "'")
                hits = [{"id": i, "appProperties": dict(f["appProperties"])} for i, f in self.live().items()
                        if f["appProperties"].get(key) == val]
            else:
                m = re.search(r"name = '((?:[^'\\]|\\.)*)'", text)
                name = m.group(1).replace("\\'", "'") if m else None
                parent = re.search(r"'([^']+)' in parents", text).group(1)
                hits = [{"id": i, "name": f["name"]} for i, f in self.live().items()
                        if (name is None or f["name"] == name) and (f["parents"] or ["root"])[0] == parent
                        and f["mimeType"] == FOLDER]
            start = int(q.get("pageToken", ["0"])[0])
            page = hits[start:start + self.page_size]
            doc: dict = {"files": page}
            if start + self.page_size < len(hits):
                doc["nextPageToken"] = str(start + self.page_size)
            return 200, json.dumps(doc).encode()
        m = re.fullmatch(r"/drive/v3/files/([^/]+)", path)
        if method == "GET" and m:
            f = self.files.get(m.group(1))
            if f is None:
                return 404, b'{"error": {"message": "File not found"}}'
            return 200, f["data"]
        if method == "POST" and path == "/drive/v3/files":
            meta = json.loads(body)
            fid = self._id()
            self.files[fid] = {"name": meta["name"], "parents": meta.get("parents") or ["root"],
                               "mimeType": meta.get("mimeType", ""), "appProperties": {}, "data": b"",
                               "trashed": False}
            return 200, json.dumps({"id": fid}).encode()
        if method == "POST" and path == "/upload/drive/v3/files":
            meta, blob = self._multipart(headers, body)
            fid = self._id()
            self.files[fid] = {"name": meta["name"], "parents": meta.get("parents") or ["root"],
                               "mimeType": "", "appProperties": dict(meta.get("appProperties") or {}),
                               "data": blob, "trashed": False}
            return 200, json.dumps({"id": fid}).encode()
        m = re.fullmatch(r"/upload/drive/v3/files/([^/]+)", path)
        if method == "PATCH" and m:
            f = self.files.get(m.group(1))
            if f is None or f["trashed"]:
                return 404, b'{"error": {"message": "File not found"}}'
            meta, blob = self._multipart(headers, body)
            f["data"] = blob
            f["appProperties"].update(meta.get("appProperties") or {})
            return 200, json.dumps({"id": m.group(1)}).encode()
        m = re.fullmatch(r"/drive/v3/files/([^/]+)", path)
        if method == "PATCH" and m:
            f = self.files.get(m.group(1))
            if f is None:
                return 404, b'{"error": {"message": "File not found"}}'
            f.update({k: v for k, v in json.loads(body).items() if k in ("trashed", "name")})
            return 200, json.dumps({"id": m.group(1)}).encode()
        return 400, json.dumps({"error": {"message": f"the fake has no {method} {path}"}}).encode()
