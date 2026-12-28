"""StorageBackend seam — the project's memory substrate as a swappable protocol.

Two implementations prove the protocol composes (open-substrate plan, Vector D):

  * ``CollectionsBackend`` — the xAI Collections managed-RAG path (server-side
    chunking, embedding, ``retrieval_mode``). This is the **single home** for the
    vendor ``xai`` collections client: the 429/backoff retry, the
    transient-server-error sniffing, the legacy unknown-field fallback, and the
    collection-lifecycle calls (create / delete / list) all live here now.
  * ``LocalBackend`` — a first-class SQLite FTS5 *document* store, promoting the
    ``xlii.storage`` LocalIndex idea from offline floor to a real backend a
    local-only project (or the conformance suite) can upload / update / delete /
    list / search against.

``retrieval_mode`` is **advisory**: CollectionsBackend passes it through;
LocalBackend accepts and ignores it (FTS has one mode). Neither errors on an
unknown mode.

Selection follows today's rule (``collection_id`` present -> collections;
absent -> local); an explicit project-level ``storage`` key overrides.

``ComposedBackend`` (OQ 5 follow-up) wraps a primary backend with a read-only
``LocalIndexFloor``: writes go to primary only; ``search`` tries primary and
on failure serves the LocalIndex floor (the remote→local degrade that used to
live as a try/except at ``t_search_project``). Exactly two *base* backends
remain — CollectionsBackend and LocalBackend; ComposedBackend is composition,
not a third store.

The retry / error-sniff helpers physically remain in ``xlii.sync`` (they are the
patch targets ``tests/test_sync_planner.py`` pins); CollectionsBackend imports
and applies them, so the *responsibility* for retry lives with the backend even
though the *functions* stay put.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Optional, Protocol, runtime_checkable

from loguru import logger

from xlii.client import iter_collection_documents

if TYPE_CHECKING:
    from pathlib import Path

    from xlii.config import GlobalConfig, ProjectConfig


LOCAL_BACKEND_DB = "local_backend.db"


@dataclass
class SearchHit:
    """One retrieval result. ``(text, source, score)`` is the contract minimum,
    shaped to render today's ``t_search_project`` block unchanged: ``source`` is
    the document name / relpath, ``score`` is higher-is-better (or ``None`` when
    the backend supplies no ranking value)."""

    text: str
    source: str
    score: Optional[float] = None


@runtime_checkable
class StorageBackend(Protocol):
    """The five-method memory substrate any backend implements.

    An adapter author implements exactly these and runs the conformance suite —
    never reading xlii internals (open-substrate plan, Vector E)."""

    def upload(self, relpath: str, data: bytes, fields: dict[str, str]) -> str: ...

    def update(self, doc_id: str, relpath: str, data: bytes, fields: dict[str, str]) -> str: ...

    def delete(self, doc_id: str) -> None: ...

    def list(self) -> dict[str, dict]:  # relpath -> {doc_id, sha256, name}
        ...

    def search(
        self, query: str, *, limit: int = 10, retrieval_mode: Optional[str] = None
    ) -> list[SearchHit]: ...


# --------------------------------------------------------------------------- #
#  CollectionsBackend — the xAI managed-RAG path (the vendor client's one home)
# --------------------------------------------------------------------------- #

def _vendor_fields(fields: dict[str, str]) -> Optional[dict[str, str]]:
    """Map protocol-normalized field keys onto the Collections ``xli_*`` schema.

    The conformance suite (Vector E) supplies ``relpath``/``name``/``sha256``;
    the sync algorithm supplies ``xli_relpath``/``xli_sha256`` directly. The
    adapter maps internally (Vector E contract finding b): protocol keys are
    renamed onto the vendor schema, ``name`` is dropped (it rides the document
    ``name=`` parameter), and already-vendor-keyed dicts pass through unchanged.
    """
    from xlii.sync import META_RELPATH, META_SHA256

    if not fields:
        return fields
    out = dict(fields)
    out.pop("name", None)
    for proto, vendor in (("relpath", META_RELPATH), ("sha256", META_SHA256)):
        if proto in out:
            out.setdefault(vendor, out[proto])
            del out[proto]
    return out


class CollectionsBackend:
    """Wraps the ``xai_sdk`` collections client.

    Constructed with one or more collection ids. Mutations (upload / update /
    delete / list) target the **primary** id (the first); search fans across all
    of them, so DeepContext / ``/ref``-attached persona collections join a query
    by riding in the id list — exactly as the old call site did.
    """

    def __init__(self, clients: Any, collection_ids: Any):
        self.clients = clients
        if isinstance(collection_ids, str):
            collection_ids = [collection_ids]
        self.collection_ids: list[str] = list(collection_ids)
        self.collection_id: str = self.collection_ids[0] if self.collection_ids else ""

    # --- document mutations (primary collection) ---------------------------- #
    def upload(self, relpath: str, data: bytes, fields: dict[str, str]) -> str:
        """upload_document with the legacy undeclared-fields fallback + 429/transient
        retry. Returns the new document id."""
        from xlii.power import assert_live
        from xlii.sync import _is_unknown_field_error, _with_rate_limit_retry

        assert_live(what="collections upload")

        fields = _vendor_fields(fields)

        def _do():
            try:
                return self.clients.xai.collections.upload_document(
                    collection_id=self.collection_id, name=relpath, data=data, fields=fields,
                )
            except Exception as e:
                if _is_unknown_field_error(e):
                    logger.warning(
                        f"collection {self.collection_id} predates field_definitions — uploading {relpath} "
                        "without metadata fields. Re-init the project for clean schema-aware sync."
                    )
                    return self.clients.xai.collections.upload_document(
                        collection_id=self.collection_id, name=relpath, data=data, fields=None,
                    )
                raise

        resp = _with_rate_limit_retry(_do)
        return resp.file_metadata.file_id

    def update(self, doc_id: str, relpath: str, data: bytes, fields: dict[str, str]) -> str:
        """update_document with the same fallback + retry. The doc id is stable."""
        from xlii.sync import _is_unknown_field_error, _with_rate_limit_retry

        fields = _vendor_fields(fields)

        def _do():
            try:
                return self.clients.xai.collections.update_document(
                    collection_id=self.collection_id, file_id=doc_id,
                    name=relpath, data=data, fields=fields,
                )
            except Exception as e:
                if _is_unknown_field_error(e):
                    return self.clients.xai.collections.update_document(
                        collection_id=self.collection_id, file_id=doc_id,
                        name=relpath, data=data, fields=None,
                    )
                raise

        _with_rate_limit_retry(_do)
        return doc_id

    def delete(self, doc_id: str) -> None:
        from xlii.sync import _with_rate_limit_retry

        _with_rate_limit_retry(
            self.clients.xai.collections.remove_document,
            collection_id=self.collection_id,
            file_id=doc_id,
        )

    # --- listing (primary collection) --------------------------------------- #
    def list(self) -> dict[str, dict]:
        """Every doc in the primary collection: relpath -> {doc_id, sha256, name}.

        Falls back to keying by document name when our metadata fields are absent
        (docs uploaded by something else)."""
        from xlii.sync import META_RELPATH, META_SHA256

        state: dict[str, dict] = {}
        for doc in iter_collection_documents(self.clients.xai, self.collection_id):
            fm = doc.file_metadata
            meta = dict(doc.fields) if doc.fields else {}
            rel = meta.get(META_RELPATH) or fm.name
            state[rel] = {
                "doc_id": fm.file_id,
                "sha256": meta.get(META_SHA256, ""),
                "name": fm.name,
            }
        return state

    # --- retrieval (all collections) ---------------------------------------- #
    def search(
        self, query: str, *, limit: int = 10, retrieval_mode: Optional[str] = None
    ) -> list[SearchHit]:
        from xlii.power import assert_live

        assert_live(what="collections search")
        resp = self.clients.xai.collections.search(
            query=query,
            collection_ids=self.collection_ids,
            limit=limit,
            retrieval_mode=retrieval_mode,
        )
        chunks = list(getattr(resp, "results", None) or getattr(resp, "chunks", []) or [])
        hits: list[SearchHit] = []
        for ch in chunks:
            name = getattr(getattr(ch, "file_metadata", None), "name", "?")
            text = (
                getattr(ch, "text", None)
                or getattr(getattr(ch, "chunk", None), "text", "")
                or ""
            )
            score = getattr(ch, "score", None)
            hits.append(SearchHit(text=text, source=name, score=score))
        return hits

    # --- collection lifecycle (account-level; the vendor client's only home) - #
    @staticmethod
    def create_collection(clients: Any, name: str, field_definitions: Any) -> Any:
        """Create a collection; returns the raw create-response (callers read
        ``.collection_id``). Kept a passthrough so each caller keeps its own
        error handling."""
        resp = clients.xai.collections.create(name=name, field_definitions=field_definitions)
        collection_id = getattr(resp, "collection_id", None)
        if collection_id:
            team_id = getattr(clients, "team_id", None) or ""
            from xlii.minted import record_collection_safe

            record_collection_safe(collection_id=collection_id, team_id=team_id, name=name)
        return resp

    @staticmethod
    def delete_collection(clients: Any, collection_id: str) -> None:
        """Delete a whole collection (project teardown / gc)."""
        clients.xai.collections.delete(collection_id)

    @staticmethod
    def list_collections(clients: Any) -> dict[str, str]:
        """Every cloud collection as ``{id: name}``, paging until exhausted."""
        out: dict[str, str] = {}
        token = None
        while True:
            resp = clients.xai.collections.list(limit=500, pagination_token=token)
            for c in resp.collections:
                out[c.collection_id] = c.collection_name
            token = resp.pagination_token or None
            if not token or not resp.collections:
                break
        return out


@runtime_checkable
class MemoryAccount(Protocol):
    """Account-level index lifecycle — not document CRUD."""

    def create_index(self, name: str, *, spec: dict[str, Any] | None = None) -> str: ...

    def delete_index(self, index_id: str) -> None: ...

    def list_indexes(self) -> dict[str, str]: ...


class CollectionsAccount:
    """xAI Collections account object — returns handle strings, not SDK objects."""

    def __init__(self, clients: Any) -> None:
        self._clients = clients

    def create_index(self, name: str, *, spec: Any | None = None) -> str:
        meta = CollectionsBackend.create_collection(self._clients, name, spec)
        cid = getattr(meta, "collection_id", None) or ""
        if not cid:
            raise ValueError(f"create_collection returned no collection_id for {name!r}")
        return cid

    def delete_index(self, index_id: str) -> None:
        CollectionsBackend.delete_collection(self._clients, index_id)

    def list_indexes(self) -> dict[str, str]:
        return CollectionsBackend.list_collections(self._clients)


# --------------------------------------------------------------------------- #
#  LocalBackend — a first-class SQLite FTS5 document store
# --------------------------------------------------------------------------- #

class LocalBackend:
    """A writable document store over SQLite FTS5 — the local twin of a managed
    collection.

    Distinct from ``xlii.storage.LocalIndex`` (which *rebuilds* a read-only search
    floor from the file tree): this store takes per-document upload / update /
    delete, tracks ``(doc_id, sha256, name)`` metadata, and searches its own
    contents. It lives in its own db file (``local_backend.db``) so it never
    collides with the LocalIndex offline floor.
    """

    def __init__(
        self,
        project: "ProjectConfig",
        *,
        cfg: Optional["GlobalConfig"] = None,
        db_path: Path | None = None,
    ) -> None:
        self.project = project
        self.cfg = cfg
        # A caller (e.g. the journal) can point the store at its own db file so
        # several LocalBackends under one project never collide; default is the
        # project-level store.
        self.path = db_path if db_path is not None else project.xli_dir / LOCAL_BACKEND_DB

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(self.path)
        # Metadata columns ride the FTS5 table as UNINDEXED so a single table
        # serves both search (rel, content) and CRUD/list (doc_id, sha256, name).
        con.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS docs USING fts5("
            "doc_id UNINDEXED, rel, content, sha256 UNINDEXED, name UNINDEXED)"
        )
        return con

    @staticmethod
    def _sha(data: bytes, fields: dict[str, str]) -> str:
        """Caller-supplied fingerprint under the protocol key (``sha256``) or the
        internal sync key (``xli_sha256``); computed from content when absent —
        ``list()`` always reports a true fingerprint (Vector E contract)."""
        f = fields or {}
        return f.get("sha256") or f.get("xli_sha256") or hashlib.sha256(data).hexdigest()

    def upload(self, relpath: str, data: bytes, fields: dict[str, str]) -> str:
        """Insert (or replace, for an idempotent re-upload of the same relpath) a
        document. Returns its stable doc id."""
        text = data.decode("utf-8", errors="replace")
        sha = self._sha(data, fields)
        con = self._connect()
        try:
            with con:
                row = con.execute(
                    "SELECT doc_id FROM docs WHERE rel = ?", (relpath,)
                ).fetchone()
                if row is not None:
                    # Same relpath already present — idempotent replace, id preserved.
                    doc_id = row[0]
                    con.execute(
                        "UPDATE docs SET content = ?, sha256 = ?, name = ? WHERE doc_id = ?",
                        (text, sha, relpath, doc_id),
                    )
                    return doc_id
                doc_id = uuid.uuid4().hex
                con.execute(
                    "INSERT INTO docs(doc_id, rel, content, sha256, name) VALUES (?, ?, ?, ?, ?)",
                    (doc_id, relpath, text, sha, relpath),
                )
                return doc_id
        finally:
            con.close()

    def update(self, doc_id: str, relpath: str, data: bytes, fields: dict[str, str]) -> str:
        text = data.decode("utf-8", errors="replace")
        sha = self._sha(data, fields)
        con = self._connect()
        try:
            with con:
                cur = con.execute(
                    "UPDATE docs SET rel = ?, content = ?, sha256 = ?, name = ? WHERE doc_id = ?",
                    (relpath, text, sha, relpath, doc_id),
                )
                if cur.rowcount == 0:
                    # No row matched — the update silently affected nothing but we'd
                    # have told the caller it succeeded (content dropped). CollectionsBackend
                    # surfaces a missing id as an API error; match that so the two backends
                    # don't diverge on the same input.
                    raise KeyError(f"no local doc with doc_id {doc_id!r} to update")
            return doc_id
        finally:
            con.close()

    def delete(self, doc_id: str) -> None:
        con = self._connect()
        try:
            with con:
                con.execute("DELETE FROM docs WHERE doc_id = ?", (doc_id,))
        finally:
            con.close()

    def list(self) -> dict[str, dict]:
        con = self._connect()
        try:
            cur = con.execute("SELECT rel, doc_id, sha256, name FROM docs")
            return {
                rel: {"doc_id": doc_id, "sha256": sha, "name": name}
                for rel, doc_id, sha, name in cur.fetchall()
            }
        finally:
            con.close()

    def search(
        self, query: str, *, limit: int = 10, retrieval_mode: Optional[str] = None
    ) -> list[SearchHit]:
        """BM25-ranked FTS search. ``retrieval_mode`` is accepted and ignored —
        FTS has a single mode. Model-written FTS operators (NEAR/"/*) are reduced
        to bare OR-ed terms so they never become a syntax error."""
        _ = retrieval_mode  # advisory; FTS has one mode
        terms = re.findall(r"[A-Za-z0-9_]+", query)
        if not terms:
            return []
        match = " OR ".join(f'"{t}"' for t in terms)
        con = self._connect()
        try:
            cur = con.execute(
                "SELECT rel, content, bm25(docs) FROM docs WHERE docs MATCH ? "
                "ORDER BY bm25(docs) LIMIT ?",
                (match, limit),
            )
            # bm25() is a cost (lower = better); negate so higher = better.
            return [SearchHit(text=content, source=rel, score=-score)
                    for rel, content, score in cur.fetchall()]
        except sqlite3.OperationalError:
            return []
        finally:
            con.close()


# --------------------------------------------------------------------------- #
#  LocalIndexFloor + ComposedBackend — OQ 4–5 carried follow-up
# --------------------------------------------------------------------------- #

class LocalIndexFloor:
    """Read-only search floor over :class:`~xlii.storage.LocalIndex`.

    Writes raise — the floor is never the write path. Used as the degrade half
    of :class:`ComposedBackend` (and nowhere else).
    """

    def __init__(self, project: "ProjectConfig") -> None:
        self.project = project

    def upload(self, relpath: str, data: bytes, fields: dict[str, str]) -> str:
        raise NotImplementedError("LocalIndexFloor is read-only")

    def update(self, doc_id: str, relpath: str, data: bytes, fields: dict[str, str]) -> str:
        raise NotImplementedError("LocalIndexFloor is read-only")

    def delete(self, doc_id: str) -> None:
        raise NotImplementedError("LocalIndexFloor is read-only")

    def list(self) -> dict[str, dict]:
        raise NotImplementedError("LocalIndexFloor is read-only")

    def search(
        self, query: str, *, limit: int = 10, retrieval_mode: Optional[str] = None
    ) -> list[SearchHit]:
        _ = retrieval_mode
        from xlii.storage import LocalIndex

        idx = LocalIndex(self.project)
        if not idx.exists():
            return []
        return [
            SearchHit(text=snippet, source=rel, score=score)
            for rel, snippet, score in idx.search(query, limit)
        ]


class ComposedBackend:
    """Primary backend + read-only LocalIndex floor (OQ 5).

    Writes/list go to ``primary`` only. ``search`` tries primary; on any
    exception it sets :attr:`degraded_from` and serves the floor. Exactly two
    base backends remain — this is composition, not a third store.
    """

    def __init__(self, primary: StorageBackend, floor: LocalIndexFloor) -> None:
        self.primary = primary
        self.floor = floor
        self.degraded_from: Optional[BaseException] = None

    def upload(self, relpath: str, data: bytes, fields: dict[str, str]) -> str:
        return self.primary.upload(relpath, data, fields)

    def update(self, doc_id: str, relpath: str, data: bytes, fields: dict[str, str]) -> str:
        return self.primary.update(doc_id, relpath, data, fields)

    def delete(self, doc_id: str) -> None:
        self.primary.delete(doc_id)

    def list(self) -> dict[str, dict]:
        return self.primary.list()

    def search(
        self, query: str, *, limit: int = 10, retrieval_mode: Optional[str] = None
    ) -> list[SearchHit]:
        self.degraded_from = None
        try:
            return self.primary.search(
                query, limit=limit, retrieval_mode=retrieval_mode
            )
        except Exception as e:
            self.degraded_from = e
            return self.floor.search(
                query, limit=limit, retrieval_mode=retrieval_mode
            )


# --------------------------------------------------------------------------- #
#  GeminiCorporaBackend / GeminiCorporaAccount — Google Semantic Retriever
# --------------------------------------------------------------------------- #

GEMINI_CORPORA_LEDGER_DB = "gemini_corpora_ledger.db"
_CORPUS_CHUNK_CHARS = 2000
_CORPUS_BATCH_CHUNKS = 100


def _normalize_corpus_name(raw: str) -> str:
    s = (raw or "").strip()
    if s.startswith("corpora/"):
        s = s[len("corpora/"):]
    slug = re.sub(r"[^a-z0-9-]+", "-", s.lower()).strip("-") or "xlii-corpus"
    return f"corpora/{slug[:40].rstrip('-')}"


def _gemini_storage_credentials(
    cfg: Optional["GlobalConfig"],
    *,
    api_key: Optional[str] = None,
    base_url: Optional[str] = None,
) -> tuple[str, str]:
    from xlii.chat_backend import GigError, resolve_gig_key
    from xlii.gemini_native import DEFAULT_BASE, api_base

    mem_gem = dict(((getattr(cfg, "memory", None) or {}).get("gemini")) or {})
    env_name = str(mem_gem.get("api_key_env") or "GEMINI_API_KEY").strip()
    key = api_key or resolve_gig_key("gemini", env_name)
    if not key:
        raise GigError(
            f"storage='gemini': no key — store {env_name} on the keys:// pane (vault) "
            "or export it in the environment"
        )
    raw_base = str(base_url or mem_gem.get("base_url") or DEFAULT_BASE).strip()
    return key, api_base(raw_base)


def _split_corpus_chunks(text: str) -> list[str]:
    if not text:
        return [""]
    return [
        text[i : i + _CORPUS_CHUNK_CHARS]
        for i in range(0, len(text), _CORPUS_CHUNK_CHARS)
    ]


def _meta_dict(custom_metadata: Any) -> dict[str, str]:
    out: dict[str, str] = {}
    if not isinstance(custom_metadata, list):
        return out
    for item in custom_metadata:
        if isinstance(item, dict) and item.get("key"):
            out[str(item["key"])] = str(item.get("stringValue") or "")
    return out


class GeminiCorporaAccount:
    """``MemoryAccount`` over Google's Semantic Retriever ``v1beta/corpora`` REST API."""

    def __init__(
        self,
        cfg: Optional["GlobalConfig"] = None,
        *,
        http_client: Any = None,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
    ) -> None:
        self._cfg = cfg
        self._http_client = http_client
        self._api_key = api_key
        self._base_url = base_url

    def _client_and_creds(self) -> tuple[Any, str, str]:
        from xlii.power import assert_live

        assert_live(what="gemini corpora")
        key, base = _gemini_storage_credentials(
            self._cfg, api_key=self._api_key, base_url=self._base_url
        )
        if self._http_client is None:
            import httpx

            self._http_client = httpx.Client(
                timeout=httpx.Timeout(60.0, connect=15.0),
                follow_redirects=False,
            )
        return self._http_client, key, base

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: Optional[dict[str, Any]] = None,
        allow_404: bool = False,
    ) -> Optional[dict[str, Any]]:
        from xlii.chat_backend import GigError
        from xlii.gemini_native import KEY_HEADER, scrub
        from xlii.power import assert_live

        assert_live(what=f"gemini corpora {method} {path}")
        client, key, base = self._client_and_creds()
        url = f"{base}/{path.lstrip('/')}"
        resp = client.request(
            method,
            url,
            headers={KEY_HEADER: key, "content-type": "application/json"},
            json=json_body,
        )
        if allow_404 and resp.status_code == 404:
            return None
        if resp.status_code not in (200, 201, 204):
            detail = scrub(resp.text[:400], key)
            raise GigError(f"gemini corpora {method} {path} ({resp.status_code}): {detail}")
        if not resp.content:
            return {}
        return resp.json()

    def create_index(self, name: str, *, spec: Any = None) -> str:
        _ = spec
        corpus_name = _normalize_corpus_name(name)
        payload = self._request(
            "POST",
            "corpora",
            json_body={"name": corpus_name, "displayName": name},
        )
        return str((payload or {}).get("name") or corpus_name)

    def delete_index(self, index_id: str) -> None:
        corpus_name = _normalize_corpus_name(index_id)
        self._request("DELETE", f"{corpus_name}?force=true", allow_404=True)

    def list_indexes(self) -> dict[str, str]:
        payload = self._request("GET", "corpora") or {}
        corpora = payload.get("corpora")
        if not isinstance(corpora, list):
            return {}
        return {
            str(c["name"]): str(c.get("displayName") or c["name"])
            for c in corpora
            if isinstance(c, dict) and c.get("name")
        }


class GeminiCorporaBackend:
    """``StorageBackend`` over Google's Semantic Retriever ``v1beta/corpora`` API.

    Free-tier friendly, zero local embedding step (Google chunks/indexes and
    scores via ``corpora/{id}:query``), with a sidecar SQLite ledger at
    ``.xlii/gemini_corpora_ledger.db`` for instant ``list()`` and diff checks.
    """

    def __init__(
        self,
        project: "ProjectConfig",
        cfg: Optional["GlobalConfig"] = None,
        *,
        http_client: Any = None,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
    ) -> None:
        self.project = project
        self._cfg = cfg
        raw_ref = (getattr(project, "storage_ref", "") or "").strip()
        if not raw_ref:
            raw_ref = allocate_storage_ref(project, "gemini")
        self.corpus_name = _normalize_corpus_name(raw_ref)
        self._account = GeminiCorporaAccount(
            cfg, http_client=http_client, api_key=api_key, base_url=base_url
        )
        self._corpus_ready = False

    def _ledger_path(self) -> Path:
        self.project.xli_dir.mkdir(parents=True, exist_ok=True)
        return self.project.xli_dir / GEMINI_CORPORA_LEDGER_DB

    def _ledger_conn(self) -> sqlite3.Connection:
        con = sqlite3.connect(str(self._ledger_path()))
        con.execute(
            "CREATE TABLE IF NOT EXISTS docs ("
            "relpath TEXT PRIMARY KEY, "
            "doc_id TEXT NOT NULL, "
            "sha256 TEXT NOT NULL, "
            "name TEXT NOT NULL)"
        )
        return con

    @staticmethod
    def _doc_id_for(relpath: str) -> str:
        return "gdoc-" + hashlib.sha256(relpath.encode("utf-8")).hexdigest()[:24]

    def _ensure_corpus(self) -> None:
        if self._corpus_ready:
            return
        found = self._account._request("GET", self.corpus_name, allow_404=True)
        if found is None:
            self._account._request(
                "POST",
                "corpora",
                json_body={
                    "name": self.corpus_name,
                    "displayName": self.project.name or self.corpus_name,
                },
            )
        self._corpus_ready = True

    def upload(self, relpath: str, data: bytes, fields: dict[str, str]) -> str:
        doc_id = self._doc_id_for(relpath)
        sha = (fields or {}).get("sha256") or hashlib.sha256(data).hexdigest()
        name = (fields or {}).get("name") or relpath
        meta = [
            {"key": "relpath", "stringValue": relpath},
            {"key": "doc_id", "stringValue": doc_id},
            {"key": "sha256", "stringValue": sha},
            {"key": "name", "stringValue": name},
        ]
        self._ensure_corpus()
        doc_res = f"{self.corpus_name}/documents/{doc_id}"
        self._account._request("DELETE", f"{doc_res}?force=true", allow_404=True)
        self._account._request(
            "POST",
            f"{self.corpus_name}/documents",
            json_body={
                "name": doc_res,
                "displayName": name[:512],
                "customMetadata": meta,
            },
        )
        text = data.decode("utf-8", errors="replace")
        chunks = _split_corpus_chunks(text)
        for start in range(0, len(chunks), _CORPUS_BATCH_CHUNKS):
            batch = chunks[start : start + _CORPUS_BATCH_CHUNKS]
            self._account._request(
                "POST",
                f"{doc_res}/chunks:batchCreate",
                json_body={
                    "requests": [
                        {
                            "parent": doc_res,
                            "chunk": {
                                "data": {"stringValue": ch},
                                "customMetadata": meta,
                            },
                        }
                        for ch in batch
                    ]
                },
            )
        con = self._ledger_conn()
        try:
            with con:
                con.execute(
                    "INSERT OR REPLACE INTO docs(relpath, doc_id, sha256, name) VALUES (?,?,?,?)",
                    (relpath, doc_id, sha, name),
                )
        finally:
            con.close()
        return doc_id

    def update(self, doc_id: str, relpath: str, data: bytes, fields: dict[str, str]) -> str:
        expected = self._doc_id_for(relpath)
        if doc_id and doc_id != expected:
            self.delete(doc_id)
        return self.upload(relpath, data, fields)

    def delete(self, doc_id: str) -> None:
        doc_res = (
            doc_id
            if doc_id.startswith("corpora/")
            else f"{self.corpus_name}/documents/{doc_id}"
        )
        self._account._request("DELETE", f"{doc_res}?force=true", allow_404=True)
        short_id = doc_id.rsplit("/", 1)[-1]
        con = self._ledger_conn()
        try:
            with con:
                con.execute("DELETE FROM docs WHERE doc_id = ?", (short_id,))
        finally:
            con.close()

    def list(self) -> dict[str, dict]:
        con = self._ledger_conn()
        try:
            rows = con.execute("SELECT relpath, doc_id, sha256, name FROM docs").fetchall()
        finally:
            con.close()
        return {
            rel: {"doc_id": did, "sha256": sha, "name": name}
            for rel, did, sha, name in rows
        }

    def search(
        self, query: str, *, limit: int = 10, retrieval_mode: Optional[str] = None
    ) -> list[SearchHit]:
        _ = retrieval_mode  # advisory
        if not query or not query.strip():
            return []
        payload = self._account._request(
            "POST",
            f"{self.corpus_name}:query",
            json_body={"query": query, "resultsCount": max(1, min(int(limit), 100))},
            allow_404=True,
        )
        if not payload:
            return []
        hits: list[SearchHit] = []
        for item in payload.get("relevantChunks") or []:
            if not isinstance(item, dict):
                continue
            chunk = item.get("chunk") or {}
            text = str(((chunk.get("data") or {}).get("stringValue")) or "")
            meta = _meta_dict(chunk.get("customMetadata"))
            source = meta.get("relpath") or meta.get("name") or ""
            score = float(item.get("chunkRelevanceScore") or 0.0)
            hits.append(SearchHit(text=text, source=source, score=score))
        return hits

    def rebuild_ledger_from_corpus(self) -> None:
        """Rebuild the local SQLite ledger by listing documents in the remote corpus."""
        payload = self._account._request(
            "GET", f"{self.corpus_name}/documents", allow_404=True
        )
        docs = (payload or {}).get("documents") or []
        con = self._ledger_conn()
        try:
            with con:
                con.execute("DELETE FROM docs")
                for doc in docs:
                    if not isinstance(doc, dict):
                        continue
                    meta = _meta_dict(doc.get("customMetadata"))
                    relpath = meta.get("relpath") or str(doc.get("displayName") or "")
                    doc_id = meta.get("doc_id") or str(doc.get("name") or "").rsplit("/", 1)[-1]
                    sha = meta.get("sha256") or ""
                    name = meta.get("name") or str(doc.get("displayName") or relpath)
                    if relpath and doc_id:
                        con.execute(
                            "INSERT OR REPLACE INTO docs(relpath, doc_id, sha256, name) VALUES (?,?,?,?)",
                            (relpath, doc_id, sha, name),
                        )
        finally:
            con.close()


class FakeGeminiCorporaTransport:
    """In-memory ``v1beta/corpora`` wire double for unit and conformance tests."""

    def __init__(self) -> None:
        self.corpora: dict[str, dict[str, Any]] = {}
        self.documents: dict[str, dict[str, dict[str, Any]]] = {}
        self.chunks: dict[str, dict[str, list[dict[str, Any]]]] = {}
        self.requests: list[Any] = []

    def client(self) -> Any:
        from httpx import Client, MockTransport

        return Client(transport=MockTransport(self))

    def __call__(self, request: Any) -> Any:
        import json as _json

        from httpx import Response

        self.requests.append(request)
        method = request.method.upper()
        path = request.url.path
        if path.startswith("/v1beta/"):
            path = path[len("/v1beta/"):]
        path = path.lstrip("/")
        body = _json.loads(request.content.decode("utf-8")) if request.content else {}

        if method == "POST" and path == "corpora":
            cname = _normalize_corpus_name(body.get("name") or body.get("displayName") or "default")
            entry = {"name": cname, "displayName": body.get("displayName") or cname}
            self.corpora[cname] = entry
            self.documents.setdefault(cname, {})
            self.chunks.setdefault(cname, {})
            return Response(200, json=entry)

        if method == "GET" and path == "corpora":
            return Response(200, json={"corpora": list(self.corpora.values())})

        if path.endswith(":query") and method == "POST":
            cname = path[: -len(":query")]
            if cname not in self.corpora:
                return Response(404, json={"error": {"code": 404, "message": "corpus not found"}})
            q_str = str(body.get("query") or "")
            limit = int(body.get("resultsCount") or 10)
            terms = [t.lower() for t in re.findall(r"[^\W_]+", q_str, flags=re.UNICODE)]
            scored: list[tuple[float, dict[str, Any]]] = []
            for _doc_name, ch_list in self.chunks.get(cname, {}).items():
                for ch in ch_list:
                    txt = str(((ch.get("data") or {}).get("stringValue")) or "")
                    low = txt.lower()
                    hits = sum(1 for t in terms if t in low) if terms else 0
                    if hits > 0:
                        score = float(hits) / max(1, len(terms))
                        scored.append((score, ch))
            scored.sort(key=lambda pair: pair[0], reverse=True)
            relevant = [
                {"chunk": ch, "chunkRelevanceScore": sc}
                for sc, ch in scored[:limit]
            ]
            return Response(200, json={"relevantChunks": relevant})

        parts = path.split("/")
        if len(parts) == 2 and parts[0] == "corpora":
            cname = path
            if method == "GET":
                if cname not in self.corpora:
                    return Response(404, json={"error": {"code": 404, "message": "not found"}})
                return Response(200, json=self.corpora[cname])
            if method == "DELETE":
                self.corpora.pop(cname, None)
                self.documents.pop(cname, None)
                self.chunks.pop(cname, None)
                return Response(200, json={})

        if len(parts) == 3 and parts[0] == "corpora" and parts[2] == "documents":
            cname = f"corpora/{parts[1]}"
            if cname not in self.corpora:
                return Response(404, json={"error": {"code": 404, "message": "corpus not found"}})
            if method == "POST":
                dname = str(body.get("name") or f"{cname}/documents/doc-{len(self.documents[cname])}")
                doc_entry = {
                    "name": dname,
                    "displayName": body.get("displayName") or dname,
                    "customMetadata": body.get("customMetadata") or [],
                }
                self.documents[cname][dname] = doc_entry
                self.chunks[cname][dname] = []
                return Response(200, json=doc_entry)
            if method == "GET":
                return Response(200, json={"documents": list(self.documents.get(cname, {}).values())})

        if len(parts) == 4 and parts[0] == "corpora" and parts[2] == "documents":
            cname = f"corpora/{parts[1]}"
            dname = f"{cname}/documents/{parts[3]}"
            if method == "DELETE":
                if cname in self.documents:
                    self.documents[cname].pop(dname, None)
                if cname in self.chunks:
                    self.chunks[cname].pop(dname, None)
                return Response(200, json={})

        if len(parts) == 5 and parts[0] == "corpora" and parts[2] == "documents" and parts[4] == "chunks:batchCreate":
            cname = f"corpora/{parts[1]}"
            dname = f"{cname}/documents/{parts[3]}"
            if cname not in self.documents or dname not in self.documents[cname]:
                return Response(404, json={"error": {"code": 404, "message": "document not found"}})
            created: list[dict[str, Any]] = []
            for req_item in body.get("requests") or []:
                ch = dict((req_item or {}).get("chunk") or {})
                self.chunks[cname][dname].append(ch)
                created.append(ch)
            return Response(200, json={"chunks": created})

        return Response(400, json={"error": {"code": 400, "message": f"unhandled {method} {path}"}})


# --------------------------------------------------------------------------- #
#  Selection — production routing (open-home P1a + google-ecosphere corpora)
# --------------------------------------------------------------------------- #

def project_storage_kind(project: "ProjectConfig") -> str:
    """``collections`` | ``local`` | ``pinecone`` | ``gemini`` | ``drive`` — inferred when unset."""
    storage = (getattr(project, "storage", "") or "").strip().lower()
    if storage in ("local", "collections", "pinecone", "gemini", "drive"):
        return storage
    if getattr(project, "local_only", False):
        return "local"
    if (getattr(project, "collection_id", "") or "").strip():
        return "collections"
    return "local"


def project_needs_xai_management(project: "ProjectConfig") -> bool:
    """True when init/sync must talk to the xAI management plane."""
    return project_storage_kind(project) == "collections"


def throne_attach_pending(project: "ProjectConfig", cfg: Optional["GlobalConfig"]) -> bool:
    """Local desk with ``files_root`` + management key — throne Collection attach."""
    from xlii.desk_files import files_root_of

    return bool(
        project_storage_kind(project) == "local"
        and files_root_of(project)
        and cfg is not None
        and bool(getattr(cfg, "management_api_key", None) or "")
    )


def allocate_storage_ref(project: "ProjectConfig", kind: str) -> str:
    """Unique remote handle seed (Pinecone ``index/namespace`` or Gemini ``corpora/<id>``)."""
    name = re.sub(r"[^a-zA-Z0-9_-]+", "-", (project.name or "project").strip()).strip("-") or "project"
    cid = (getattr(project, "conversation_id", None) or "")[:12] or "000000000000"
    if kind == "pinecone":
        return f"xlii/{name}-{cid}"
    if kind == "gemini":
        return _normalize_corpus_name(f"xlii-{name}-{cid}")
    return ""


def get_backend(clients: Any, project: "ProjectConfig", *, cfg: Optional["GlobalConfig"] = None) -> StorageBackend:
    """Resolve the ``StorageBackend`` for a project."""
    kind = project_storage_kind(project)
    collection_id = (getattr(project, "collection_id", "") or "").strip()
    if kind == "local":
        return LocalBackend(project, cfg=cfg)
    if kind == "collections":
        if not collection_id:
            raise ValueError(
                "Invalid project configuration: storage='collections' requires a non-empty collection_id."
            )
        return CollectionsBackend(clients, [collection_id])
    if kind == "pinecone":
        storage_ref = (getattr(project, "storage_ref", "") or "").strip()
        if not storage_ref:
            raise ValueError(
                "storage='pinecone' requires storage_ref — run `xlii init --storage pinecone`"
            )
        from xlii.config import GlobalConfig
        from xlii.storage_pinecone import PineconeBackend

        return PineconeBackend(project, cfg or GlobalConfig.load())
    if kind == "gemini":
        storage_ref = (getattr(project, "storage_ref", "") or "").strip()
        if not storage_ref:
            raise ValueError(
                "storage='gemini' requires storage_ref — run `xlii init --storage gemini`"
            )
        from xlii.config import GlobalConfig

        return GeminiCorporaBackend(project, cfg or GlobalConfig.load())
    if kind == "drive":
        from xlii.storage_drive import DriveBackend

        return DriveBackend(project, cfg)
    raise ValueError(f"unknown project storage kind: {kind!r}")


def compose_with_local_floor(
    primary: StorageBackend, project: "ProjectConfig"
) -> ComposedBackend:
    """Wrap ``primary`` with the LocalIndex read-only floor for search degrade."""
    return ComposedBackend(primary, LocalIndexFloor(project))
