"""CI ratchet: every model-HTTP site must call assert_live in the same function.

Detection is AST-based, not substring-based: a comment or docstring that happens to
mention ``responses.create()`` is not a call site, and one that mentions
``assert_live`` is not a gate.

Two marker families, deliberately treated differently:

* ``_SDK_CALLS`` are unambiguous model-plane SDK calls. Every module under ``xlii/``
  is scanned for them — the SDK routes through a client object and never names a
  host, so a host-string pre-filter would skip the real call sites (which is exactly
  how this ratchet passed while ``deep_search.py`` was ungated).
* ``_RAW_HTTP_PREFIXES`` are generic transports used all over the tree for non-model
  traffic (plugins, browser fetches, media, docs). Those only need the gate when the
  module also names a model host.
"""

from __future__ import annotations

import ast
from pathlib import Path

_MODEL_HOST_MARKERS = (
    "api.x.ai",
    "api.openai.com",
    "api.anthropic.com",
    "management-api.x.ai",
    "base_url",
)

# Attribute suffixes of model-plane SDK calls. Scanned in every module.
_SDK_CALLS = (
    "completions.create",
    "responses.create",
    "embeddings.create",
    "collections.search",
    "collections.upload",
    "upload_document",
)

# Generic transports. Only gated in modules that also name a model host.
_RAW_HTTP_PREFIXES = (
    "urllib.request.",
    "httpx.",
)

# The Pinecone SDK does its own transport, so neither family above sees it.
# Scanned only in modules that build the client — elsewhere ``.query`` / ``.delete``
# are ordinary method names.
_VECTOR_SDK_MARKER = "Pinecone("
_VECTOR_CALLS = (
    "upsert",
    "query",
    "fetch",
    "list",
    "delete",
    "describe_index_stats",
    "describe_index",
    "create_index",
    "delete_index",
)

_GATE_NAMES = frozenset({"assert_live"})

# Read-only management GET helpers used by xlii doctor / xlii keys while DARK.
_ALLOWLIST: dict[str, frozenset[str]] = {
    "xlii/bootstrap.py": frozenset({
        "_request_models_json",  # read-only GET /v1/models for xlii keys/models
    }),
    "xlii/xai_mgmt.py": frozenset({
        "_request",
        "_get",
        "list_teams",
        "resolve_active_team",
        "team_status",
        "list_keys",
        "spending_limits",
        "invoice_preview",
        "list_invoices",
        "transactions",
        "prepaid_balance",
        "prepaid_total_usd",
        "invoice_preview_usd",
    }),
    # onboard.py names a model host only via embedding base_url config strings;
    # these two raw-HTTP calls are not model-plane: one is the PyPI version
    # check, the other a local Ollama /api/tags health probe (no model traffic).
    "xlii/onboard.py": frozenset({
        "update_check",
        "check_ollama",
    }),
    # radio.py names a model host only through the mic's speech-to-text call
    # (hear_clip → stt.transcribe, which gates itself); station_status is the
    # card asking the station's own process on 127.0.0.1 — no model traffic.
    "xlii/radio.py": frozenset({
        "station_status",
    }),
    # remotefs.py names "base_url" only as a WebDAV connection's own field (the
    # remote host's URL, never a model host). _http_status is the one GET a
    # publish sends to the published site's own https URL to read its status —
    # no model traffic, and it is the report a publish owes while DARK too.
    "xlii/remotefs.py": frozenset({
        "_http_status",
    }),
}

_FuncDef = (ast.FunctionDef, ast.AsyncFunctionDef)


def _module_references_model_host(source: str) -> bool:
    return any(marker in source for marker in _MODEL_HOST_MARKERS)


def _call_name(node: ast.Call) -> str:
    try:
        return ast.unparse(node.func)
    except Exception:  # pragma: no cover - unparse handles every real func expr
        return ""


def _own_calls(node: ast.AST):
    """Calls written directly in *node*'s body, not inside a nested def/lambda."""
    stack = list(ast.iter_child_nodes(node))
    while stack:
        child = stack.pop()
        if isinstance(child, (*_FuncDef, ast.Lambda)):
            continue
        if isinstance(child, ast.Call):
            yield child
        stack.extend(ast.iter_child_nodes(child))


def _is_model_http(call: ast.Call, *, host_named: bool, vector_sdk: bool) -> bool:
    name = _call_name(call)
    if any(name.endswith(f".{suffix}") or name == suffix for suffix in _SDK_CALLS):
        return True
    if host_named and any(name.startswith(p) for p in _RAW_HTTP_PREFIXES):
        return True
    if vector_sdk and name.rsplit(".", 1)[-1] in _VECTOR_CALLS and "." in name:
        return True
    return False


def _has_gate(node: ast.AST) -> bool:
    """True when *node* calls assert_live anywhere in its own body."""
    return any(_call_name(c).split(".")[-1] in _GATE_NAMES for c in _own_calls(node))


def _parents(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    out: dict[ast.AST, ast.AST] = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            out[child] = parent
    return out


def _gated_by_self_or_enclosing(fn: ast.AST, parents: dict[ast.AST, ast.AST]) -> bool:
    """A gate in an enclosing function counts: it runs before the closure can."""
    node: ast.AST | None = fn
    while node is not None:
        if isinstance(node, _FuncDef) and _has_gate(node):
            return True
        node = parents.get(node)
    return False


def _iter_functions(tree: ast.AST):
    for node in ast.walk(tree):
        if isinstance(node, _FuncDef):
            yield node


def _violations(source: str, *, rel: str = "<memory>") -> list[str]:
    """Ungated model-HTTP functions in *source*, as ``rel:lineno:name`` strings."""
    tree = ast.parse(source, filename=rel)
    parents = _parents(tree)
    host_named = _module_references_model_host(source)
    vector_sdk = _VECTOR_SDK_MARKER in source
    allowed = _ALLOWLIST.get(rel, frozenset())
    out: list[str] = []
    for fn in _iter_functions(tree):
        if fn.name in allowed:
            continue
        calls = list(_own_calls(fn))
        if not any(
            _is_model_http(c, host_named=host_named, vector_sdk=vector_sdk) for c in calls
        ):
            continue
        if _gated_by_self_or_enclosing(fn, parents):
            continue
        out.append(f"{rel}:{fn.lineno}:{fn.name}")
    return out


def test_model_http_sites_are_gated():
    """source: shape"""
    root = Path(__file__).resolve().parents[1] / "xlii"
    violations: list[str] = []
    for path in sorted(root.rglob("*.py")):
        rel = str(path.relative_to(root.parent))
        source = path.read_text(encoding="utf-8")
        try:
            violations.extend(_violations(source, rel=rel))
        except SyntaxError as e:
            raise AssertionError(f"cannot parse {rel}: {e}") from e
    assert not violations, (
        "ungated model-HTTP function(s) — add assert_live as the first line "
        "before the request, or allow-list with a comment in test_dark_ratchet.py:\n"
        + "\n".join(violations)
    )


def test_ratchet_detects_missing_gate():
    """source: shape
    Prove the helper flags ungated bodies and accepts gated ones."""
    leaky = (
        'HOST = "https://api.x.ai/v1"\n'
        "def leaky():\n"
        "    return client.chat.completions.create(model='x')\n"
    )
    gated = (
        'HOST = "https://api.x.ai/v1"\n'
        "def gated():\n"
        "    assert_live(what='x')\n"
        "    return client.chat.completions.create(model='x')\n"
    )
    assert _violations(leaky) == ["<memory>:2:leaky"]
    assert _violations(gated) == []


def test_ratchet_catches_sdk_call_with_no_host_string():
    """source: shape
    The regression that shipped: SDK calls name a client, never a host."""
    leaky = (
        "def leaky(clients):\n"
        "    return clients.chat.chat.completions.create(model='x')\n"
    )
    assert _violations(leaky) == ["<memory>:1:leaky"]
    assert _violations(
        "def gated(clients):\n"
        "    assert_live(what='x')\n"
        "    return clients.chat.chat.completions.create(model='x')\n"
    ) == []


def test_comments_are_not_calls_and_not_gates():
    """source: spec docs/ARCHITECTURE.md §13 (the dark ratchet: every model-HTTP site calls assert_live)
    Prose about the model plane must neither trip nor satisfy the ratchet."""
    prose_only = (
        "def talks_about_it():\n"
        "    # responses.create() happens elsewhere; this only drains the queue.\n"
        "    return 1\n"
    )
    assert _violations(prose_only) == []
    fake_gate = (
        "def leaky(clients):\n"
        "    # assert_live is handled by the caller, honest\n"
        "    return clients.chat.responses.create(model='x')\n"
    )
    assert _violations(fake_gate) == ["<memory>:1:leaky"]


def test_gate_in_enclosing_function_counts():
    """source: shape
    A gate before a closure is defined still runs before the closure's call."""
    nested = (
        "def outer(client):\n"
        "    assert_live(what='embeddings')\n"
        "    def _call():\n"
        "        return client.embeddings.create(input=['x'])\n"
        "    return _retry(_call)\n"
    )
    assert _violations(nested) == []
    ungated_nested = (
        "def outer(client):\n"
        "    def _call():\n"
        "        return client.embeddings.create(input=['x'])\n"
        "    return _retry(_call)\n"
    )
    assert _violations(ungated_nested) == ["<memory>:2:_call"]


def test_raw_http_needs_host_marker():
    """source: shape
    Generic transports are only model-plane when the module names a model host."""
    plugin_fetch = (
        "import httpx\n"
        "def fetch(url):\n"
        "    return httpx.get(url)\n"
    )
    assert _violations(plugin_fetch) == []
    model_fetch = (
        "import httpx\n"
        'HOST = "https://api.x.ai/v1"\n'
        "def fetch(url):\n"
        "    return httpx.get(url)\n"
    )
    assert _violations(model_fetch) == ["<memory>:3:fetch"]


def test_vector_calls_only_gated_in_pinecone_modules():
    """source: invariant vector calls only gated in pinecone modules
    ``.query`` is a model call in the Pinecone backend and a method name elsewhere."""
    elsewhere = (
        "def search(db, q):\n"
        "    return db.query(q)\n"
    )
    assert _violations(elsewhere) == []
    backend = (
        "def scan(cfg):\n"
        "    client = Pinecone(api_key='k')\n"
        "    return client.Index('xlii').describe_index_stats()\n"
    )
    assert _violations(backend) == ["<memory>:1:scan"]
    gated = (
        "def scan(cfg):\n"
        "    assert_live(what='pinecone')\n"
        "    client = Pinecone(api_key='k')\n"
        "    return client.Index('xlii').describe_index_stats()\n"
    )
    assert _violations(gated) == []
