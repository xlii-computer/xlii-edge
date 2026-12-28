"""Amazon Bedrock Converse API backend — zero-SDK ``httpx`` adapter
(bedrock-ecosphere B1).

Translates the agent loop's OpenAI-shaped chat-completions request to Bedrock's
unified **Converse** / **ConverseStream** REST endpoints::

    POST https://bedrock-runtime.<region>.amazonaws.com/model/{modelId}/converse
    POST https://bedrock-runtime.<region>.amazonaws.com/model/{modelId}/converse-stream

using Bedrock API keys (``Authorization: Bearer $AWS_BEARER_TOKEN_BEDROCK``)
over plain ``httpx`` — zero ``boto3`` / ``botocore`` dependency — and adapts
the answer back to the OpenAI-shaped response/chunk objects the turn loop,
``WorkerAgent``, the journal, and ``/consult`` already read.

Why Converse instead of only Mantle OpenAI-compat:
* **Unified across every Bedrock model:** Amazon Ergo-1.0, Amazon Nova
  (Premier / Pro / Lite / Micro), Claude on Bedrock, Meta Llama 4, DeepSeek R1,
  Mistral — all share one request/response schema.
* **Explicit prompt caching (``cachePoint``):** Unlocks Amazon Ergo's $0.03/M
  cached input rate (97% discount off $1.00/M) and Claude-on-Bedrock caching,
  reporting ``cacheReadInputTokens`` and ``cacheWriteInputTokens`` directly to
  ``CallStats`` / ``brain_ledger``.
* **Native ``reasoningContent`` replay:** Preserves reasoning blocks (including
  signatures and redacted reasoning) verbatim across multi-turn tool calls via
  :class:`~xlii.chat_backend.ThinkingReplay`, while showing reasoning text only
  when ``thinking_display == "summarized"``.
* **Pure-stdlib AWS binary EventStream decoder:** Parses
  ``application/vnd.amazon.eventstream`` frames incrementally with prelude and
  message CRC-32 validation — no AWS SDK needed.

Security & isolation:
* Honors ``power.assert_live()`` before every call.
* Sends the key ONLY in ``Authorization: Bearer`` (never in URLs or argv) and
  scrubs it via :mod:`xlii.key_scrub` from every error message.
* Never follows HTTP redirects; rejects plain ``http://`` to non-loopback hosts.
* Loopback ``XLII_BEDROCK_BASE`` replaces the origin in tests (pinned to
  ``http://127.0.0.1:9`` in ``tests/conftest.py``); non-loopback values are
  ignored.
"""

from __future__ import annotations

import copy
import json
import os
import re
import struct
import time
import urllib.parse
import uuid
import zlib
from types import SimpleNamespace
from typing import Any, Callable, Iterator, Optional

from xlii.bedrock_caps import (
    DEFAULT_REGION,
    extract_region,
    knob_problem,
    mantle_base_url,
    model_caps,
    normalize_model_id,
    runtime_base_url,
    supports_cache_point,
)
from xlii.chat_backend import (
    CUT_OFF_LINE,
    GIG_CAPABILITIES,
    ChatBackend,
    GigAuth,
    GigError,
    GigQuota,
    GigThrottled,
    ThinkingReplay,
)

DEFAULT_BASE = runtime_base_url(DEFAULT_REGION)
BASE_OVERRIDE_VAR = "XLII_BEDROCK_BASE"
_LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")
_RETRY_STATUSES = frozenset({500, 502, 503, 504})
_MAX_RETRIES = 2
_ERROR_SHOWN = 400
_IMAGE_CAP = 20_000_000
_MAX_FRAME_BYTES = 24 * 1024 * 1024
_SYNTH_PREFIX = "xlii_bdr_"
# Bedrock model IDs may contain dots, colons, hyphens, underscores, slashes (ARN / inference profile).
_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$")
_DATA_URL_RE = re.compile(r"^data:image/(png|jpeg|jpg|webp|gif);base64,(.+)$", re.I | re.S)
_QUOTA_WORDS = re.compile(
    r"quota|billing|payment|credit|balance|limit exceeded|account.*suspended|"
    r"daily.*limit|spend.*limit|insufficient",
    re.I,
)
_CLAUDE_EFFORT_BUDGETS = {"low": 2_048, "medium": 8_192, "high": 24_576}


def scrub(text: str, key: str = "") -> str:
    """Scrub *key* (and its 8-char windows) from *text*."""
    from xlii.key_scrub import scrub as _scrub

    return _scrub(text, [key] if key else [])


def api_base(base_url: str = DEFAULT_BASE) -> str:
    """Validated Bedrock base URL (https, or http to loopback only), with a
    loopback ``XLII_BEDROCK_BASE`` replacing its origin."""
    raw = (base_url or DEFAULT_BASE).strip().rstrip("/")
    u = urllib.parse.urlsplit(raw)
    if u.scheme not in ("http", "https") or not u.hostname or u.username or u.query or u.fragment:
        raise GigError(f"bedrock_native: base_url {raw[:80]!r} is not a plain http(s) URL — not sent")
    if u.scheme == "http" and u.hostname not in _LOOPBACK_HOSTS:
        raise GigError(
            f"bedrock_native: base_url {raw[:80]!r} is plain http to a remote host — "
            "the key would travel in the clear; use https — not sent"
        )
    path = u.path.rstrip("/")
    override = os.environ.get(BASE_OVERRIDE_VAR, "").strip()
    if override:
        try:
            o = urllib.parse.urlsplit(override)
            host, port = o.hostname, o.port
        except ValueError:
            return f"{u.scheme}://{u.netloc}{path}"
        if (
            o.scheme in ("http", "https")
            and host in _LOOPBACK_HOSTS
            and "@" not in o.netloc
            and o.path in ("", "/")
            and not o.query
            and not o.fragment
            and (port is None or 0 < port < 65536)
        ):
            return override.rstrip("/") + path
    return f"{u.scheme}://{u.netloc}{path}"


def compat_base_url(base_url: str = DEFAULT_BASE) -> str:
    """Matching regional Mantle OpenAI-compatible URL for *base_url*."""
    return mantle_base_url(extract_region(base_url))


# --------------------------------------------------------------------------- #
#  AWS Binary EventStream codec (application/vnd.amazon.eventstream)
# --------------------------------------------------------------------------- #


class EventStreamError(ValueError):
    """Malformed or checksum-corrupt AWS EventStream binary frame."""


def encode_eventstream_frame(headers: dict[str, str], payload: bytes) -> bytes:
    """Encode one AWS EventStream binary frame (string headers + bytes payload).

    Useful for unit tests and loopback fake servers; implements the exact
    prelude + headers + payload + CRC-32 layout specified by AWS.
    """
    hdr_parts: list[bytes] = []
    for k, v in headers.items():
        kb = k.encode("utf-8")
        vb = v.encode("utf-8")
        # value_type = 7 (UTF-8 string, uint16 length)
        hdr_parts.append(struct.pack("!B", len(kb)) + kb + struct.pack("!BH", 7, len(vb)) + vb)
    hdr_bytes = b"".join(hdr_parts)
    total_len = 12 + len(hdr_bytes) + len(payload) + 4
    prelude_body = struct.pack("!II", total_len, len(hdr_bytes))
    prelude_crc = zlib.crc32(prelude_body) & 0xFFFFFFFF
    body = prelude_body + struct.pack("!I", prelude_crc) + hdr_bytes + payload
    msg_crc = zlib.crc32(body) & 0xFFFFFFFF
    return body + struct.pack("!I", msg_crc)


def _parse_headers(buf: bytes) -> dict[str, Any]:
    headers: dict[str, Any] = {}
    pos = 0
    end = len(buf)
    while pos < end:
        name_len = buf[pos]
        pos += 1
        if pos + name_len + 1 > end:
            raise EventStreamError("truncated header name")
        name = buf[pos : pos + name_len].decode("utf-8", "replace")
        pos += name_len
        vtype = buf[pos]
        pos += 1
        if vtype == 0:
            val: Any = True
        elif vtype == 1:
            val = False
        elif vtype == 2:
            if pos + 1 > end:
                raise EventStreamError("truncated byte header")
            (val,) = struct.unpack_from("!b", buf, pos)
            pos += 1
        elif vtype == 3:
            if pos + 2 > end:
                raise EventStreamError("truncated short header")
            (val,) = struct.unpack_from("!h", buf, pos)
            pos += 2
        elif vtype == 4:
            if pos + 4 > end:
                raise EventStreamError("truncated int header")
            (val,) = struct.unpack_from("!i", buf, pos)
            pos += 4
        elif vtype == 5:
            if pos + 8 > end:
                raise EventStreamError("truncated long header")
            (val,) = struct.unpack_from("!q", buf, pos)
            pos += 8
        elif vtype == 6:
            if pos + 2 > end:
                raise EventStreamError("truncated bytes header length")
            (vlen,) = struct.unpack_from("!H", buf, pos)
            pos += 2
            if pos + vlen > end:
                raise EventStreamError("truncated bytes header")
            val = buf[pos : pos + vlen]
            pos += vlen
        elif vtype == 7:
            if pos + 2 > end:
                raise EventStreamError("truncated string header length")
            (vlen,) = struct.unpack_from("!H", buf, pos)
            pos += 2
            if pos + vlen > end:
                raise EventStreamError("truncated string header")
            val = buf[pos : pos + vlen].decode("utf-8", "replace")
            pos += vlen
        elif vtype == 8:
            if pos + 8 > end:
                raise EventStreamError("truncated timestamp header")
            (val,) = struct.unpack_from("!q", buf, pos)
            pos += 8
        elif vtype == 9:
            if pos + 16 > end:
                raise EventStreamError("truncated uuid header")
            val = buf[pos : pos + 16]
            pos += 16
        else:
            raise EventStreamError(f"unknown eventstream header type {vtype}")
        headers[name] = val
    return headers


class EventStreamDecoder:
    """Incremental parser for AWS ``application/vnd.amazon.eventstream``."""

    def __init__(self) -> None:
        self._buf = bytearray()

    def feed(self, chunk: bytes) -> Iterator[tuple[dict[str, Any], bytes]]:
        if chunk:
            self._buf.extend(chunk)
        while len(self._buf) >= 12:
            total_len, headers_len, prelude_crc = struct.unpack_from("!III", self._buf, 0)
            expected_prelude = zlib.crc32(memoryview(self._buf)[:8]) & 0xFFFFFFFF
            if prelude_crc != expected_prelude:
                raise EventStreamError("eventstream prelude CRC mismatch")
            if total_len < 16 or total_len > _MAX_FRAME_BYTES:
                raise EventStreamError(f"invalid eventstream frame length {total_len}")
            if 12 + headers_len + 4 > total_len:
                raise EventStreamError(f"invalid eventstream headers length {headers_len}")
            if len(self._buf) < total_len:
                break
            frame = bytes(self._buf[:total_len])
            del self._buf[:total_len]
            (msg_crc,) = struct.unpack_from("!I", frame, total_len - 4)
            expected_msg = zlib.crc32(frame[:-4]) & 0xFFFFFFFF
            if msg_crc != expected_msg:
                raise EventStreamError("eventstream message CRC mismatch")
            headers = _parse_headers(frame[12 : 12 + headers_len])
            payload = frame[12 + headers_len : total_len - 4]
            yield headers, payload

    @property
    def has_trailing_bytes(self) -> bool:
        return bool(self._buf)


# --------------------------------------------------------------------------- #
#  OpenAI <-> Bedrock Converse translation
# --------------------------------------------------------------------------- #


def _cache_point(ttl: str = "5m", model: str = "") -> dict[str, Any]:
    cp: dict[str, Any] = {"type": "default"}
    caps = model_caps(model)
    if ttl == "1h" and caps is not None and caps.supports_cache_ttl_1h:
        cp["ttl"] = "1h"
    return {"cachePoint": cp}


def _call_args(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        parsed = json.loads(str(raw))
    except ValueError:
        return {"raw": str(raw)}
    return parsed if isinstance(parsed, dict) else {"value": parsed}


def _image_part_to_bedrock(url: str) -> dict[str, Any]:
    m = _DATA_URL_RE.match(url.strip())
    if not m:
        if url.strip().lower().startswith("data:"):
            raise GigError(
                f"bedrock_native: unsupported image data URL ({url[:50]!r}) — "
                "PNG, JPEG, WebP, or GIF base64 data URLs only"
            )
        raise GigError(
            f"bedrock_native: remote image URL {url[:60]!r} has no inline Bedrock form — "
            "use a local image attachment (data: URL)"
        )
    fmt = m.group(1).lower()
    if fmt == "jpg":
        fmt = "jpeg"
    b64 = re.sub(r"\s+", "", m.group(2))
    if len(b64) > _IMAGE_CAP:
        raise GigError(
            f"bedrock_native: image is {len(b64):,} bytes base64-encoded — "
            f"over the {_IMAGE_CAP:,}-byte cap"
        )
    return {"image": {"format": fmt, "source": {"bytes": b64}}}


def _content_to_blocks(content: Any) -> list[dict[str, Any]]:
    if content is None:
        return []
    if isinstance(content, str):
        return [{"text": content}] if content else []
    if not isinstance(content, list):
        text = str(content)
        return [{"text": text}] if text else []
    out: list[dict[str, Any]] = []
    for part in content:
        if isinstance(part, str):
            if part:
                out.append({"text": part})
            continue
        if not isinstance(part, dict):
            continue
        kind = str(part.get("type") or "")
        if kind == "text":
            t = str(part.get("text") or "")
            if t:
                out.append({"text": t})
        elif kind == "image_url":
            img = part.get("image_url")
            url = img.get("url") if isinstance(img, dict) else str(img or "")
            out.append(_image_part_to_bedrock(str(url)))
        else:
            raise GigError(f"bedrock_native: content part {kind!r} has no Bedrock mapping — not sent")
    return out


def _system_texts(content: Any) -> list[str]:
    if content is None:
        return []
    if isinstance(content, str):
        return [content] if content else []
    if isinstance(content, list):
        out: list[str] = []
        for part in content:
            if isinstance(part, str) and part:
                out.append(part)
            elif isinstance(part, dict):
                if part.get("type") == "image_url":
                    raise GigError("bedrock_native: a system message carries an image — not sent")
                t = str(part.get("text") or "")
                if t:
                    out.append(t)
        return out
    text = str(content)
    return [text] if text else []


def _kept_blocks(replay: Optional[ThinkingReplay], calls: list[dict[str, Any]]) -> Optional[list[dict[str, Any]]]:
    if replay is None or not calls:
        return None
    key = tuple(str(tc.get("id") or "") for tc in calls)
    hit = replay.get(key)
    if hit is None:
        return None
    blocks, _digest = hit
    # Verify kept toolUse blocks match the history's call names & args.
    kept_uses = [b["toolUse"] for b in blocks if isinstance(b, dict) and "toolUse" in b]
    if len(kept_uses) != len(calls):
        return None
    for ku, tc in zip(kept_uses, calls):
        fn = tc.get("function") or {}
        if ku.get("name") != str(fn.get("name") or ""):
            return None
        if ku.get("input") != _call_args(fn.get("arguments") or "{}"):
            return None
    return copy.deepcopy(blocks)


def _place_tails(
    system: list[dict[str, Any]],
    converse_msgs: list[dict[str, Any]],
    anchors: list[tuple[dict[str, Any], int, str]],
    split: tuple[int, str],
    named: int,
) -> None:
    live = {id(m) for m in converse_msgs}
    placed = [(turn, at, text) for turn, at, text in anchors if id(turn) in live]
    if len(placed) < named:
        system[split[0]] = {"text": split[1]}
        return
    for turn, at, text in sorted(placed, key=lambda a: a[1], reverse=True):
        turn["content"].insert(at, {"text": text})


def openai_messages_to_bedrock(
    messages: list[Any],
    *,
    replay: Optional[ThinkingReplay] = None,
    system_rail: Optional[str] = None,
    system_tails: Optional[dict[str, Any]] = None,
    cache_marks: bool = False,
    cache_ttl: str = "5m",
    model: str = "",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Translate OpenAI-shaped ``messages`` → Bedrock Converse ``(system, messages)``."""
    system: list[dict[str, Any]] = []
    converse_msgs: list[dict[str, Any]] = []
    known_call_ids: set[str] = set()

    tails: Optional[dict[int, str]] = None
    named_tail = ""
    if (
        isinstance(system_tails, dict)
        and system_tails.get("thread")
        and system_rail
        and isinstance(system_rail, str)
    ):
        try:
            tails = {int(k): str(v) for k, v in (system_tails.get("sent") or {}).items() if v}
        except (TypeError, ValueError):
            tails = None
        named_tail = str(system_tails.get("tail") or "")

    split: Optional[tuple[int, str]] = None
    anchors: list[tuple[dict[str, Any], int, str]] = []

    def _add(role: str, blocks: list[dict[str, Any]]) -> None:
        if not blocks:
            return
        if converse_msgs and converse_msgs[-1]["role"] == role:
            converse_msgs[-1]["content"].extend(blocks)
        else:
            converse_msgs.append({"role": role, "content": list(blocks)})

    for i, msg in enumerate(messages):
        if not isinstance(msg, dict):
            continue
        role = msg.get("role")
        if role == "system":
            content = msg.get("content")
            if (
                tails is not None
                and split is None
                and not system
                and isinstance(content, str)
                and content.startswith(str(system_rail))
                and content[len(str(system_rail)) :] == named_tail
            ):
                split = (len(system), content)
                system.append({"text": str(system_rail)})
                continue
            for t in _system_texts(content):
                if t:
                    system.append({"text": t})
        elif role == "user":
            blocks = _content_to_blocks(msg.get("content"))
            _add("user", blocks)
            if split is not None and blocks and i in (tails or {}):
                anchors.append((converse_msgs[-1], len(converse_msgs[-1]["content"]), (tails or {})[i]))
        elif role == "assistant":
            calls = [tc for tc in msg.get("tool_calls") or [] if isinstance(tc, dict)]
            for tc in calls:
                cid = str(tc.get("id") or "")
                if cid:
                    known_call_ids.add(cid)
            kept = _kept_blocks(replay, calls) if calls else None
            if kept is not None:
                _add("assistant", kept)
                continue
            blocks = _content_to_blocks(msg.get("content"))
            for tc in calls:
                fn = tc.get("function") or {}
                cid = str(tc.get("id") or "") or f"{_SYNTH_PREFIX}{uuid.uuid4().hex[:12]}"
                known_call_ids.add(cid)
                blocks.append(
                    {
                        "toolUse": {
                            "toolUseId": cid,
                            "name": str(fn.get("name") or ""),
                            "input": _call_args(fn.get("arguments") or "{}"),
                        }
                    }
                )
            _add("assistant", blocks)
        elif role == "tool":
            cid = str(msg.get("tool_call_id") or "")
            content = msg.get("content")
            text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False, default=str)
            if not cid or cid not in known_call_ids:
                _add("user", [{"text": f"(result of an earlier tool call)\n{text}"}])
                continue
            tr: dict[str, Any] = {
                "toolUseId": cid,
                "content": [{"text": text or "(empty)"}],
                "status": "error" if getattr(msg, "is_error", False) else "success",
            }
            _add("user", [{"toolResult": tr}])

    # Converse requires conversations to start with a user turn.
    while converse_msgs and converse_msgs[0]["role"] != "user":
        converse_msgs.pop(0)

    if split is not None:
        _place_tails(system, converse_msgs, anchors, split, len(tails or {}))

    if cache_marks and supports_cache_point(model):
        if system:
            system.append(_cache_point(cache_ttl, model))
        # Mark the last user message so multi-turn tool loops cache the growing prefix.
        for m in reversed(converse_msgs):
            if m["role"] == "user" and m["content"]:
                m["content"].append(_cache_point(cache_ttl, model))
                break

    return system, converse_msgs


def openai_tools_to_bedrock(
    tools: Any,
    *,
    tool_choice: Any = None,
    cache_marks: bool = False,
    cache_ttl: str = "5m",
    model: str = "",
) -> Optional[dict[str, Any]]:
    """OpenAI ``tools`` + ``tool_choice`` → Bedrock Converse ``toolConfig``."""
    if not tools or not isinstance(tools, list):
        return None
    if tool_choice == "none":
        return None
    specs: list[dict[str, Any]] = []
    for item in tools:
        if not isinstance(item, dict):
            continue
        fn = item.get("function") if item.get("type") == "function" else item
        if not isinstance(fn, dict):
            continue
        name = str(fn.get("name") or "").strip()
        if not name:
            continue
        params = fn.get("parameters")
        if not isinstance(params, dict):
            params = {"type": "object", "properties": {}}
        spec: dict[str, Any] = {
            "name": name,
            "inputSchema": {"json": params},
        }
        desc = str(fn.get("description") or "").strip()
        if desc:
            spec["description"] = desc
        specs.append({"toolSpec": spec})
    if not specs:
        return None
    if cache_marks and supports_cache_point(model):
        specs.append(_cache_point(cache_ttl, model))
    cfg: dict[str, Any] = {"tools": specs}
    if tool_choice == "required":
        cfg["toolChoice"] = {"any": {}}
    elif tool_choice == "auto":
        cfg["toolChoice"] = {"auto": {}}
    elif isinstance(tool_choice, dict):
        fn = tool_choice.get("function") if isinstance(tool_choice.get("function"), dict) else {}
        tname = str(fn.get("name") or tool_choice.get("name") or "").strip()
        if tname:
            cfg["toolChoice"] = {"tool": {"name": tname}}
    return cfg


def usage_to_openai(usage: dict[str, Any], *, cache_ttl: str = "5m") -> SimpleNamespace:
    """Bedrock Converse ``usage`` → OpenAI-shaped usage for ``CallStats`` / ledger."""
    raw_in = int(usage.get("inputTokens") or 0)
    cache_read = int(usage.get("cacheReadInputTokens") or 0)
    cache_write = int(usage.get("cacheWriteInputTokens") or 0)
    out_toks = int(usage.get("outputTokens") or 0)
    prompt_total = raw_in + cache_read + cache_write
    details = SimpleNamespace(cached_tokens=cache_read)
    ns = SimpleNamespace(
        prompt_tokens=prompt_total,
        completion_tokens=out_toks,
        total_tokens=prompt_total + out_toks,
        prompt_tokens_details=details,
    )
    if cache_write > 0:
        ns.xlii_cache_writes = {cache_ttl: cache_write}
    return ns


def _delta_chunk(
    *,
    content: Optional[str] = None,
    reasoning_content: Optional[str] = None,
    tool_calls: Optional[list[Any]] = None,
    finish_reason: Optional[str] = None,
    cut_off: Optional[str] = None,
) -> SimpleNamespace:
    delta = SimpleNamespace(
        content=content,
        reasoning_content=reasoning_content,
        tool_calls=tool_calls,
    )
    choice = SimpleNamespace(index=0, delta=delta, finish_reason=finish_reason)
    chunk = SimpleNamespace(choices=[choice], usage=None)
    if cut_off:
        chunk.cut_off = cut_off
    return chunk


def _map_stop_reason(reason: str, *, where: str, has_calls: bool, max_out: Optional[int]) -> tuple[str, str]:
    """Return ``(openai_finish_reason, cut_off_note)`` or raise GigError on refusal."""
    r = (reason or "").strip().lower()
    if r in ("guardrail_intervened", "content_filtered"):
        raise GigError(f"{where}: response stopped by Bedrock safety filter ({r})")
    if r == "max_tokens":
        if has_calls:
            raise GigError(f"{where}: max_tokens cut off a tool call — raise max_tokens and retry")
        note = f"(cut off: max_tokens {max_out:,} reached)" if max_out else CUT_OFF_LINE
        return "length", note
    if r == "tool_use" or has_calls:
        return "tool_calls", ""
    return "stop", ""


def _transport_errors() -> tuple[tuple[type, ...], tuple[type, ...], tuple[type, ...]]:
    import httpx

    connect = (httpx.ConnectError, httpx.ConnectTimeout)
    timeout = (httpx.ReadTimeout, httpx.WriteTimeout, httpx.PoolTimeout, httpx.TimeoutException)
    transport = (httpx.TransportError,)
    return connect, timeout, transport


def status_error(
    where: str,
    status: int,
    text: str,
    *,
    headers: Any = None,
    key: str = "",
) -> GigError:
    """Map an HTTP status from Bedrock into a typed, key-scrubbed GigError."""
    from xlii.failure_class import retry_after

    clean = scrub((text or "").strip(), key)[:_ERROR_SHOWN]
    after = retry_after(headers)
    if status in (401, 403):
        lead = "the Bedrock API key was refused (401)" if status == 401 else "the Bedrock API key lacks permission (403)"
        return GigAuth(f"{where}: {lead} — {clean}", retry_after=after)
    if status == 429:
        if _QUOTA_WORDS.search(clean):
            return GigQuota(f"{where}: quota spent (429) — {clean}", retry_after=after)
        return GigThrottled(f"{where}: rate limited (429) — {clean}", retry_after=after)
    if status == 402:
        return GigQuota(f"{where}: quota spent (402) — {clean}", retry_after=after)
    return GigError(f"{where}: HTTP {status} — {clean}")


# --------------------------------------------------------------------------- #
#  Backend class
# --------------------------------------------------------------------------- #


class BedrockNativeBackend(ChatBackend):
    """Gig or home brain speaking Amazon Bedrock's native Converse API."""

    kind = "bedrock_native"
    capabilities = GIG_CAPABILITIES
    takes_system_rail = True
    takes_thinking_replay = True
    supports_prefix_cache = True

    def __init__(
        self,
        *,
        label: str,
        model: str,
        api_key: str,
        base_url: str = DEFAULT_BASE,
        temperature: Optional[float] = None,
        cache_marks: bool = True,
        cache_ttl: str = "5m",
        thinking: Optional[str] = None,
        effort: Optional[str] = None,
        thinking_display: Optional[str] = None,
        max_tokens: Optional[int] = None,
        http_client: Any = None,
        timeout_s: float = 300.0,
    ) -> None:
        self.label = label
        self.model = model
        self._api_key = api_key
        self.base_url = (base_url or DEFAULT_BASE).rstrip("/")
        self.temperature = temperature
        self.cache_marks = cache_marks
        self.cache_ttl = cache_ttl
        self.thinking = thinking
        self.effort = effort
        self.thinking_display = thinking_display
        self.max_tokens = max_tokens
        self.last_effort: Optional[str] = None
        self.http_client = http_client
        self.timeout_s = timeout_s
        self._sleep: Callable[[float], None] = time.sleep
        self._replay = ThinkingReplay()

    def sees_images(self) -> Optional[bool]:
        caps = model_caps(self.model)
        if caps is not None:
            return caps.supports_vision
        from xlii.multimodal import model_supports_vision

        return model_supports_vision(self.model)

    def context_window(self, model: str = "") -> Optional[int]:
        caps = model_caps(model or self.model)
        if caps is not None and caps.input_limit:
            return int(caps.input_limit)
        from xlii.session_meter import context_window as meter_window

        return meter_window(model or self.model)

    @property
    def client(self) -> Any:
        from xlii.power import assert_live

        assert_live(what="bedrock converse")
        if self.http_client is None:
            import httpx

            self.http_client = httpx.Client(
                timeout=httpx.Timeout(self.timeout_s, connect=15.0),
                follow_redirects=False,
            )
        return self.http_client

    def _url(self, model: str, *, stream: bool) -> str:
        if not _MODEL_RE.fullmatch(model or ""):
            raise GigError(f"bedrock_native {self.label}: model {str(model)[:80]!r} is not a model id — not sent")
        encoded = urllib.parse.quote(model, safe="")
        verb = "converse-stream" if stream else "converse"
        return f"{api_base(self.base_url)}/model/{encoded}/{verb}"

    def _headers(self, *, stream: bool) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "Accept": "application/vnd.amazon.eventstream" if stream else "application/json",
        }

    def scrub(self, text: str) -> str:
        return scrub(text, self._api_key)

    def _additional_fields(self, model: str) -> Optional[dict[str, Any]]:
        norm = normalize_model_id(model)
        if norm.startswith("anthropic.claude-"):
            if self.thinking == "off":
                return None
            if self.effort and self.effort in _CLAUDE_EFFORT_BUDGETS:
                return {
                    "thinking": {
                        "type": "enabled",
                        "budget_tokens": _CLAUDE_EFFORT_BUDGETS[self.effort],
                    }
                }
            return None
        if self.effort:
            return {"reasoning_effort": self.effort}
        return None

    def _payload(
        self,
        kwargs: dict[str, Any],
        *,
        store: ThinkingReplay,
    ) -> tuple[str, dict[str, Any], Optional[int]]:
        model = str(kwargs.get("model") or self.model).strip()
        where = f"bedrock_native {self.label}/{model}"
        max_out = kwargs.get("max_tokens") or kwargs.get("max_completion_tokens") or self.max_tokens
        if max_out is not None:
            max_out = int(max_out)
        problem = knob_problem(
            model,
            thinking=self.thinking,
            effort=self.effort,
            thinking_display=self.thinking_display,
            max_tokens=max_out,
            temperature=self.temperature,
        )
        if problem:
            raise GigError(f"{where}: {problem} — not sent")

        store.bind((model, self.base_url))
        messages = kwargs.get("messages") or []
        system_rail = kwargs.get("system_rail")
        system_tails = kwargs.get("system_tails")
        system, converse_msgs = openai_messages_to_bedrock(
            messages,
            replay=store,
            system_rail=system_rail,
            system_tails=system_tails,
            cache_marks=self.cache_marks,
            cache_ttl=self.cache_ttl,
            model=model,
        )
        if not converse_msgs:
            raise GigError(f"{where}: no user message to send — not sent")

        body: dict[str, Any] = {"messages": converse_msgs}
        if system:
            body["system"] = system

        tool_cfg = openai_tools_to_bedrock(
            kwargs.get("tools"),
            tool_choice=kwargs.get("tool_choice"),
            cache_marks=self.cache_marks,
            cache_ttl=self.cache_ttl,
            model=model,
        )
        if tool_cfg is not None:
            body["toolConfig"] = tool_cfg

        inf_cfg: dict[str, Any] = {}
        if max_out is not None:
            inf_cfg["maxTokens"] = max_out
        if self.temperature is not None:
            inf_cfg["temperature"] = self.temperature
        if inf_cfg:
            body["inferenceConfig"] = inf_cfg

        extra = self._additional_fields(model)
        if extra:
            body["additionalModelRequestFields"] = extra

        self.last_effort = self.effort
        return model, body, max_out

    def _send(self, model: str, body: dict[str, Any], *, stream: bool) -> Any:
        url = self._url(model, stream=stream)
        headers = self._headers(stream=stream)
        where = f"bedrock_native {self.label}/{model}"
        connect_err, timeout_err, transport_err = _transport_errors()

        for attempt in range(_MAX_RETRIES + 1):
            try:
                req = self.client.build_request("POST", url, headers=headers, json=body)
                resp = self.client.send(req, stream=stream)
            except connect_err as e:
                if attempt < _MAX_RETRIES:
                    self._sleep(0.5 * (attempt + 1))
                    continue
                raise GigError(self.scrub(f"{where}: could not connect — {e}")[:500]) from None
            except timeout_err:
                raise GigError(f"{where}: request timed out") from None
            except transport_err as e:
                raise GigError(self.scrub(f"{where}: transport error ({type(e).__name__}) — {e}")[:500]) from None

            if 300 <= resp.status_code < 400:
                resp.close()
                raise GigError(f"{where}: refused redirect ({resp.status_code}) — not followed")
            if resp.status_code in _RETRY_STATUSES and attempt < _MAX_RETRIES:
                resp.close()
                self._sleep(0.5 * (attempt + 1))
                continue
            if resp.status_code != 200:
                try:
                    raw = resp.read().decode("utf-8", "replace")
                except Exception:
                    raw = ""
                finally:
                    resp.close()
                raise status_error(where, resp.status_code, raw, headers=resp.headers, key=self._api_key)
            return resp
        raise GigError(f"{where}: request failed after retries")  # pragma: no cover

    def create(self, **kwargs: Any) -> Any:
        from xlii.power import assert_live

        assert_live(what="bedrock converse")
        stream = bool(kwargs.pop("stream", False))
        store = kwargs.pop("thinking_replay", None)
        store = store if isinstance(store, ThinkingReplay) else self._replay
        # Drop xAI / OpenAI-only kwargs cleanly
        kwargs.pop("extra_headers", None)
        kwargs.pop("stream_options", None)
        kwargs.pop("temperature", None)

        model, body, max_out = self._payload(kwargs, store=store)
        if stream:
            resp = self._send(model, body, stream=True)
            return self._stream_chunks(resp, model, store, max_out)

        resp = self._send(model, body, stream=False)
        where = f"bedrock_native {self.label}/{model}"
        _connect, timeout_err, transport_err = _transport_errors()
        try:
            raw = resp.read().decode("utf-8", "replace")
        except timeout_err:
            raise GigError(f"{where}: the answer timed out — the reply is incomplete") from None
        except transport_err as e:
            raise GigError(self.scrub(f"{where}: transport error reading answer ({type(e).__name__})")) from None
        finally:
            resp.close()

        try:
            payload = json.loads(raw)
        except ValueError as e:
            raise GigError(self.scrub(f"{where}: unreadable JSON answer — {e}")[:500]) from None
        return self._adapt_response(payload, model, store, max_out)

    def _adapt_response(
        self,
        payload: dict[str, Any],
        model: str,
        store: ThinkingReplay,
        max_out: Optional[int],
    ) -> SimpleNamespace:
        where = f"bedrock_native {self.label}/{model}"
        msg_obj = ((payload.get("output") or {}).get("message") or {})
        blocks = msg_obj.get("content") or []
        text_parts: list[str] = []
        reasoning_parts: list[str] = []
        tool_calls: list[SimpleNamespace] = []
        kept: list[dict[str, Any]] = []
        has_reasoning = False

        for block in blocks:
            if not isinstance(block, dict):
                continue
            kept.append(block)
            if "text" in block:
                text_parts.append(str(block["text"] or ""))
            elif "reasoningContent" in block:
                has_reasoning = True
                rc = block["reasoningContent"]
                if isinstance(rc, dict):
                    rt = rc.get("reasoningText")
                    if isinstance(rt, dict) and rt.get("text"):
                        reasoning_parts.append(str(rt["text"]))
            elif "toolUse" in block:
                tu = block["toolUse"]
                if isinstance(tu, dict):
                    cid = str(tu.get("toolUseId") or f"{_SYNTH_PREFIX}{uuid.uuid4().hex[:12]}")
                    name = str(tu.get("name") or "")
                    args = json.dumps(tu.get("input") if isinstance(tu.get("input"), dict) else {}, ensure_ascii=False)
                    tool_calls.append(
                        SimpleNamespace(
                            id=cid,
                            type="function",
                            function=SimpleNamespace(name=name, arguments=args),
                        )
                    )

        if tool_calls and has_reasoning:
            key = tuple(tc.id for tc in tool_calls)
            store.put(key, kept, "")

        finish, cut_off = _map_stop_reason(
            str(payload.get("stopReason") or "end_turn"),
            where=where,
            has_calls=bool(tool_calls),
            max_out=max_out,
        )
        msg = SimpleNamespace(
            role="assistant",
            content="".join(text_parts) if text_parts else None,
            tool_calls=tool_calls or None,
        )
        if self.thinking_display == "summarized" and reasoning_parts:
            msg.reasoning_content = "".join(reasoning_parts)
        choice = SimpleNamespace(index=0, message=msg, finish_reason=finish)
        usage = usage_to_openai(payload.get("usage") or {}, cache_ttl=self.cache_ttl)
        out = SimpleNamespace(model=model, choices=[choice], usage=usage)
        if cut_off:
            out.cut_off = cut_off
        return out

    def _stream_chunks(
        self,
        resp: Any,
        model: str,
        store: ThinkingReplay,
        max_out: Optional[int],
    ) -> Iterator[SimpleNamespace]:
        where = f"bedrock_native {self.label}/{model}"
        _connect, timeout_err, transport_err = _transport_errors()
        decoder = EventStreamDecoder()
        show_thoughts = self.thinking_display == "summarized"

        kept_blocks: list[dict[str, Any]] = []
        active_blocks: dict[int, dict[str, Any]] = {}
        tool_call_ids: list[str] = []
        tool_index = 0
        has_reasoning = False
        stop_reason = ""
        usage_raw: dict[str, Any] = {}

        try:
            try:
                for raw_bytes in resp.iter_bytes():
                    for headers, payload_bytes in decoder.feed(raw_bytes):
                        msg_type = str(headers.get(":message-type") or "event")
                        if msg_type in ("exception", "error"):
                            exc_type = str(headers.get(":exception-type") or headers.get(":error-code") or "streamError")
                            detail = payload_bytes.decode("utf-8", "replace")
                            if "throttl" in exc_type.lower():
                                raise GigThrottled(self.scrub(f"{where}: {exc_type} — {detail}")[:500])
                            if "accessdenied" in exc_type.lower() or "unauthoriz" in exc_type.lower():
                                raise GigAuth(self.scrub(f"{where}: {exc_type} — {detail}")[:500])
                            raise GigError(self.scrub(f"{where}: {exc_type} — {detail}")[:500])

                        event_type = str(headers.get(":event-type") or "")
                        if not payload_bytes:
                            continue
                        try:
                            ev = json.loads(payload_bytes.decode("utf-8", "replace"))
                        except ValueError:
                            raise GigError(f"{where}: unreadable stream event JSON") from None

                        if event_type == "contentBlockStart":
                            idx = int(ev.get("contentBlockIndex") or 0)
                            start = ev.get("start") or {}
                            if isinstance(start, dict) and "toolUse" in start:
                                tu = start["toolUse"]
                                active_blocks[idx] = {
                                    "kind": "toolUse",
                                    "toolUseId": str(tu.get("toolUseId") or f"{_SYNTH_PREFIX}{uuid.uuid4().hex[:12]}"),
                                    "name": str(tu.get("name") or ""),
                                    "input_parts": [],
                                }
                        elif event_type == "contentBlockDelta":
                            idx = int(ev.get("contentBlockIndex") or 0)
                            delta = ev.get("delta") or {}
                            if not isinstance(delta, dict):
                                continue
                            if "text" in delta:
                                t = str(delta["text"] or "")
                                blk = active_blocks.setdefault(idx, {"kind": "text", "parts": []})
                                blk["parts"].append(t)
                                if t:
                                    yield _delta_chunk(content=t)
                            elif "reasoningContent" in delta:
                                has_reasoning = True
                                rc = delta["reasoningContent"]
                                blk = active_blocks.setdefault(
                                    idx, {"kind": "reasoning", "text_parts": [], "signature": "", "redacted": None}
                                )
                                if isinstance(rc, dict):
                                    if "text" in rc and rc["text"] is not None:
                                        rt = str(rc["text"])
                                        blk["text_parts"].append(rt)
                                        if show_thoughts and rt:
                                            yield _delta_chunk(reasoning_content=rt)
                                    if "signature" in rc and rc["signature"]:
                                        blk["signature"] = str(rc["signature"])
                                    if "redactedContent" in rc and rc["redactedContent"] is not None:
                                        blk["redacted"] = rc["redactedContent"]
                            elif "toolUse" in delta:
                                tu = delta["toolUse"]
                                if isinstance(tu, dict) and "input" in tu:
                                    blk = active_blocks.get(idx)
                                    if blk and blk.get("kind") == "toolUse":
                                        blk["input_parts"].append(str(tu["input"] or ""))
                        elif event_type == "contentBlockStop":
                            idx = int(ev.get("contentBlockIndex") or 0)
                            blk = active_blocks.pop(idx, None)
                            if not blk:
                                continue
                            kind = blk["kind"]
                            if kind == "text":
                                kept_blocks.append({"text": "".join(blk["parts"])})
                            elif kind == "reasoning":
                                if blk["redacted"] is not None:
                                    kept_blocks.append({"reasoningContent": {"redactedContent": blk["redacted"]}})
                                else:
                                    rt_obj: dict[str, Any] = {"text": "".join(blk["text_parts"])}
                                    if blk["signature"]:
                                        rt_obj["signature"] = blk["signature"]
                                    kept_blocks.append({"reasoningContent": {"reasoningText": rt_obj}})
                            elif kind == "toolUse":
                                raw_args = "".join(blk["input_parts"]) or "{}"
                                parsed_input = _call_args(raw_args)
                                normalized_args = json.dumps(parsed_input, ensure_ascii=False)
                                cid = blk["toolUseId"]
                                name = blk["name"]
                                kept_blocks.append(
                                    {"toolUse": {"toolUseId": cid, "name": name, "input": parsed_input}}
                                )
                                tool_call_ids.append(cid)
                                tc_delta = SimpleNamespace(
                                    index=tool_index,
                                    id=cid,
                                    type="function",
                                    function=SimpleNamespace(name=name, arguments=normalized_args),
                                )
                                tool_index += 1
                                yield _delta_chunk(tool_calls=[tc_delta])
                        elif event_type == "messageStop":
                            stop_reason = str(ev.get("stopReason") or "")
                        elif event_type == "metadata":
                            if isinstance(ev.get("usage"), dict):
                                usage_raw = ev["usage"]
            except EventStreamError as e:
                raise GigError(f"{where}: corrupt binary stream ({e}) — the reply is incomplete") from None
            except timeout_err:
                raise GigError(f"{where}: the stream timed out — the reply is incomplete") from None
            except transport_err as e:
                raise GigError(
                    self.scrub(f"{where}: the stream broke ({type(e).__name__}) — the reply is incomplete")
                ) from None

            if decoder.has_trailing_bytes:
                raise GigError(f"{where}: stream ended with truncated binary frame — the reply is incomplete")
            if not stop_reason:
                raise GigError(f"{where}: stream ended without a stopReason — the reply is incomplete")

            finish, cut_off = _map_stop_reason(
                stop_reason,
                where=where,
                has_calls=bool(tool_call_ids),
                max_out=max_out,
            )
            if tool_call_ids and has_reasoning:
                store.put(tuple(tool_call_ids), kept_blocks, "")

            yield _delta_chunk(finish_reason=finish, cut_off=cut_off or None)
            yield SimpleNamespace(
                choices=[],
                usage=usage_to_openai(usage_raw, cache_ttl=self.cache_ttl),
            )
        finally:
            resp.close()
