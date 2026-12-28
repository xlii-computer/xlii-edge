"""Meta's image model — the ``muse-image`` stock card
(xlii/stock_plugins/muse-image.md, proposals/productions.md P6).

``python -m xlii.instrument_scripts.muse_image <verb> …`` on the owner's Meta
Model API key — the slot scribe's Muse brain reads (``gig`` ·
``META_MUSE_API_KEY``, the gigwork ``meta-muse`` preset):

* ``generate`` draws a NEW picture from a prompt: ``POST /v1/images/generations``.
* ``edit`` changes a picture the owner has: the file is read ONCE (no
  symlink, no hard link, at most 10 MiB, a PNG, JPEG or WebP within 25 MP),
  drawn again as a PNG, and sent with the prompt as a ``data:`` URL in
  ``images`` to ``POST /v1/images/edits``.

The shape was read from Meta's docs on this build (2026-10-25:
https://dev.meta.ai/docs/image-generation, …/pricing-rate-limits): model
``muse-image-1.0``, a JSON body on both endpoints, ``n`` 1 (always one
picture here), ``size`` a ``WxH`` that sets only the aspect, ``response_format``
``b64_json``, ``output_format`` ``png``, ``reasoning_strength`` high or low,
``tool_enablement`` (image search, web search, shell — every one OFF here
unless ``search=on``: what the model looks up on the web is not the owner's
line). $0.01 a picture, billed only for a picture made; a ``400``
``content_policy_violation`` is not billed.

Both are paid, so the card marks them ``plan: true`` (the owner's line, or a
spend grant), and :func:`price_usd` / :func:`preview_line` read the price from
the line. What comes back is decoded as a picture within 25 MP and written as
a NEW ``.png`` (``write_new``), drawn again so only its pixels are kept. No
picture in a 200 answer exits 3 (the call may have been billed); an HTTP
error status exits 1.

The key goes only to ``https://api.meta.ai`` (or a loopback
``XLII_META_BASE`` — the test suite's fake), as ``Authorization: Bearer``,
never in argv, scrubbed from every line; nothing goes while the house is DARK.
"""

from __future__ import annotations

import base64
import contextlib
import http.client
import io
import json
import os
import re
import socket
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Optional

from xlii.instrument_scripts import MAY_HAVE_BEEN_SENT, Parser, Refusal, SentUnknown, dest_file, play, write_new
from xlii.instrument_scripts import gemini_video as gvid

BASE = "https://api.meta.ai/v1"
BASE_OVERRIDE_VAR = "XLII_META_BASE"
GENERATE_PATH = "/images/generations"
EDIT_PATH = "/images/edits"
MODEL = "muse-image-1.0"
USD_PER_PICTURE = 0.01
PRICE_READ = "2026-10-25 from dev.meta.ai"
KEY_PROVIDER = "meta-muse"              # chat_backend.GIG_PRESETS — the same key, the same slot
KEY_DOOR = "https://dev.meta.ai"
KEY_SHAPE = re.compile(r"[A-Za-z0-9_.:-]{8,512}")
PROMPT_MAX = 4000
ANSWER_MAX = 64 << 20                   # bytes of Meta's answer read — a picture rides it in base64
NOTE_SHOWN = 300
REQUEST_TIMEOUT = 140                   # seconds; the card's door waits 150 (high reasoning refines in passes)
REASONING = ("high", "low")
# ``size`` sets the aspect only (Meta's docs); each aspect as the WxH it is sent as
ASPECTS = {"1:1": "1024x1024", "3:2": "1536x1024", "2:3": "1024x1536", "16:9": "1792x1024",
           "9:16": "1024x1792", "4:3": "1376x1024", "3:4": "1024x1376"}
DEFAULT_ASPECT = ""                     # left out: Meta picks the aspect
_LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")

_SECRETS: list[str] = []


# --------------------------------------------------------------------------- #
#  words that leave this process, the key, the house, the host
# --------------------------------------------------------------------------- #

# It sends model traffic: a DARK house refuses it before it starts
# (instrument_run.dark_refusal, security audit 2026-11 rank 9).
MODEL_TRAFFIC = True


def scrub(text: str) -> str:
    from xlii.key_scrub import scrub as _scrub

    return _scrub(str(text), _SECRETS)


def clean(text: Any, limit: int) -> str:
    return gvid.clean(scrub(str(text.decode("utf-8", "replace") if isinstance(text, (bytes, bytearray)) else text or "")),
                      limit)


def quoted(text: Any, limit: int) -> str:
    return '"' + clean(text, limit).replace("\\", "\\\\").replace('"', '\\"') + '"'


def key_env() -> str:
    from xlii.chat_backend import GIG_PRESETS

    return str(GIG_PRESETS[KEY_PROVIDER]["api_key_env"])


def key_howto() -> str:
    from xlii.chat_backend import GIG_VAULT_NS

    env = key_env()
    return (f"no Meta Model API key — store it once: `xlii auth set {GIG_VAULT_NS} {env}` in a terminal (it asks, "
            f"hidden), or the keys panel (keys:// · {GIG_VAULT_NS} {env}), or this card's set-key form; a key comes "
            f"from {KEY_DOOR}. Nothing was sent.")


def api_key() -> str:
    """The key scribe's ``meta-muse`` brain reads: the vault's ``gig``
    namespace first, the environment second. Never from argv."""
    try:
        from xlii.chat_backend import resolve_gig_key

        key = str(resolve_gig_key(KEY_PROVIDER, key_env()) or "").strip()
    except Exception as e:  # noqa: BLE001 — an unreadable vault is the reason
        raise Refusal(f"{key_howto()} ({clean(e, 120)})") from None
    if not key:
        raise Refusal(key_howto())
    _SECRETS.append(key)
    if not KEY_SHAPE.fullmatch(key):
        raise Refusal(f"the stored Meta key is not a key — store it again: `xlii auth set gig {key_env()}`. "
                      "Nothing was sent.")
    return key


def api_base() -> str:
    """Meta's host — or a loopback ``XLII_META_BASE``, never any other
    override: http(s), a loopback host, a port, and nothing else. The key
    follows no other host."""
    raw = os.environ.get(BASE_OVERRIDE_VAR, "").strip()
    if raw:
        try:
            u = urllib.parse.urlsplit(raw)
            host, port = u.hostname, u.port
        except ValueError:
            return BASE
        plain = (u.scheme in ("http", "https") and host in _LOOPBACK_HOSTS and "@" not in u.netloc
                 and u.path in ("", "/", "/v1") and not u.query and not u.fragment and "?" not in raw
                 and "#" not in raw and (port is None or 0 < port < 65536))
        if plain:
            return raw.rstrip("/").removesuffix("/v1") + "/v1"
    return BASE


class ApiAnswered(Exception):
    """Meta answered an HTTP error status: no picture made, nothing billed."""

    def __init__(self, status: int, said: str) -> None:
        super().__init__(f"Meta answered HTTP {status}: {said}")
        self.status = status


def _server_words(e: urllib.error.HTTPError) -> str:
    try:
        raw = e.read(8192) or b""
    except Exception:  # noqa: BLE001
        raw = b""
    try:
        err = json.loads(raw.decode("utf-8", "replace")).get("error") or {}
        said = " ".join(str(x) for x in (err.get("code") or err.get("type"), err.get("message")) if x)
    except Exception:  # noqa: BLE001
        said = raw.decode("utf-8", "replace")
    return quoted(said, 200) if said.strip() else "(no reason given)"


def call(path: str, key: str, body: dict) -> dict:
    """One POST to Meta's API: the key in ``Authorization`` only, no redirect
    followed, at most :data:`ANSWER_MAX` read. :class:`ApiAnswered` on an
    HTTP error status; a Refusal when it never left; a lost answer is
    :class:`SentUnknown` — a picture may have been made and billed."""
    from xlii import __version__

    base = api_base()
    url = base + path
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST", headers={
        "Authorization": f"Bearer {key}", "Content-Type": "application/json", "User-Agent": f"xlii/{__version__}"})
    host = urllib.parse.urlsplit(base).hostname or "Meta"
    try:
        with gvid._opener(url).open(req, timeout=REQUEST_TIMEOUT) as resp:
            raw = gvid._read_capped(resp, ANSWER_MAX)
    except gvid.AnswerTooLarge as e:
        raise SentUnknown(f"{host}: {clean(e, 160)} — not read") from None
    except urllib.error.HTTPError as e:
        if e.code in gvid.REDIRECTS:
            raise Refusal(f"{host} redirected the request ({e.code}) — refused: the key follows no redirect") from None
        raise ApiAnswered(e.code, _server_words(e)) from None
    except urllib.error.URLError as e:
        reason = getattr(e, "reason", e)
        if isinstance(reason, (ConnectionRefusedError, socket.gaierror)):
            raise Refusal(f"cannot reach {host}: {clean(reason, 160)} — nothing was sent") from None
        raise SentUnknown(f"no answer from {host}: {clean(reason, 160)}") from None
    except (TimeoutError, ConnectionError, http.client.HTTPException, OSError, ValueError) as e:
        raise SentUnknown(f"no answer from {host}: {clean(e, 160)}") from None
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise SentUnknown(f"{host} answered something that is not JSON") from None
    if not isinstance(payload, dict):
        raise SentUnknown(f"{host} answered something that is not an object")
    return payload


# --------------------------------------------------------------------------- #
#  the checks — before any request
# --------------------------------------------------------------------------- #

def _choice(params: dict[str, Any], key: str, default: str) -> str:
    return str(params.get(key) or default).strip()


def check_line(action_id: str, params: dict[str, Any]) -> str:
    """The pure checks of a generate or edit line (no file read): '' or why."""
    try:
        if action_id not in ("generate", "edit"):
            return ""
        prompt = str(params.get("prompt") or "")
        if not prompt.strip():
            raise Refusal("prompt is what to draw; it is empty")
        if len(prompt) > PROMPT_MAX:
            raise Refusal(f"prompt is at most {PROMPT_MAX} characters, got {len(prompt)}")
        aspect = _choice(params, "aspect", DEFAULT_ASPECT)
        if aspect and aspect not in ASPECTS:
            raise Refusal(f"aspect is one of {', '.join(ASPECTS)} (or left out), got {clean(aspect, 20)!r}")
        if _choice(params, "reasoning", "high") not in REASONING:
            raise Refusal("reasoning is high or low")
        if _choice(params, "search", "off") not in ("off", "on"):
            raise Refusal("search is off or on")
        if action_id == "edit":
            src = str(params.get("file") or "").strip()
            if not src:
                raise Refusal("file is the picture to edit")
            if not src.lower().endswith(gvid.PICTURE_SUFFIXES):
                raise Refusal(f"file is a picture ({', '.join(gvid.PICTURE_SUFFIXES)}), got {clean(src, 80)}")
        out = str(params.get("output") or "").strip()
        if out and not out.lower().endswith(".png"):
            raise Refusal("output is a NEW .png")
    except Refusal as e:
        return str(e)
    return ""


def request_body(params: dict[str, Any], *, picture: Optional[bytes] = None) -> dict[str, Any]:
    """The JSON Meta takes on either endpoint: one picture, PNG, base64 back,
    the tools the model may call itself off unless ``search=on``."""
    search = _choice(params, "search", "off") == "on"
    body: dict[str, Any] = {"model": MODEL, "prompt": str(params.get("prompt") or ""), "n": 1,
                            "response_format": "b64_json", "output_format": "png",
                            "reasoning_strength": _choice(params, "reasoning", "high"),
                            "tool_enablement": {"enable_image_search": search, "enable_web_search": search,
                                                "enable_shell": False}}
    aspect = _choice(params, "aspect", DEFAULT_ASPECT)
    if aspect:
        body["size"] = ASPECTS[aspect]
    if picture is not None:
        body["images"] = [{"image_url": "data:image/png;base64," + base64.b64encode(picture).decode("ascii")}]
    return body


def picture_of(payload: dict[str, Any]) -> Optional[bytes]:
    data = payload.get("data")
    first = data[0] if isinstance(data, list) and data and isinstance(data[0], dict) else {}
    raw = first.get("b64_json")
    if not isinstance(raw, str) or len(raw) > ANSWER_MAX:
        return None
    try:
        return base64.b64decode(raw, validate=True)
    except ValueError:
        return None


def _billed(why: str) -> SentUnknown:
    return SentUnknown(f"{why} (Meta answered, so the picture may have been billed — {MAY_HAVE_BEEN_SENT})")


def _ask(action_id: str, path: str, body: dict[str, Any], key: str) -> Optional[bytes]:
    try:
        return picture_of(call(path, key, body))
    except ApiAnswered as e:
        raise Refusal(f"{action_id} failed: {clean(e, 260)} — nothing was made") from None


def _keep(data: Optional[bytes], dest: Path) -> tuple[int, int, int]:
    from xlii.media_client import reencode_png

    if not data:
        raise _billed("no picture came back")
    try:
        png = reencode_png(data, "Meta's picture")
    except ValueError as e:
        raise _billed(f"what came back is not a picture xlii keeps: {clean(e, 120)}") from None
    try:
        write_new(dest, lambda fh: fh.write(png))
    except Refusal as e:
        raise _billed(f"the picture came back and could not be written: {clean(e, 160)}") from None
    from PIL import Image

    with Image.open(io.BytesIO(png)) as im:
        w, h = im.size
    return w, h, len(png)


def _answer(verb: str, dest: Path, size: tuple[int, int, int]) -> str:
    w, h, n = size
    return f"{verb} {dest} — {w}x{h} PNG, {n:,} bytes · {MODEL} · ${USD_PER_PICTURE:.2f} (Meta's price, read {PRICE_READ})"


# --------------------------------------------------------------------------- #
#  the verbs
# --------------------------------------------------------------------------- #

def _params(a: Any) -> dict[str, Any]:
    return {k: getattr(a, k, "") for k in ("prompt", "aspect", "reasoning", "search", "file", "output")}


def v_generate(a: Any) -> str:
    params = _params(a)
    why = check_line("generate", params)
    if why:
        raise Refusal(why)
    dest = dest_file(a.output)
    gvid.assert_live("picture generation")
    key = api_key()
    return _answer("generate", dest, _keep(_ask("generate", GENERATE_PATH, request_body(params), key), dest))


def v_edit(a: Any) -> str:
    from xlii.media_client import load_reference_png

    params = _params(a)
    why = check_line("edit", params)
    if why:
        raise Refusal(why)
    src = Path(os.path.expanduser(a.file))
    if not src.is_file():
        raise Refusal(f"no such file: {clean(a.file, 120)}")
    dest = dest_file(a.output, src)
    try:
        picture = load_reference_png(str(src))        # read once, drawn again: only its pixels are sent
    except ValueError as e:
        raise Refusal(f"file: {clean(str(e).replace('reference image', 'the picture'), 200)}") from None
    gvid.assert_live("picture edit")
    key = api_key()
    return _answer("edit", dest, _keep(_ask("edit", EDIT_PATH, request_body(params, picture=picture), key), dest))


# --------------------------------------------------------------------------- #
#  the door's hooks
# --------------------------------------------------------------------------- #

def check_params(action_id: str, params: dict[str, Any]) -> str:
    return check_line(action_id, params)


def price_usd(action_id: str, params: dict[str, Any]) -> Optional[float]:
    """One picture at Meta's flat price; None for a line this card would refuse."""
    if action_id not in ("generate", "edit") or check_line(action_id, params):
        return None
    return USD_PER_PICTURE


def preview_line(action_id: str, params: dict[str, Any]) -> str:
    """What the face shows under a proposed line: the price, the picture
    edited, the new file, whether the model may search, and the prompt."""
    if action_id not in ("generate", "edit"):
        return ""
    why = check_line(action_id, params)
    if why:
        return f"preview refused: {why}"
    prompt = " ".join(str(params.get("prompt") or "").split())
    more = len(prompt) - 600
    shown = quoted(prompt[:600], 601) + (f" …{more} more" if more > 0 else "")
    aspect = _choice(params, "aspect", DEFAULT_ASPECT) or "its own aspect"
    what = f"edits {clean(params.get('file'), 160)}" if action_id == "edit" else f"draws {aspect}"
    search = "may search the web and images" if _choice(params, "search", "off") == "on" else "no search"
    return (f"{action_id} ${USD_PER_PICTURE:.2f} (one picture, Meta's price read {PRICE_READ}) · {MODEL} · {what} · "
            f"{search} · into NEW {clean(params.get('output'), 160)} · prompt: {shown}")


# --------------------------------------------------------------------------- #

def build_parser() -> Parser:
    p = Parser(prog="xlii.instrument_scripts.muse_image", add_help=False)
    sub = p.add_subparsers(dest="verb", required=True, parser_class=Parser)
    for verb, fn in (("generate", v_generate), ("edit", v_edit)):
        s = sub.add_parser(verb)
        if verb == "edit":
            s.add_argument("--file", required=True)
        s.add_argument("--prompt", required=True)
        s.add_argument("--output", required=True)
        s.add_argument("--aspect", default=DEFAULT_ASPECT)
        s.add_argument("--reasoning", default="high")
        s.add_argument("--search", default="off")
        s.add_argument("--by", default="")
        s.set_defaults(verb_fn=fn)
    return p


def main(argv: Optional[list[str]] = None) -> int:
    """Run one verb; everything it prints is scrubbed of the key first."""
    out, err = io.StringIO(), io.StringIO()
    _SECRETS.clear()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = play(build_parser(), argv)
    sys.stdout.write(scrub(out.getvalue()))
    sys.stderr.write(scrub(err.getvalue()))
    return code


__all__ = ["ASPECTS", "MODEL", "build_parser", "check_params", "main", "picture_of", "preview_line", "price_usd",
           "request_body"]

if __name__ == "__main__":
    sys.exit(main())
