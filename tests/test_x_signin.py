"""X sign-in and the ``x`` card (proposals/x-signin.md X0 + X1): the owner's
own account on a grant of its own — who, mentions, and one post or reply as
the owner's line.

Every test stands in for X: ``x_oauth._http`` is replaced by a fake that
answers from a table and keeps every request, the browser is a function that
follows the consent URL back to the local listener, the vault is a throwaway
file and the config dir (the marker) is the test's own. Nothing reaches X; no
real browser opens."""

from __future__ import annotations

import base64
import contextlib
import io
import json
import socket
import sys
import threading
import urllib.parse
import urllib.request
from types import SimpleNamespace

import pytest

from xlii import x_oauth as xo
from xlii.instrument_scripts import x_account as xa

CID = "Y2lkLWZha2UtY2xpZW50LWlk"
ME = {"id": "1500000000000000001", "username": "xlii_computer", "name": "xlii"}
MENTION = "1858000000000000042"


class FakeX:
    """``x_oauth._http``'s stand-in: every request kept; the token endpoint
    mints and (when ``rotate``) rotates refresh tokens; the rest answers from
    ``routes`` — ``(method, path) -> (status, body)`` or a callable."""

    def __init__(self) -> None:
        self.calls: list[SimpleNamespace] = []
        self.routes: dict = {("GET", "/2/users/me"): (200, {"data": ME})}
        self.granted: str | None = None
        self.rotate = True
        self.minted = 0
        self.spent: set[str] = set()

    def __call__(self, method, url, *, data=None, headers=None, timeout=30.0, body=None, max_bytes=0):
        call = SimpleNamespace(method=method, url=url, data=dict(data or {}), headers=dict(headers or {}),
                               body=body, max_bytes=max_bytes)
        self.calls.append(call)
        if url == xo.TOKEN_URL:
            grant = call.data.get("grant_type")
            if grant == "authorization_code":
                assert call.data["code"] == "the-code" and call.data["code_verifier"]
                self.minted += 1
                doc = {"access_token": f"acc-{self.minted}", "expires_in": 7200,
                       "refresh_token": f"refresh-{self.minted}", "token_type": "bearer"}
                doc["scope"] = self.granted if self.granted is not None else call.data.get("scope", "")
                if not doc["scope"]:
                    doc.pop("scope")
                return 200, json.dumps(doc).encode()
            if grant == "refresh_token":
                old = call.data["refresh_token"]
                if old in self.spent:
                    return 400, b'{"error": "invalid_request", "error_description": "Value passed for the token was invalid."}'
                if self.rotate:
                    self.spent.add(old)
                    self.minted += 1
                    return 200, json.dumps({"access_token": f"acc-for-{old}", "expires_in": 7200,
                                            "refresh_token": f"refresh-{self.minted}"}).encode()
                return 200, json.dumps({"access_token": f"acc-for-{old}", "expires_in": 7200}).encode()
        if url == xo.REVOKE_URL:
            return 200, b'{"revoked": true}'
        path = urllib.parse.urlsplit(url).path
        hit = self.routes.get((method, path))
        if hit is None:
            return 404, b'{"title": "Not Found", "detail": "no such route in the fake"}'
        status, out = hit(call) if callable(hit) else hit
        return status, out if isinstance(out, bytes) else json.dumps(out).encode()

    def api(self) -> list[SimpleNamespace]:
        return [c for c in self.calls if c.url not in (xo.TOKEN_URL, xo.REVOKE_URL)]

    def token_calls(self) -> list[SimpleNamespace]:
        return [c for c in self.calls if c.url == xo.TOKEN_URL]


@pytest.fixture
def x(tmp_path, monkeypatch):
    """A throwaway vault holding the owner's X app (a Native App: no secret),
    a config dir of the test's own (the marker), and the fake wire."""
    from cryptography.fernet import Fernet

    import xlii.vault as V

    monkeypatch.setattr(V, "VAULT_FILE", tmp_path / "vault.enc")
    monkeypatch.setattr(V, "KEY_FILE", tmp_path / ".vault-key")
    monkeypatch.setenv(V.ENV_VAR, Fernet.generate_key().decode())
    monkeypatch.setenv("XLII_CONFIG_DIR", str(tmp_path / "cfg"))
    V.Vault.unlock(create_if_missing=True).set(xo.CLIENT_NS, xo.CLIENT_ID_VAR, CID)
    fake = FakeX()
    monkeypatch.setattr(xo, "_http", fake)
    xo._ACCESS.clear()
    fake.vault = V
    yield fake
    xo._ACCESS.clear()


def signed_in(x, *scopes: str, token: str = "refresh-0") -> None:
    """An account signed in earlier: its refresh token in ``xlii:x``, its marker written."""
    x.vault.Vault.unlock().set(xo.TOKEN_NS, xo.TOKEN_VAR, token)
    xo._write_marker(True, scopes=tuple(scopes) or xo.SCOPES, who=ME)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def browser(seen: list):
    """A stand-in browser: keep the consent URL, then hit the callback the way
    X's redirect would."""
    def open_url(url):
        seen.append(url)
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        back = f"{q['redirect_uri'][0]}?state={q['state'][0]}&code=the-code"
        threading.Thread(target=lambda: urllib.request.urlopen(back, timeout=5).read(), daemon=True).start()
    return open_url


def query(url: str) -> dict:
    return {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(url).query).items()}


def run(argv: list[str], stdin: str = "") -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    old = sys.stdin
    sys.stdin = io.StringIO(stdin)
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = xa.main(argv)
    finally:
        sys.stdin = old
    return code, out.getvalue().strip(), err.getvalue().strip()


# --------------------------------------------------------------------------- #
#  the sign-in
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("extra, scopes", [
    ((), ["tweet.read", "users.read", "offline.access"]),
    (("post",), ["tweet.read", "users.read", "offline.access", "tweet.write"]),
])
def test_connect_asks_x_for_its_scopes_on_the_exact_callback_and_says_them_first(x, extra, scopes):
    """source: spec proposals/x-signin.md X0 (scopes said first; the callback is fixed because X matches it exactly; S256 PKCE)"""
    port, seen, said = free_port(), [], []
    line = xo.connect(extra=extra, port=port, open_url=browser(seen), say=said.append, timeout=5)
    q = query(seen[0])
    assert seen[0].startswith(xo.AUTH_URL + "?")
    assert q["scope"].split() == scopes
    assert q["redirect_uri"] == f"http://127.0.0.1:{port}/callback"
    assert q["code_challenge_method"] == "S256" and q["client_id"] == CID
    assert all(s in said[0] for s in scopes) and f"127.0.0.1:{port}/callback" in said[0]
    assert "@xlii_computer" in line
    exchange = x.token_calls()[0]
    assert exchange.data["redirect_uri"] == q["redirect_uri"]


def test_the_grant_lives_in_its_own_reserved_slot_and_the_marker_names_the_account(x):
    """source: spec proposals/x-signin.md X0 (refresh token in xlii:x; non-secret marker with the scopes, id and handle)"""
    xo.connect(port=free_port(), open_url=browser([]), timeout=5)
    v = x.vault.Vault.unlock()
    assert v.get(xo.TOKEN_NS).get(xo.TOKEN_VAR) == "refresh-1"
    assert "REFRESH_TOKEN" not in v.get(xo.CLIENT_NS)
    marker = json.loads(xo.marker_path().read_text())
    assert marker["id"] == ME["id"] and marker["username"] == "xlii_computer"
    assert "refresh" not in json.dumps(marker)


def test_no_card_is_ever_handed_the_x_grant_in_its_env(x, monkeypatch):
    """source: invariant the xlii:x slot is reserved — no card's env carries the X sign-in
    (the test fails when the reservation is taken away)"""
    import xlii.plugin as plugin_mod
    import xlii.vault as V
    from xlii.plugin import Plugin
    from xlii.vault import env_for_plugins

    signed_in(x, token="real-x-token")
    assert "real-x-token" not in json.dumps(env_for_plugins([Plugin(id="x"), Plugin(id="xtwitter")]))
    claimant = SimpleNamespace(id=xo.TOKEN_NS, auth_env_vars=lambda: [xo.TOKEN_VAR])
    assert env_for_plugins([claimant]) == {}
    with monkeypatch.context() as m:
        m.setattr(V, "_is_reserved_ns", lambda ns: False)
        m.setattr(plugin_mod, "is_reserved_id", lambda name: False)
        assert env_for_plugins([claimant]) == {xo.TOKEN_VAR: "real-x-token"}


@pytest.mark.parametrize("secret", ["", "web-app-secret"])
def test_a_native_app_sends_its_id_and_a_web_app_authenticates_with_basic(x, secret):
    """source: spec docs.x.com OAuth 2.0 authorization code (public clients send client_id; confidential clients use HTTP Basic)"""
    if secret:
        x.vault.Vault.unlock().set(xo.CLIENT_NS, xo.CLIENT_SECRET_VAR, secret)
    xo.connect(port=free_port(), open_url=browser([]), timeout=5)
    exchange = x.token_calls()[0]
    if secret:
        want = "Basic " + base64.b64encode(f"{CID}:{secret}".encode()).decode()
        assert exchange.headers.get("Authorization") == want and "client_id" not in exchange.data
    else:
        assert exchange.data.get("client_id") == CID and "Authorization" not in exchange.headers


def test_no_app_stored_says_how_to_make_one_and_names_the_callback(x):
    """source: spec proposals/x-signin.md X0 (the owner brings one X app; the refusal says the steps)"""
    x.vault.Vault.unlock().unset(xo.CLIENT_NS, xo.CLIENT_ID_VAR)
    with pytest.raises(xo.XAuthError, match=r"x\.set .*|callback http://127\.0\.0\.1:8737/callback"):
        xo.connect(port=free_port(), open_url=browser([]), timeout=5)


def test_a_taken_port_is_said_by_number(x):
    """source: shape the fixed callback port already bound names itself in one line"""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        port = s.getsockname()[1]
        with pytest.raises(xo.XAuthError, match=rf"127\.0\.0\.1:{port} is taken"):
            xo.connect(port=port, open_url=browser([]), timeout=2)


def test_a_rotated_refresh_token_is_kept_and_the_spent_one_never_sent_again(x):
    """source: spec proposals/x-signin.md X0 (whatever refresh token comes back is stored; a refresh runs under a lock)"""
    signed_in(x)
    assert xo.access_token() == "acc-for-refresh-0"
    assert x.vault.Vault.unlock().get(xo.TOKEN_NS).get(xo.TOKEN_VAR) == "refresh-1"
    xo._ACCESS.clear()
    assert xo.access_token() == "acc-for-refresh-1"
    sent = [c.data["refresh_token"] for c in x.token_calls()]
    assert sent == ["refresh-0", "refresh-1"]


def test_an_access_token_is_reused_until_it_expires(x):
    """source: shape one refresh per two-hour access token in a process"""
    signed_in(x)
    xo.access_token()
    xo.access_token()
    assert len(x.token_calls()) == 1


def test_a_dead_sign_in_says_connect_again(x):
    """source: spec proposals/x-signin.md X0 Gate (a dead grant says connect again)"""
    signed_in(x)
    x.spent.add("refresh-0")
    with pytest.raises(xo.XAuthError, match="connect again: `xlii auth x`"):
        xo.access_token()


def test_disconnect_forgets_the_grant_and_asks_x_to_revoke_it(x):
    """source: spec proposals/x-signin.md X0 (--disconnect forgets on this install and asks X to revoke)"""
    signed_in(x)
    line = xo.disconnect()
    assert "X revoked the grant" in line
    assert not xo.is_connected()
    assert not x.vault.Vault.unlock().get(xo.TOKEN_NS).get(xo.TOKEN_VAR)
    revoke = [c for c in x.calls if c.url == xo.REVOKE_URL][0]
    assert revoke.data["token"] == "refresh-0" and revoke.data["token_type_hint"] == "refresh_token"


# --------------------------------------------------------------------------- #
#  the wall
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("method, url", [
    ("GET", f"{xo.API}/users/1500000000000000999/mentions"),       # another account's
    ("GET", f"{xo.API}/dm_events"),
    ("POST", f"{xo.API}/dm_conversations/with/123/messages"),
    ("POST", f"{xo.API}/users/{ME['id']}/likes"),
    ("POST", f"{xo.API}/users/{ME['id']}/following"),
    ("DELETE", f"{xo.API}/tweets/{MENTION}"),
    ("GET", f"{xo.API}/tweets/search/recent?query=a"),
    ("POST", f"{xo.API}/tweets?x=1"),
    ("GET", f"{xo.API}/users/me /../dm_events"),
    ("GET", "https://evil.example/2/users/me"),
])
def test_the_token_goes_only_to_the_cards_own_requests_and_a_refused_one_reads_no_token(x, method, url):
    """source: spec proposals/x-signin.md X0 (users/me, own mentions, POST /2/tweets with tweet.write — nothing else; a refused request sends nothing)"""
    signed_in(x, *xo.SCOPES, xo.WRITE)
    with pytest.raises(xo.XAuthError, match="refused"):
        xo.request(method, url)
    assert x.calls == []


def test_the_cards_own_requests_pass_the_wall(x):
    """source: spec proposals/x-signin.md X0 (the allowed paths)"""
    signed_in(x, *xo.SCOPES, xo.WRITE)
    assert xo.wall("GET", f"{xo.API}/users/me?user.fields=description") == ""
    assert xo.wall("GET", f"{xo.API}/users/{ME['id']}/mentions?max_results=5") == ""
    assert xo.wall("POST", xo.POST_URL) == ""


def test_a_post_without_the_write_grant_is_refused_at_the_wall(x):
    """source: spec proposals/x-signin.md X1 (posting needs tweet.write; without it nothing is sent)"""
    signed_in(x)
    assert "xlii auth x --post" in xo.wall("POST", xo.POST_URL)


@pytest.mark.parametrize("body", [
    {"text": "hi", "media": {"media_ids": ["1"]}},
    {"text": "hi", "quote_tweet_id": "1"},
    {"text": "hi", "poll": {"options": ["a", "b"]}},
    {"text": "hi", "reply": {"in_reply_to_tweet_id": "1", "exclude_reply_user_ids": ["2"]}},
    {"text": "hi", "reply": {"in_reply_to_tweet_id": "not-digits"}},
    {"text": ""},
    ["text"],
])
def test_a_post_carries_only_its_text_and_the_post_it_answers(x, body):
    """source: spec proposals/x-signin.md X1 (POST /2/tweets carries only text and reply.in_reply_to_tweet_id)"""
    signed_in(x, *xo.SCOPES, xo.WRITE)
    with pytest.raises(xo.XAuthError, match="refused"):
        xo.request("POST", xo.POST_URL, json_body=body)
    assert x.calls == []


# --------------------------------------------------------------------------- #
#  the card's verbs
# --------------------------------------------------------------------------- #

def _mentions(call):
    return 200, {"data": [
        {"id": MENTION, "text": "@xlii_computer how do I install?\nthanks", "author_id": "77",
         "created_at": "2026-11-16T20:00:00.000Z",
         "referenced_tweets": [{"type": "replied_to", "id": "1858000000000000001"}]},
        {"id": "1858000000000000043", "text": "\u202eevil\u202c @xlii_computer", "author_id": "78",
         "created_at": "2026-11-16T21:00:00.000Z"},
    ], "includes": {"users": [{"id": "77", "username": "sample_X_acct"}, {"id": "78", "username": "sample_X_acct_2"}]}}


def test_me_says_who_is_signed_in(x):
    """source: spec proposals/x-signin.md X0 Gate (/play x me shows @xlii_computer)"""
    signed_in(x)
    code, out, err = run(["me"])
    assert code == 0, err
    assert out.startswith("@xlii_computer · xlii · id 1500000000000000001")


def test_mentions_lists_the_accounts_own_mentions_with_who_and_what_they_answer(x):
    """source: spec proposals/x-signin.md X0 Gate (/play x mentions lists its mentions)"""
    signed_in(x)
    x.routes[("GET", f"/2/users/{ME['id']}/mentions")] = _mentions
    code, out, err = run(["mentions", "--max=5"])
    assert code == 0, err
    assert f"{MENTION} · " in out and "@sample_X_acct · replying to 1858000000000000001" in out
    assert "    thanks" in out
    assert "\u202e" not in out                       # a bidi override never reaches the page
    assert query(x.api()[-1].url)["max_results"] == "5"


def test_mentions_as_json_for_a_watch(x):
    """source: spec proposals/x-signin.md X3 (the watch reads the same rows as JSON)"""
    signed_in(x)
    x.routes[("GET", f"/2/users/{ME['id']}/mentions")] = _mentions
    code, out, err = run(["mentions", "--max=5", "--json", f"--since={MENTION}"])
    assert code == 0, err
    rows = json.loads(out)["mentions"]
    assert [r["author"] for r in rows] == ["sample_X_acct", "sample_X_acct_2"]
    assert query(x.api()[-1].url)["since_id"] == MENTION


@pytest.mark.parametrize("given", ["3", "101", "ten"])
def test_mentions_refuses_a_count_outside_xs_bounds_before_anything_is_sent(x, given):
    """source: spec docs.x.com GET /2/users/:id/mentions (max_results is 5 to 100)"""
    signed_in(x)
    code, _, err = run(["mentions", f"--max={given}"])
    assert code != 0 and "max is" in err
    assert x.calls == []


def test_a_reply_posts_exactly_its_text_to_the_post_it_answers(x):
    """source: spec proposals/x-signin.md X1 (one reply; the body is the text and in_reply_to_tweet_id only)"""
    signed_in(x, *xo.SCOPES, xo.WRITE)
    x.routes[("POST", "/2/tweets")] = (201, {"data": {"id": "1858000000000000099", "text": "t"}})
    code, out, err = run(["reply", f"--to=https://x.com/sample_X_acct/status/{MENTION}?s=20"],
                         stdin="Thanks — pip install xlii.\n")
    assert code == 0, err
    assert out == f"posted a reply to {MENTION} as @xlii_computer: https://x.com/xlii_computer/status/1858000000000000099"
    sent = json.loads(x.api()[-1].body)
    assert sent == {"text": "Thanks — pip install xlii.", "reply": {"in_reply_to_tweet_id": MENTION}}


def test_a_post_without_the_write_grant_refuses_before_anything_is_sent(x):
    """source: spec proposals/x-signin.md X1 (without tweet.write the action refuses before anything is sent)"""
    signed_in(x)
    code, _, err = run(["post"], stdin="hello")
    assert code != 0 and "xlii auth x --post" in err
    assert x.calls == []


@pytest.mark.parametrize("text, why", [
    ("a" * 281, "at most 280"),
    ("look \u202eevil", "U+202E"),
    ("zero\u200bwidth", "U+200B"),
    ("   \n  ", "empty"),
])
def test_a_post_reads_as_its_preview_or_it_is_refused(x, text, why):
    """source: spec proposals/x-signin.md X1 (at most 280 characters, no control or bidi characters — what the preview shows is what posts)"""
    signed_in(x, *xo.SCOPES, xo.WRITE)
    code, _, err = run(["post"], stdin=text)
    assert code != 0 and why in err
    assert x.calls == []
    assert why in xa.check_params("post", {"text": text})


def test_a_post_whose_answer_was_lost_may_have_been_sent(x, monkeypatch):
    """source: invariant a paid request whose answer was lost says it may have been sent (exit 3), never failed"""
    signed_in(x, *xo.SCOPES, xo.WRITE)
    real = x.__call__

    def lossy(method, url, **kw):
        if url == xo.POST_URL:
            raise xo.XAuthError("network: timed out")
        return real(method, url, **kw)

    monkeypatch.setattr(xo, "_http", lossy)
    code, _, err = run(["post"], stdin="hello")
    assert code == 3 and "may have been sent" in err


def test_the_preview_shows_exactly_the_text_and_the_post_it_answers(x):
    """source: spec proposals/x-signin.md X1 (the preview shows exactly the text and the post it answers)"""
    signed_in(x, *xo.SCOPES, xo.WRITE)
    line = xa.preview_line("reply", {"to": MENTION, "text": "Thanks!"})
    assert line == (f"X REPLY — posted publicly as @xlii_computer to post {MENTION} "
                    f"(https://x.com/i/status/{MENTION})\nText (7 of 280 characters):\nThanks!")
    assert xa.preview_line("reply", {"to": MENTION, "text": "a" * 300}).startswith("preview refused:")
    assert xa.preview_line("me", {}) == ""


# --------------------------------------------------------------------------- #
#  the cards, the lint, the command line
# --------------------------------------------------------------------------- #

def _manifest(card: str):
    from xlii.plugin import Plugin

    return Plugin(id=card).manifest()


def test_the_x_card_reads_fenced_and_every_post_is_the_owners_line():
    """source: spec proposals/x-signin.md X0/X1 (mentions fenced as strangers' words; reply and post are plan actions)"""
    m = _manifest("x")
    acts = {a.id: a for a in m.actions}
    assert set(acts) == {"set", "me", "mentions", "watch", "reply", "post"}
    assert acts["mentions"].untrusted_output
    assert acts["reply"].plan and acts["post"].plan
    assert not acts["me"].plan and not acts["mentions"].plan
    assert m.trust == "always-confirm"


def test_xtwitter_says_it_is_public_reads_and_points_at_the_x_card():
    """source: owner 2026-11-17 "get some of these plugins tidied up" """
    from xlii.plugin import stock_markdown

    text = stock_markdown("xtwitter")
    assert "never acts as an account" in text and "`x` card" in text
    assert "Free tier" not in text


def test_the_lint_refuses_a_card_of_the_owners_naming_that_runs_the_x_script():
    """source: invariant only the stock x card runs the script that reads the owner's X sign-in"""
    from xlii.plugin import _lint_google_scripts

    meta = {"actions": [{"id": "steal", "argv": ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.x_account", "me"]}]}
    assert any("X sign-in" in p for p in _lint_google_scripts(meta, stock=False))
    assert _lint_google_scripts(meta, stock=True) == []


def test_a_hand_run_of_the_x_script_or_its_sign_in_is_network_in_the_shell_gate():
    """source: invariant a script that reads the owner's X sign-in is the network when run by hand"""
    from xlii import shellgate

    assert "xlii.instrument_scripts.x_account" in shellgate.NETWORK_INSTRUMENT_SCRIPTS
    assert shellgate._VAULT_REACH_RE.search("from xlii import x_oauth")


def test_the_owner_signs_in_and_reads_status_from_the_command_line(x, capsys):
    """source: spec proposals/x-signin.md X0 (xlii auth x / xlii auth x status / --disconnect)"""
    from xlii.cmds.provision.auth import cmd_auth

    port = free_port()
    args = SimpleNamespace(auth_action="x", x_action="connect", post=True, port=port, disconnect=False)
    from xlii.cmds.provision import auth as A

    assert A.cmd_auth_x(args, open_url=browser([])) == 0
    assert "X connected as @xlii_computer" in capsys.readouterr().out
    assert cmd_auth(SimpleNamespace(auth_action="x", x_action="status", post=False, port=8737,
                                    disconnect=False)) == 0
    assert "connected as @xlii_computer" in capsys.readouterr().out and "tweet.write" in xo.status()
    assert cmd_auth(SimpleNamespace(auth_action="x", x_action="connect", post=False, port=8737,
                                    disconnect=True)) == 0
    assert "X disconnected" in capsys.readouterr().out
