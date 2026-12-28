"""X — the ``x`` stock card (xlii/stock_plugins/x.md, proposals/x-signin.md
X0 + X1). The owner's own X account, on its own grant.

``python -m xlii.instrument_scripts.x_account <verb> …`` on the grant made by
``xlii auth x`` (``tweet.read users.read offline.access``, and ``tweet.write``
with ``--post``), read inside this process from its reserved vault slot by
:mod:`xlii.x_oauth` — never in argv or env:

* ``me`` — who is signed in: handle, name, id, counts;
* ``mentions`` — the newest posts that mention the account: id, date, author,
  text (strangers' words: every line is ``untrusted_output``, fenced);
* ``watch`` — the mentions since the last ``watch`` read, as JSON: the watch
  engine's ``x_mentions`` watcher (X3a). Its cursor (the newest post id it
  handed out, for the account it read) lives beside the sign-in marker, so a
  quiet hour reads nothing and costs nothing on X's meter;
* ``reply`` / ``post`` — ONE post as the account, the text on stdin, a reply
  naming the post it answers. Each is the owner's line (``plan: true``); its
  preview (:func:`preview_line`) shows exactly the text and the post it
  answers. A post is a paid request: an answer lost after it left says it
  may have been sent (exit 3), never "failed". Every post that left — and
  every one whose answer was lost — is a line in ``x-posted.jsonl`` beside
  the marker: when, the account, the post's id, what it answered, the text.

Every request passes ``x_oauth.wall``: the token reaches ``users/me``, the
account's own ``mentions`` and ``POST /2/tweets`` (``text`` and
``reply.in_reply_to_tweet_id`` only) — no DM, like, follow, delete or media.
"""

from __future__ import annotations

import datetime as _dt
import json
import re
import sys
import unicodedata
import urllib.parse
from typing import Any, Optional

from xlii.instrument_scripts import MAY_HAVE_BEEN_SENT, Parser, Refusal, SentUnknown, play
from xlii.instrument_scripts.google_common import block, clean, stdin_text

LIST_DEFAULT = 10
LIST_MIN, LIST_MAX = 5, 100            # X's own bounds for max_results
TEXT_MAX = 280                         # characters; X weighs links and some scripts, and refuses past its own count
TEXT_BYTES_MAX = 4 << 10
READ_MAX = 2 << 20                     # bytes of one X answer read
OUTPUT_MAX = 16_000
POST_ID = re.compile(r"[0-9]{1,25}")
URL_RE = re.compile(r"(?:https?://)?(?:www\.)?(?:x|twitter)\.com/[A-Za-z0-9_]{1,15}/status/([0-9]{1,25})(?:[/?#].*)?")

WATCH_FIRST = 10                       # the first watch read: the newest few, history not news
WATCH_MAX = 25                         # one watch read at most (X's meter: $0.001 a post)
CURSOR_FILE = "x-mentions-cursor.json"
POSTED_FILE = "x-posted.jsonl"

# A post's text is the owner's own words on his own line (plan action): no
# param of this card is a stranger's data a job may fill.
DATA_PARAMS: dict[str, tuple[str, ...]] = {}


def _x():
    from xlii import x_oauth

    return x_oauth


def _call(method: str, url: str, what: str, *, json_body: Any = None) -> dict:
    xo = _x()
    try:
        status, raw = xo.request(method, url, json_body=json_body, max_bytes=READ_MAX)
    except xo.XAuthError as e:
        raise Refusal(f"{what}: {e}") from None
    if status >= 400:
        raise Refusal(f"{what}: X answered HTTP {status}: {xo.server_words(raw)}")
    try:
        doc = json.loads(raw.decode("utf-8")) if raw else {}
    except (UnicodeDecodeError, ValueError):
        raise Refusal(f"{what}: X answered something that is not JSON") from None
    if not isinstance(doc, dict):
        raise Refusal(f"{what}: X answered something that is not an object")
    return doc


def _require(scope: str) -> None:
    xo = _x()
    try:
        xo.require_scope(scope)
    except xo.XAuthError as e:
        raise Refusal(str(e)) from None


# --------------------------------------------------------------------------- #
#  reading
# --------------------------------------------------------------------------- #

def _count(raw: Any) -> int:
    try:
        n = int(str(raw if raw not in (None, "") else LIST_DEFAULT).strip())
    except ValueError:
        raise Refusal(f"max is a whole number from {LIST_MIN} to {LIST_MAX}, got {clean(raw, 20)!r}") from None
    if not LIST_MIN <= n <= LIST_MAX:
        raise Refusal(f"max is from {LIST_MIN} to {LIST_MAX} (X's own bounds), got {n}")
    return n


def post_id(raw: Any) -> str:
    """A post id, or a post's x.com / twitter.com link read down to its id."""
    s = str(raw or "").strip()
    if POST_ID.fullmatch(s):
        return s
    m = URL_RE.fullmatch(s)
    if m:
        return m.group(1)
    raise Refusal(f"a post is its id (digits) or its x.com/…/status/… link, got {clean(s, 70)!r}")


def _when(raw: Any) -> str:
    try:
        t = _dt.datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return t.astimezone().strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return clean(raw, 30) or "?"


def me() -> str:
    xo = _x()
    _require(xo.READ)
    doc = _call("GET", f"{xo.API}/users/me?" + urllib.parse.urlencode(
        {"user.fields": "created_at,description,public_metrics,verified"}), "who is signed in")
    d = doc.get("data") if isinstance(doc.get("data"), dict) else {}
    pm = d.get("public_metrics") if isinstance(d.get("public_metrics"), dict) else {}
    lines = [f"@{clean(d.get('username'), 15)} · {clean(d.get('name'), 50)} · id {clean(d.get('id'), 25)}"]
    bio = block(d.get("description"), 300)
    if bio:
        lines += ["", bio]
    lines += ["", f"followers {int(pm.get('followers_count') or 0):,} · following {int(pm.get('following_count') or 0):,}"
                  f" · posts {int(pm.get('tweet_count') or 0):,}"]
    if d.get("created_at"):
        lines.append(f"joined {_when(d.get('created_at'))}")
    return "\n".join(lines)


def mention_rows(n: int, since: str = "") -> list[dict[str, Any]]:
    """The newest posts mentioning the signed-in account: id, date, author
    handle, the post it answers, and the text — one list for the listing and
    for the JSON a watch reads (X3)."""
    xo = _x()
    _require(xo.READ)
    uid = str(xo.account().get("id") or "")
    if not uid:
        raise Refusal(f"X was connected before xlii kept the account's id — connect again: `{xo.connect_command()}`")
    q = {"max_results": str(n), "tweet.fields": "created_at,author_id,conversation_id,referenced_tweets",
         "expansions": "author_id", "user.fields": "username"}
    if since:
        q["since_id"] = post_id(since)
    doc = _call("GET", f"{xo.API}/users/{uid}/mentions?" + urllib.parse.urlencode(q), "read mentions")
    users = {}
    inc = doc.get("includes") if isinstance(doc.get("includes"), dict) else {}
    for u in inc.get("users") or []:
        if isinstance(u, dict) and u.get("id"):
            users[str(u["id"])] = clean(u.get("username"), 15)
    replied = answered(uid)
    out = []
    for t in doc.get("data") or []:
        if not isinstance(t, dict) or not POST_ID.fullmatch(str(t.get("id") or "")):
            continue
        answers = next((str(r.get("id")) for r in (t.get("referenced_tweets") or [])
                        if isinstance(r, dict) and r.get("type") == "replied_to" and POST_ID.fullmatch(str(r.get("id") or ""))), "")
        out.append({"id": str(t["id"]), "date": _when(t.get("created_at")),
                    "at": clean(t.get("created_at"), 30),          # X's own UTC stamp: the watch times by it
                    "author": users.get(str(t.get("author_id") or ""), "?"),
                    "answers": answers, "text": block(t.get("text"), 600),
                    **({"replied": replied[str(t["id"])]} if str(t["id"]) in replied else {})})
    return out[:n]


def answered(account_id: str) -> dict[str, str]:
    """The posts this account already answered, from the posted log: the post
    answered → how (``posted <id>``, ``posted`` when the log has no id, or
    ``maybe`` when X's answer was lost). Courier saw its own old proposal and
    called a sent reply unsent (2026-11-18) — the log is how it knows."""
    out: dict[str, str] = {}
    try:
        lines = _config_file(POSTED_FILE).read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for ln in lines:
        try:
            e = json.loads(ln)
        except ValueError:
            continue
        if not isinstance(e, dict) or str(e.get("account_id") or "") != account_id:
            continue
        to = str(e.get("answers") or "")
        if not POST_ID.fullmatch(to):
            continue
        if e.get("status") == "posted":
            pid = str(e.get("id") or "")
            out[to] = f"posted {pid}" if POST_ID.fullmatch(pid) else "posted"
        elif to not in out:
            out[to] = "maybe (X's answer was lost)"
    return out


def mentions(n: int, since: str = "") -> str:
    rows = mention_rows(n, since)
    if not rows:
        return "(no mentions)"
    parts = []
    for r in rows:
        head = f"{r['id']} · {r['date']} · @{r['author']}" + (f" · replying to {r['answers']}" if r["answers"] else "")
        if r.get("replied"):
            head += f" · ANSWERED by this account: {r['replied']}"
        parts.append(head + "\n" + "\n".join("    " + line for line in r["text"].splitlines()))
    text = "\n\n".join(parts)
    return text if len(text) <= OUTPUT_MAX else text[:OUTPUT_MAX].rstrip() + "\n… (cut)"


def _config_file(name: str):
    from xlii.config import global_config_dir

    return global_config_dir() / name


def _newer(a: str, b: str) -> bool:
    """Post ids are snowflakes: a longer one is newer, then by digits."""
    return (len(a), a) > (len(b), b)


def read_cursor(account_id: str) -> str:
    """The newest mention id the watch handed out for *account_id* ('' when
    none, or when it was another account's)."""
    try:
        doc = json.loads(_config_file(CURSOR_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    if not isinstance(doc, dict) or str(doc.get("account") or "") != account_id:
        return ""
    since = str(doc.get("since") or "")
    return since if POST_ID.fullmatch(since) else ""


def write_cursor(account_id: str, since: str) -> None:
    from xlii.atomicio import write_text_atomic

    path = _config_file(CURSOR_FILE)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(path, json.dumps({"account": account_id, "since": since}) + "\n")


def watch_rows() -> list[dict[str, Any]]:
    """The mentions newer than the cursor (the first read: the newest
    :data:`WATCH_FIRST`), oldest kept last as X gives them; the cursor moves
    to the newest id handed out, never back."""
    uid = str(_x().account().get("id") or "")
    since = read_cursor(uid) if uid else ""
    rows = mention_rows(WATCH_MAX if since else WATCH_FIRST, since)
    newest = since
    for r in rows:
        if not newest or _newer(r["id"], newest):
            newest = r["id"]
    if uid and newest and newest != since:
        write_cursor(uid, newest)
    return rows


def v_watch(a: Any) -> str:
    return json.dumps({"mentions": watch_rows()})


def record_post(entry: dict[str, Any]) -> None:
    """One line in the posted log. Never raises: the post already left."""
    try:
        path = _config_file(POSTED_FILE)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass  # the post is on X whatever the log says; the reply line still names it


# --------------------------------------------------------------------------- #
#  posting (X1) — the owner's line every time
# --------------------------------------------------------------------------- #

def _bad_char(c: str) -> bool:
    return unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp", "Co", "Cs")


def text_of(raw: Any) -> str:
    """The post exactly as X gets it: line ends as ``\\n``, the ends trimmed,
    no control or format character but the newline (an escape sequence, a
    bidi override or a zero-width space would read one way in the preview and
    another on X), at most :data:`TEXT_MAX` characters."""
    s = str(raw or "")
    if len(s.encode("utf-8")) > TEXT_BYTES_MAX:
        raise Refusal(f"the text is at most {TEXT_MAX} characters — nothing was posted")
    s = s.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not s:
        raise Refusal("the text is empty — nothing was posted")
    bad = next((c for c in s if c != "\n" and _bad_char(c)), None)
    if bad is not None:
        raise Refusal(f"the text carries a control or format character (U+{ord(bad):04X}) — write it plainly; "
                      "nothing was posted")
    if len(s) > TEXT_MAX:
        raise Refusal(f"the text is {len(s)} characters; a post is at most {TEXT_MAX} — nothing was posted")
    return s


def publish(text_raw: Any, to: str = "") -> str:
    """ONE post as the account (a reply when *to* names a post). A lost
    answer after the request left is :class:`SentUnknown`."""
    xo = _x()
    text = text_of(text_raw)
    reply_to = post_id(to) if str(to or "").strip() else ""
    _require(xo.WRITE)
    body: dict[str, Any] = {"text": text}
    if reply_to:
        body["reply"] = {"in_reply_to_tweet_id": reply_to}
    try:
        xo.access_token()                           # refreshed first: a network error after this is the post's own
    except xo.XAuthError as e:
        raise Refusal(f"post: {e} — nothing was posted") from None
    acct = xo.account()
    entry = {"at": _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
             "account": acct.get("username") or "", "account_id": str(acct.get("id") or ""),
             "answers": reply_to, "text": text}
    try:
        status, raw = xo.request("POST", xo.POST_URL, json_body=body, max_bytes=READ_MAX)
    except xo.XAuthError as e:
        if str(e).startswith("network:"):
            record_post({**entry, "id": "", "status": "unknown"})
            raise SentUnknown(f"post: the answer was lost ({e}) — it {MAY_HAVE_BEEN_SENT}; look at "
                              f"@{xo.account().get('username') or 'the account'} before posting it again") from None
        raise Refusal(f"post: {e}") from None
    if status >= 400:
        raise Refusal(f"post: X answered HTTP {status}: {xo.server_words(raw)} — nothing was posted")
    try:
        doc = json.loads(raw.decode("utf-8")) if raw else {}
    except (UnicodeDecodeError, ValueError):
        doc = {}
    data = doc.get("data") if isinstance(doc, dict) and isinstance(doc.get("data"), dict) else {}
    pid = str(data.get("id") or "")
    record_post({**entry, "id": pid if POST_ID.fullmatch(pid) else "", "status": "posted"})
    handle = acct.get("username") or "i"
    where = f"https://x.com/{handle}/status/{pid}" if POST_ID.fullmatch(pid) else "(X gave no id)"
    what = f"a reply to {reply_to}" if reply_to else "a post"
    return f"posted {what} as @{handle}: {where}"


def check_params(action_id: str, params: dict[str, Any]) -> str:
    """A proposed line's params, checked before it is proposed (nothing sent)."""
    try:
        if action_id in ("reply", "post"):
            text_of(params.get("text"))
            if action_id == "reply":
                post_id(params.get("to"))
        elif action_id == "mentions":
            _count(params.get("max"))
            if str(params.get("since") or "").strip():
                post_id(params.get("since"))
    except Refusal as e:
        return str(e)
    return ""


def preview_line(action_id: str, params: dict[str, Any]) -> str:
    """What the face shows under a proposed ``/play x reply …`` line: exactly
    the text, its length, and the post it answers — read from the line
    itself, never the seat's words."""
    if action_id not in ("reply", "post"):
        return ""
    try:
        text = text_of(params.get("text"))
        to = post_id(params.get("to")) if action_id == "reply" else ""
    except Refusal as e:
        return f"preview refused: {e}"
    who = _x().account().get("username") or "the signed-in account"
    head = (f"X REPLY — posted publicly as @{who} to post {to} (https://x.com/i/status/{to})" if to
            else f"X POST — posted publicly as @{who}")
    return f"{head}\nText ({len(text)} of {TEXT_MAX} characters):\n{text}"


# --------------------------------------------------------------------------- #
#  the command line
# --------------------------------------------------------------------------- #

def v_me(a: Any) -> str:
    return me()


def v_mentions(a: Any) -> str:
    n, since = _count(a.max), str(a.since or "").strip()
    if a.json:
        return json.dumps({"mentions": mention_rows(n, since)})
    return mentions(n, since)


def v_reply(a: Any, stream: Optional[Any] = None) -> str:
    return publish(stdin_text(TEXT_BYTES_MAX, "text", stream), to=post_id(a.to))


def v_post(a: Any, stream: Optional[Any] = None) -> str:
    return publish(stdin_text(TEXT_BYTES_MAX, "text", stream))


def build_parser() -> Parser:
    p = Parser(prog="python -m xlii.instrument_scripts.x_account",
               description="The owner's X account for the x card: who, mentions, one post or reply (text on stdin).")
    sub = p.add_subparsers(dest="verb", metavar="verb", required=True)
    m = sub.add_parser("me", help="who is signed in")
    m.set_defaults(verb_fn=v_me)
    n = sub.add_parser("mentions", help="the newest posts mentioning the account")
    n.add_argument("--max", default=str(LIST_DEFAULT))
    n.add_argument("--since", default="")
    n.add_argument("--json", action="store_true")
    n.set_defaults(verb_fn=v_mentions)
    w = sub.add_parser("watch", help="the mentions since the last watch read, as JSON (the watch engine's)")
    w.set_defaults(verb_fn=v_watch)
    r = sub.add_parser("reply", help="ONE reply as the account; the text on stdin")
    r.add_argument("--to", required=True)
    r.set_defaults(verb_fn=v_reply)
    o = sub.add_parser("post", help="ONE post as the account; the text on stdin")
    o.set_defaults(verb_fn=v_post)
    return p


def main(argv: Optional[list[str]] = None) -> int:
    return play(build_parser(), argv)


if __name__ == "__main__":
    sys.exit(main())
