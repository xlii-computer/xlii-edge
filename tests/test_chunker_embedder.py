"""recursive-v1 chunker + OpenAI-compat embedder (open-home P1c)."""

from __future__ import annotations

import hashlib
from types import SimpleNamespace

import pytest

from xlii.chunker import (
    CHUNKER_ALGORITHM,
    chunk_bytes,
    chunk_text,
    is_binary,
)
from xlii.embedder import (
    DimensionMismatch,
    EmbedderError,
    OpenAICompatEmbedder,
    embedding_block_from_config,
)


class HashEmbedder:
    """Deterministic fake: sha256(text) → fixed-dimension unit-ish vector."""

    def __init__(self, dimension: int = 8):
        self._dimension = dimension
        self._model = "fake-hash"

    @property
    def model(self) -> str:
        return self._model

    @property
    def dimension(self) -> int:
        return self._dimension

    def embed(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for text in texts:
            digest = hashlib.sha256(text.encode("utf-8")).digest()
            vec = [float(digest[i % len(digest)]) / 255.0 for i in range(self._dimension)]
            out.append(vec)
        return out


def test_chunker_algorithm_name():
    """source: shape"""
    assert CHUNKER_ALGORITHM == "recursive-v1"


def test_chunk_text_overlap_on_long_line():
    """source: shape"""
    text = "word " * 600
    chunks = chunk_text(text, max_chunk_chars=200, overlap_chars=40)
    assert len(chunks) > 1
    assert all(c.index == i for i, c in enumerate(chunks))
    tail = chunks[0].text[-40:]
    assert tail and tail in chunks[1].text


def test_chunk_text_unicode_safe():
    """source: spec proposals/open-home.md P1c (the recursive-v1 chunker and the OpenAI-compatible embedder)"""
    text = "café\n\nnaïve résumé. Still going! 日本語"
    chunks = chunk_text(text, max_chunk_chars=50, overlap_chars=5)
    joined = "\n\n".join(c.text for c in chunks)
    assert "café" in joined and "日本語" in joined


def test_chunk_text_empty_returns_one_chunk():
    """source: shape"""
    chunks = chunk_text("")
    assert len(chunks) == 1
    assert chunks[0].text == ""


def test_chunk_text_tiny_file_minimum_one_chunk():
    """source: shape"""
    chunks = chunk_text("hi")
    assert len(chunks) == 1
    assert chunks[0].text == "hi"


def test_chunk_bytes_skips_binary():
    """source: shape"""
    assert is_binary(b"hello\x00world")
    assert chunk_bytes(b"hello\x00world") is None


def test_chunk_bytes_honors_max_file_bytes():
    """source: spec proposals/open-home.md P1c (the recursive-v1 chunker and the OpenAI-compatible embedder)"""
    data = b"x" * 100
    assert chunk_bytes(data, max_file_bytes=50) is None
    ok = chunk_bytes(data, max_file_bytes=200)
    assert ok is not None and len(ok) >= 1


def test_hash_embedder_dimension_stable():
    """source: spec proposals/open-home.md P1c (the recursive-v1 chunker and the OpenAI-compatible embedder)"""
    emb = HashEmbedder(dimension=12)
    vecs = emb.embed(["alpha", "beta"])
    assert len(vecs) == 2
    assert all(len(v) == 12 for v in vecs)
    assert vecs[0] != vecs[1]


def test_embedding_block_refuses_inline_key():
    """source: invariant embedding block refuses inline key"""
    with pytest.raises(EmbedderError, match="inline api_key is refused"):
        embedding_block_from_config({
            "base_url": "https://api.openai.com/v1",
            "api_key": "sk-oops",
            "api_key_env": "OPENAI_API_KEY",
            "model": "text-embedding-3-small",
            "dimension": 1536,
        })


def test_openai_compat_missing_env(monkeypatch):
    """source: spec proposals/open-home.md P1c (the recursive-v1 chunker and the OpenAI-compatible embedder)"""
    monkeypatch.delenv("MISSING_EMBED_KEY", raising=False)
    emb = OpenAICompatEmbedder(
        base_url="https://api.openai.com/v1",
        api_key_env="MISSING_EMBED_KEY",
        model="text-embedding-3-small",
        dimension=4,
    )
    with pytest.raises(EmbedderError, match="MISSING_EMBED_KEY is not set"):
        emb.embed(["hello"])


def test_openai_compat_batches_and_checks_dimension(monkeypatch):
    """source: shape"""
    monkeypatch.setenv("EMBED_TEST_KEY", "sk-test")
    seen_batches: list[list[str]] = []

    class _FakeOpenAI:
        def __init__(self, *, api_key, base_url):
            self.embeddings = self

        def create(self, *, model, input):
            seen_batches.append(list(input))
            data = []
            for i, _ in enumerate(input):
                data.append(SimpleNamespace(embedding=[0.1] * 3))
            return SimpleNamespace(data=data)

    monkeypatch.setattr("openai.OpenAI", _FakeOpenAI)
    emb = OpenAICompatEmbedder(
        base_url="https://api.openai.com/v1",
        api_key_env="EMBED_TEST_KEY",
        model="m",
        dimension=3,
    )
    texts = [f"t{i}" for i in range(70)]
    out = emb.embed(texts)
    assert len(out) == 70
    assert len(seen_batches) == 2
    assert len(seen_batches[0]) == 64
    assert len(seen_batches[1]) == 6


def test_openai_compat_dimension_mismatch_fails_closed(monkeypatch):
    """source: spec proposals/open-home.md P1c (the recursive-v1 chunker and the OpenAI-compatible embedder)"""
    monkeypatch.setenv("EMBED_TEST_KEY", "sk-test")

    class _FakeOpenAI:
        def __init__(self, *, api_key, base_url):
            self.embeddings = self

        def create(self, *, model, input):
            return SimpleNamespace(
                data=[SimpleNamespace(embedding=[0.1, 0.2])]
            )

    monkeypatch.setattr("openai.OpenAI", _FakeOpenAI)
    emb = OpenAICompatEmbedder(
        base_url="https://api.openai.com/v1",
        api_key_env="EMBED_TEST_KEY",
        model="m",
        dimension=3,
    )
    with pytest.raises(DimensionMismatch):
        emb.embed(["x"])


def test_no_pinecone_import_in_chunker_or_embedder():
    """source: shape"""
    import importlib

    for mod in ("xlii.chunker", "xlii.embedder"):
        spec = importlib.util.find_spec(mod)
        assert spec is not None
        loaded = importlib.import_module(mod)
        assert "pinecone" not in getattr(loaded, "__file__", "")
