"""PineconeBackend unit tests with an in-memory fake (open-home P1d)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from xlii.config import GlobalConfig, ProjectConfig
from xlii.storage_pinecone import (
    JOURNAL_LEDGER_DB,
    LEDGER_DB,
    FakePineconeClient,
    PineconeBackend,
    _FakeIndex,
    allocate_storage_ref,
    ledger_db_for_namespace,
)


class HashEmbedder:
    def __init__(self, dimension: int = 4):
        self._dimension = dimension
        self._model = "fake"

    @property
    def model(self) -> str:
        return self._model

    @property
    def dimension(self) -> int:
        return self._dimension

    def embed(self, texts):
        import hashlib

        out = []
        for t in texts:
            digest = hashlib.sha256(t.encode()).digest()
            out.append([float(digest[i % len(digest)]) / 255.0 for i in range(self._dimension)])
        return out


def _project(tmp_path, *, name="demo", cid="abc123def456"):
    d = tmp_path / ".xlii"
    d.mkdir()
    (d / "project.json").write_text(json.dumps({
        "name": name,
        "root": str(tmp_path.resolve()),
        "collection_id": "",
        "created_at": "2026-01-01",
        "conversation_id": cid,
        "local_only": False,
        "storage": "pinecone",
        "storage_ref": f"xlii/{name}-{cid[:12]}",
    }))
    proj = ProjectConfig.load(tmp_path)
    cfg = GlobalConfig()
    cfg.memory = {
        "pinecone": {"index": "xlii", "api_key_env": "PINECONE_API_KEY", "install_id": "inst-1"},
        "embedding": {
            "base_url": "https://api.openai.com/v1",
            "api_key_env": "OPENAI_API_KEY",
            "model": "text-embedding-3-small",
            "dimension": 4,
        },
    }
    return proj, cfg


def test_allocate_storage_ref_unique_for_web_projects(tmp_path):
    """source: shape"""
    a = SimpleNamespace(name="web", conversation_id="aaaaaaaaaaaa1111")
    b = SimpleNamespace(name="web", conversation_id="bbbbbbbbbbbb2222")
    cfg = GlobalConfig()
    assert allocate_storage_ref(a, cfg, index="xlii") != allocate_storage_ref(b, cfg, index="xlii")


def test_pinecone_backend_upload_list_search(tmp_path, monkeypatch):
    """source: shape"""
    monkeypatch.setenv("PINECONE_API_KEY", "pk-test")
    proj, cfg = _project(tmp_path)
    client = FakePineconeClient(dimension=4)
    backend = PineconeBackend(proj, cfg, embedder=HashEmbedder(4), client=client)
    doc_id = backend.upload("notes.md", b"hello pinecone world", {"sha256": "x", "name": "notes.md"})
    assert doc_id
    listed = backend.list()
    assert "notes.md" in listed
    hits = backend.search("pinecone", limit=3)
    assert hits and any("notes.md" in h.source for h in hits)


def test_pinecone_backend_delete(tmp_path, monkeypatch):
    """source: shape"""
    monkeypatch.setenv("PINECONE_API_KEY", "pk-test")
    proj, cfg = _project(tmp_path)
    client = FakePineconeClient(dimension=4)
    backend = PineconeBackend(proj, cfg, embedder=HashEmbedder(4), client=client)
    doc_id = backend.upload("x.md", b"text", {"sha256": "a"})
    backend.delete(doc_id)
    assert backend.list() == {}
    assert backend.search("text") == []


def test_verify_dimension_ignores_total_vector_count(tmp_path, monkeypatch):
    """source: shape
    Serverless stats may omit dimension; total_vector_count is not dimensionality."""
    monkeypatch.setenv("PINECONE_API_KEY", "pk-test")
    proj, cfg = _project(tmp_path)
    client = FakePineconeClient(dimension=4)

    class _StatsIndex:
        def __init__(self, inner):
            self._inner = inner

        def describe_index_stats(self):
            return SimpleNamespace(dimension=None, total_vector_count=80000)

        def delete(self, **kwargs):
            return self._inner.delete(**kwargs)

        def upsert(self, **kwargs):
            return self._inner.upsert(**kwargs)

        def query(self, **kwargs):
            return self._inner.query(**kwargs)

    orig_index = client.Index

    def _wrap(name):
        inner = orig_index(name)
        return _StatsIndex(inner)

    monkeypatch.setattr(client, "Index", _wrap)
    backend = PineconeBackend(proj, cfg, embedder=HashEmbedder(4), client=client)
    backend.upload("ok.md", b"works", {"sha256": "x"})


def test_failed_upload_clears_ledger_so_sync_reindexes(tmp_path, monkeypatch):
    """source: shape
    Delete-before-upsert must not leave a stale ledger row when upsert fails."""
    monkeypatch.setenv("PINECONE_API_KEY", "pk-test")
    proj, cfg = _project(tmp_path)
    client = FakePineconeClient(dimension=4)
    backend = PineconeBackend(proj, cfg, embedder=HashEmbedder(4), client=client)
    backend.upload("notes.md", b"hello pinecone world", {"sha256": "orig"})
    assert backend.search("pinecone")

    orig_upsert = _FakeIndex.upsert

    def _boom(self, **kwargs):
        raise RuntimeError("API down")

    _FakeIndex.upsert = _boom
    try:
        with pytest.raises(RuntimeError, match="API down"):
            backend.upload("notes.md", b"hello pinecone world", {"sha256": "orig"})
    finally:
        _FakeIndex.upsert = orig_upsert

    assert backend.list() == {}
    assert not backend.search("pinecone")


def test_journal_namespace_uses_separate_ledger(tmp_path, monkeypatch):
    """source: shape"""
    monkeypatch.setenv("PINECONE_API_KEY", "pk-test")
    proj, cfg = _project(tmp_path)
    client = FakePineconeClient(dimension=4)
    main = PineconeBackend(proj, cfg, embedder=HashEmbedder(4), client=client)
    from dataclasses import replace

    journal_proj = replace(proj, storage_ref=f"{proj.storage_ref}__journal")
    journal = PineconeBackend(journal_proj, cfg, embedder=HashEmbedder(4), client=client)
    assert ledger_db_for_namespace(main._namespace) == LEDGER_DB
    assert ledger_db_for_namespace(journal._namespace) == JOURNAL_LEDGER_DB
    journal.upload("entry-1.md", b"journal body", {"sha256": "j"})
    assert main.list() == {}
    assert "entry-1.md" in journal.list()


# In-memory fake lives in storage_pinecone for reuse by conformance wiring tests.
