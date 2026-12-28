"""P1e: xlii memory gc/reindex, destroy-all help, journal archive by kind."""

from __future__ import annotations

import argparse
import json
from unittest.mock import MagicMock, patch

from xlii.cmds.memory import cmd_memory_gc, cmd_memory_reindex
from xlii.config import GlobalConfig, ProjectConfig
from xlii.storage_pinecone import (
    INSTALL_META_KEY,
    FakePineconeClient,
    PineconeBackend,
    namespaces_for_install,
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


def _cfg(install_id: str = "inst-own") -> GlobalConfig:
    cfg = GlobalConfig()
    cfg.memory = {
        "pinecone": {"index": "xlii", "api_key_env": "PINECONE_API_KEY", "install_id": install_id},
        "embedding": {
            "base_url": "https://api.openai.com/v1",
            "api_key_env": "OPENAI_API_KEY",
            "model": "text-embedding-3-small",
            "dimension": 4,
        },
    }
    return cfg


def _seed_namespace(client: FakePineconeClient, namespace: str, install_id: str) -> None:
    client.Index("xlii").upsert(
        vectors=[{
            "id": f"{namespace}-0",
            "values": [0.1, 0.2, 0.3, 0.4],
            "metadata": {
                "doc_id": "abc",
                "relpath": "notes.md",
                INSTALL_META_KEY: install_id,
            },
        }],
        namespace=namespace,
    )


def test_namespaces_for_install_splits_own_and_foreign(monkeypatch):
    """source: spec proposals/open-home.md P1e (xlii memory gc and reindex, the journal archive)"""
    monkeypatch.setenv("PINECONE_API_KEY", "pk-test")
    cfg = _cfg("inst-own")
    client = FakePineconeClient(dimension=4)
    monkeypatch.setattr(PineconeBackend, "_connect_client", staticmethod(lambda _cfg: client))
    _seed_namespace(client, "mine-ns", "inst-own")
    _seed_namespace(client, "other-ns", "inst-foreign")
    own, foreign = namespaces_for_install(cfg, "xlii", "inst-own")
    assert "mine-ns" in own
    assert "other-ns" in foreign


def test_memory_gc_deletes_only_own_install(monkeypatch):
    """source: invariant memory gc deletes only own install"""
    monkeypatch.setenv("PINECONE_API_KEY", "pk-test")
    cfg = _cfg("inst-own")
    monkeypatch.setattr("xlii.cmds.memory.GlobalConfig.load", lambda: cfg)
    client = FakePineconeClient(dimension=4)
    monkeypatch.setattr(PineconeBackend, "_connect_client", staticmethod(lambda _cfg: client))
    _seed_namespace(client, "mine-ns", "inst-own")
    _seed_namespace(client, "other-ns", "inst-foreign")
    args = argparse.Namespace(drop_index=False)
    assert cmd_memory_gc(args) == 0
    assert "mine-ns" not in client._namespaces
    assert "other-ns" in client._namespaces


def test_memory_gc_drop_index_refused_when_foreign(monkeypatch):
    """source: invariant memory gc drop index refused when foreign"""
    monkeypatch.setenv("PINECONE_API_KEY", "pk-test")
    cfg = _cfg("inst-own")
    monkeypatch.setattr("xlii.cmds.memory.GlobalConfig.load", lambda: cfg)
    client = FakePineconeClient(dimension=4)
    monkeypatch.setattr(PineconeBackend, "_connect_client", staticmethod(lambda _cfg: client))
    _seed_namespace(client, "other-ns", "inst-foreign")
    args = argparse.Namespace(drop_index=True)
    assert cmd_memory_gc(args) == 1
    assert client._namespaces  # index not dropped


def test_destroy_all_help_mentions_collections_only():
    """source: invariant destroy all help mentions collections only"""
    from xlii.cli import build_parser

    help_text = build_parser().format_help()
    assert "Collections only" in help_text
    assert "Pinecone" in help_text


def test_destroy_gate_prints_collections_only_line():
    """source: invariant destroy gate prints collections only line"""
    from xlii.destroy import _gate_level1

    console = MagicMock()
    with patch("xlii.destroy.require_human"), patch(
        "xlii.destroy.verify_fresh_admin", return_value=True
    ), patch("xlii.destroy.confirm_typed_phrase", return_value=False):
        _gate_level1(console)
    console.print.assert_any_call(
        "[dim]Collections only; Pinecone namespaces need xlii memory gc.[/dim]"
    )


def test_journal_archive_pinecone_uses_journal_namespace(tmp_path, monkeypatch):
    """source: spec proposals/open-home.md P1e (xlii memory gc and reindex, the journal archive)"""
    import xlii.journal as J

    d = tmp_path / ".xlii"
    d.mkdir()
    (d / "project.json").write_text(json.dumps({
        "name": "demo",
        "root": str(tmp_path.resolve()),
        "collection_id": "",
        "created_at": "2026-01-01",
        "conversation_id": "abc123def456",
        "local_only": False,
        "storage": "pinecone",
        "storage_ref": "xlii/demo-abc123def456",
    }))
    proj = ProjectConfig.load(tmp_path)
    captured: dict = {}

    class _FakeBackend:
        def __init__(self, project, cfg):
            captured["storage_ref"] = project.storage_ref

        def upload(self, *_a, **_k):
            pass

    monkeypatch.setattr("xlii.storage_pinecone.PineconeBackend", _FakeBackend)
    monkeypatch.setattr("xlii.storage_pinecone.build_embedder", lambda _cfg: object())
    j = J.ProjectJournal(project=proj, pool=None, cfg=GlobalConfig(), code_on=True)
    entry = J.JournalEntry(ts="t", goal="g", files=[], tool_calls=0)
    j._archive_to_collection([entry])
    assert captured["storage_ref"] == "xlii/demo-abc123def456__journal"


def test_memory_reindex_wipes_namespace(tmp_path, monkeypatch):
    """source: spec proposals/open-home.md P1e (xlii memory gc and reindex, the journal archive)"""
    monkeypatch.setenv("PINECONE_API_KEY", "pk-test")
    d = tmp_path / ".xlii"
    d.mkdir()
    (d / "project.json").write_text(json.dumps({
        "name": "demo",
        "root": str(tmp_path.resolve()),
        "collection_id": "",
        "created_at": "2026-01-01",
        "conversation_id": "abc123def456",
        "local_only": False,
        "storage": "pinecone",
        "storage_ref": "xlii/demo-abc123def456",
    }))
    client = FakePineconeClient(dimension=4)
    monkeypatch.setattr(PineconeBackend, "_connect_client", staticmethod(lambda _cfg: client))
    _seed_namespace(client, "demo-abc123def456", "inst-own")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("xlii.cmds.memory.GlobalConfig.load", lambda: _cfg("inst-own"))
    args = argparse.Namespace(repair_ledger=False)
    assert cmd_memory_reindex(args) == 0
    assert "demo-abc123def456" not in client._namespaces
