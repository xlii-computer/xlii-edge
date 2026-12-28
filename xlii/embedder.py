"""OpenAI-compatible embedding driver for vector backends (open-home P1c)."""

from __future__ import annotations

import threading
from typing import Any, Optional, Protocol, runtime_checkable

from xlii.power import assert_live
from xlii.sync import _with_rate_limit_retry

_EMBED_BATCH = 64
_EMBED_CONCURRENCY = 2
_embed_semaphore = threading.Semaphore(_EMBED_CONCURRENCY)


class EmbedderError(Exception):
    """Embedding configuration or wire failure."""


class DimensionMismatch(EmbedderError):
    """Returned vector width disagrees with configured dimension."""


@runtime_checkable
class Embedder(Protocol):
    @property
    def model(self) -> str: ...

    @property
    def dimension(self) -> int: ...

    def embed(self, texts: list[str]) -> list[list[float]]: ...


# Named fillings for ``memory.embedding`` (google-ecosphere G4, §5.4): a block
# may say ``"preset": "gemini"`` instead of spelling the four keys out; any key
# the block also sets wins. Google's OpenAI-compatible endpoint serves
# ``/embeddings`` with the same GEMINI_API_KEY the gemini brain reads (vault
# ``gig`` slot first, the environment second — _resolve_api_key).
# ``gemini-embedding-001`` returns 3,072 dimensions by default — a Pinecone
# index made for another width must be made again (verify the model id and
# width against live docs). ``openai`` is onboarding's default, named.
EMBEDDING_PRESETS: dict[str, dict[str, Any]] = {
    "bedrock": {
        "base_url": "https://bedrock-runtime.us-east-1.amazonaws.com",
        "api_key_env": "AWS_BEARER_TOKEN_BEDROCK",
        "model": "amazon.titan-embed-text-v2:0",
        "dimension": 1024,
    },
    "gemini": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "api_key_env": "GEMINI_API_KEY",
        "model": "gemini-embedding-001",
        "dimension": 3072,
    },
    "openai": {
        "base_url": "https://api.openai.com/v1",
        "api_key_env": "OPENAI_API_KEY",
        "model": "text-embedding-3-small",
        "dimension": 1536,
    },
}

GEMINI_TASK_TYPES: tuple[str, ...] = (
    "RETRIEVAL_DOCUMENT",
    "RETRIEVAL_QUERY",
    "CODE_RETRIEVAL_QUERY",
    "SEMANTIC_SIMILARITY",
    "CLASSIFICATION",
    "CLUSTERING",
    "QUESTION_ANSWERING",
    "FACT_VERIFICATION",
)


def check_task_type(raw: Any) -> Optional[str]:
    """Validate an optional Gemini embedding ``taskType``."""
    if raw is None or raw == "":
        return None
    val = str(raw).strip().upper()
    if val not in GEMINI_TASK_TYPES:
        raise EmbedderError(
            f"memory.embedding.task_type {raw!r} is unknown — task types: "
            f"{', '.join(GEMINI_TASK_TYPES)}"
        )
    return val


def resolve_embedding_block(block: dict) -> dict:
    """``block`` with its ``preset`` filled in (the block's own keys win).
    An unknown preset raises :class:`EmbedderError` naming the presets.

    A ``dimension`` that differs from the preset's width is ASKED for: the
    resolved block carries ``request_dimensions`` and the embedder sends
    ``dimensions=`` (the OpenAI embeddings parameter; ``gemini-embedding-001``
    can answer 768 / 1,536 / 3,072 — that Google's compat endpoint takes the
    parameter is *verify live*; if it is ignored, the width check refuses the
    vectors by name, never stores them). Review L2."""
    out = dict(block or {})
    if "task_type" in out and out["task_type"] not in (None, ""):
        out["task_type"] = check_task_type(out["task_type"])
    name = out.pop("preset", None)
    if name is None or name == "":
        return out
    preset = EMBEDDING_PRESETS.get(str(name).strip().lower())
    if preset is None:
        raise EmbedderError(
            f"memory.embedding.preset {name!r} is unknown — presets: "
            f"{', '.join(sorted(EMBEDDING_PRESETS))}"
        )
    merged = {**preset, **{k: v for k, v in out.items() if v not in (None, "")}}
    try:
        wanted = int(merged.get("dimension") or 0)
    except (TypeError, ValueError):
        wanted = 0
    if wanted and wanted != int(preset["dimension"]):
        merged["request_dimensions"] = wanted
    return merged


def embedding_block_from_config(block: dict) -> OpenAICompatEmbedder:
    """Build from a config ``memory.embedding`` block (a ``preset`` filled
    in first); refuse inline secrets."""
    if "api_key" in block:
        raise EmbedderError("inline api_key is refused — use api_key_env only")
    block = resolve_embedding_block(block)
    return OpenAICompatEmbedder(
        base_url=str(block.get("base_url") or ""),
        api_key_env=str(block.get("api_key_env") or ""),
        model=str(block.get("model") or ""),
        dimension=int(block.get("dimension") or 0),
        key_optional=bool(block.get("key_optional")),
        request_dimensions=int(block.get("request_dimensions") or 0) or None,
        task_type=check_task_type(block.get("task_type")),
    )


def _resolve_api_key(api_key_env: str, *, key_optional: bool) -> str:
    """The vault's ``gig`` slot first (the keys:// form's store, shared with
    the gig brains), the environment second — so an owner who moved a key
    out of the shell rc into the vault keeps memory working."""
    from xlii.chat_backend import resolve_gig_key

    key = resolve_gig_key("", api_key_env) if api_key_env else ""
    if key:
        return key
    if key_optional:
        return "unused"
    raise EmbedderError(f"{api_key_env} is not set")


def _check_dimensions(vectors: list[list[float]], dimension: int) -> None:
    for vec in vectors:
        if len(vec) != dimension:
            raise DimensionMismatch(
                f"embedder returned dimension {len(vec)}, expected {dimension}"
            )


class OpenAICompatEmbedder:
    """POST embeddings to an explicit OpenAI-compatible endpoint (or Gemini's
    native ``:batchEmbedContents`` when ``task_type`` is active)."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key_env: str,
        model: str,
        dimension: int,
        key_optional: bool = False,
        request_dimensions: Optional[int] = None,
        task_type: Optional[str] = None,
        http_client: Any = None,
    ) -> None:
        if not base_url:
            raise EmbedderError("embedding base_url is required")
        if not model:
            raise EmbedderError("embedding model is required")
        if dimension <= 0:
            raise EmbedderError("embedding dimension must be positive")
        self._base_url = base_url.rstrip("/")
        self._api_key_env = api_key_env
        self._model = model
        self._dimension = dimension
        self._key_optional = key_optional
        # sent as ``dimensions=`` only when a preset's width was overridden
        self._request_dimensions = request_dimensions
        self._task_type = check_task_type(task_type)
        self._client: Any = None
        self._http_client: Any = http_client

    @property
    def model(self) -> str:
        return self._model

    @property
    def dimension(self) -> int:
        return self._dimension

    @property
    def task_type(self) -> Optional[str]:
        return self._task_type

    def _client_lazy(self) -> Any:
        if self._client is None:
            from openai import OpenAI

            self._client = OpenAI(
                api_key=_resolve_api_key(
                    self._api_key_env, key_optional=self._key_optional
                ),
                base_url=self._base_url,
            )
        return self._client

    def _http_client_lazy(self) -> Any:
        from xlii.power import assert_live

        assert_live(what="gemini batchEmbedContents")
        if self._http_client is None:
            import httpx

            self._http_client = httpx.Client(
                timeout=httpx.Timeout(60.0, connect=15.0),
                follow_redirects=False,
            )
        return self._http_client

    def _gemini_native_base(self) -> str:
        from xlii.gemini_native import api_base

        raw = self._base_url
        if raw.endswith("/openai"):
            raw = raw[: -len("/openai")]
        return api_base(raw)

    def _is_bedrock_native(self) -> bool:
        base_l = self._base_url.lower()
        model_l = self._model.lower()
        return (
            ("bedrock-runtime." in base_l and not base_l.endswith("/openai/v1"))
            or model_l.startswith("amazon.titan-embed")
        )

    def embed(self, texts: list[str], *, task_type: Optional[str] = None) -> list[list[float]]:
        if not texts:
            return []
        eff_task = check_task_type(task_type) if task_type is not None else self._task_type
        out: list[list[float]] = []
        for start in range(0, len(texts), _EMBED_BATCH):
            batch = texts[start : start + _EMBED_BATCH]
            if self._is_bedrock_native() and self._client is None:
                out.extend(self._embed_batch_bedrock_native(batch))
            elif eff_task and self._client is None:
                out.extend(self._embed_batch_gemini_native(batch, eff_task))
            else:
                out.extend(self._embed_batch(batch, task_type=eff_task))
        return out

    def _embed_batch_bedrock_native(self, texts: list[str]) -> list[list[float]]:
        import urllib.parse

        assert_live(what="bedrock invoke embeddings")
        from xlii.bedrock_native import api_base as bedrock_api_base
        from xlii.bedrock_native import scrub as bedrock_scrub

        api_key = _resolve_api_key(self._api_key_env, key_optional=self._key_optional)
        base = bedrock_api_base(self._base_url)
        encoded = urllib.parse.quote(self._model, safe="")
        url = f"{base}/model/{encoded}/invoke"
        is_titan_v2 = "titan-embed-text-v2" in self._model.lower()
        if is_titan_v2 and self._dimension not in (256, 512, 1024):
            raise EmbedderError(
                f"amazon.titan-embed-text-v2:0 supports dimensions 256, 512, or 1024; got {self._dimension}"
            )

        def _call() -> list[list[float]]:
            vectors: list[list[float]] = []
            headers = {
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            }
            for text in texts:
                body: dict[str, Any] = {"inputText": text}
                if is_titan_v2:
                    body["dimensions"] = self._dimension
                    body["normalize"] = True
                with _embed_semaphore:
                    resp = self._http_client_lazy().post(url, headers=headers, json=body)
                if resp.status_code != 200:
                    detail = bedrock_scrub(resp.text[:400], api_key)
                    raise EmbedderError(f"bedrock embeddings ({resp.status_code}): {detail}")
                payload = resp.json()
                vec = payload.get("embedding") if isinstance(payload, dict) else None
                if not isinstance(vec, list):
                    raise EmbedderError("bedrock embeddings returned malformed embedding payload")
                vectors.append(list(vec))
            _check_dimensions(vectors, self._dimension)
            return vectors

        return _with_rate_limit_retry(_call)

    def _embed_batch_gemini_native(self, texts: list[str], task_type: str) -> list[list[float]]:
        assert_live(what="gemini batchEmbedContents")
        from xlii.gemini_native import KEY_HEADER, scrub

        api_key = _resolve_api_key(self._api_key_env, key_optional=self._key_optional)
        model_id = self._model[len("models/"):] if self._model.startswith("models/") else self._model
        model_path = f"models/{model_id}"
        url = f"{self._gemini_native_base()}/{model_path}:batchEmbedContents"
        req_base: dict[str, Any] = {"model": model_path, "taskType": task_type}
        if self._request_dimensions:
            req_base["outputDimensionality"] = int(self._request_dimensions)
        body = {
            "requests": [
                {**req_base, "content": {"parts": [{"text": t}]}}
                for t in texts
            ]
        }

        def _call() -> list[list[float]]:
            with _embed_semaphore:
                resp = self._http_client_lazy().post(
                    url,
                    headers={KEY_HEADER: api_key, "content-type": "application/json"},
                    json=body,
                )
            if resp.status_code != 200:
                detail = scrub(resp.text[:400], api_key)
                raise EmbedderError(
                    f"gemini batchEmbedContents ({resp.status_code}): {detail}"
                )
            payload = resp.json()
            items = payload.get("embeddings") if isinstance(payload, dict) else None
            if not isinstance(items, list) or len(items) != len(texts):
                raise EmbedderError("gemini batchEmbedContents returned malformed embeddings list")
            vectors = [list(item.get("values") or []) for item in items]
            _check_dimensions(vectors, self._dimension)
            return vectors

        return _with_rate_limit_retry(_call)

    def _embed_batch(self, texts: list[str], *, task_type: Optional[str] = None) -> list[list[float]]:
        assert_live(what="embeddings")

        def _call() -> list[list[float]]:
            with _embed_semaphore:
                extra: dict[str, Any] = {}
                if self._request_dimensions:
                    extra["dimensions"] = self._request_dimensions
                if task_type:
                    extra["extra_body"] = {"task_type": task_type}
                resp = self._client_lazy().embeddings.create(
                    model=self._model,
                    input=texts,
                    **extra,
                )
            vectors = [list(item.embedding) for item in resp.data]
            _check_dimensions(vectors, self._dimension)
            return vectors

        return _with_rate_limit_retry(_call)
