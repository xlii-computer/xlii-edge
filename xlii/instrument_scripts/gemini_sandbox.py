"""Gemini's platform tools — the ``gemini-sandbox`` stock card
(xlii/stock_plugins/gemini-sandbox.md, proposals/google-ecosphere.md §3.1).

``python -m xlii.instrument_scripts.gemini_sandbox <verb> …``, one request to
Google's ``generateContent`` (``https://generativelanguage.googleapis.com/
v1beta/models/<model>:generateContent``) on the owner's Gemini key:

* ``exec`` runs the seat's EXACT Python (on stdin, never argv) in Google's
  remote code-execution sandbox (``tools: [{code_execution: {}}]``). Google has
  no bare "run this" endpoint — a Gemini model drives the tool — so the
  answer is checked: every ``executableCode`` part must be the code that was
  sent, compared after only trailing whitespace and line endings are
  normalised (:func:`same_code`). Anything else is refused with
  :data:`VERBATIM_REFUSAL` and neither output is shown. An optional ``data``
  file (CSV, TSV, JSON or text, at most :data:`DATA_MAX`) rides the request
  inline; a PNG the sandbox draws can be saved as a NEW ``chart`` file.
* ``ground`` answers a question with Google Search grounding
  (``tools: [{google_search: {}}]``): the answer, the searches Google ran, the
  sources (title, uri) and whether Google sent its Search suggestions entry
  point — its terms ask that it be shown with a grounded answer.
* ``ground-url`` adds up to :data:`URLS_MAX` public http(s) pages for Google
  to read (``url_context`` beside ``google_search``); a page with credentials
  in it, a non-http scheme or a local/private host is refused before anything
  is sent, and a seat's pages carry no query and no fragment. It is the
  owner's line (``plan: true``, :func:`preview_line` shows every page) or a
  spend grant's.

Who spends (review fold 2026-10-18): with the owner present a seat plays
``exec`` and ``ground`` itself; on a turn no owner can answer only under a
spend grant, at :func:`price_usd` (``SPENDING_ACTIONS``,
``instrument_run.spending_action``). A refusal after Google answered exits 3
(:func:`billed`): the call was paid, so a grant counts it.

Every verb needs the house LIVE (``power.assert_live``) and the key, which is
read inside this process from the vault namespace the gigwork ``gemini``
preset uses (``gig`` · ``GEMINI_API_KEY``, the environment second — the
preset's own rule, ``chat_backend.resolve_gig_key``), sent only as the
``x-goog-api-key`` header (never in the URL, never in argv) and scrubbed, with
any 8-character piece of it, from every line this script prints. The host is
fixed; ``XLII_GEMINI_BASE`` overrides it only for a loopback address (the
test suite's dead port, tests/conftest.py). Every answer is strangers' words:
the card marks each action ``untrusted_output`` and the door fences it.
"""

from __future__ import annotations

import base64
import hashlib
import http.client
import ipaddress
import json
import os
import re
import socket
import stat
import struct
import sys
import tokenize
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Optional

from xlii.instrument_scripts import (
    MAX_PIXELS,
    MAY_HAVE_BEEN_SENT,
    Parser,
    Refusal,
    SentUnknown,
    dest_file,
    input_file,
    play,
)

HOST = "generativelanguage.googleapis.com"
BASE = f"https://{HOST}"
BASE_OVERRIDE_VAR = "XLII_GEMINI_BASE"
_LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")
API_PATH = "/v1beta/models/{model}:generateContent"
KEY_HEADER = "x-goog-api-key"
KEY_PROVIDER = "gemini"                 # chat_backend.GIG_PRESETS — the same key, the same slot
KEY_DOOR = "https://aistudio.google.com/apikey"

# The models the card sends to, with Google's list price per million tokens
# (input, output — thinking counts as output), read off PRICE_SOURCE in
# PRICE_READ; every figure is an estimate and says so. The card repeats the
# default (a test holds the two together).
DEFAULT_MODEL = "gemini-3.8-flash"
MODELS: dict[str, tuple[float, float]] = {
    "gemini-3.8-flash": (0.75, 3.75),     # list price through 2026-12-31 (xlii/gemini_caps.py)
    "gemini-2.5-flash": (0.30, 2.50),     # 2.5: still served to existing accounts, retired for new ones (2026-11)
    "gemini-2.5-flash-lite": (0.10, 0.40),
    "gemini-2.5-pro": (1.25, 10.00),
}
NO_THINKING = frozenset({"gemini-2.5-flash", "gemini-2.5-flash-lite"})   # thinkingBudget 0 is allowed here
PRICE_SOURCE = "https://ai.google.dev/gemini-api/docs/pricing"
PRICE_READ = "2025-06"
# A call's price ahead of the call (``price_usd`` — what a spend grant
# reserves and a ground-url preview shows): an upper estimate, never a quote.
# The prompt's own overhead, the answer, one page url_context reads, and
# Search grounding's fee per grounded prompt past Google's free daily
# allowance ($35 per 1,000 on that list), charged as if past it.
EST_PROMPT_TOKENS = 2_000
EST_ANSWER_TOKENS = 2_000
EST_PAGE_TOKENS = 20_000
GROUNDING_USD = 0.035
KEY_SHAPE = re.compile(r"[A-Za-z0-9_-]{8,256}")

CODE_MAX = 64 << 10                     # bytes of code
QUESTION_MAX = 8000                     # characters of a question
DATA_MAX = 256 << 10                    # bytes of a data file sent inline
DATA_TYPES = {".csv": "text/csv", ".tsv": "text/tab-separated-values",
              ".json": "application/json", ".txt": "text/plain"}
CHART_MAX = 10 << 20                    # bytes of a chart PNG
ANSWER_READ_MAX = 24 << 20              # bytes of Google's answer read (an inline PNG rides it)
OUTPUT_MAX = 16_000                     # characters of the sandbox's output shown
ANSWER_MAX = 16_000                     # characters of a grounded answer shown
SOURCES_MAX = 20
QUERIES_MAX = 10
URLS_MAX = 20                           # Google's url_context reads at most 20 per request
URL_LEN_MAX = 2048
REQUEST_TIMEOUT = 110                   # seconds; the card's door waits 150
SERVER_SHOWN = 300
SECRET_PIECE = 8
PNG_SIG = b"\x89PNG\r\n\x1a\n"

VERBATIM_REFUSAL = "the sandbox ran different code than was sent — no result"

# A stranger's words as data (instruments G3 L5): the code and the question are
# parsed here and sent, never opened as a path on this box.
DATA_PARAMS = {"exec": ("code",), "ground": ("question",)}

_SECRETS: list[str] = []


# --------------------------------------------------------------------------- #
#  words that leave this process
# --------------------------------------------------------------------------- #

# It sends model traffic: a DARK house refuses it before it starts
# (instrument_run.dark_refusal, security audit 2026-11 rank 9).
MODEL_TRAFFIC = True


def _secret_forms(secret: str) -> list[str]:
    """The key and its base64 forms (``xlii.key_scrub.secret_forms``)."""
    from xlii.key_scrub import secret_forms

    return secret_forms(secret)


def _windows() -> set[str]:
    from xlii.key_scrub import windows

    return windows(_SECRETS)


def scrub(text: str) -> str:
    """*text* with the key gone: every run of characters covered by any
    :data:`SECRET_PIECE`-character window of the key — or of its base64 —
    compared without case, replaced by ``[secret]``. A cut, a lower-cased
    echo, a piece from the middle, two halves around a ``%0A``: no eight
    characters of it survive. (The one implementation, shared with the gemini
    brain: ``xlii.key_scrub``.)"""
    from xlii.key_scrub import scrub as _scrub

    return _scrub(text, _SECRETS)


def clean(text: Any, limit: int) -> str:
    """One printable line: scrubbed FIRST, control and format characters
    dropped, whitespace collapsed, at most *limit* characters."""
    s = text.decode("utf-8", "replace") if isinstance(text, (bytes, bytearray)) else str(text or "")
    s = scrub(s)
    s = "".join(c for c in s if unicodedata.category(c) not in ("Cc", "Cf", "Zl", "Zp") or c in " \t")
    s = " ".join(s.split())
    return s if len(s) <= limit else s[: limit - 1] + "…"


def block(text: Any, limit: int) -> str:
    """Many lines kept as lines: scrubbed, every control and format character
    but the newline and the tab dropped (no escape sequence, no bidi
    override), at most *limit* characters, the cut said."""
    s = scrub(str(text or "")).replace("\r\n", "\n").replace("\r", "\n")
    s = "".join(c for c in s if c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cf", "Zl", "Zp", "Co"))
    s = s.rstrip()
    if len(s) > limit:
        s = s[:limit].rstrip() + f"\n… (cut at {limit:,} characters)"
    return s


def quoted(text: Any, limit: int) -> str:
    return '"' + clean(text, limit).replace("\\", "\\\\").replace('"', '\\"') + '"'


# --------------------------------------------------------------------------- #
#  the key, the house, the host
# --------------------------------------------------------------------------- #

def key_env() -> str:
    """The key's name — the gigwork gemini preset's ``api_key_env``."""
    from xlii.chat_backend import GIG_PRESETS

    return str(GIG_PRESETS[KEY_PROVIDER]["api_key_env"])


def key_howto() -> str:
    from xlii.chat_backend import GIG_VAULT_NS

    env = key_env()
    return (f"no Gemini API key — store it once: `xlii auth set {GIG_VAULT_NS} {env}` in a terminal (it asks, "
            f"hidden), or the keys panel (keys:// · {GIG_VAULT_NS} {env}), or this card's set-key form; "
            f"a key comes from {KEY_DOOR}. Nothing was sent.")


def api_key() -> str:
    """The key the gigwork gemini preset reads: the vault's ``gig`` namespace
    first, the environment second. Never from argv."""
    try:
        from xlii.chat_backend import resolve_gig_key

        key = str(resolve_gig_key(KEY_PROVIDER, key_env()) or "").strip()
    except Exception as e:  # noqa: BLE001 — an unreadable vault is the reason
        raise Refusal(f"{key_howto()} ({clean(e, 120)})") from None
    if not key:
        raise Refusal(key_howto())
    _SECRETS.append(key)
    if not KEY_SHAPE.fullmatch(key):
        raise Refusal("the stored Gemini key is not a key (8 to 256 letters, digits, - or _) — store it again: "
                      f"`xlii auth set gig {key_env()}`. Nothing was sent.")
    return key


def assert_live(what: str) -> None:
    from xlii.power import HouseDark
    from xlii.power import assert_live as _live

    try:
        _live(what=what)
    except HouseDark as e:
        raise Refusal(f"{e} — nothing was sent") from None


def api_base() -> str:
    """Google's host — or a loopback ``XLII_GEMINI_BASE`` (the test suite's
    dead port), never any other override: http(s), a loopback host, a port
    that is a port, and nothing else — no user, no path, no query, no
    fragment. The key follows no other host."""
    raw = os.environ.get(BASE_OVERRIDE_VAR, "").strip()
    if raw:
        try:
            u = urllib.parse.urlsplit(raw)
            host, port = u.hostname, u.port
        except ValueError:
            return BASE
        plain = (u.scheme in ("http", "https") and host in _LOOPBACK_HOSTS and "@" not in u.netloc
                 and u.path in ("", "/") and not u.query and not u.fragment and "?" not in raw and "#" not in raw
                 and (port is None or 0 < port < 65536))
        if plain:
            return raw.rstrip("/")
    return BASE


def check_model(raw: Any) -> str:
    model = str(raw or DEFAULT_MODEL).strip()
    if model not in MODELS:
        raise Refusal(f"model is one of {', '.join(MODELS)}, got {clean(model, 60)!r}")
    return model


def client_id() -> str:
    try:
        from xlii import __version__
    except Exception:  # noqa: BLE001
        __version__ = "unknown"
    return f"xlii/{__version__}"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        raise Refusal(f"{HOST} redirected the request ({code}) — refused: the key follows no redirect")


def _server_words(e: urllib.error.HTTPError) -> str:
    try:
        raw = e.read(8192) or b""
    except Exception:  # noqa: BLE001
        raw = b""
    try:
        err = json.loads(raw.decode("utf-8", "replace")).get("error") or {}
        said = " ".join(str(x) for x in (err.get("status"), err.get("message")) if x)
    except Exception:  # noqa: BLE001
        said = raw.decode("utf-8", "replace")
    return quoted(said, SERVER_SHOWN) if said.strip() else "(no reason given)"


def _read_capped(resp: Any) -> bytes:
    chunks: list[bytes] = []
    got = 0
    while True:
        chunk = resp.read(1 << 20)
        if not chunk:
            break
        chunks.append(chunk)
        got += len(chunk)
        if got > ANSWER_READ_MAX:
            raise Refusal(f"{HOST} sent more than {ANSWER_READ_MAX >> 20} MiB — not read")
    return b"".join(chunks)


def generate(model: str, body: dict[str, Any], key: str) -> dict[str, Any]:
    """POST *body* to the model's ``generateContent``: the key in the
    ``x-goog-api-key`` header only, no redirect followed. The parsed answer,
    or a refusal: one Google answered (an HTTP error), one that never left
    (no route), or :class:`SentUnknown` when the answer was lost after the
    request may have gone (a timeout, a dropped connection)."""
    base = api_base()
    url = base + API_PATH.format(model=urllib.parse.quote(model, safe=".-_"))
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST", headers={
        KEY_HEADER: key, "Content-Type": "application/json", "User-Agent": client_id()})
    handlers: list[Any] = [_NoRedirect()]
    if base != BASE:
        handlers.append(urllib.request.ProxyHandler({}))     # a loopback base is never proxied
    opener = urllib.request.build_opener(*handlers)
    host = urllib.parse.urlsplit(base).hostname or HOST
    try:
        with opener.open(req, timeout=REQUEST_TIMEOUT) as resp:
            raw = _read_capped(resp)
    except Refusal:
        raise
    except urllib.error.HTTPError as e:
        raise Refusal(f"Gemini answered HTTP {e.code}: {_server_words(e)}") from None
    except urllib.error.URLError as e:
        reason = getattr(e, "reason", e)
        if isinstance(reason, (ConnectionRefusedError, socket.gaierror)):
            raise Refusal(f"cannot reach {host}: {clean(reason, 160)} — nothing was sent") from None
        raise SentUnknown(f"no answer from {host}: {clean(reason, 160)}") from None
    except (TimeoutError, ConnectionError, http.client.HTTPException, OSError) as e:
        raise SentUnknown(f"no answer from {host}: {clean(e, 160)}") from None
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise billed(f"{host} answered something that is not JSON — no result") from None
    if not isinstance(payload, dict):
        raise billed(f"{host} answered something that is not an object — no result")
    return payload


# --------------------------------------------------------------------------- #
#  reading Google's answer
# --------------------------------------------------------------------------- #

def _get(d: Any, *names: str) -> Any:
    """The first of *names* in *d* (REST answers in camelCase; snake_case is read too)."""
    if not isinstance(d, dict):
        return None
    for n in names:
        if n in d:
            return d[n]
    return None


def billed(why: str) -> SentUnknown:
    """A refusal after Google answered: the call was made and billed, so a
    spend grant's door settles it, never releases it (exit 3)."""
    return SentUnknown(f"{why} (Google answered, so the call was billed — {MAY_HAVE_BEEN_SENT})")


def first_candidate(payload: dict[str, Any]) -> dict[str, Any]:
    feedback = _get(payload, "promptFeedback", "prompt_feedback")
    blocked = _get(feedback, "blockReason", "block_reason")
    if blocked:
        raise billed(f"Gemini blocked the request: {clean(blocked, 60)} — no result")
    cands = payload.get("candidates")
    if not isinstance(cands, list) or not cands or not isinstance(cands[0], dict):
        raise billed("Gemini sent no answer (no candidates) — no result")
    return cands[0]


def parts_of(cand: dict[str, Any]) -> list[dict[str, Any]]:
    parts = _get(_get(cand, "content"), "parts")
    return [p for p in parts if isinstance(p, dict)] if isinstance(parts, list) else []


def answer_text(parts: list[dict[str, Any]]) -> str:
    """The model's words: its text parts, never a thought."""
    return "".join(str(p.get("text") or "") for p in parts
                   if isinstance(p.get("text"), str) and not p.get("thought"))


def tokens_line(model: str, payload: dict[str, Any], *, grounded: bool = False) -> str:
    usage = _get(payload, "usageMetadata", "usage_metadata")
    if not isinstance(usage, dict):
        return "tokens: not reported"

    def n(*names: str) -> int:
        v = _get(usage, *names)
        return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0 else 0

    inp = n("promptTokenCount", "prompt_token_count") + n("toolUsePromptTokenCount", "tool_use_prompt_token_count")
    out = n("candidatesTokenCount", "candidates_token_count") + n("thoughtsTokenCount", "thoughts_token_count")
    per_in, per_out = MODELS[model]
    usd = inp / 1e6 * per_in + out / 1e6 * per_out
    extra = "; grounding is priced per prompt past Google's free daily allowance" if grounded else ""
    return (f"tokens: {inp:,} in · {out:,} out · est. ${usd:.4f} "
            f"(Google's list price read {PRICE_READ}, {PRICE_SOURCE}{extra})")


# --------------------------------------------------------------------------- #
#  exec — the verbatim check
# --------------------------------------------------------------------------- #

def prepared(code: str) -> str:
    """The code as sent: its line endings as ``\\n`` and its leading and
    trailing blank lines dropped (nothing Python reads); every other byte
    as the seat wrote it."""
    lines = code.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines)


_LINE_END_BLANKS = " \t"


def _lines(code: str) -> str:
    return str(code).replace("\r\n", "\n").replace("\r", "\n")


def normalised(code: str) -> str:
    """The comparison's form: line endings as ``\\n``, each line's trailing
    spaces and tabs and the trailing blank lines dropped — nothing else (a
    form feed, a no-break space, U+3000 stay)."""
    lines = [ln.rstrip(_LINE_END_BLANKS) for ln in _lines(code).split("\n")]
    while lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines)


def _tokens(code: str) -> Optional[list[tuple[int, str]]]:
    """Python's own token stream of *code* (type and text, no positions),
    or None when it does not tokenize."""
    import io as _io

    try:
        return [(t.type, t.string.rstrip(_LINE_END_BLANKS) if t.type == tokenize.COMMENT else t.string)
                for t in tokenize.generate_tokens(_io.StringIO(code + "\n").readline)]
    except (tokenize.TokenError, SyntaxError, IndentationError, ValueError):
        return None


def same_code(sent: str, ran: str) -> bool:
    """*ran* is *sent*: equal once line endings are ``\\n`` and the trailing
    blank lines dropped; or, where they differ only in spaces and tabs at
    line ends, only when Python reads the two as the same tokens — trailing
    spaces inside a triple-quoted string, or after a backslash, change what
    the program is, and refuse."""
    a, b = _lines(sent), _lines(ran)
    a_t, b_t = a.rstrip("\n"), b.rstrip("\n")
    if a_t == b_t:
        return True
    if normalised(a) != normalised(b):
        return False
    ta, tb = _tokens(a_t), _tokens(b_t)
    return ta is not None and ta == tb


def fence_for(code: str) -> str:
    """A Markdown fence longer than any run of backticks in *code*."""
    longest = run = 0
    for c in code:
        run = run + 1 if c == "`" else 0
        longest = max(longest, run)
    return "`" * max(3, longest + 1)


def exec_prompt(code: str, data_name: str = "", data_type: str = "") -> str:
    fence = fence_for(code)
    attached = (f"One file is attached: {data_name} ({data_type}). The code reads it itself.\n"
                if data_name else "")
    return ("Run the Python code below with the code execution tool exactly as written: once, unchanged — "
            "do not fix, reformat, shorten or add to it, and run no other code. If it raises, do not retry: "
            "the error is the result. Reply with nothing else.\n"
            f"{attached}\n{fence}python\n{code}\n{fence}\n")


def exec_body(code: str, model: str, data: Optional[tuple[str, str, bytes]] = None) -> dict[str, Any]:
    parts: list[dict[str, Any]] = [{"text": exec_prompt(code, *(data[:2] if data else ("", "")))}]
    if data:
        parts.append({"inlineData": {"mimeType": data[1], "data": base64.b64encode(data[2]).decode("ascii")}})
    return {"contents": [{"role": "user", "parts": parts}],
            "tools": [{"code_execution": {}}],
            "generationConfig": _generation(model)}


def _generation(model: str) -> dict[str, Any]:
    gen: dict[str, Any] = {"temperature": 0}
    if model in NO_THINKING:
        gen["thinkingConfig"] = {"thinkingBudget": 0}
    return gen


def _part_codes(p: dict[str, Any]) -> list[Any]:
    return [p[k] for k in ("executableCode", "executable_code") if k in p]


def _part_results(p: dict[str, Any]) -> list[Any]:
    return [p[k] for k in ("codeExecutionResult", "code_execution_result") if k in p]


def runs_of(parts: list[dict[str, Any]]) -> Optional[list[tuple[dict[str, Any], dict[str, Any]]]]:
    """Each ``executableCode`` part with the one ``codeExecutionResult`` that
    follows it, in order — or None when the answer does not read as such
    pairs: a result before any code or after its code's result, a code with
    no result before the next, a part carrying two codes (camelCase and
    snake_case) or a code and a result, a thought that carries either."""
    runs: list[tuple[dict[str, Any], Optional[dict[str, Any]]]] = []
    for p in parts:
        codes, results = _part_codes(p), _part_results(p)
        if not codes and not results:
            continue
        if p.get("thought") or len(codes) + len(results) != 1:
            return None
        if codes:
            if not isinstance(codes[0], dict) or (runs and runs[-1][1] is None):
                return None
            runs.append((codes[0], None))
        else:
            if not isinstance(results[0], dict) or not runs or runs[-1][1] is not None:
                return None
            runs[-1] = (runs[-1][0], results[0])
    if any(r is None for _c, r in runs):
        return None
    return [(c, r) for c, r in runs if r is not None]


def checked_run(sent: str, parts: list[dict[str, Any]]) -> tuple[dict[str, Any], int]:
    """The result of the code that was sent, and how many times it ran — or
    :data:`VERBATIM_REFUSAL` when ANY code the sandbox ran is not the code
    sent (:func:`same_code`), is not declared Python, or the answer does not
    read as code-then-result pairs (:func:`runs_of`)."""
    if not any(_part_codes(p) or _part_results(p) for p in parts):
        raise billed("the sandbox ran nothing (the model answered without running the code) — no result")
    runs = runs_of(parts)
    if runs is None:
        raise billed(VERBATIM_REFUSAL)
    for code, _result in runs:
        lang = str(_get(code, "language") or "").upper()
        if lang != "PYTHON" or not isinstance(code.get("code"), str) or not same_code(sent, code["code"]):
            raise billed(VERBATIM_REFUSAL)
    return runs[0][1], len(runs)


def png_size(data: bytes) -> Optional[tuple[int, int]]:
    if len(data) < 24 or data[:8] != PNG_SIG or data[12:16] != b"IHDR":
        return None
    return struct.unpack(">II", data[16:24])


def charts_of(parts: list[dict[str, Any]]) -> list[bytes]:
    out: list[bytes] = []
    for p in parts:
        inline = _get(p, "inlineData", "inline_data")
        if not isinstance(inline, dict):
            continue
        if str(_get(inline, "mimeType", "mime_type") or "").lower() != "image/png":
            continue
        raw = inline.get("data")
        if not isinstance(raw, str) or len(raw) > (CHART_MAX // 3 + 1) * 4:
            continue
        try:
            out.append(base64.b64decode(raw, validate=True))
        except ValueError:
            continue
    return out


# --------------------------------------------------------------------------- #
#  the files: a data file in, a chart out — a seat's own area only
# --------------------------------------------------------------------------- #

def _is_owner(seat: str) -> bool:
    from xlii.project_paths import seat_slug

    return seat_slug(str(seat or "")) == "owner"


def _area_refusal(path: str, seat: str, desk: str, what: str) -> str:
    from xlii.instrument_scripts.sqlite_read import in_own_area
    from xlii.project_paths import seat_slug
    from xlii.seat_caps import SEAT_AREA_HINT

    if _is_owner(seat) or in_own_area(path, seat, desk):
        return ""
    own = seat_slug(str(seat or "")) or "<seat>"
    return (f"{what} is not in {seat or 'an unnamed caller'}'s own area — a seat sends and keeps files only "
            f"in its own ({SEAT_AREA_HINT.replace('<seat>', own)}); nothing was sent")


def _fd_path(fd: int) -> str:
    try:
        where = os.readlink(f"/proc/self/fd/{fd}")
    except OSError:
        return ""
    return where if where.startswith(os.sep) else ""


def read_data(raw: str, seat: str, desk: str) -> tuple[str, str, bytes]:
    """The data file: a CSV, TSV, JSON or text file of at most
    :data:`DATA_MAX` bytes, UTF-8 with no NUL; a regular file, not a link,
    opened once (``O_NOFOLLOW``) and read from that descriptor; a seat's only
    in its own area and with one name (the owner names any)."""
    suffix = os.path.splitext(str(raw))[1].lower()
    if suffix not in DATA_TYPES:
        raise Refusal(f"data is a {', '.join(DATA_TYPES)} file, got {clean(raw, 120)}")
    p = input_file(raw)
    if os.path.islink(p):
        raise Refusal(f"data {clean(raw, 120)} is a link — name the file itself")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(os.path.realpath(p), flags)
    except OSError as e:
        raise Refusal(f"cannot read {clean(raw, 120)}: {e.strerror}") from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise Refusal(f"data {clean(raw, 120)} is not a regular file")
        where = _fd_path(fd) or os.path.realpath(p)
        why = _area_refusal(where, seat, desk, f"data {clean(raw, 120)}")
        if why:
            raise Refusal(why)
        if not _is_owner(seat) and st.st_nlink != 1:
            raise Refusal(f"data {clean(raw, 120)} has {st.st_nlink} names (a hard link) — copy it into your area")
        if st.st_size > DATA_MAX:
            raise Refusal(f"data is at most {DATA_MAX // 1024} KiB, {clean(raw, 120)} is {st.st_size:,} bytes "
                          "— nothing was sent")
        with os.fdopen(os.dup(fd), "rb") as fh:
            body = fh.read(DATA_MAX + 1)
    finally:
        os.close(fd)
    if len(body) > DATA_MAX:
        raise Refusal(f"data is at most {DATA_MAX // 1024} KiB — nothing was sent")
    if b"\x00" in body:
        raise Refusal(f"data {clean(raw, 120)} is not text (a NUL byte) — nothing was sent")
    try:
        body.decode("utf-8")
    except UnicodeDecodeError:
        raise Refusal(f"data {clean(raw, 120)} is not UTF-8 text — nothing was sent") from None
    return os.path.basename(str(raw)), DATA_TYPES[suffix], body


class ChartDest:
    """Where a chart is kept: its folder opened ONCE, before the request
    (``O_DIRECTORY | O_NOFOLLOW``), and the file written through that
    descriptor — a folder swapped for a link after the check writes nowhere
    else."""

    def __init__(self, fd: int, name: str, path: Path) -> None:
        self.fd, self.name, self.path = fd, name, path

    def close(self) -> None:
        if self.fd >= 0:
            with _suppress_oserror():
                os.close(self.fd)
            self.fd = -1

    def write(self, data: bytes) -> None:
        """A NEW file: a temp name beside it (``O_EXCL | O_NOFOLLOW``), then
        linked into place, never over anything."""
        import secrets

        tmp = f".{self.name}.{secrets.token_hex(6)}.part"
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
        try:
            fd = os.open(tmp, flags, 0o600, dir_fd=self.fd)
        except OSError as e:
            raise Refusal(f"cannot write in {self.path.parent}: {e.strerror}") from None
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            try:
                os.link(tmp, self.name, src_dir_fd=self.fd, dst_dir_fd=self.fd, follow_symlinks=False)
            except FileExistsError:
                raise Refusal(f"dest already exists, pick a new name: {self.path}") from None
            except OSError as e:
                raise Refusal(f"cannot write {self.path}: {e.strerror}") from None
        finally:
            with _suppress_oserror():
                os.unlink(tmp, dir_fd=self.fd)


class _suppress_oserror:
    def __enter__(self) -> None:
        return None

    def __exit__(self, kind: Any, *_rest: Any) -> bool:
        return kind is not None and issubclass(kind, OSError)


def chart_dest(raw: str, seat: str, desk: str, *inputs: Path) -> ChartDest:
    """Where a chart is kept: a NEW ``.png`` (never the data file, never
    anything that exists, its folder there) — a seat's only in its own area,
    judged by the folder descriptor's own path."""
    if not str(raw).lower().endswith(".png"):
        raise Refusal(f"chart is a new .png, got {clean(raw, 120)}")
    p = dest_file(raw, *inputs)
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(p.parent, flags)
    except OSError as e:
        raise Refusal(f"chart's folder {clean(p.parent, 120)} cannot be opened as a folder: {e.strerror}") from None
    dest = ChartDest(fd, p.name, p)
    try:
        where = _fd_path(fd) or os.path.realpath(p.parent)
        why = _area_refusal(os.path.join(where, p.name), seat, desk, f"chart {clean(raw, 120)}")
        if why:
            raise Refusal(why)
        try:
            os.stat(p.name, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise Refusal(f"dest already exists, pick a new name: {raw}")
    except BaseException:
        dest.close()
        raise
    return dest


# --------------------------------------------------------------------------- #
#  ground-url — which pages may be named
# --------------------------------------------------------------------------- #

_LOCAL_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home", ".home.arpa", ".corp", ".intranet",
                   ".localdomain", ".test", ".invalid", ".example", ".onion", ".fritz.box", ".ts.net")
# Wildcard-DNS services: a name that answers with the address spelled in it.
_WILDCARD_DNS = ("nip.io", "sslip.io", "xip.io", "traefik.me", "localtest.me", "lvh.me")
_DOTS = str.maketrans({"\u3002": ".", "\uff0e": ".", "\uff61": "."})
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_NAT64_LOCAL = ipaddress.ip_network("64:ff9b:1::/48")


def _ip_of(name: str) -> Optional[Any]:
    try:
        return ipaddress.ip_address(name.split("%", 1)[0])
    except ValueError:
        pass
    try:
        return ipaddress.IPv4Address(socket.inet_aton(name))   # 2130706433, 0x7f.1 — IPv4 spelled oddly
    except (OSError, ValueError):
        return None


def _address_problem(ip: Any) -> str:
    """'' for a global address; why not, for one that is not — or that
    carries a private IPv4 inside it (IPv4-mapped, IPv4-compatible, NAT64,
    6to4, Teredo)."""
    bad = "is a loopback, private or reserved address"
    if not ip.is_global:
        return bad
    if isinstance(ip, ipaddress.IPv6Address):
        inner: list[Any] = []
        if ip.ipv4_mapped is not None:
            inner.append(ip.ipv4_mapped)
        if int(ip) >> 32 == 0:                                     # ::a.b.c.d, IPv4-compatible
            inner.append(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
        if ip in _NAT64 or ip in _NAT64_LOCAL:
            inner.append(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
        if ip.sixtofour is not None:
            inner.append(ip.sixtofour)
        if ip.teredo is not None:
            inner.extend(ip.teredo)
        if any(not v4.is_global for v4 in inner):
            return bad
    return ""


def _wildcard_problem(name: str) -> str:
    for service in _WILDCARD_DNS:
        if name == service or name.endswith("." + service):
            head = name[: -len(service)].rstrip(".")
            for cand in [head, *head.split(".")]:
                for spelled in (cand, cand.replace("-", ".")):
                    m = re.search(r"(\d{1,3}(?:[.-]\d{1,3}){3})$|^([0-9a-f]{8})$", spelled)
                    if not m:
                        continue
                    text = (m.group(1) or "").replace("-", ".")
                    ip = _ip_of(text) if text else _ip_of(str(ipaddress.IPv4Address(int(m.group(2), 16))))
                    if ip is not None and _address_problem(ip):
                        return f"names {service}, which answers with the private address spelled in it"
    return ""


def host_of(url: str) -> str:
    """*url*'s host as a name to judge: NFKC-folded, the ideographic and
    full-width dots as ``.``, IDNA-encoded, lower-case, no trailing dot."""
    host = urllib.parse.urlsplit(url).hostname or ""
    host = unicodedata.normalize("NFKC", host.translate(_DOTS)).translate(_DOTS)
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    if any(ord(c) > 127 for c in host):
        host = host.encode("idna").decode("ascii")
    return host.rstrip(".").lower()


def url_problem(url: str, *, plain: bool = False) -> str:
    """'' when *url* may be handed to Google to read, else why: http(s)
    only, no credentials, a public host — never an address that is (or
    carries) loopback, private, link-local or reserved, nor a local name,
    nor a wildcard-DNS name that spells a private address. *plain* (a seat's
    line): no query string and no fragment either — a seat names pages, it
    never writes data into a link."""
    if len(url) > URL_LEN_MAX:
        return f"longer than {URL_LEN_MAX} characters"
    if any(c.isspace() or unicodedata.category(c) in ("Cc", "Cf") for c in url):
        return "has a space or a control character"
    try:
        u = urllib.parse.urlsplit(url)
        port = u.port
        name = host_of(url)
    except (ValueError, UnicodeError):
        return "is not a URL with a host name"
    if u.scheme.lower() not in ("http", "https"):
        return "is not http(s)"
    if "@" in u.netloc or u.username is not None or u.password is not None:
        return "carries credentials"
    if port == 0:
        return "names port 0"
    if plain and (u.query or u.fragment or "?" in url or "#" in url):
        return "carries a query or a fragment — a seat names plain pages"
    if not name:
        return "names no host"
    ip = _ip_of(name)
    if ip is not None:
        return _address_problem(ip)
    if "." not in name or name == "localhost" or name.endswith(_LOCAL_SUFFIXES):
        return "is a local or private host name"
    return _wildcard_problem(name)


def check_urls(raw: Any, *, plain: bool = False) -> list[str]:
    urls = [u for u in str(raw or "").replace(",", " ").split() if u]
    if not urls:
        raise Refusal("urls names at least one http(s) page — nothing was sent")
    urls = list(dict.fromkeys(urls))
    if len(urls) > URLS_MAX:
        raise Refusal(f"urls: at most {URLS_MAX} pages, got {len(urls)} — nothing was sent")
    for u in urls:
        why = url_problem(u, plain=plain)
        if why:
            raise Refusal(f"url {quoted(u, 160)} {why} — refused, nothing was sent")
    return urls


# --------------------------------------------------------------------------- #
#  the verbs
# --------------------------------------------------------------------------- #

def _stdin(limit_bytes: int, what: str) -> str:
    text = sys.stdin.read(limit_bytes + 1)
    if len(text.encode("utf-8", "surrogatepass")) > limit_bytes:
        raise Refusal(f"{what} is over {limit_bytes:,} bytes — nothing was sent")
    return text


def v_exec(a: Any) -> str:
    model = check_model(a.model)
    code = prepared(_stdin(CODE_MAX, "the code"))
    if not code.strip():
        raise Refusal("code is the exact Python to run; it is empty")
    data = read_data(a.data, a.seat, a.desk) if str(a.data or "").strip() else None
    inputs = [Path(os.path.expanduser(a.data))] if data else []
    chart = chart_dest(a.chart, a.seat, a.desk, *inputs) if str(a.chart or "").strip() else None
    try:
        return _exec_sent(model, code, data, chart)
    finally:
        if chart is not None:
            chart.close()


def _exec_sent(model: str, code: str, data: Optional[tuple[str, str, bytes]], chart: Optional["ChartDest"]) -> str:
    assert_live("the Gemini sandbox")
    key = api_key()
    payload = generate(model, exec_body(code, model, data), key)
    cand = first_candidate(payload)
    parts = parts_of(cand)
    result, times = checked_run(code, parts)
    outcome = clean(_get(result, "outcome") or "OUTCOME_UNSPECIFIED", 40)
    output = block(_get(result, "output") or "", OUTPUT_MAX)
    sha = hashlib.sha256(code.encode("utf-8")).hexdigest()[:12]
    n_lines = code.count("\n") + 1
    head = (f"ran the code as sent — {model}, {n_lines} line{'s' if n_lines != 1 else ''}, sha256 {sha}"
            + (f", with {data[0]} ({len(data[2]):,} bytes)" if data else "")
            + (f"; the sandbox ran it {times} times unchanged, the first run shown" if times > 1 else ""))
    lines = [head, f"outcome: {outcome}", "output:" + (f"\n{output}" if output else " (none)")]
    charts = charts_of(parts)
    lines.append(_keep_chart(charts, chart))
    lines.append(tokens_line(model, payload))
    return "\n".join(lines)


def _keep_chart(charts: list[bytes], chart: Optional["ChartDest"]) -> str:
    if not charts:
        return "chart: none came back" + (" (nothing written)" if chart else "")
    more = f" ({len(charts)} came back, the first kept)" if len(charts) > 1 else ""
    if chart is None:
        return f"chart: {len(charts)} came back, not kept — name chart=<a new .png> to keep it"
    png = charts[0]
    size = png_size(png)
    if size is None:
        return "chart: what came back is not a PNG — nothing written"
    w, h = size
    if not (0 < w and 0 < h and w * h <= MAX_PIXELS) or len(png) > CHART_MAX:
        return f"chart: {w}×{h}, {len(png):,} bytes is over the cap ({MAX_PIXELS:,} pixels, {CHART_MAX >> 20} MiB) — nothing written"
    try:
        chart.write(png)
    except Refusal as e:            # the run is paid and its output stands; only the chart is lost
        return f"chart: not written — {clean(e, 200)}"
    return f"chart: saved {chart.path} ({w}×{h}){more}"


def ground_body(question: str, model: str, urls: Optional[list[str]] = None) -> dict[str, Any]:
    text = question if not urls else question + "\n\nRead these pages:\n" + "\n".join(urls)
    tools: list[dict[str, Any]] = ([{"url_context": {}}, {"google_search": {}}] if urls
                                   else [{"google_search": {}}])
    return {"contents": [{"role": "user", "parts": [{"text": text}]}],
            "tools": tools,
            "generationConfig": _generation(model)}


def check_lat_lng(lat_raw: Any, lng_raw: Any) -> Optional[tuple[float, float]]:
    """Validate optional ``(lat, lng)`` coordinates for ``ground-maps``."""
    import math

    s_lat = str(lat_raw if lat_raw is not None else "").strip()
    s_lng = str(lng_raw if lng_raw is not None else "").strip()
    if not s_lat and not s_lng:
        return None
    if not s_lat or not s_lng:
        raise Refusal("lat and lng go together — give both or neither")
    try:
        lat = float(s_lat)
        lng = float(s_lng)
    except ValueError:
        raise Refusal("lat and lng must be numbers (lat -90..90, lng -180..180)") from None
    if not (math.isfinite(lat) and math.isfinite(lng) and -90.0 <= lat <= 90.0 and -180.0 <= lng <= 180.0):
        raise Refusal("lat must be in -90..90 and lng in -180..180")
    return (lat, lng)


def ground_maps_body(
    question: str, model: str, lat_lng: Optional[tuple[float, float]] = None
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "contents": [{"role": "user", "parts": [{"text": question}]}],
        "tools": [{"googleMaps": {}}, {"google_search": {}}],
        "generationConfig": _generation(model),
    }
    if lat_lng is not None:
        body["toolConfig"] = {
            "retrievalConfig": {
                "latLng": {"latitude": lat_lng[0], "longitude": lat_lng[1]}
            }
        }
    return body


def grounding_lines(cand: dict[str, Any]) -> list[str]:
    """What Google says it searched and read: the searches, the sources
    (title, uri — web or Maps places) and the Search suggestions entry point's
    presence."""
    meta = _get(cand, "groundingMetadata", "grounding_metadata")
    lines: list[str] = []
    queries = _get(meta, "webSearchQueries", "web_search_queries")
    if isinstance(queries, list) and queries:
        lines.append("searched: " + " · ".join(quoted(q, 120) for q in queries[:QUERIES_MAX]))
    chunks = _get(meta, "groundingChunks", "grounding_chunks")
    sources: list[str] = []
    for ch in chunks if isinstance(chunks, list) else []:
        web = _get(ch, "web")
        maps = _get(ch, "maps")
        item = web if isinstance(web, dict) else (maps if isinstance(maps, dict) else None)
        if item is None:
            continue
        uri = clean(item.get("uri") or "", 500)
        title = clean(item.get("title") or "", 200)
        if uri:
            sources.append(f"{len(sources) + 1}. {title or '(no title)'} — {uri}")
        if len(sources) >= SOURCES_MAX:
            break
    if sources:
        lines.append(f"sources ({len(sources)}):")
        lines.extend(sources)
    else:
        lines.append("sources: none — Google named no source for this answer (it may not be grounded)")
    entry = _get(meta, "searchEntryPoint", "search_entry_point")
    rendered = _get(entry, "renderedContent", "rendered_content")
    if isinstance(rendered, str) and rendered.strip():
        lines.append(f"search suggestions: Google sent its Search suggestions entry point ({len(rendered):,} "
                     "characters of HTML); its terms ask that it be shown with a grounded answer — the face "
                     "shows the sources above as links under your reply, never Google's own HTML, so name "
                     "them when you pass the answer on")
    elif meta:
        lines.append("search suggestions: none sent")
    return lines


_SOURCES_HEAD = re.compile(r"^sources \((\d{1,2})\):$")
_SOURCE_LINE = re.compile(r"^(\d{1,2})\. (.{0,200}) — (\S{1,500})$")
_WEB_LINK = re.compile(r"^https?://[^\s/?#]+", re.I)
# What _ground writes after grounding_lines' sources, and the fence a caller
# may close round it (seat_caps.fence_untrusted): the card's own tail.
_SOURCES_TAIL = re.compile(r"^(?:search suggestions: |finish: |tokens: |UNTRUSTED [0-9a-f]{12,}>>>$)")


def answer_sources(text: Any) -> list[dict[str, str]]:
    """The Google Search sources a ``ground`` / ``ground-url`` answer named —
    ``[{"title", "uri"}]`` from the numbered list :func:`grounding_lines`
    writes, for the face to draw as links under a seat's reply (antigravity
    A3). Read from the card's whole output, never a capped copy of it, and
    from its trailer only: the LAST ``sources …`` line, its numbered lines
    exactly as many as it says, and after them nothing but the card's own tail
    (search suggestions, finish, tokens, a fence's close). A list the answer
    text itself spells out never stands for Google's — ``sources: none`` last
    is none, and a list with the answer's words after it is none.
    http(s) links only, at most :data:`SOURCES_MAX`; [] when none."""
    lines = [ln.strip() for ln in str(text or "").splitlines()]
    heads = [i for i, ln in enumerate(lines) if _SOURCES_HEAD.match(ln) or ln.startswith("sources: none")]
    if not heads or not _SOURCES_HEAD.match(lines[heads[-1]]):
        return []
    start = heads[-1]
    want = int(_SOURCES_HEAD.match(lines[start]).group(1))
    listed, tail = lines[start + 1:start + 1 + want], lines[start + 1 + want:]
    if not 0 < want <= SOURCES_MAX or len(listed) != want or not all(_SOURCES_TAIL.match(ln) for ln in tail if ln):
        return []                                   # not grounding_lines' trailer
    out: list[dict[str, str]] = []
    for n, ln in enumerate(listed, 1):
        m = _SOURCE_LINE.match(ln)
        if m is None or int(m.group(1)) != n:
            return []                               # not grounding_lines' list
        if not _WEB_LINK.match(m.group(3)):
            continue                                # a link that is not a web page is never drawn
        title = clean(m.group(2), 120)
        out.append({"title": "" if title == "(no title)" else title, "uri": m.group(3)})
    return out


def url_lines(cand: dict[str, Any]) -> list[str]:
    meta = _get(cand, "urlContextMetadata", "url_context_metadata")
    entries = _get(meta, "urlMetadata", "url_metadata")
    if not isinstance(entries, list) or not entries:
        return ["pages read: Google reported none"]
    lines = ["pages read:"]
    for e in entries[:URLS_MAX]:
        url = clean(_get(e, "retrievedUrl", "retrieved_url") or "", 300)
        status = clean(_get(e, "urlRetrievalStatus", "url_retrieval_status") or "", 60)
        state = "read" if status.endswith("SUCCESS") else (status.lower().replace("url_retrieval_status_", "")
                                                          or "unknown")
        lines.append(f"- {url or '(no url)'} — {state}")
    return lines


def _ground(a: Any, urls: Optional[list[str]]) -> str:
    model = check_model(a.model)
    question = _stdin(QUESTION_MAX * 4, "the question").strip()
    if not question:
        raise Refusal("question is what to ask; it is empty")
    if len(question) > QUESTION_MAX:
        raise Refusal(f"question is at most {QUESTION_MAX:,} characters, got {len(question):,}")
    assert_live("Gemini grounding")
    key = api_key()
    payload = generate(model, ground_body(question, model, urls), key)
    cand = first_candidate(payload)
    text = block(answer_text(parts_of(cand)), ANSWER_MAX)
    finish = str(_get(cand, "finishReason", "finish_reason") or "")
    if not text:
        raise billed("Gemini sent no answer text" + (f" (finish: {clean(finish, 40)})" if finish else "")
                     + " — no result")
    lines = [f"answer — {model}, grounded on Google Search" + (" and the pages named" if urls else "") + ":", text]
    if urls:
        lines.extend(url_lines(cand))
    lines.extend(grounding_lines(cand))
    if finish and finish != "STOP":
        lines.append(f"finish: {clean(finish, 40)} (the answer may be cut)")
    lines.append(tokens_line(model, payload, grounded=True))
    return "\n".join(lines)


def v_ground(a: Any) -> str:
    return _ground(a, None)


def v_ground_url(a: Any) -> str:
    urls = check_urls(a.urls, plain=not _is_owner(a.seat))
    return _ground(a, urls)


def v_ground_maps(a: Any) -> str:
    model = check_model(a.model)
    lat_lng = check_lat_lng(getattr(a, "lat", ""), getattr(a, "lng", ""))
    question = _stdin(QUESTION_MAX * 4, "the question").strip()
    if not question:
        raise Refusal("question is what to ask; it is empty")
    if len(question) > QUESTION_MAX:
        raise Refusal(f"question is at most {QUESTION_MAX:,} characters, got {len(question):,}")
    assert_live("Gemini Maps grounding")
    key = api_key()
    payload = generate(model, ground_maps_body(question, model, lat_lng), key)
    cand = first_candidate(payload)
    text = block(answer_text(parts_of(cand)), ANSWER_MAX)
    finish = str(_get(cand, "finishReason", "finish_reason") or "")
    if not text:
        raise billed("Gemini sent no answer text" + (f" (finish: {clean(finish, 40)})" if finish else "")
                     + " — no result")
    loc_note = f" near ({lat_lng[0]:.4f}, {lat_lng[1]:.4f})" if lat_lng is not None else ""
    lines = [f"answer — {model}, grounded on Google Maps and Search{loc_note}:", text]
    lines.extend(grounding_lines(cand))
    if finish and finish != "STOP":
        lines.append(f"finish: {clean(finish, 40)} (the answer may be cut)")
    lines.append(tokens_line(model, payload, grounded=True))
    return "\n".join(lines)


def _scrubbed(fn: Any) -> Any:
    """A verb whose every word — the answer, any refusal, any other failure
    (a library's error can quote a header value) — is scrubbed."""
    def run(a: Any) -> str:
        try:
            return scrub(fn(a))
        except Refusal as e:
            raise type(e)(scrub(str(e))) from None
        except Exception as e:  # noqa: BLE001 — one scrubbed line, never a raw message
            raise Refusal(scrub(f"{type(e).__name__}: {e}")) from None
    return run


# --------------------------------------------------------------------------- #
#  the door's hooks: a price ahead of the call, a preview, a line's check
# --------------------------------------------------------------------------- #

SPENDING_ACTIONS = ("exec", "ground", "ground-url", "ground-maps")


def _urls_of(params: dict[str, Any]) -> list[str]:
    return [u for u in str(params.get("urls") or "").replace(",", " ").split() if u]


def price_usd(action_id: str, params: dict[str, Any]) -> Optional[float]:
    """What one call is estimated to spend, in US dollars, from the line's
    own params (``instrument_run.proposal_price``; a spend grant reserves
    it): the prompt and the answer at the model's list price — the code
    counted twice, sent and echoed; a data file at its cap; each page at
    :data:`EST_PAGE_TOKENS` — plus Search grounding's fee. An upper
    estimate, never a quote. None for a line this card would refuse."""
    if action_id not in SPENDING_ACTIONS:
        return None
    try:
        model = check_model(params.get("model"))
    except Refusal:
        return None
    per_in, per_out = MODELS[model]
    if action_id == "exec":
        code = str(params.get("code") or "")
        if not code.strip():
            return None
        tin = EST_PROMPT_TOKENS + len(code) / 3 + (DATA_MAX / 3 if str(params.get("data") or "").strip() else 0)
        tout = EST_ANSWER_TOKENS + len(code) / 3
        extra = 0.0
    else:
        question = str(params.get("question") or "")
        if not question.strip():
            return None
        if action_id == "ground-maps":
            try:
                check_lat_lng(params.get("lat", ""), params.get("lng", ""))
            except Refusal:
                return None
        pages = len(_urls_of(params)) if action_id == "ground-url" else 0
        if action_id == "ground-url" and not 0 < pages <= URLS_MAX:
            return None
        tin = EST_PROMPT_TOKENS + len(question) / 3 + pages * EST_PAGE_TOKENS
        tout = EST_ANSWER_TOKENS
        extra = GROUNDING_USD
    return round(tin / 1e6 * per_in + tout / 1e6 * per_out + extra, 4)


def check_params(action_id: str, params: dict[str, Any]) -> str:
    """A seat's line, checked before it is proposed or played under a grant
    (``instrument_run.play_line``): the model, and for ``ground-url`` every
    page — a plain public page, no query and no fragment. Nothing is sent."""
    try:
        if "model" in params:
            check_model(params.get("model"))
        if action_id == "ground-url":
            check_urls(params.get("urls"), plain=True)
        if action_id == "ground-maps":
            check_lat_lng(params.get("lat", ""), params.get("lng", ""))
    except Refusal as e:
        return str(e)
    return ""


def preview_line(action_id: str, params: dict[str, Any]) -> str:
    """What the face shows under a proposed ``/play gemini-sandbox
    ground-url …`` line: every page in full, the question, the model and the
    estimate — read from the line itself, never the seat's words."""
    if action_id != "ground-url":
        return ""
    try:
        model = check_model(params.get("model"))
        urls = check_urls(params.get("urls"))
    except Refusal as e:
        return f"preview refused: {e}"
    usd = price_usd(action_id, params)
    question = " ".join(str(params.get("question") or "").split())
    shown = " · ".join(clean(u, URL_LEN_MAX) for u in urls)
    est = f"≈ ${usd:.3f} est. (list price read {PRICE_READ}, grounding fee included)" if usd is not None else "price unknown"
    return (f"Google reads {len(urls)} page{'s' if len(urls) != 1 else ''}, in full: {shown} · asks: "
            f"{quoted(question, 300)} · {model} · {est}")


# --------------------------------------------------------------------------- #
#  the command line
# --------------------------------------------------------------------------- #

def build_parser() -> Parser:
    p = Parser(prog="python -m xlii.instrument_scripts.gemini_sandbox",
               description="Gemini's code sandbox and Search grounding for the gemini-sandbox card; "
                           "the code or the question comes on stdin.")
    sub = p.add_subparsers(dest="verb", metavar="verb", required=True)
    s = sub.add_parser("exec", help="run the exact Python on stdin in Google's sandbox")
    s.add_argument("--seat", required=True)            # the door's ${XLII_SEAT}: never assumed the owner
    s.add_argument("--desk", required=True)
    s.add_argument("--model", default=DEFAULT_MODEL)
    s.add_argument("--data", default="")
    s.add_argument("--chart", default="")
    s.set_defaults(verb_fn=_scrubbed(v_exec))
    g = sub.add_parser("ground", help="answer the question on stdin from Google Search, with its sources")
    g.add_argument("--model", default=DEFAULT_MODEL)
    g.set_defaults(verb_fn=_scrubbed(v_ground))
    u = sub.add_parser("ground-url", help="the same, reading the named pages too")
    u.add_argument("--seat", required=True)
    u.add_argument("--model", default=DEFAULT_MODEL)
    u.add_argument("--urls", required=True)
    u.set_defaults(verb_fn=_scrubbed(v_ground_url))
    m = sub.add_parser("ground-maps", help="answer the question on stdin from Google Maps and Search")
    m.add_argument("--model", default=DEFAULT_MODEL)
    m.add_argument("--lat", default="")
    m.add_argument("--lng", default="")
    m.set_defaults(verb_fn=_scrubbed(v_ground_maps))
    return p


def main(argv: Optional[list[str]] = None) -> int:
    return play(build_parser(), argv)


if __name__ == "__main__":
    sys.exit(main())
