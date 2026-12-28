"""GeminiCorporaBackend + GeminiCorporaAccount (Semantic Retriever v1beta/corpora)
and Gemini native taskType embeddings in embedder.py."""

from __future__ import annotations

import json

import httpx
import pytest

from tests.test_storage_conformance import (
    check_delete_removes,
    check_empty_index_search_clean,
    check_max_file_bytes_boundary,
    check_reupload_idempotent,
    check_unknown_retrieval_mode_ok,
    check_unicode_content,
    check_update_reflected,
    check_upload_search_list,
)
from xlii.config import GlobalConfig, ProjectConfig
from xlii.embedder import (
    EmbedderError,
    OpenAICompatEmbedder,
    embedding_block_from_config,
    resolve_embedding_block,
)
from xlii.storage_backend import (
    FakeGeminiCorporaTransport,
    GeminiCorporaAccount,
    GeminiCorporaBackend,
    MemoryAccount,
    StorageBackend,
    allocate_storage_ref,
    get_backend,
    project_storage_kind,
)
from xlii.sync import init_project


def _key() -> str:
    return "".join(("AIza", "CorpSt", "TestKey", "0123456789", "abcdefgh"))


@pytest.fixture(autouse=True)
def _live_house(monkeypatch):
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)


def _make_gemini_backend(tmp_path) -> tuple[GeminiCorporaBackend, FakeGeminiCorporaTransport]:
    d = tmp_path / ".xlii"
    d.mkdir(exist_ok=True)
    cid = "gemcorp00001"
    (d / "project.json").write_text(json.dumps({
        "name": "demo",
        "root": str(tmp_path.resolve()),
        "collection_id": "",
        "created_at": "2026-10-28",
        "conversation_id": cid,
        "local_only": False,
        "storage": "gemini",
        "storage_ref": f"corpora/xlii-demo-{cid}",
    }))
    fake = FakeGeminiCorporaTransport()
    backend = GeminiCorporaBackend(
        ProjectConfig.load(tmp_path),
        GlobalConfig(),
        http_client=fake.client(),
        api_key=_key(),
    )
    return backend, fake


def test_gemini_corpora_passes_full_storage_conformance_suite(tmp_path):
    """source: spec proposals/antigravity-google-parity.md (GeminiCorporaBackend satisfies the 5-method StorageBackend conformance contract)"""
    backend, _fake = _make_gemini_backend(tmp_path)
    assert isinstance(backend, StorageBackend)
    check_empty_index_search_clean(backend)
    check_upload_search_list(backend)
    check_update_reflected(backend)
    check_delete_removes(backend)
    check_reupload_idempotent(backend)
    check_unicode_content(backend)
    check_max_file_bytes_boundary(backend)
    check_unknown_retrieval_mode_ok(backend)


def test_gemini_corpora_account_lifecycle():
    """source: spec proposals/antigravity-google-parity.md (GeminiCorporaAccount implements MemoryAccount create_index / list_indexes / delete_index)"""
    fake = FakeGeminiCorporaTransport()
    acct = GeminiCorporaAccount(GlobalConfig(), http_client=fake.client(), api_key=_key())
    assert isinstance(acct, MemoryAccount)

    cid = acct.create_index("xlii/my-corpus")
    assert cid == "corpora/xlii-my-corpus"
    listed = acct.list_indexes()
    assert listed == {"corpora/xlii-my-corpus": "xlii/my-corpus"}

    acct.delete_index(cid)
    assert acct.list_indexes() == {}
    # Deleting again is idempotent (404 allowed)
    acct.delete_index(cid)


def test_rebuild_ledger_from_corpus_restores_local_sqlite_sidecar(tmp_path):
    """source: invariant rebuild_ledger_from_corpus restores the local SQLite ledger from remote document customMetadata"""
    backend, _fake = _make_gemini_backend(tmp_path)
    data = b"hello from gemini semantic retriever\n"
    doc_id = backend.upload("src/app.py", data, {"name": "src/app.py"})
    assert "src/app.py" in backend.list()

    # Wipe the local ledger file and rebuild from the remote corpus
    backend._ledger_path().unlink()
    assert backend.list() == {}
    backend.rebuild_ledger_from_corpus()
    restored = backend.list()
    assert "src/app.py" in restored
    assert restored["src/app.py"]["doc_id"] == doc_id


def test_init_project_and_get_backend_wire_gemini_storage_without_xai_keys(tmp_path, monkeypatch):
    """source: spec proposals/antigravity-google-parity.md (init_project with storage='gemini' allocates a corpora/ storage_ref and needs no xAI credentials)"""
    monkeypatch.setenv("GEMINI_API_KEY", _key())
    proj_dir = tmp_path / "gem_proj"
    proj_dir.mkdir()
    proj = init_project(
        None,
        proj_dir,
        name="gem-proj",
        storage="gemini",
        cfg=GlobalConfig(),
    )
    assert project_storage_kind(proj) == "gemini"
    assert proj.storage_ref.startswith("corpora/xlii-gem-proj-")
    assert allocate_storage_ref(proj, "gemini") == proj.storage_ref

    resolved = get_backend(None, proj, cfg=GlobalConfig())
    assert isinstance(resolved, GeminiCorporaBackend)
    assert resolved.corpus_name == proj.storage_ref


def test_embedder_supports_gemini_task_type_and_batch_embed_contents(monkeypatch):
    """source: spec proposals/antigravity-google-parity.md (embedder supports Gemini taskType RETRIEVAL_DOCUMENT / RETRIEVAL_QUERY / CODE_RETRIEVAL_QUERY via batchEmbedContents)"""
    monkeypatch.setenv("GEMINI_API_KEY", _key())

    block = resolve_embedding_block({
        "preset": "gemini",
        "dimension": 768,
        "task_type": "retrieval_document",
    })
    assert block["task_type"] == "RETRIEVAL_DOCUMENT"
    assert block["request_dimensions"] == 768

    with pytest.raises(EmbedderError, match="task types: RETRIEVAL_DOCUMENT"):
        resolve_embedding_block({"preset": "gemini", "task_type": "NOT_A_TASK_TYPE"})

    seen_requests: list[tuple[str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_requests.append((str(request.url), body))
        n = len(body.get("requests") or [])
        return httpx.Response(
            200,
            json={"embeddings": [{"values": [0.25] * 4} for _ in range(n)]},
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    emb = OpenAICompatEmbedder(
        base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        api_key_env="GEMINI_API_KEY",
        model="gemini-embedding-001",
        dimension=4,
        request_dimensions=4,
        task_type="RETRIEVAL_DOCUMENT",
        http_client=client,
    )
    vecs = emb.embed(["doc one", "doc two"])
    assert vecs == [[0.25, 0.25, 0.25, 0.25], [0.25, 0.25, 0.25, 0.25]]
    url, body = seen_requests[-1]
    assert url.endswith("/models/gemini-embedding-001:batchEmbedContents")
    assert body["requests"][0] == {
        "model": "models/gemini-embedding-001",
        "taskType": "RETRIEVAL_DOCUMENT",
        "outputDimensionality": 4,
        "content": {"parts": [{"text": "doc one"}]},
    }

    # Per-call override for query time (e.g. CODE_RETRIEVAL_QUERY)
    q_vecs = emb.embed(["where is auth checked?"], task_type="CODE_RETRIEVAL_QUERY")
    assert q_vecs == [[0.25, 0.25, 0.25, 0.25]]
    assert seen_requests[-1][1]["requests"][0]["taskType"] == "CODE_RETRIEVAL_QUERY"

    # Config builder preserves task_type
    cfg_emb = embedding_block_from_config({
        "preset": "gemini",
        "task_type": "RETRIEVAL_QUERY",
    })
    assert cfg_emb.task_type == "RETRIEVAL_QUERY"
