"""X sign-in on the owner's own account — proposals/x-signin.md (X0, X1).

The owner brings ONE X app (developer.x.com → the app's *User authentication
settings*: OAuth 2.0, type **Native App** or **Web App**, callback
``http://127.0.0.1:8737/callback``) and stores its client id — and its
secret, for a Web App — with the stock ``x`` card's ``set`` form. Then
``xlii auth x`` signs the account in: it prints the scopes, opens X's
consent page, catches the code on a FIXED loopback port (X matches the
callback URL exactly, so the port cannot be random as Google's is), and
keeps the refresh token in the reserved vault slot ``xlii:x``. No card can
declare, read or be handed that slot (``vault.env_for_plugins`` skips
``xlii:``); only the shipped ``x`` script reaches it, through this module.

Every request the token makes passes :func:`wall`: ``GET /2/users/me``,
``GET /2/users/<the signed-in account's id>/mentions`` and — with the
``tweet.write`` grant (``xlii auth x --post``) — ``POST /2/tweets`` carrying
only ``text`` and ``reply.in_reply_to_tweet_id``. Nothing else: no DM, no
like, no follow, no delete, no media. A refused request reads no token and
sends nothing.

X's access token lives two hours; the refresh token (``offline.access``) may
be rotated on every refresh — the docs do not say, so whatever refresh token
comes back is stored, and a refresh runs under a file lock so two processes
never spend the same one.

Whether the account is connected, its granted scopes, its id and handle are a
NON-secret marker (``x.json`` in the config dir), so a status line never
unlocks the vault. All network I/O goes through :func:`_http` so tests fake
it; no request follows a redirect.

The walls hold for xlii's own code path — the card, its script, this module.
They are not an operating-system boundary: any program running as the owner
can unlock the vault and read the token (the same note as google_oauth).
"""

from __future__ import annotations

import base64
import contextlib
import json
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

__all__ = [
    "XAuthError",
    "access_token",
    "account",
    "body_refusal",
    "connect",
    "connect_command",
    "disconnect",
    "granted_scopes",
    "is_connected",
    "request",
    "request_json",
    "require_scope",
    "status",
    "wall",
]

AUTH_URL = "https://x.com/i/oauth2/authorize"
TOKEN_URL = "https://api.x.com/2/oauth2/token"
REVOKE_URL = "https://api.x.com/2/oauth2/revoke"
API = "https://api.x.com/2"
APPS_PAGE = "https://developer.x.com/en/portal/projects-and-apps"
REVOKE_PAGE = "https://x.com/settings/connected_apps"
CONNECT_TIMEOUT_S = 300

CLIENT_NS = "x"                      # the stock x card's own slot (x.set)
CLIENT_ID_VAR = "X_CLIENT_ID"
CLIENT_SECRET_VAR = "X_CLIENT_SECRET"
TOKEN_NS = "xlii:x"                  # reserved: no card can name it
TOKEN_VAR = "REFRESH_TOKEN"
MARKER = "x.json"
LOCK = "x.lock"

DEFAULT_PORT = 8737
CALLBACK_PATH = "/callback"

READ = "tweet.read"
USERS = "users.read"
OFFLINE = "offline.access"
WRITE = "tweet.write"
SCOPES = (READ, USERS, OFFLINE)
EXTRA = {"post": WRITE}
SCOPE_MEANS = {
    READ: "read the posts this account can see (its mentions)",
    USERS: "read accounts this account can see (who it is, who wrote to it)",
    OFFLINE: "stay signed in until you revoke it (a refresh token)",
    WRITE: "post and reply as this account — every post is your line, approved one by one",
}

_ID = r"[0-9]{1,25}"
_QUERY = r"(?:\?[^#]*)?"
POST_URL = f"{API}/tweets"


class XAuthError(RuntimeError):
    """One line the owner can act on; never carries a token."""


def connect_command(extra: tuple[str, ...] = (), port: int = DEFAULT_PORT) -> str:
    flags = "".join(f" --{f}" for f in extra) + ("" if int(port) == DEFAULT_PORT else f" --port {int(port)}")
    return f"xlii auth x{flags}"


def callback_url(port: int = DEFAULT_PORT) -> str:
    return f"http://127.0.0.1:{int(port)}{CALLBACK_PATH}"


def scope_lines(extra: tuple[str, ...] = ()) -> list[str]:
    return [f"{s} — {SCOPE_MEANS[s]}" for s in _asked(extra)]


def _asked(extra: tuple[str, ...]) -> tuple[str, ...]:
    out = list(SCOPES)
    for flag in extra:
        if flag not in EXTRA:
            raise XAuthError(f"--{flag} is not an X option ({', '.join('--' + k for k in EXTRA)})")
        out.append(EXTRA[flag])
    return tuple(dict.fromkeys(out))


# --------------------------------------------------------------------------- #
#  the wire (one seam — tests replace it)
# --------------------------------------------------------------------------- #

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        raise XAuthError(f"X redirected the request ({code}) — refused: a token follows no redirect")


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
        with opener.open(req, timeout=timeout) as resp:  # noqa: S310 — fixed X hosts (wall)
            raw = resp.read(max_bytes + 1) if max_bytes > 0 else resp.read()
            status = int(getattr(resp, "status", 200) or 200)
    except urllib.error.HTTPError as e:
        return int(e.code), (e.read(65536) if e.fp else b"")
    except XAuthError:
        raise
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise XAuthError(f"network: {e}") from e
    if max_bytes > 0 and len(raw) > max_bytes:
        raise XAuthError(f"X's answer is larger than {max_bytes:,} bytes — not read")
    return status, raw


def _wire(method: str, url: str, **kw: Any) -> tuple[int, bytes]:
    return _http(method, url, **kw)          # looked up at call time: the seam tests replace


def server_words(raw: bytes) -> str:
    """X's own reason, one line: ``error_description`` / ``detail`` /
    ``errors[0].message`` / ``title``, else the first bytes."""
    try:
        doc = json.loads(raw.decode("utf-8", "replace")) if raw else {}
    except ValueError:
        doc = {}
    said: Any = ""
    if isinstance(doc, dict):
        errs = doc.get("errors")
        first = errs[0] if isinstance(errs, list) and errs and isinstance(errs[0], dict) else {}
        said = (doc.get("error_description") or doc.get("detail") or first.get("message")
                or doc.get("title") or doc.get("error") or "")
    if not said:
        said = raw[:200].decode("utf-8", "replace") if raw else "(no reason given)"
    return " ".join(str(said).split())[:300]


def _json(status: int, raw: bytes, what: str) -> dict:
    if status >= 400:
        raise XAuthError(f"{what}: X answered HTTP {status}: {server_words(raw)}")
    try:
        doc = json.loads(raw.decode("utf-8", "replace")) if raw else {}
    except ValueError:
        raise XAuthError(f"{what}: X answered something that is not JSON") from None
    if not isinstance(doc, dict):
        raise XAuthError(f"{what}: X answered something that is not an object")
    return doc


# --------------------------------------------------------------------------- #
#  the request wall: the token goes to the x card's own requests only
# --------------------------------------------------------------------------- #

def _shown(url: Any) -> str:
    try:
        u = urllib.parse.urlsplit(str(url))
        return f"{u.scheme}://{u.netloc}{u.path}"[:160]
    except ValueError:
        return "(an unreadable URL)"


def wall(method: str, url: str, *, marker: Optional[Path] = None) -> str:
    """'' when *method* *url* is a request the x card makes, else the refusal.
    Mentions are the signed-in account's own (its id from the marker); a post
    needs the ``tweet.write`` grant."""
    u = str(url or "")
    m = str(method or "").upper()
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in u):
        return f"refused: {m} {_shown(u)} carries a space or a control character — nothing was sent"
    if m == "GET" and re.fullmatch(rf"{re.escape(API)}/users/me{_QUERY}", u):
        return ""
    hit = re.fullmatch(rf"{re.escape(API)}/users/({_ID})/mentions{_QUERY}", u) if m == "GET" else None
    if hit:
        own = str(account(marker=marker).get("id") or "")
        if own and hit.group(1) == own:
            return ""
        return (f"refused: GET {_shown(u)} reads another account's mentions — the x token reads only "
                "the signed-in account's own; nothing was sent")
    if m == "POST" and u == POST_URL:
        if WRITE not in granted_scopes(marker=marker):
            return (f"refused: posting needs the {WRITE} grant — connect with `{connect_command(('post',))}`; "
                    "nothing was sent")
        return ""
    return (f"refused: {m} {_shown(u)} is not a request the x card makes — the x token goes nowhere "
            "else (no DM, like, follow, delete or media); nothing was sent")


def body_refusal(method: str, url: str, body: Any) -> str:
    """'' when *body* is what the x card's request carries: nothing on a GET;
    a post's ``text`` and, for a reply, ``reply.in_reply_to_tweet_id`` only."""
    if str(method or "").upper() != "POST":
        return "" if body is None else "refused: a read carries no body — nothing was sent"
    if not isinstance(body, dict) or not isinstance(body.get("text"), str) or not body["text"].strip():
        return "refused: a post is an object with its text — nothing was sent"
    stray = sorted(set(body) - {"text", "reply"})
    if stray:
        return f"refused: a post carries only text and reply, not {', '.join(stray)} — nothing was sent"
    if "reply" in body:
        r = body["reply"]
        if (not isinstance(r, dict) or set(r) != {"in_reply_to_tweet_id"}
                or not re.fullmatch(_ID, str(r.get("in_reply_to_tweet_id") or ""))):
            return "refused: a reply carries only in_reply_to_tweet_id (a post id) — nothing was sent"
    return ""


# --------------------------------------------------------------------------- #
#  the connected marker (non-secret; never touches the vault)
# --------------------------------------------------------------------------- #

def marker_path() -> Path:
    from xlii.config import global_config_dir

    return global_config_dir() / MARKER


def _read_marker(marker: Optional[Path]) -> dict:
    try:
        doc = json.loads((marker or marker_path()).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def is_connected(*, marker: Optional[Path] = None) -> bool:
    return bool(_read_marker(marker).get("connected"))


def account(*, marker: Optional[Path] = None) -> dict:
    """``{"id", "username"}`` of the signed-in account ({} when none)."""
    doc = _read_marker(marker)
    if not doc.get("connected"):
        return {}
    return {"id": str(doc.get("id") or ""), "username": str(doc.get("username") or "")}


def granted_scopes(*, marker: Optional[Path] = None) -> frozenset:
    doc = _read_marker(marker)
    if not doc.get("connected"):
        return frozenset()
    raw = str(doc.get("scope") or "").split()
    return frozenset(raw) if raw else frozenset(SCOPES)


def require_scope(scope: str, *, marker: Optional[Path] = None) -> None:
    """Refuse, before anything is sent, a verb whose scope X did not grant."""
    if not is_connected(marker=marker):
        raise XAuthError(f"X is not connected — `{connect_command()}`")
    if scope in granted_scopes(marker=marker):
        return
    extra = tuple(k for k, v in EXTRA.items() if v == scope)
    raise XAuthError(f"X was connected without {scope} — connect again with "
                     f"`{connect_command(extra)}`; nothing was sent")


def _write_marker(on: bool, *, scopes: tuple[str, ...] = (), who: Optional[dict] = None,
                  marker: Optional[Path] = None) -> None:
    from xlii.atomicio import write_text_atomic

    path = marker or marker_path()
    if not on:
        try:
            path.unlink()
        except OSError:
            pass  # already gone is the goal
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    who = who or {}
    write_text_atomic(path, json.dumps({"connected": True, "scope": " ".join(scopes),
                                        "id": str(who.get("id") or ""),
                                        "username": str(who.get("username") or ""),
                                        "at": int(time.time())}) + "\n")


@contextlib.contextmanager
def _refresh_lock(marker: Optional[Path] = None) -> Iterator[None]:
    """One refresh at a time across processes — a rotated refresh token spent
    twice is a dead sign-in."""
    import fcntl

    path = (marker or marker_path()).with_name(LOCK)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


# --------------------------------------------------------------------------- #
#  credentials (vault)
# --------------------------------------------------------------------------- #

def _vault(*, create: bool = True):
    from xlii.vault import Vault, VaultError

    try:
        return Vault.unlock(create_if_missing=create)
    except VaultError as e:
        raise XAuthError(f"vault locked: {e}") from e


def client(vault: Any = None) -> tuple[str, str]:
    """The owner's X app: its client id, and its secret ('' for a Native App)."""
    slot = (vault or _vault()).get(CLIENT_NS)
    cid, secret = slot.get(CLIENT_ID_VAR, "").strip(), slot.get(CLIENT_SECRET_VAR, "").strip()
    if not cid:
        raise XAuthError(
            f"no X app yet — at {APPS_PAGE} turn on OAuth 2.0 in the app's user authentication "
            f"settings (Native App, or Web App with its secret), add the callback {callback_url()}, "
            "then run x.set with its client id (/plugin subscribe x lists the steps)"
        )
    return cid, secret


def _token_call(cid: str, secret: str, form: dict) -> tuple[dict, dict]:
    """The token endpoint's form and headers: a Web App's secret goes as HTTP
    Basic; a Native App sends its client id in the form."""
    if secret:
        basic = base64.b64encode(f"{cid}:{secret}".encode()).decode()
        return dict(form), {"Authorization": f"Basic {basic}"}
    return {**form, "client_id": cid}, {}


# --------------------------------------------------------------------------- #
#  sign-in: fixed loopback redirect + S256 PKCE
# --------------------------------------------------------------------------- #

def consent_url(client_id: str, redirect: str, state: str, challenge: str, scopes: tuple[str, ...]) -> str:
    q = {
        "response_type": "code", "client_id": client_id, "redirect_uri": redirect,
        "scope": " ".join(scopes), "state": state, "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    return f"{AUTH_URL}?{urllib.parse.urlencode(q, quote_via=urllib.parse.quote)}"


def connect(*, extra: tuple[str, ...] = (), port: int = DEFAULT_PORT,
            open_url: Optional[Callable[[str], Any]] = None, say: Callable[[str], None] = lambda s: None,
            timeout: float = CONNECT_TIMEOUT_S, http: Optional[Callable[..., tuple[int, bytes]]] = None,
            marker: Optional[Path] = None) -> str:
    """Sign the account in: say the scopes and the callback, open X's consent
    page, catch the code, keep the refresh token in ``xlii:x``, learn which
    account it is (``/2/users/me``), and mark it connected. Returns one line."""
    from xlii import google_oauth as go

    scopes = _asked(tuple(extra))
    if open_url is None:
        import webbrowser

        open_url = webbrowser.open
    wire = http or _wire
    vault = _vault()
    cid, secret = client(vault)
    verifier, challenge = go._pkce()
    state = secrets.token_urlsafe(16)
    redirect = callback_url(port)
    say("X — the consent page will ask you to allow:\n" + "\n".join(f"  · {line}" for line in scope_lines(extra))
        + f"\nthe app's callback must be exactly {redirect}")

    def _listening(_base: str) -> None:
        url = consent_url(cid, redirect, state, challenge, scopes)
        say(f"opening X's consent page — if no browser appears, open:\n{url}")
        try:
            open_url(url)
        except Exception:  # noqa: BLE001 — the printed URL is the fallback
            pass

    try:
        code = go.wait_for_code(state, timeout, _listening, label="X", port=int(port), who="X")
    except go.GoogleAuthError as e:
        raise XAuthError(str(e)) from None
    form, headers = _token_call(cid, secret, {
        "code": code, "grant_type": "authorization_code", "redirect_uri": redirect,
        "code_verifier": verifier,
    })
    doc = _json(*wire("POST", TOKEN_URL, data=form, headers=headers), "token exchange")
    refresh = str(doc.get("refresh_token") or "")
    access = str(doc.get("access_token") or "")
    if not refresh or not access:
        raise XAuthError("X sent no refresh token — the app must allow offline.access; connect again")
    granted = tuple(str(doc.get("scope") or "").split()) or scopes
    who = _me(access, wire)
    vault.set(TOKEN_NS, TOKEN_VAR, refresh)
    _cache_access(access, int(doc.get("expires_in") or 0))
    _write_marker(True, scopes=granted, who=who, marker=marker)
    missing = [s for s in scopes if s not in granted]
    tail = f" — NOT granted: {', '.join(missing)} (the actions that need it refuse until you connect again)" if missing else ""
    can = "reads its mentions and replies as your line" if WRITE in granted else "reads its mentions (no posting: --post asks for it)"
    return f"X connected as @{who['username']} — the x card {can}{tail}"


def _me(access: str, wire: Callable[..., tuple[int, bytes]]) -> dict:
    url = f"{API}/users/me"
    doc = _json(*wire("GET", url, headers={"Authorization": f"Bearer {access}"}, max_bytes=1 << 16),
                "who is signed in")
    data = doc.get("data") if isinstance(doc.get("data"), dict) else {}
    uid, name = str(data.get("id") or ""), str(data.get("username") or "")
    if not re.fullmatch(_ID, uid) or not re.fullmatch(r"[A-Za-z0-9_]{1,15}", name):
        raise XAuthError("X did not say which account signed in — nothing was stored; connect again")
    return {"id": uid, "username": name}


def disconnect(*, http: Optional[Callable[..., tuple[int, bytes]]] = None,
               marker: Optional[Path] = None) -> str:
    """Forget the account on this install and ask X to revoke the grant; the
    owner's connected-apps page is the word if X did not answer."""
    revoked = False
    try:
        v = _vault()
        refresh = str(v.get(TOKEN_NS).get(TOKEN_VAR) or "")
        if refresh:
            try:
                cid, secret = client(v)
                form, headers = _token_call(cid, secret, {"token": refresh, "token_type_hint": "refresh_token"})
                status_code, _ = (http or _wire)("POST", REVOKE_URL, data=form, headers=headers)
                revoked = status_code < 400
            except XAuthError:
                pass  # no client or no network: the local forget still stands
        v.unset(TOKEN_NS, TOKEN_VAR)
    except XAuthError:
        pass  # a locked vault still clears the marker; the token is inert without it
    _write_marker(False, marker=marker)
    _ACCESS.clear()
    tail = ("X revoked the grant" if revoked
            else f"X did not confirm the revoke — remove the app at {REVOKE_PAGE} to end it there")
    return f"X disconnected on this install — {tail}"


def status(*, marker: Optional[Path] = None) -> str:
    if is_connected(marker=marker):
        who = account(marker=marker)
        scopes = ", ".join(sorted(granted_scopes(marker=marker)))
        return f"X: connected as @{who.get('username') or '?'} ({scopes}) — the x card"
    return (f"X: not connected — store your X app with x.set (callback {callback_url()}), "
            f"then `{connect_command()}`")


# --------------------------------------------------------------------------- #
#  access token (refreshed under a lock, rotation kept, cached in memory)
# --------------------------------------------------------------------------- #

_ACCESS: dict[str, Any] = {}
_ACCESS_LOCK = threading.Lock()


def _cache_access(token: str, expires_in: int) -> None:
    if token:
        with _ACCESS_LOCK:
            _ACCESS.update(token=token, until=time.time() + max(0, expires_in - 60))


def access_token(*, http: Optional[Callable[..., tuple[int, bytes]]] = None,
                 marker: Optional[Path] = None) -> str:
    """A live access token for the signed-in account."""
    with _ACCESS_LOCK:
        if _ACCESS.get("token") and time.time() < float(_ACCESS.get("until") or 0):
            return str(_ACCESS["token"])
    if not is_connected(marker=marker):
        raise XAuthError(f"X is not connected — `{connect_command()}`")
    with _refresh_lock(marker):
        vault = _vault()
        cid, secret = client(vault)
        refresh = str(vault.get(TOKEN_NS).get(TOKEN_VAR) or "")      # read under the lock: maybe just rotated
        if not refresh:
            raise XAuthError(f"no X sign-in stored — `{connect_command()}`")
        form, headers = _token_call(cid, secret, {"refresh_token": refresh, "grant_type": "refresh_token"})
        status_code, raw = (http or _wire)("POST", TOKEN_URL, data=form, headers=headers)
        if status_code in (400, 401) and (b"invalid_request" in raw or b"invalid_grant" in raw):
            raise XAuthError("X no longer accepts the stored sign-in (revoked, or the refresh token was "
                             f"spent) — connect again: `{connect_command()}`")
        doc = _json(status_code, raw, "token refresh")
        token = str(doc.get("access_token") or "")
        if not token:
            raise XAuthError("token refresh returned no access token")
        rotated = str(doc.get("refresh_token") or "")
        if rotated and rotated != refresh:
            vault.set(TOKEN_NS, TOKEN_VAR, rotated)                     # the old one is spent
    _cache_access(token, int(doc.get("expires_in") or 7200))
    return token


def request(method: str, url: str, *, json_body: Any = None, max_bytes: int = 0, timeout: float = 30.0,
            http: Optional[Callable[..., tuple[int, bytes]]] = None,
            marker: Optional[Path] = None) -> tuple[int, bytes]:
    """One API request with the account's token — after :func:`wall` and
    :func:`body_refusal` passed it (a refused request reads no token and
    sends nothing)."""
    why = wall(method, url, marker=marker) or body_refusal(method, url, json_body)
    if why:
        raise XAuthError(why)
    token = access_token(http=http, marker=marker)
    headers = {"Authorization": f"Bearer {token}"}
    kw: dict[str, Any] = {"headers": headers, "timeout": timeout}
    if json_body is not None:
        kw["body"] = json.dumps(json_body).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    if max_bytes:
        kw["max_bytes"] = int(max_bytes)
    return (http or _wire)(str(method).upper(), url, **kw)


def request_json(method: str, url: str, what: str, **kw: Any) -> dict:
    return _json(*request(method, url, **kw), what)
