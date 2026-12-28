"""Google sign-in, one grant per card — proposals/google-ecosphere.md §5.3 (G3).

The owner brings ONE OAuth client of type **Desktop app** (Google Cloud
Console) and stores it once — the stock ``gdrive`` card's ``set`` form, or
``xlii auth set gdrive GDRIVE_CLIENT_ID`` / ``GDRIVE_CLIENT_SECRET``. That
client signs in each Google card on its own, a **compartment** each:

* ``drive`` — the ``gdrive`` card and ``gdrive://`` (``drive.readonly``);
* ``gmail`` — the ``gmail`` card (``gmail.readonly`` + ``gmail.compose``;
  Google has no drafts-only scope: ``gmail.compose`` can also send, so "drafts
  only" is the card's rule and this module's request wall, never the token's);
* ``calendar`` — the ``gcal`` card (``calendar.readonly``; ``calendar.events``
  only when the owner asks for it, for the card's ``propose-event``).

``xlii auth google drive|gmail|calendar`` runs Google's installed-app flow
(loopback redirect on ``127.0.0.1:<random port>`` + PKCE) for ONE compartment,
printing the exact scopes first, and keeps that compartment's refresh token in
its own vault slot, ``xlii:google:<compartment>``. The ``xlii:`` namespace is
reserved: no card can declare, read or be handed it (``vault.env_for_plugins``
skips it), so a token reaches only the shipped script that asks for its own
compartment by name — and that script's requests pass :func:`wall`: each
compartment's token goes only to its own API paths, and a Gmail ``send`` is
refused for every caller. Before this module the Drive token lived in the
card's own slot (``gdrive`` · ``GDRIVE_REFRESH_TOKEN``); it moves to
``xlii:google:drive`` the first time it is read (:func:`refresh_token`).

The walls hold for xlii's own code path — the cards, their scripts, this
module. They are not an operating-system boundary: any program running as the
owner can unlock the vault and read a token. What keeps a seat on xlii's path
is its hire (read-only by default, no shell); the shell gate reads a hand-run
of these scripts, or an inline script naming the vault or this module, as
NETWORK (G3 review M2).

Whether a compartment is connected, and which scopes Google granted, is a
NON-secret marker file in the config dir (Drive keeps its ``gdrive.json``), so
listing ``remote://`` never unlocks the vault. All network I/O goes through
:func:`_http` so tests fake it; no request follows a redirect.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

__all__ = [
    "COMPARTMENTS",
    "Compartment",
    "GoogleAuthError",
    "access_token",
    "card_compartment",
    "compartment",
    "compartment_status",
    "connect",
    "disconnect",
    "granted_scopes",
    "is_connected",
    "linked_cards",
    "marker_path",
    "refresh_token",
    "request",
    "require_scope",
    "scope_lines",
    "status",
    "wall",
]

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_PAGE = "https://myaccount.google.com/permissions"
CONNECT_TIMEOUT_S = 300

# The owner's one Desktop OAuth client: the gdrive card's slot, unchanged.
CLIENT_NS = "gdrive"
CLIENT_ID_VAR = "GDRIVE_CLIENT_ID"
CLIENT_SECRET_VAR = "GDRIVE_CLIENT_SECRET"
# Each compartment's refresh token: its own reserved slot.
TOKEN_NS_PREFIX = "xlii:google:"
TOKEN_VAR = "REFRESH_TOKEN"
# Where the Drive token lived before G3 (read once, then moved).
LEGACY_DRIVE_NS = "gdrive"
LEGACY_DRIVE_VAR = "GDRIVE_REFRESH_TOKEN"

_S = "https://www.googleapis.com/auth/"
DRIVE_READONLY = _S + "drive.readonly"
DRIVE_FILE = _S + "drive.file"
GMAIL_READONLY = _S + "gmail.readonly"
GMAIL_COMPOSE = _S + "gmail.compose"
CALENDAR_READONLY = _S + "calendar.readonly"
CALENDAR_EVENTS = _S + "calendar.events"

# What each scope lets the token do, in the owner's words (printed before the
# consent page opens, and in the HOWTO).
SCOPE_MEANS = {
    DRIVE_READONLY: "see and download every file in your Google Drive (read-only)",
    DRIVE_FILE: ("create, change and trash only the files xlii itself makes (its xlii/ folder) — "
                 "nothing else in your Drive is visible to it"),
    GMAIL_READONLY: "read all your mail and its settings (no changes)",
    GMAIL_COMPOSE: ("create drafts — Google's grant ALSO allows sending; the gmail card has no send "
                    "action and xlii refuses every Gmail send request, so a draft waits in Drafts for you"),
    CALENDAR_READONLY: "see your calendars and their events (read-only)",
    CALENDAR_EVENTS: ("view and edit events on all your calendars — the gcal card only ever adds one event, "
                      "on your approve, with no guests"),
}

_DRIVE_API = r"https://www\.googleapis\.com/drive/v3"
_DRIVE_UPLOAD = r"https://www\.googleapis\.com/upload/drive/v3"
_GMAIL_API = r"https://gmail\.googleapis\.com/gmail/v1/users/me"
_CAL_API = r"https://www\.googleapis\.com/calendar/v3/calendars/primary"
_ID = r"[A-Za-z0-9_-]{1,200}"
_QUERY = r"(?:\?[^#]*)?"
# A body key whose value is a list of plain strings (a Drive file's parents).
STRINGS = "strings"


@dataclass(frozen=True)
class Compartment:
    name: str                       # drive | gmail | calendar
    card: str                       # the stock card it serves
    label: str                      # what the owner calls it
    scopes: tuple[str, ...]         # asked for every time
    marker: str                     # the non-secret marker's file name in the config dir
    allow: tuple[tuple[str, str], ...]          # (method, full-URL regex) the token may go to
    extra: dict[str, str] = field(default_factory=dict)   # optional scopes, by the flag that asks
    done: str = ""                  # the connect message's tail
    # The JSON body a request may carry: top-level key -> the keys allowed one
    # level down (None: a value of its own). Anything else is refused at the
    # wall (G3 review L8) — no `attendees` on an event, no `labelIds` on a draft.
    body: dict[str, Any] = field(default_factory=dict)

    @property
    def vault_ns(self) -> str:
        return TOKEN_NS_PREFIX + self.name


COMPARTMENTS: dict[str, Compartment] = {
    "drive": Compartment(
        name="drive", card="gdrive", label="Google Drive", scopes=(DRIVE_READONLY,), marker="gdrive.json",
        allow=(("GET", rf"{_DRIVE_API}/files(?:/{_ID}(?:/export)?)?{_QUERY}"),),
        done="Google Drive connected (read-only) — it lists under remote:// as a cloud drive; "
             "the gdrive card's export reads Docs and Sheets",
    ),
    "gmail": Compartment(
        name="gmail", card="gmail", label="Gmail", scopes=(GMAIL_READONLY, GMAIL_COMPOSE),
        marker="google-gmail.json",
        allow=(("GET", rf"{_GMAIL_API}/threads(?:/[A-Za-z0-9]{{1,64}})?{_QUERY}"),
               ("POST", rf"{_GMAIL_API}/drafts")),
        body={"message": frozenset({"raw", "threadId"})},
        done="Gmail connected — the gmail card reads threads and makes drafts; it never sends",
    ),
    "calendar": Compartment(
        name="calendar", card="gcal", label="Google Calendar", scopes=(CALENDAR_READONLY,),
        marker="google-calendar.json",
        allow=(("GET", rf"{_CAL_API}/events{_QUERY}"),
               ("POST", rf"{_CAL_API}/events\?sendUpdates=none")),
        extra={"events": CALENDAR_EVENTS},
        body={"summary": None, "location": None, "description": None,
              "start": frozenset({"date", "dateTime"}), "end": frozenset({"date", "dateTime"})},
        done="Google Calendar connected — the gcal card reads your primary calendar",
    ),
    # proposals/drive-memory.md D0: the drive store's copies, in xlii's own
    # folder. drive.file sees only what xlii made; no DELETE (a removed file is
    # trashed), no permissions, no sharing.
    "drive_files": Compartment(
        name="drive_files", card="", label="Google Drive (xlii's folder)", scopes=(DRIVE_FILE,),
        marker="google-drive-files.json",
        allow=(("GET", rf"{_DRIVE_API}/files(?:/{_ID})?{_QUERY}"),
               ("GET", rf"{_DRIVE_API}/about{_QUERY}"),
               ("POST", rf"{_DRIVE_API}/files{_QUERY}"),
               ("POST", rf"{_DRIVE_UPLOAD}/files\?uploadType=multipart(?:&[^#]*)?"),
               ("PATCH", rf"{_DRIVE_API}/files/{_ID}{_QUERY}"),
               ("PATCH", rf"{_DRIVE_UPLOAD}/files/{_ID}\?uploadType=multipart(?:&[^#]*)?")),
        body={"name": None, "mimeType": None, "trashed": None, "parents": STRINGS,
              "appProperties": frozenset({"xlii_ref", "xlii_relpath", "xlii_sha256"})},
        done="Google Drive (xlii's folder) connected — the drive store keeps project copies there; "
             "`xlii init --storage drive` uses it",
    ),
}
ALIASES = {"gdrive": "drive", "gcal": "calendar", "mail": "gmail", "drive-files": "drive_files"}


class GoogleAuthError(RuntimeError):
    """A Google step failed or was refused; the message says what to do next."""


def compartment(name: str) -> Compartment:
    key = ALIASES.get(str(name or "").strip().lower(), str(name or "").strip().lower())
    try:
        return COMPARTMENTS[key]
    except KeyError:
        raise GoogleAuthError(f"no Google card {name!r} — {' | '.join(COMPARTMENTS)}") from None


def connect_command(name: str, *, extra: tuple[str, ...] = ()) -> str:
    c = compartment(name)
    return f"xlii auth google {c.name.replace('_', '-')}" + "".join(f" --{x}" for x in extra)


def short_scope(scope: str) -> str:
    return scope[len(_S):] if scope.startswith(_S) else scope


def scope_lines(name: str, extra: tuple[str, ...] = ()) -> list[str]:
    """The scopes a connect asks for, each with what it allows — printed
    before the browser opens."""
    c = compartment(name)
    return [f"{short_scope(s)} — {SCOPE_MEANS.get(s, s)}" for s in _asked(c, extra)]


def _asked(c: Compartment, extra: tuple[str, ...]) -> tuple[str, ...]:
    out = list(c.scopes)
    for flag in extra:
        if flag not in c.extra:
            raise GoogleAuthError(f"--{flag} is not a {c.label} option"
                                  + (f" ({', '.join('--' + k for k in c.extra)})" if c.extra else ""))
        out.append(c.extra[flag])
    return tuple(dict.fromkeys(out))


# --------------------------------------------------------------------------- #
#  the wire (one seam — tests replace it)
# --------------------------------------------------------------------------- #

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        raise GoogleAuthError(f"Google redirected the request ({code}) — refused: a token follows no redirect")


def _http(method: str, url: str, *, data: Optional[dict] = None, headers: Optional[dict] = None,
          timeout: float = 30.0, body: Optional[bytes] = None, max_bytes: int = 0) -> tuple[int, bytes]:
    """One request: a form (*data*) or raw *body*; the answer's status and
    bytes. *max_bytes* > 0 refuses a longer answer instead of reading it."""
    hdrs = dict(headers or {})
    if data is not None:
        body = urllib.parse.urlencode(data).encode()
        hdrs.setdefault("Content-Type", "application/x-www-form-urlencoded")
    req = urllib.request.Request(url, data=body, method=method, headers=hdrs)
    opener = urllib.request.build_opener(_NoRedirect())
    try:
        with opener.open(req, timeout=timeout) as resp:  # noqa: S310 — fixed Google hosts (wall)
            raw = resp.read(max_bytes + 1) if max_bytes > 0 else resp.read()
            status = int(getattr(resp, "status", 200) or 200)
    except urllib.error.HTTPError as e:
        return int(e.code), (e.read(65536) if e.fp else b"")
    except GoogleAuthError:
        raise
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise GoogleAuthError(f"network: {e}") from e
    if max_bytes > 0 and len(raw) > max_bytes:
        raise GoogleAuthError(f"Google's answer is larger than {max_bytes:,} bytes — not read")
    return status, raw


def _wire(method: str, url: str, **kw: Any) -> tuple[int, bytes]:
    return _http(method, url, **kw)          # looked up at call time: the seam tests replace


def _json(status: int, raw: bytes, what: str) -> dict:
    try:
        doc = json.loads(raw.decode("utf-8", "replace")) if raw else {}
    except ValueError:
        doc = {}
    if not isinstance(doc, dict):
        doc = {}
    if status >= 400:
        err: Any = doc.get("error_description") or doc.get("error") or raw[:200].decode("utf-8", "replace")
        if isinstance(err, dict):
            err = err.get("message") or json.dumps(err)[:200]
        raise GoogleAuthError(f"{what}: HTTP {status}: {' '.join(str(err).split())[:300]}")
    return doc


# --------------------------------------------------------------------------- #
#  the request wall: a compartment's token goes to its own API only
# --------------------------------------------------------------------------- #

def _sends(url: str) -> bool:
    """Any request whose path names a send — ``…/send`` or ``…:send``, in any
    case, however it is quoted. No Google card sends anything (a Gmail draft
    waits in Drafts; a calendar event goes out with ``sendUpdates=none``)."""
    try:
        path = urllib.parse.urlsplit(url).path
    except ValueError:
        return True
    text = path
    for _ in range(4):
        once = urllib.parse.unquote(text)
        if once == text:
            break
        text = once
    return any(seg.strip().lower() == "send" or seg.lower().endswith(":send") for seg in re.split(r"[/;]", text))


def wall(name: str, method: str, url: str) -> str:
    """'' when *method* *url* is one this compartment's token may go to, else
    the refusal. A send is refused first, for every compartment."""
    c = compartment(name)
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in str(url or "")):
        return f"refused: {method} {_shown(url)} carries a space or a control character — nothing was sent"
    if _sends(url):
        return f"refused: {method} {_shown(url)} is a send — no Google card sends; nothing was sent"
    m = str(method or "").upper()
    for allowed_method, pattern in c.allow:
        if m == allowed_method and re.fullmatch(pattern, str(url or "")):
            return ""
    return (f"refused: {m} {_shown(url)} is not a {c.label} request this card makes — "
            f"the {c.name} token goes nowhere else; nothing was sent")


def body_refusal(name: str, body: Any) -> str:
    """'' when *body* (a request's JSON) has only the keys this compartment's
    requests carry, else the refusal (G3 review L8)."""
    if body is None:
        return ""
    c = compartment(name)
    if not isinstance(body, dict):
        return f"refused: a {c.label} request body is an object — nothing was sent"
    for key, value in body.items():
        if key not in c.body:
            return f"refused: {key!r} is not in a {c.label} request this card makes — nothing was sent"
        inner = c.body[key]
        if inner == STRINGS:
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                return f"refused: {key!r} is a list of names in a {c.label} request — nothing was sent"
            continue
        if inner is None:
            if isinstance(value, (dict, list)):
                return f"refused: {key!r} is a plain value in a {c.label} request — nothing was sent"
            continue
        if not isinstance(value, dict) or not set(value) <= inner:
            extra = sorted(set(value) - inner) if isinstance(value, dict) else [type(value).__name__]
            return (f"refused: {key!r} carries {', '.join(map(str, extra))}, not in a {c.label} request "
                    "this card makes — nothing was sent")
    return ""


def _shown(url: str) -> str:
    try:
        u = urllib.parse.urlsplit(str(url))
        return f"{u.scheme}://{u.netloc}{u.path}"[:160]
    except ValueError:
        return "(an unreadable URL)"


# --------------------------------------------------------------------------- #
#  the connected marker (non-secret; never touches the vault)
# --------------------------------------------------------------------------- #

def marker_path(name: str) -> Path:
    from xlii.config import global_config_dir

    return global_config_dir() / compartment(name).marker


def _read_marker(name: str, marker: Optional[Path]) -> dict:
    try:
        doc = json.loads((marker or marker_path(name)).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def is_connected(name: str, *, marker: Optional[Path] = None) -> bool:
    """True when a sign-in for this compartment completed on this install.
    Reads a plain marker — no vault, no keyring."""
    return bool(_read_marker(name, marker).get("connected"))


def compartment_status(*, markers: Optional[dict[str, Path]] = None) -> dict[str, bool]:
    """``{compartment: connected}`` for every Google compartment — the marker
    files only (no vault, no keyring, no network); an unreadable marker reads
    as not connected. *markers* replaces a compartment's marker path (tests)."""
    paths = markers or {}
    return {name: is_connected(name, marker=paths.get(name)) for name in COMPARTMENTS}


def card_compartment(card_id: Any) -> str:
    """The compartment a stock Google card signs in with (``gmail`` → ``gmail``,
    ``gcal`` → ``calendar``, ``gdrive`` → ``drive``), '' for any other card."""
    pid = str(card_id or "").strip()
    return next((c.name for c in COMPARTMENTS.values() if c.card and c.card == pid), "")


def linked_cards(card_ids: Any, *, status: Optional[dict[str, bool]] = None) -> list[str]:
    """*card_ids* minus every Google card whose compartment is not connected on
    this install — what a seat's prompt may name (antigravity A3: an unlinked
    compartment stays silent: no ledger line, no hand Mojo routes to). The card
    stays on the loadout and callable; its own refusal says how to connect it.
    Never raises: a marker that cannot be read is a compartment not connected."""
    ids = [str(p) for p in (card_ids or ())]
    if not any(card_compartment(p) for p in ids):
        return ids
    try:
        state = status if status is not None else compartment_status()
    except Exception:  # noqa: BLE001 — no config dir: every Google card is unlinked
        state = {}
    return [p for p in ids if not card_compartment(p) or state.get(card_compartment(p), False)]


def granted_scopes(name: str, *, marker: Optional[Path] = None) -> frozenset:
    """The scopes Google granted at the last connect (Google's consent screen
    lets the owner untick one). A marker that says none: the compartment's own."""
    doc = _read_marker(name, marker)
    raw = str(doc.get("scope") or "").split()
    return frozenset(raw) if raw else frozenset(compartment(name).scopes)


def require_scope(name: str, scope: str, *, marker: Optional[Path] = None) -> None:
    """Refuse, before anything is sent, a verb whose scope Google did not grant."""
    if scope in granted_scopes(name, marker=marker):
        return
    c = compartment(name)
    extra = tuple(k for k, v in c.extra.items() if v == scope)
    raise GoogleAuthError(f"{c.label} was connected without {short_scope(scope)} — connect it again "
                          f"with `{connect_command(name, extra=extra)}` and leave that box ticked; nothing was sent")


def _write_marker(name: str, on: bool, *, scopes: tuple[str, ...] = (), marker: Optional[Path] = None) -> None:
    from xlii.atomicio import write_text_atomic

    path = marker or marker_path(name)
    if not on:
        try:
            path.unlink()
        except OSError:
            pass  # already gone is the goal
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(path, json.dumps({"connected": True, "scope": " ".join(scopes),
                                        "at": int(time.time())}) + "\n")


# --------------------------------------------------------------------------- #
#  credentials (vault)
# --------------------------------------------------------------------------- #

def _vault(*, create: bool = True):
    from xlii.vault import Vault, VaultError

    try:
        return Vault.unlock(create_if_missing=create)
    except VaultError as e:
        raise GoogleAuthError(f"vault locked: {e}") from e


def client(vault: Any = None) -> tuple[str, str]:
    """The owner's Desktop OAuth client (the gdrive card's slot)."""
    slot = (vault or _vault()).get(CLIENT_NS)
    cid, secret = slot.get(CLIENT_ID_VAR, "").strip(), slot.get(CLIENT_SECRET_VAR, "").strip()
    if not cid or not secret:
        raise GoogleAuthError(
            "no Google OAuth client yet — create one (type Desktop app) in Google Cloud "
            "Console, then run gdrive.set with its client id and secret "
            "(/plugin subscribe gdrive, the card lists the steps); the one client signs in "
            "Drive, Gmail and Calendar, each on its own"
        )
    return cid, secret


def refresh_token(name: str, vault: Any = None) -> str:
    """This compartment's refresh token, from its own slot only. Drive's from
    before G3 (the card's ``gdrive`` slot) is moved there the first time."""
    c = compartment(name)
    v = vault or _vault()
    token = str(v.get(c.vault_ns).get(TOKEN_VAR) or "")
    if token or c.name != "drive":
        return token
    legacy = str(v.get(LEGACY_DRIVE_NS).get(LEGACY_DRIVE_VAR) or "")
    if legacy:
        v.set(c.vault_ns, TOKEN_VAR, legacy)
        v.unset(LEGACY_DRIVE_NS, LEGACY_DRIVE_VAR)
    return legacy


# --------------------------------------------------------------------------- #
#  sign-in: loopback redirect + PKCE (Google's installed-app flow)
# --------------------------------------------------------------------------- #

def _pkce() -> tuple[str, str]:
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(48)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def consent_url(client_id: str, redirect: str, state: str, challenge: str, scopes: tuple[str, ...]) -> str:
    q = {
        "client_id": client_id, "redirect_uri": redirect, "response_type": "code",
        "scope": " ".join(scopes), "state": state, "code_challenge": challenge,
        "code_challenge_method": "S256",
        "access_type": "offline", "prompt": "consent",   # a refresh token every time
    }
    return f"{AUTH_URL}?{urllib.parse.urlencode(q)}"


REQUEST_TIMEOUT_S = 10          # one loopback request's socket: a stalled client is dropped


def wait_for_code(expect_state: str, timeout: float, on_listen: Callable[[str], None],
                  *, label: str = "Google", port: int = 0, who: str = "Google") -> str:
    """One-shot listener on 127.0.0.1:<random>. Calls ``on_listen(redirect_uri)``
    once bound, returns the ``code`` Google redirects back with.

    *port* binds a fixed port instead (X matches its callback URL exactly —
    proposals/x-signin.md), and *who* names the provider in the refusals; a
    port already taken is a :class:`GoogleAuthError` naming it.

    Only a request carrying this sign-in's ``state`` (compared in constant
    time) counts, and only the FIRST such request: any other request (a
    favicon, a stray tab, a guess without the state) is answered 400 and the
    wait goes on; a later request cannot replace the first answer (G3 review
    M1). Each connection is served on its own thread with a
    :data:`REQUEST_TIMEOUT_S` socket timeout, so an idle client never holds
    the listener past *timeout*."""
    import http.server

    got: dict[str, str] = {}
    done = threading.Event()
    lock = threading.Lock()
    shown = html.escape(label)
    want = str(expect_state or "").encode("utf-8")

    class _H(http.server.BaseHTTPRequestHandler):
        timeout = REQUEST_TIMEOUT_S

        def _answer(self, status: int, page: str) -> None:
            body = page.encode()
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802 — http.server's hook name
            q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).items() if v}
            ours = bool(want) and secrets.compare_digest(str(q.get("state", "")).encode("utf-8"), want)
            if not ours:
                self._answer(400, "<p>xlii: this is not the reply to the sign-in that is waiting.</p>")
                return
            with lock:
                first = not done.is_set()
                if first:
                    got.update(q)
                    done.set()
            if not first:
                self._answer(400, "<p>xlii: this sign-in already has its answer.</p>")
                return
            ok = "code" in q and "error" not in q
            error = html.escape(q.get("error", "no code"))
            self._answer(200, f"<p>xlii: {shown} is connected — you can close this tab.</p>" if ok
                         else f"<p>xlii: sign-in did not finish ({error}).</p>")

        def log_message(self, *args: Any) -> None:
            return  # keep the face quiet

    class _Server(http.server.ThreadingHTTPServer):
        daemon_threads = True            # a stalled connection never blocks the close
        block_on_close = False

    try:
        srv = _Server(("127.0.0.1", int(port)), _H)
    except OSError as e:
        raise GoogleAuthError(f"127.0.0.1:{port} is taken ({e.strerror or e}) — close what holds it, "
                              "or connect with another port registered on the app") from e
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True)
    t.start()
    try:
        on_listen(f"http://127.0.0.1:{port}")
        if not done.wait(timeout):
            raise GoogleAuthError(f"no answer from {who} within {int(timeout)}s — run connect again")
    finally:
        srv.shutdown()
        srv.server_close()
    if got.get("error"):
        raise GoogleAuthError(f"{who} refused: {got['error']}")
    if not got.get("code"):
        raise GoogleAuthError(f"{who}'s reply carried no code — run connect again")
    return got["code"]


def connect(name: str, *, extra: tuple[str, ...] = (), open_url: Optional[Callable[[str], Any]] = None,
            say: Callable[[str], None] = lambda s: None, timeout: float = CONNECT_TIMEOUT_S,
            http: Optional[Callable[..., tuple[int, bytes]]] = None, marker: Optional[Path] = None) -> str:
    """Sign ONE compartment in: say the scopes, open Google's consent page,
    catch the code, store the refresh token in the compartment's own slot and
    mark it connected with the scopes Google granted. Returns one line."""
    c = compartment(name)
    scopes = _asked(c, tuple(extra))
    if open_url is None:
        import webbrowser

        open_url = webbrowser.open
    wire = http or _wire
    vault = _vault()
    cid, secret = client(vault)
    verifier, challenge = _pkce()
    state = secrets.token_urlsafe(16)
    redirect_box: dict[str, str] = {}
    say(f"{c.label} — Google will ask you to allow:\n" + "\n".join(f"  · {line}" for line in scope_lines(c.name, extra)))

    def _listening(redirect: str) -> None:
        redirect_box["uri"] = redirect
        url = consent_url(cid, redirect, state, challenge, scopes)
        say(f"opening Google's consent page — if no browser appears, open:\n{url}")
        try:
            open_url(url)
        except Exception:  # noqa: BLE001 — the printed URL is the fallback
            pass

    code = wait_for_code(state, timeout, _listening, label=c.label)
    status_code, raw = wire("POST", TOKEN_URL, data={
        "code": code, "client_id": cid, "client_secret": secret,
        "redirect_uri": redirect_box["uri"], "grant_type": "authorization_code",
        "code_verifier": verifier,
    })
    doc = _json(status_code, raw, "token exchange")
    refresh = str(doc.get("refresh_token") or "")
    if not refresh:
        raise GoogleAuthError("Google sent no refresh token — remove xlii's access at "
                              f"{REVOKE_PAGE} and connect again")
    granted = tuple(str(doc.get("scope") or "").split()) or scopes
    vault.set(c.vault_ns, TOKEN_VAR, refresh)
    if c.name == "drive" and vault.has(LEGACY_DRIVE_NS, LEGACY_DRIVE_VAR):
        vault.unset(LEGACY_DRIVE_NS, LEGACY_DRIVE_VAR)          # one Drive token, in its own slot
    _cache_access(c.name, str(doc.get("access_token") or ""), int(doc.get("expires_in") or 0))
    _write_marker(c.name, True, scopes=granted, marker=marker)
    missing = [short_scope(s) for s in scopes if s not in granted]
    tail = f" — NOT granted: {', '.join(missing)} (the actions that need it refuse until you connect again)" if missing else ""
    return c.done + tail


def disconnect(name: str, *, marker: Optional[Path] = None) -> str:
    """Forget this compartment on this install: its token, its marker, its
    cached access. The other cards' grants stand."""
    c = compartment(name)
    try:
        v = _vault()
        v.unset(c.vault_ns, TOKEN_VAR)
        if c.name == "drive":
            v.unset(LEGACY_DRIVE_NS, LEGACY_DRIVE_VAR)
    except GoogleAuthError:
        pass  # a locked vault still clears the marker; the token is inert without it
    _write_marker(c.name, False, marker=marker)
    _ACCESS[c.name].clear()
    return (f"{c.label} disconnected on this install (Google still lists xlii's access until you "
            f"remove it at {REVOKE_PAGE} — that removes it for every card at once)")


def status(name: str, *, marker: Optional[Path] = None) -> str:
    c = compartment(name)
    if is_connected(c.name, marker=marker):
        scopes = ", ".join(sorted(short_scope(s) for s in granted_scopes(c.name, marker=marker)))
        return f"{c.label}: connected ({scopes})" + (f" — the {c.card} card" if c.card else "")
    return (f"{c.label}: not connected — store your OAuth client with gdrive.set, then "
            f"`{connect_command(c.name)}`")


# --------------------------------------------------------------------------- #
#  access token (refreshed, cached in memory, per compartment)
# --------------------------------------------------------------------------- #

_ACCESS: dict[str, dict[str, Any]] = {name: {} for name in COMPARTMENTS}
_ACCESS_LOCK = threading.Lock()


def _cache_access(name: str, token: str, expires_in: int) -> None:
    if token:
        with _ACCESS_LOCK:
            _ACCESS[name].update(token=token, until=time.time() + max(0, expires_in - 60))


def access_token(name: str, *, http: Optional[Callable[..., tuple[int, bytes]]] = None,
                 marker: Optional[Path] = None) -> str:
    """A live access token for this compartment — from its own refresh token,
    never another's."""
    c = compartment(name)
    cache = _ACCESS[c.name]
    with _ACCESS_LOCK:
        if cache.get("token") and time.time() < float(cache.get("until") or 0):
            return str(cache["token"])
    if not is_connected(c.name, marker=marker):
        raise GoogleAuthError(f"{c.label} is not connected — `{connect_command(c.name)}`")
    vault = _vault()
    cid, secret = client(vault)
    refresh = refresh_token(c.name, vault)
    if not refresh:
        raise GoogleAuthError(f"no {c.label} sign-in stored — `{connect_command(c.name)}`")
    status_code, raw = (http or _wire)("POST", TOKEN_URL, data={
        "client_id": cid, "client_secret": secret, "refresh_token": refresh,
        "grant_type": "refresh_token",
    })
    if status_code == 400 and b"invalid_grant" in raw:
        raise GoogleAuthError(f"Google no longer accepts the stored {c.label} sign-in (expired or removed; an "
                              "app left in Testing gets 7-day sign-ins) — connect again: "
                              f"`{connect_command(c.name)}`")
    doc = _json(status_code, raw, "token refresh")
    token = str(doc.get("access_token") or "")
    if not token:
        raise GoogleAuthError("token refresh returned no access token")
    _cache_access(c.name, token, int(doc.get("expires_in") or 3600))
    return token


def request(name: str, method: str, url: str, *, json_body: Any = None, max_bytes: int = 0,
            timeout: float = 30.0, http: Optional[Callable[..., tuple[int, bytes]]] = None,
            marker: Optional[Path] = None, upload: Optional[tuple[dict, bytes]] = None) -> tuple[int, bytes]:
    """One API request with this compartment's token — after :func:`wall`
    passed it (a refused request reads no token and sends nothing). *upload*
    is ``(metadata, data)`` for a Drive multipart upload: the metadata passes
    :func:`body_refusal` like a JSON body does."""
    why = wall(name, method, url) or body_refusal(name, json_body if upload is None else upload[0])
    if why:
        raise GoogleAuthError(why)
    token = access_token(name, http=http, marker=marker)
    headers = {"Authorization": f"Bearer {token}"}
    kw: dict[str, Any] = {"headers": headers}
    if upload is not None:
        boundary = "xlii-" + secrets.token_hex(16)
        meta, data = upload
        kw["body"] = (f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n"
                      f"{json.dumps(meta)}\r\n--{boundary}\r\nContent-Type: application/octet-stream\r\n\r\n"
                      ).encode("utf-8") + bytes(data) + f"\r\n--{boundary}--".encode("ascii")
        headers["Content-Type"] = f"multipart/related; boundary={boundary}"
    elif json_body is not None:
        kw["body"] = json.dumps(json_body).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    if max_bytes:
        kw["max_bytes"] = int(max_bytes)
    if timeout != 30.0:
        kw["timeout"] = timeout
    return (http or _wire)(str(method).upper(), url, **kw)


def request_json(name: str, method: str, url: str, what: str, **kw: Any) -> dict:
    return _json(*request(name, method, url, **kw), what)
