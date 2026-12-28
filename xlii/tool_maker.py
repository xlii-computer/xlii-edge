"""Compile owner-supplied HAR files into bounded, offline replay tools."""

from __future__ import annotations

import base64
import binascii
import copy
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
from typing import Any
from urllib.parse import parse_qsl, unquote, urlsplit

from xlii.atomicio import write_text_atomic

BUNDLE_SCHEMA = "xlii.replay-tools.v1"
COMPILER_VERSION = 1
MAX_HAR_BYTES = 16 * 1024 * 1024
MAX_ENTRIES = 2000
MAX_BODY_BYTES = 1024 * 1024
MAX_BUNDLE_FILE_BYTES = 8 * 1024 * 1024
MAX_TOOLS = 100
MAX_JSON_NODES = 20000
MAX_JSON_DEPTH = 40
MAX_TOOL_NAME = 64
REDACTED = "[redacted]"

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_TOOL_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_SENSITIVE_KEYS = {
    "apikey",
    "authorization",
    "clientsecret",
    "cookie",
    "credential",
    "credentials",
    "csrftoken",
    "passwd",
    "password",
    "privatekey",
    "refreshtoken",
    "secret",
    "sessionid",
    "setcookie",
    "token",
    "xsrf",
    "xsrftoken",
}


class ToolMakerError(ValueError):
    """A bounded input or output cannot be compiled."""


class BundleError(ToolMakerError):
    """A replay bundle is missing, malformed, or inconsistent."""


class CallRefusal(ToolMakerError):
    """A requested call is outside the recorded capability boundary."""


@dataclass(frozen=True)
class Issue:
    ordinal: int | None
    reason: str
    detail: str = ""


@dataclass(frozen=True)
class Exchange:
    ordinal: int
    path: str
    query: tuple[tuple[str, str], ...]
    status: int
    body: Any
    redactions: tuple[str, ...]


@dataclass(frozen=True)
class HarDocument:
    sha256: str
    exchanges: tuple[Exchange, ...]
    issues: tuple[Issue, ...]


@dataclass(frozen=True)
class Case:
    path: str
    query: tuple[tuple[str, str], ...]
    status: int
    body: Any
    evidence: tuple[int, ...]


@dataclass(frozen=True)
class Route:
    path: str
    parent: tuple[str, ...]
    cases: tuple[Case, ...]

    @property
    def parameterized(self) -> bool:
        return bool(self.parent)


@dataclass(frozen=True)
class BuiltBundle:
    manifest: dict[str, Any]
    state: dict[str, Any]
    coverage: str


def _json_loads(text: str) -> Any:
    def constant(value: str) -> None:
        raise ValueError(f"non-finite JSON number: {value}")

    return json.loads(text, parse_constant=constant)


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _check_json_complexity(value: Any) -> None:
    pending = [(value, 0)]
    nodes = 0
    while pending:
        current, depth = pending.pop()
        nodes += 1
        if nodes > MAX_JSON_NODES:
            raise ToolMakerError(f"JSON has more than {MAX_JSON_NODES} values")
        if depth > MAX_JSON_DEPTH:
            raise ToolMakerError(f"JSON nesting exceeds {MAX_JSON_DEPTH}")
        if isinstance(current, dict):
            pending.extend((key, depth + 1) for key in current)
            pending.extend((item, depth + 1) for item in current.values())
        elif isinstance(current, list):
            pending.extend((item, depth + 1) for item in current)


def _sensitive_key(key: str) -> bool:
    normalized = re.sub(r"[^a-z0-9]", "", key.lower())
    return normalized in _SENSITIVE_KEYS or normalized.endswith(
        ("apikey", "password", "secret", "token")
    )


def _sanitize_body(value: Any, pointer: str = "") -> tuple[Any, list[str]]:
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        redactions: list[str] = []
        for key, item in value.items():
            child = f"{pointer}/{key.replace('~', '~0').replace('/', '~1')}"
            if _sensitive_key(key):
                result[key] = REDACTED
                redactions.append(child)
            else:
                result[key], child_redactions = _sanitize_body(item, child)
                redactions.extend(child_redactions)
        return result, redactions
    if isinstance(value, list):
        result = []
        redactions = []
        for index, item in enumerate(value):
            sanitized, child_redactions = _sanitize_body(item, f"{pointer}/{index}")
            result.append(sanitized)
            redactions.extend(child_redactions)
        return result, redactions
    return value, []


def _response_json(response: Any) -> Any:
    if not isinstance(response, dict):
        raise ToolMakerError("response is not an object")
    status = response.get("status")
    if isinstance(status, bool) or not isinstance(status, int) or not 100 <= status <= 599:
        raise ToolMakerError("response status is invalid")
    content = response.get("content")
    if not isinstance(content, dict) or not isinstance(content.get("text"), str):
        raise ToolMakerError("response has no text content")
    text = content["text"]
    if content.get("encoding") == "base64":
        try:
            raw = base64.b64decode(text, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ToolMakerError("response body is not valid base64") from exc
        if len(raw) > MAX_BODY_BYTES:
            raise ToolMakerError(f"response body exceeds {MAX_BODY_BYTES} bytes")
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ToolMakerError("response body is not UTF-8") from exc
    elif len(text.encode("utf-8")) > MAX_BODY_BYTES:
        raise ToolMakerError(f"response body exceeds {MAX_BODY_BYTES} bytes")
    try:
        body = _json_loads(text)
    except (json.JSONDecodeError, ValueError, RecursionError) as exc:
        raise ToolMakerError("response body is not finite JSON") from exc
    _check_json_complexity(body)
    return status, body


def _request_parts(request: Any) -> tuple[str, tuple[tuple[str, str], ...]]:
    if not isinstance(request, dict) or not isinstance(request.get("url"), str):
        raise ToolMakerError("request URL is missing")
    try:
        parsed = urlsplit(request["url"])
        invalid = (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username
            or parsed.password
        )
    except ValueError as exc:
        raise ToolMakerError("request URL is invalid") from exc
    if invalid:
        raise ToolMakerError("request URL must be HTTP(S) without user information")
    path = unquote(parsed.path or "/")
    if _CONTROL_RE.search(path):
        raise ToolMakerError("request path contains control characters")
    try:
        pairs = parse_qsl(parsed.query, keep_blank_values=True, max_num_fields=100)
    except ValueError as exc:
        raise ToolMakerError("request query is invalid or has too many fields") from exc
    if any(_CONTROL_RE.search(key) or _CONTROL_RE.search(value) for key, value in pairs):
        raise ToolMakerError("request query contains control characters")
    if any(_sensitive_key(key) for key, _value in pairs):
        raise ToolMakerError("credential-named query parameter")
    if len({key for key, _value in pairs}) != len(pairs):
        raise ToolMakerError("duplicate query parameter")
    return path, tuple(sorted(pairs))


def load_har(path: str | Path) -> HarDocument:
    """Read and normalize a bounded HAR without retaining request credentials."""
    source = Path(path)
    try:
        with source.open("rb") as handle:
            raw = handle.read(MAX_HAR_BYTES + 1)
    except OSError as exc:
        raise ToolMakerError(f"cannot read HAR {source}: {exc}") from exc
    if len(raw) > MAX_HAR_BYTES:
        raise ToolMakerError(f"HAR exceeds {MAX_HAR_BYTES} bytes")
    try:
        document = _json_loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError) as exc:
        raise ToolMakerError(f"HAR is not bounded UTF-8 JSON: {exc}") from exc
    if not isinstance(document, dict) or not isinstance(document.get("log"), dict):
        raise ToolMakerError("HAR log object is missing")
    entries = document["log"].get("entries")
    if not isinstance(entries, list):
        raise ToolMakerError("HAR log.entries is not a list")
    if len(entries) > MAX_ENTRIES:
        raise ToolMakerError(f"HAR has more than {MAX_ENTRIES} entries")

    exchanges: list[Exchange] = []
    issues: list[Issue] = []
    for ordinal, entry in enumerate(entries):
        try:
            if not isinstance(entry, dict) or not isinstance(entry.get("request"), dict):
                raise ToolMakerError("entry request is missing")
            method = entry["request"].get("method")
            if not isinstance(method, str) or not re.fullmatch(r"[A-Za-z]+", method):
                raise ToolMakerError("entry method is invalid")
            if method.upper() != "GET":
                issues.append(Issue(ordinal, "unsupported-method", method.upper()))
                continue
            request_path, query = _request_parts(entry["request"])
            status, body = _response_json(entry.get("response"))
            body, redactions = _sanitize_body(body)
            exchanges.append(Exchange(ordinal, request_path, query, status, body, tuple(redactions)))
        except ToolMakerError as exc:
            issues.append(Issue(ordinal, "withheld-entry", str(exc)))
    return HarDocument(hashlib.sha256(raw).hexdigest(), tuple(exchanges), tuple(issues))


def _shape(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _shape(item) for key, item in sorted(value.items())}
    if isinstance(value, list):
        shapes = {_canonical(_shape(item)) for item in value}
        return {"list": sorted(shapes)}
    return type(value).__name__


def _response_fingerprint(case: Exchange) -> str:
    return _canonical([case.status, case.body])


def _cases(document: HarDocument) -> tuple[list[Case], list[Issue], set[str]]:
    grouped: dict[tuple[str, tuple[tuple[str, str], ...]], list[Exchange]] = {}
    for exchange in document.exchanges:
        grouped.setdefault((exchange.path, exchange.query), []).append(exchange)
    cases: list[Case] = []
    issues: list[Issue] = []
    conflicted: set[str] = set()
    for (path, query), exchanges in sorted(grouped.items()):
        if len({_response_fingerprint(exchange) for exchange in exchanges}) != 1:
            conflicted.add(path)
            issues.append(Issue(exchanges[0].ordinal, "contradictory-response"))
            continue
        first = exchanges[0]
        cases.append(Case(path, query, first.status, first.body, tuple(e.ordinal for e in exchanges)))
    return cases, issues, conflicted


def _routes(cases: list[Case], conflicted: set[str]) -> tuple[list[Route], list[Issue]]:
    by_path: dict[str, list[Case]] = {}
    for case in cases:
        by_path.setdefault(case.path, []).append(case)
    candidates: dict[tuple[str, ...], dict[str, list[Case]]] = {}
    for path, path_cases in by_path.items():
        segments = tuple(segment for segment in path.split("/") if segment)
        if segments:
            candidates.setdefault(segments[:-1], {})[path] = path_cases

    routes: dict[str, Route] = {}
    parameterized_paths: set[str] = set()
    withheld_paths = set(conflicted)
    for parent, paths in sorted(candidates.items()):
        if len(paths) < 2 or not parent or not _collection_word(parent[-1]):
            continue
        if any(path in conflicted for path in paths):
            withheld_paths.update(paths)
            continue
        route_cases = [case for path_cases in paths.values() for case in path_cases]
        if len({case.status for case in route_cases}) != 1:
            continue
        if len({_canonical(_shape(case.body)) for case in route_cases}) != 1:
            continue
        route_path = "/" + "/".join((*parent, "{id}"))
        routes[route_path] = Route(route_path, parent, tuple(route_cases))
        parameterized_paths.update(paths)

    for path, path_cases in by_path.items():
        if path not in parameterized_paths and path not in withheld_paths:
            routes[path] = Route(path, (), tuple(path_cases))
    return list(routes.values()), []


def _collection_word(value: str) -> bool:
    return len(value) > 1 and value.endswith("s") and not value.endswith("ss")


def _singular(value: str) -> str:
    if value.endswith("ies") and len(value) > 3:
        return value[:-3] + "y"
    if value.endswith("s") and not value.endswith("ss"):
        return value[:-1]
    return value


def _slug(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")
    return slug or "root"


def _base_name(route: Route) -> str:
    if route.parameterized:
        return f"get_{_slug(_singular(route.parent[-1]))}"
    last = route.path.rstrip("/").rsplit("/", 1)[-1] or "root"
    prefix = "list" if _collection_word(last) else "get"
    return f"{prefix}_{_slug(last)}"


def _tool_name(route: Route, used: set[str]) -> tuple[str, str]:
    base = _base_name(route)[:MAX_TOOL_NAME].rstrip("_") or "get_root"
    name = base
    suffix = 2
    while name in used:
        ending = f"_{suffix}"
        name = base[:MAX_TOOL_NAME - len(ending)] + ending
        suffix += 1
    used.add(name)
    return name, base


def _arguments(route: Route, case: Case) -> dict[str, str]:
    arguments = dict(case.query)
    if route.parameterized:
        arguments["id"] = case.path.rsplit("/", 1)[-1]
    return arguments


def _schema(route: Route) -> dict[str, Any]:
    cases = [_arguments(route, case) for case in route.cases]
    keys = sorted({key for arguments in cases for key in arguments})
    properties = {
        key: {
            "type": "string",
            "enum": sorted({arguments[key] for arguments in cases if key in arguments}),
        }
        for key in keys
    }
    required = sorted(key for key in keys if all(key in arguments for arguments in cases))
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


def compile_document(document: HarDocument, name: str) -> BuiltBundle:
    """Compile normalized exchanges into a deterministic closed-world bundle."""
    if not isinstance(name, str) or not _NAME_RE.fullmatch(name):
        raise ToolMakerError("bundle name must be 1-64 letters, digits, dots, underscores, or hyphens")
    cases, case_issues, conflicted = _cases(document)
    routes, route_issues = _routes(cases, conflicted)
    if len(routes) > MAX_TOOLS:
        raise ToolMakerError(f"HAR would generate more than {MAX_TOOLS} tools")

    tools: list[dict[str, Any]] = []
    state_tools: dict[str, list[dict[str, Any]]] = {}
    issues = [*document.issues, *case_issues, *route_issues]
    used: set[str] = set()
    for route in sorted(routes, key=lambda item: item.path):
        if route.parameterized and any(key == "id" for case in route.cases for key, _value in case.query):
            issues.append(Issue(route.cases[0].evidence[0], "argument-collision", "id"))
            continue
        tool_name, base = _tool_name(route, used)
        if tool_name != base:
            issues.append(Issue(None, "name-collision", f"{base} -> {tool_name}"))
        route_cases = sorted(route.cases, key=lambda case: (case.path, case.query))
        evidence = sorted({ordinal for case in route_cases for ordinal in case.evidence})
        tools.append({
            "name": tool_name,
            "description": f"Replay observed GET {route.path}; only recorded argument combinations are supported.",
            "method": "GET",
            "path": route.path,
            "parameters": _schema(route),
            "evidence": evidence,
        })
        state_tools[tool_name] = [
            {
                "arguments": _arguments(route, case),
                "status": case.status,
                "body": case.body,
                "evidence": list(case.evidence),
            }
            for case in route_cases
        ]

    redactions = [(exchange.ordinal, pointer) for exchange in document.exchanges for pointer in exchange.redactions]
    manifest = {
        "schema": BUNDLE_SCHEMA,
        "compiler": COMPILER_VERSION,
        "name": name,
        "source": {"sha256": document.sha256},
        "coverage": {"withheld": len(issues), "redactions": len(redactions)},
        "tools": tools,
    }
    state = {"schema": BUNDLE_SCHEMA, "tools": state_tools}
    coverage = _coverage_markdown(name, document.sha256, tools, state_tools, issues, redactions)
    return BuiltBundle(manifest, state, coverage)


def _coverage_markdown(
    name: str,
    sha256: str,
    tools: list[dict[str, Any]],
    state_tools: dict[str, list[dict[str, Any]]],
    issues: list[Issue],
    redactions: list[tuple[int, str]],
) -> str:
    lines = [
        f"# Coverage: {name}",
        "",
        f"Source SHA-256: `{sha256}`",
        "",
        f"Generated tools: {len(tools)}. Withheld findings: {len(issues)}. Redacted fields: {len(redactions)}.",
        "",
        "## Tools",
        "",
    ]
    if tools:
        for tool in tools:
            lines.append(
                f"- `{tool['name']}` — GET {tool['path']}; "
                f"{len(state_tools[tool['name']])} recorded case(s); "
                f"evidence entries {', '.join(str(item) for item in tool['evidence'])}."
            )
    else:
        lines.append("- None.")
    lines.extend(["", "## Withheld and unsupported", ""])
    if issues:
        for issue in sorted(issues, key=lambda item: (-1 if item.ordinal is None else item.ordinal, item.reason, item.detail)):
            where = "bundle" if issue.ordinal is None else f"HAR entry {issue.ordinal}"
            detail = f": {issue.detail}" if issue.detail else ""
            lines.append(f"- {where}: `{issue.reason}`{detail}.")
    else:
        lines.append("- None.")
    lines.extend(["", "## Redactions", ""])
    if redactions:
        for ordinal, pointer in redactions:
            lines.append(f"- HAR entry {ordinal}: `{pointer}`.")
        lines.extend([
            "",
            "Credential-like fields were redacted by name. This is best-effort sanitization,",
            "not proof that arbitrary response data is safe to publish. Review the bundle before sharing.",
        ])
    else:
        lines.append("- None detected by the field-name rules; review response data before sharing.")
    lines.extend([
        "",
        "## Limits",
        "",
        "This bundle replays only the recorded status and JSON body for admitted arguments.",
        "It performs no network access and establishes nothing about unrecorded application behavior.",
        "",
    ])
    return "\n".join(lines)


def write_bundle(document: HarDocument, output: str | Path, name: str) -> BuiltBundle:
    """Write a new bundle directory without replacing existing output."""
    built = compile_document(document, name)
    destination = Path(output)
    if destination.exists():
        raise ToolMakerError(f"output already exists: {destination}")
    parent = destination.parent
    if not parent.is_dir():
        raise ToolMakerError(f"output parent is not a directory: {parent}")
    payloads = {
        "manifest.json": _json_bytes(built.manifest),
        "state.json": _json_bytes(built.state),
        "coverage.md": built.coverage.encode("utf-8"),
    }
    for filename, payload in payloads.items():
        if len(payload) > MAX_BUNDLE_FILE_BYTES:
            raise ToolMakerError(f"generated {filename} exceeds {MAX_BUNDLE_FILE_BYTES} bytes")
    try:
        destination.mkdir()
        for filename, payload in payloads.items():
            write_text_atomic(destination / filename, payload.decode("utf-8"))
    except Exception:
        for filename in payloads:
            try:
                (destination / filename).unlink()
            except OSError:
                pass
        try:
            destination.rmdir()
        except OSError:
            pass
        raise
    return built


def compile_har(source: str | Path, output: str | Path, name: str) -> BuiltBundle:
    """Compile one owner-supplied HAR into a new offline replay bundle."""
    return write_bundle(load_har(source), output, name)


def _read_bundle_json(directory: Path, filename: str) -> dict[str, Any]:
    path = directory / filename
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise BundleError(f"cannot read bundle {filename}: {exc}") from exc
    if len(raw) > MAX_BUNDLE_FILE_BYTES:
        raise BundleError(f"bundle {filename} exceeds {MAX_BUNDLE_FILE_BYTES} bytes")
    try:
        value = _json_loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError) as exc:
        raise BundleError(f"bundle {filename} is not valid JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise BundleError(f"bundle {filename} must contain an object")
    return value


def load_bundle(directory: str | Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """Load and validate the manifest/state consistency of a local bundle."""
    root = Path(directory)
    if not root.is_dir():
        raise BundleError(f"bundle is not a directory: {root}")
    manifest = _read_bundle_json(root, "manifest.json")
    state = _read_bundle_json(root, "state.json")
    if manifest.get("schema") != BUNDLE_SCHEMA or state.get("schema") != BUNDLE_SCHEMA:
        raise BundleError("unsupported bundle schema")
    if not isinstance(manifest.get("name"), str) or not _NAME_RE.fullmatch(manifest["name"]):
        raise BundleError("bundle name is invalid")
    source = manifest.get("source")
    if not isinstance(source, dict) or not isinstance(source.get("sha256"), str) or not _SHA256_RE.fullmatch(source["sha256"]):
        raise BundleError("bundle source identity is invalid")
    tools = manifest.get("tools")
    state_tools = state.get("tools")
    if not isinstance(tools, list) or not isinstance(state_tools, dict):
        raise BundleError("bundle tools are invalid")
    if len(tools) > MAX_TOOLS:
        raise BundleError("bundle exceeds the tool limit")
    names: set[str] = set()
    for tool in tools:
        if not isinstance(tool, dict) or not isinstance(tool.get("name"), str) or not _TOOL_NAME_RE.fullmatch(tool["name"]):
            raise BundleError("bundle contains an invalid tool name")
        name = tool["name"]
        if name in names:
            raise BundleError(f"duplicate tool: {name}")
        names.add(name)
        if tool.get("method") != "GET" or not isinstance(tool.get("path"), str):
            raise BundleError(f"invalid replay operation: {name}")
        if not isinstance(tool.get("parameters"), dict) or not isinstance(tool.get("evidence"), list):
            raise BundleError(f"invalid tool contract: {name}")
        cases = state_tools.get(name)
        if not isinstance(cases, list) or not cases:
            raise BundleError(f"tool has no recorded cases: {name}")
        for case in cases:
            if not isinstance(case, dict) or not isinstance(case.get("arguments"), dict):
                raise BundleError(f"invalid recorded arguments: {name}")
            if any(not isinstance(key, str) or not isinstance(value, str) for key, value in case["arguments"].items()):
                raise BundleError(f"invalid recorded argument types: {name}")
            status = case.get("status")
            if isinstance(status, bool) or not isinstance(status, int) or not 100 <= status <= 599:
                raise BundleError(f"invalid recorded status: {name}")
            if "body" not in case or not isinstance(case.get("evidence"), list):
                raise BundleError(f"invalid recorded response: {name}")
            _check_json_complexity(case["body"])
            if len(_canonical(case["body"]).encode("utf-8")) > MAX_BODY_BYTES:
                raise BundleError(f"recorded response is too large: {name}")
    if set(state_tools) != names:
        raise BundleError("manifest and state tool sets differ")
    return manifest, state


def list_tools(directory: str | Path) -> dict[str, Any]:
    """Return the public tool contracts and coverage counts for a bundle."""
    manifest, _state = load_bundle(directory)
    return {
        "name": manifest["name"],
        "coverage": manifest.get("coverage", {}),
        "tools": [
            {
                "name": tool["name"],
                "description": tool["description"],
                "parameters": tool["parameters"],
                "evidence": tool["evidence"],
            }
            for tool in manifest["tools"]
        ],
    }


def _validate_arguments(tool: dict[str, Any], arguments: dict[str, Any]) -> None:
    schema = tool["parameters"]
    properties = schema.get("properties")
    required = schema.get("required")
    if not isinstance(properties, dict) or not isinstance(required, list):
        raise BundleError(f"invalid parameter schema: {tool['name']}")
    if any(not isinstance(key, str) for key in arguments):
        raise CallRefusal("argument names must be strings")
    unknown = sorted(set(arguments) - set(properties))
    if unknown:
        raise CallRefusal(f"unsupported argument(s): {', '.join(unknown)}")
    missing = sorted(set(required) - set(arguments))
    if missing:
        raise CallRefusal(f"missing required argument(s): {', '.join(missing)}")
    for key, value in arguments.items():
        rule = properties[key]
        if not isinstance(rule, dict) or rule.get("type") != "string" or not isinstance(rule.get("enum"), list):
            raise BundleError(f"invalid argument schema: {tool['name']}.{key}")
        if not isinstance(value, str) or value not in rule["enum"]:
            raise CallRefusal(f"unsupported value for {key}")


def call_tool(directory: str | Path, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Replay one exact recorded case without any network fallback."""
    manifest, state = load_bundle(directory)
    if not isinstance(arguments, dict):
        raise CallRefusal("arguments must be a JSON object")
    tool = next((item for item in manifest["tools"] if item["name"] == name), None)
    if tool is None:
        raise CallRefusal(f"unsupported tool: {name}")
    _validate_arguments(tool, arguments)
    canonical = _canonical(arguments)
    for case in state["tools"][name]:
        if _canonical(case["arguments"]) == canonical:
            return {"status": case["status"], "body": copy.deepcopy(case["body"])}
    raise CallRefusal("argument combination was not recorded")
