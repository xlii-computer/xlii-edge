"""Pinecone StorageBackend — shared index, per-project namespace (open-home P1d)."""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import uuid
from types import SimpleNamespace
from typing import Any

from xlii.chunker import CHUNKER_ALGORITHM, chunk_bytes
from xlii.embedder import EmbedderError, embedding_block_from_config
from xlii.power import assert_live
from xlii.storage_backend import SearchHit

LEDGER_DB = "pinecone_ledger.db"
JOURNAL_LEDGER_DB = "pinecone_ledger__journal.db"
LOCK_REL = "_lock"
LOCK_SENTINEL = "__xlii_lock__"
INSTALL_META_KEY = "xlii_install"


def ledger_db_for_namespace(namespace: str) -> str:
    """Sidecar ledger path segment — journal namespaces stay off the main ledger."""
    if namespace.endswith("__journal"):
        return JOURNAL_LEDGER_DB
    return LEDGER_DB


def _sanitize_name(name: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]+", "-", (name or "project").strip()).strip("-") or "project"


def memory_block(cfg: Any) -> dict:
    return dict(getattr(cfg, "memory", None) or {})


def pinecone_block(cfg: Any) -> dict:
    return dict(memory_block(cfg).get("pinecone") or {})


def embedding_cfg(cfg: Any) -> dict:
    return dict(memory_block(cfg).get("embedding") or {})


def ensure_install_id(cfg: Any) -> str:
    block = pinecone_block(cfg)
    install = (block.get("install_id") or "").strip()
    if install:
        return install
    install = uuid.uuid4().hex
    mem = memory_block(cfg)
    mem.setdefault("pinecone", {})["install_id"] = install
    cfg.memory = mem
    cfg.save()
    return install


def build_embedder(cfg: Any) -> Any:
    block = embedding_cfg(cfg)
    if not block:
        raise EmbedderError(
            "memory.embedding is required for Pinecone — set base_url, api_key_env, model, dimension"
        )
    return embedding_block_from_config(block)


def delete_namespace(cfg: Any, index: str, namespace: str) -> None:
    assert_live(what="pinecone delete namespace")
    client = PineconeBackend._connect_client(cfg)
    client.Index(index).delete(delete_all=True, namespace=namespace)


def delete_index(cfg: Any, index: str) -> None:
    assert_live(what="pinecone delete index")
    client = PineconeBackend._connect_client(cfg)
    client.delete_index(index)


def list_namespaces(cfg: Any, index: str) -> list[str]:
    assert_live(what="pinecone describe_index_stats")
    client = PineconeBackend._connect_client(cfg)
    stats = client.Index(index).describe_index_stats()
    ns = getattr(stats, "namespaces", None) or {}
    if isinstance(ns, dict):
        return list(ns.keys())
    return []


def _fetch_vectors_batched(idx: Any, vector_ids: list, namespace: str) -> dict:
    """Fetch metadata for all *vector_ids* (Pinecone caps batch size at 100)."""
    assert_live(what="pinecone fetch")
    out: dict = {}
    ids = list(vector_ids)
    for start in range(0, len(ids), 100):
        batch = ids[start : start + 100]
        fetched = idx.fetch(ids=batch, namespace=namespace)
        out.update(getattr(fetched, "vectors", None) or {})
    return out


def install_ids_in_namespace(cfg: Any, index: str, namespace: str) -> set[str]:
    """Distinct ``xlii_install`` values in a namespace (empty tag → ``\"\"``)."""
    assert_live(what="pinecone list/fetch")
    client = PineconeBackend._connect_client(cfg)
    idx = client.Index(index)
    if isinstance(client, FakePineconeClient):
        bucket = client._namespaces.get(namespace, {})
        if not bucket:
            return set()
        out: set[str] = set()
        for item in bucket.values():
            tag = (item.get("metadata") or {}).get(INSTALL_META_KEY)
            out.add(str(tag) if tag else "")
        return out
    out: set[str] = set()
    try:
        for page in idx.list(namespace=namespace):
            vector_ids = (
                page
                if isinstance(page, list)
                else getattr(page, "vectors", None) or []
            )
            if not vector_ids:
                continue
            vectors = _fetch_vectors_batched(idx, list(vector_ids), namespace)
            for rec in vectors.values():
                meta = getattr(rec, "metadata", None) or {}
                tag = meta.get(INSTALL_META_KEY)
                out.add(str(tag) if tag else "")
    except Exception:
        return {"?"}
    return out


def namespaces_for_install(
    cfg: Any, index: str, install_id: str
) -> tuple[list[str], list[str]]:
    """Return (own_install_namespaces, foreign_namespaces) via vector metadata."""
    own: list[str] = []
    foreign: list[str] = []
    for ns in list_namespaces(cfg, index):
        ids = install_ids_in_namespace(cfg, index, ns)
        if not ids:
            continue
        if ids == {install_id}:
            own.append(ns)
        else:
            foreign.append(ns)
    return own, foreign


def allocate_storage_ref(project: Any, cfg: Any, *, index: str) -> str:
    """Namespace = sanitize(name)-{conversation_id[:12]}; collision-safe."""
    ns = f"{_sanitize_name(project.name)}-{(project.conversation_id or '')[:12]}"
    if not ns.endswith((project.conversation_id or "")[:12]):
        ns = f"{_sanitize_name(project.name)}-{(project.conversation_id or uuid.uuid4().hex)[:12]}"
    return f"{index}/{ns}"


class PineconeBackend:
    """Dense vector store: chunk + embed on upload; sidecar ledger for list()."""

    def __init__(
        self,
        project: Any,
        cfg: Any,
        *,
        embedder: Any | None = None,
        client: Any | None = None,
    ) -> None:
        self.project = project
        self.cfg = cfg
        self._embedder = embedder or build_embedder(cfg)
        self._index_name, self._namespace = self._parse_ref(
            (getattr(project, "storage_ref", "") or "").strip()
        )
        self._ledger_path = project.xli_dir / ledger_db_for_namespace(self._namespace)
        self._install_id = ensure_install_id(cfg)
        self._client = client or self._connect()
        self._verify_dimension()
        self.conformance_search_retries: tuple[int, float] | None = None

    @staticmethod
    def _parse_ref(storage_ref: str) -> tuple[str, str]:
        if "/" not in storage_ref:
            raise ValueError(
                f"invalid storage_ref {storage_ref!r} — expected index/namespace"
            )
        index, namespace = storage_ref.split("/", 1)
        if not index or not namespace:
            raise ValueError(f"invalid storage_ref {storage_ref!r}")
        return index, namespace

    @staticmethod
    def _connect_client(cfg: Any) -> Any:
        block = pinecone_block(cfg)
        api_key_env = block.get("api_key_env") or "PINECONE_API_KEY"
        key = os.environ.get(api_key_env, "")
        if not key:
            raise EmbedderError(f"{api_key_env} is not set")
        try:
            from pinecone import Pinecone
        except ImportError as e:
            raise EmbedderError(
                "pinecone package not installed — pip install 'xlii[pinecone]'"
            ) from e
        return Pinecone(api_key=key)

    def _connect(self) -> Any:
        return self._connect_client(self.cfg)

    def _index(self) -> Any:
        return self._client.Index(self._index_name)

    def _ledger_conn(self) -> sqlite3.Connection:
        self.project.xli_dir.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(self._ledger_path)
        con.execute(
            "CREATE TABLE IF NOT EXISTS docs "
            "(relpath TEXT PRIMARY KEY, doc_id TEXT, sha256 TEXT, name TEXT)"
        )
        con.execute(
            "CREATE TABLE IF NOT EXISTS lock "
            "(key TEXT PRIMARY KEY, model TEXT, dimension INTEGER, chunker TEXT)"
        )
        return con

    def _verify_dimension(self) -> None:
        assert_live(what="pinecone describe_index")
        desc = self._index().describe_index_stats()
        # Serverless may not expose dimension in stats — trust embedder when absent.
        dim = getattr(desc, "dimension", None)
        if isinstance(dim, int) and dim != self._embedder.dimension:
            raise EmbedderError(
                f"index dimension {dim} != embedder dimension {self._embedder.dimension}"
            )
        con = self._ledger_conn()
        try:
            row = con.execute("SELECT dimension, model, chunker FROM lock WHERE key=?", (LOCK_REL,)).fetchone()
            if row and row[0] and int(row[0]) != self._embedder.dimension:
                raise EmbedderError("embedding lock mismatch — run `xlii memory reindex`")
            if not row:
                with con:
                    con.execute(
                        "INSERT OR REPLACE INTO lock(key, model, dimension, chunker) VALUES (?,?,?,?)",
                        (LOCK_REL, self._embedder.model, self._embedder.dimension, CHUNKER_ALGORITHM),
                    )
        finally:
            con.close()

    def _doc_id(self, relpath: str) -> str:
        return hashlib.sha256(relpath.encode("utf-8")).hexdigest()[:32]

    def _delete_doc_vectors(self, doc_id: str) -> None:
        assert_live(what="pinecone delete")
        self._index().delete(filter={"doc_id": doc_id}, namespace=self._namespace)

    def _drop_ledger_relpath(self, relpath: str) -> None:
        """Remove a ledger row so sync re-uploads after a failed vector write."""
        con = self._ledger_conn()
        try:
            with con:
                con.execute("DELETE FROM docs WHERE relpath=?", (relpath,))
        finally:
            con.close()

    def upload(self, relpath: str, data: bytes, fields: dict[str, str]) -> str:
        cap = int(getattr(self.cfg, "max_file_bytes", 0) or 0)
        chunks = chunk_bytes(data, max_file_bytes=cap if cap > 0 else None)
        if chunks is None:
            raise ValueError(f"skip upload for {relpath}: binary or oversize")
        doc_id = self._doc_id(relpath)
        self._delete_doc_vectors(doc_id)
        try:
            texts = [c.text for c in chunks]
            vectors = self._embedder.embed(texts)
            payload = []
            for chunk, vec in zip(chunks, vectors, strict=True):
                vid = f"{doc_id}:{chunk.index}"
                payload.append({
                    "id": vid,
                    "values": vec,
                    "metadata": {
                        "doc_id": doc_id,
                        "relpath": relpath,
                        "chunk_index": chunk.index,
                        "text": chunk.text[:2000],
                        INSTALL_META_KEY: self._install_id,
                    },
                })
            if payload:
                assert_live(what="pinecone upsert")
                self._index().upsert(vectors=payload, namespace=self._namespace)
            sha = fields.get("sha256") or hashlib.sha256(data).hexdigest()
            name = fields.get("name") or relpath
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
        except Exception:
            # Vectors were deleted before upsert; drop the ledger row so sync
            # does not treat a matching sha256 as unchanged with zero vectors.
            self._drop_ledger_relpath(relpath)
            raise

    def update(self, doc_id: str, relpath: str, data: bytes, fields: dict[str, str]) -> str:
        return self.upload(relpath, data, fields)

    def delete(self, doc_id: str) -> None:
        self._delete_doc_vectors(doc_id)
        con = self._ledger_conn()
        try:
            with con:
                con.execute("DELETE FROM docs WHERE doc_id=?", (doc_id,))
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
        self,
        query: str,
        *,
        limit: int = 10,
        retrieval_mode: str | None = None,
    ) -> list[SearchHit]:
        _ = retrieval_mode  # advisory — dense-only in v1
        qvec = self._embedder.embed([query])[0]
        assert_live(what="pinecone query")
        resp = self._index().query(
            vector=qvec,
            top_k=limit,
            include_metadata=True,
            namespace=self._namespace,
        )
        hits: list[SearchHit] = []
        for match in getattr(resp, "matches", []) or []:
            meta = getattr(match, "metadata", None) or {}
            hits.append(
                SearchHit(
                    text=str(meta.get("text") or ""),
                    source=str(meta.get("relpath") or ""),
                    score=float(getattr(match, "score", 0.0) or 0.0),
                )
            )
        return hits

    def rebuild_ledger_from_namespace(self) -> None:
        """Rebuild the sidecar ``docs`` table from vector metadata (repair path)."""
        assert_live(what="pinecone list/fetch")
        bucket: dict[str, dict] = {}
        idx = self._index()
        if isinstance(self._client, FakePineconeClient):
            bucket = self._client._namespaces.get(self._namespace, {})
        else:
            try:
                for page in idx.list(namespace=self._namespace):
                    vector_ids = (
                        page
                        if isinstance(page, list)
                        else getattr(page, "vectors", None) or []
                    )
                    if not vector_ids:
                        continue
                    bucket.update(
                        _fetch_vectors_batched(idx, list(vector_ids), self._namespace)
                    )
            except Exception as exc:
                raise EmbedderError(f"namespace scan failed: {exc}") from exc
        by_doc: dict[str, tuple[str, str, str]] = {}
        for item in bucket.values():
            meta = item.get("metadata") if isinstance(item, dict) else getattr(item, "metadata", None)
            meta = meta or {}
            doc_id = str(meta.get("doc_id") or "")
            relpath = str(meta.get("relpath") or "")
            if doc_id and relpath:
                by_doc[doc_id] = (relpath, str(meta.get("sha256") or ""), str(meta.get("name") or relpath))
        con = self._ledger_conn()
        try:
            with con:
                con.execute("DELETE FROM docs")
                for doc_id, (relpath, sha, name) in by_doc.items():
                    con.execute(
                        "INSERT OR REPLACE INTO docs(relpath, doc_id, sha256, name) VALUES (?,?,?,?)",
                        (relpath, doc_id, sha, name),
                    )
        finally:
            con.close()


class FakePineconeClient:
    """In-memory Pinecone double for unit tests (not wire-compatible with the SDK)."""

    def __init__(self, *, dimension: int = 4) -> None:
        self._dimension = dimension
        self._namespaces: dict[str, dict[str, dict]] = {}

    def Index(self, name: str) -> "_FakeIndex":
        return _FakeIndex(self._namespaces, dimension=self._dimension)

    def delete_index(self, name: str) -> None:
        self._namespaces.clear()


class _FakeIndex:
    def __init__(self, namespaces: dict, *, dimension: int) -> None:
        self._namespaces = namespaces
        self._dimension = dimension

    def describe_index_stats(self) -> Any:
        return SimpleNamespace(
            dimension=self._dimension,
            namespaces={k: {"vector_count": len(v)} for k, v in self._namespaces.items()},
        )

    def upsert(self, *, vectors, namespace: str) -> None:
        bucket = self._namespaces.setdefault(namespace, {})
        for item in vectors:
            bucket[item["id"]] = item

    def delete(
        self,
        *,
        delete_all: bool = False,
        filter: dict | None = None,
        namespace: str,
    ) -> None:
        if delete_all:
            self._namespaces.pop(namespace, None)
            return
        doc_id = (filter or {}).get("doc_id")
        bucket = self._namespaces.get(namespace, {})
        for vid in list(bucket):
            meta = bucket[vid].get("metadata") or {}
            if meta.get("doc_id") == doc_id or vid.startswith(f"{doc_id}:"):
                del bucket[vid]

    def query(self, *, vector, top_k: int, include_metadata: bool, namespace: str):
        bucket = self._namespaces.get(namespace, {})
        scored = []
        for vid, item in bucket.items():
            score = sum(a * b for a, b in zip(vector, item["values"], strict=False))
            scored.append(SimpleNamespace(id=vid, score=score, metadata=item.get("metadata")))
        scored.sort(key=lambda m: m.score, reverse=True)
        return SimpleNamespace(matches=scored[:top_k])
