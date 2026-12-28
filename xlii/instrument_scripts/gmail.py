"""Gmail — the ``gmail`` stock card (xlii/stock_plugins/gmail.md,
proposals/google-ecosphere.md §3.6, G3). Reads threads and makes drafts.
It never sends.

``python -m xlii.instrument_scripts.gmail <verb> …`` on the owner's Gmail
grant (``xlii auth google gmail``: ``gmail.readonly`` + ``gmail.compose``),
read inside this process from its own reserved vault slot by
:mod:`xlii.google_oauth` — never another card's, never in argv or env:

* ``inbox`` / ``search`` list threads — id, date, from, subject, snippet;
* ``read-thread`` reads one thread as text: each message's from, to, date and
  subject, its body (the text part, or the HTML read as text with every link
  written out as plain words), capped, attachments named and never fetched;
* ``create-draft`` saves ONE draft in Gmail's Drafts — to, subject, the body
  on stdin, optionally a reply in a thread (its subject must be the thread's,
  so Gmail keeps it there). It is the owner's line (``plan: true``), and its
  preview (:func:`preview_line`) shows exactly the draft.

**No send.** Google has no drafts-only scope: ``gmail.compose`` lets a token
send. So the wall is here, three times over: the card has no send action;
this script names no send endpoint (``xlii plugin --lint`` reads its source
for one); and every request passes ``google_oauth.wall``, which refuses any
URL that names a send and lets the Gmail token reach only ``threads`` (GET)
and ``drafts`` (POST, create only).

Everything a mail says is a stranger's words: every read action is
``untrusted_output`` and reaches a brain only fenced.
"""

from __future__ import annotations

import base64
import datetime as _dt
import email.policy
import email.utils
import html
import json
import re
import sys
import urllib.parse
from email.headerregistry import Address
from email.message import EmailMessage
from typing import Any, Optional

from xlii import mail_screen as _ms
from xlii.instrument_scripts import Parser, Refusal, play
from xlii.instrument_scripts.google_common import block, call, clean, html_to_text, quoted, require, stdin_text

COMPARTMENT = "gmail"
TRUSTED_AUTH_HOST = "mx.google.com"
API = "https://gmail.googleapis.com/gmail/v1/users/me"
READ_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
DRAFT_SCOPE = "https://www.googleapis.com/auth/gmail.compose"

LIST_DEFAULT = 10
LIST_MAX = 25
QUERY_MAX = 500
THREAD_ID = re.compile(r"[A-Za-z0-9]{1,64}")
THREAD_MESSAGES_MAX = 30
BODY_MAX = 4_000              # characters of one message's body shown
OUTPUT_MAX = 16_000           # characters of a whole answer
SNIPPET_MAX = 160
SUBJECT_MAX = 250
RECIPIENTS_MAX = 20
DRAFT_BODY_MAX = 64 << 10     # bytes of a draft's body
NAME_MAX = 120                # characters of a recipient's display name
READ_MAX = 8 << 20            # bytes of one Gmail answer read (G3 review L7)
_ADDR = re.compile(r"[^@\s<>()\[\],;:\"\\]+@[^@\s<>()\[\],;:\"\\]+\.[^@\s<>()\[\],;:\"\\]+")
_RE_PREFIX = re.compile(r"^\s*(?:(?:re|fwd?|aw|wg|sv)\s*:\s*)+", re.IGNORECASE)

# A draft's body is the owner's own words on his own line (plan action): no
# param of this card is a stranger's data a job may fill.
DATA_PARAMS: dict[str, tuple[str, ...]] = {}


# --------------------------------------------------------------------------- #
#  reading
# --------------------------------------------------------------------------- #

def _count(raw: Any) -> int:
    try:
        n = int(str(raw if raw not in (None, "") else LIST_DEFAULT).strip())
    except ValueError:
        raise Refusal(f"max is a whole number from 1 to {LIST_MAX}, got {clean(raw, 20)!r}") from None
    if not 1 <= n <= LIST_MAX:
        raise Refusal(f"max is from 1 to {LIST_MAX}, got {n}")
    return n


def _thread_id(raw: Any) -> str:
    tid = str(raw or "").strip()
    if not THREAD_ID.fullmatch(tid):
        raise Refusal(f"a thread id is letters and digits (from inbox or search), got {clean(tid, 70)!r}")
    return tid


def _headers(msg: dict[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for h in (msg.get("payload") or {}).get("headers") or []:
        if isinstance(h, dict) and h.get("name"):
            out.setdefault(str(h["name"]).lower(), str(h.get("value") or ""))
    return out


def _headers_all(msg: dict[str, Any], name: str) -> list[str]:
    want = name.lower()
    out: list[str] = []
    for h in (msg.get("payload") or {}).get("headers") or []:
        if isinstance(h, dict) and str(h.get("name") or "").lower() == want:
            out.append(str(h.get("value") or ""))
    return out


def _when(msg: dict[str, Any]) -> str:
    try:
        ms = int(str(msg.get("internalDate") or ""))
        return _dt.datetime.fromtimestamp(ms / 1000).astimezone().strftime("%Y-%m-%d %H:%M")
    except (ValueError, OverflowError, OSError):
        return clean(_headers(msg).get("date", ""), 40) or "?"


def _when_iso(msg: dict[str, Any]) -> str:
    """UTC ISO-8601 stamp from Gmail's epoch-ms ``internalDate`` (unambiguous across timezones)."""
    try:
        ms = int(str(msg.get("internalDate") or ""))
        return _dt.datetime.fromtimestamp(ms / 1000, tz=_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (ValueError, OverflowError, OSError):
        return ""


def list_url(query: str, n: int) -> str:
    return f"{API}/threads?" + urllib.parse.urlencode({"q": query, "maxResults": str(n)})


def thread_url(tid: str, *, metadata: bool) -> str:
    if metadata:
        q = [("format", "metadata")] + [
            ("metadataHeaders", h)
            for h in (
                "From", "To", "Subject", "Date", "Message-ID", "References",
                "Authentication-Results", "ARC-Authentication-Results",
            )
        ]
        return f"{API}/threads/{tid}?" + urllib.parse.urlencode(q)
    return f"{API}/threads/{tid}?" + urllib.parse.urlencode({"format": "full"})


def thread_rows(query: str, n: int) -> list[dict[str, Any]]:
    """The threads matching *query*, newest first: id, date, from, subject,
    snippet, message count, and Layer-1 screen + auth verdicts — one list for
    the text listing and for the JSON one the watch engine reads (``unread``)."""
    require(COMPARTMENT, READ_SCOPE)
    doc = call(COMPARTMENT, "GET", list_url(query, n), "list threads", max_bytes=READ_MAX)
    rows = [t for t in (doc.get("threads") or []) if isinstance(t, dict) and THREAD_ID.fullmatch(str(t.get("id") or ""))]
    out = []
    for t in rows[:n]:
        tid = str(t["id"])
        meta = call(COMPARTMENT, "GET", thread_url(tid, metadata=True), "read thread headers", max_bytes=READ_MAX)
        msgs = [m for m in (meta.get("messages") or []) if isinstance(m, dict)]
        last = msgs[-1] if msgs else {}
        h = _headers(last)
        raw_from = h.get("from", "")
        raw_to = h.get("to", "")
        raw_subject = h.get("subject", "")
        raw_snippet = html.unescape(str(last.get("snippet") or t.get("snippet") or ""))
        auth_headers = _headers_all(last, "Authentication-Results")
        # Screen raw wire text BEFORE google_common.clean so hidden/control chars are counted
        verdict = _ms.screen_mail(
            sender=raw_from,
            to=raw_to,
            subject=raw_subject,
            snippet=raw_snippet,
            auth_headers=auth_headers,
            trusted_auth_host=TRUSTED_AUTH_HOST,
        )
        out.append({
            "id": tid,
            "date": _when(last),
            "posted_at": _when_iso(last),
            "from": clean(verdict.cleaned_from or "?", 80),
            "from_addr": verdict.from_addr,
            "from_name": clean(verdict.from_name, 80),
            "from_lookalike": verdict.from_lookalike,
            "subject": clean(verdict.cleaned_subject or "(no subject)", 120),
            "snippet": clean(verdict.cleaned_snippet, SNIPPET_MAX),
            "messages": len(msgs),
            "screen_status": verdict.status,
            "screen_reasons": list(verdict.reasons),
            "credibility": verdict.credibility,
            "auth_ok": verdict.auth_ok,
            "auth_status": verdict.auth_status,
            "auth_detail": verdict.auth_detail,
        })
    return out


def threads(query: str, n: int) -> str:
    rows = thread_rows(query, n)
    shown = f"query {quoted(query, 120)}"
    if not rows:
        return f"no threads ({shown})"
    lines = [f"{len(rows)} thread{'s' if len(rows) != 1 else ''} ({shown}), newest first — "
             "read one with read-thread id=<id>:"]
    for r in rows:
        count = f" · {r['messages']} messages" if r["messages"] > 1 else ""
        if r.get("screen_status") == _ms.VERDICT_HELD:
            stub = _ms.held_model_stub(
                mail_id=r["id"],
                from_addr=str(r.get("from_addr") or ""),
                when=str(r.get("date") or ""),
                reasons=r.get("screen_reasons") or (),
                hint="open in Gmail",
            )
            lines.append(stub + count)
            continue
        flag_note = ""
        if r.get("screen_status") == _ms.VERDICT_FLAGGED:
            why = ", ".join(r.get("screen_reasons") or ())
            flag_note = f" [screen: flagged — {why}]" if why else " [screen: flagged]"
        lines.append(f"{r['id']} · {r['date']} · from {r['from']} · "
                     f"{quoted(r['subject'], 120)}{count}{flag_note} · {r['snippet']}")
    return "\n".join(lines)


def _b64(data: Any) -> bytes:
    s = str(data or "")
    try:
        return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
    except (ValueError, TypeError):
        return b""


def _charset(part: dict[str, Any]) -> str:
    ctype = _headers({"payload": part}).get("content-type", "")
    m = re.search(r'charset="?([A-Za-z0-9_.:-]{1,40})"?', ctype, re.IGNORECASE)
    return m.group(1) if m else "utf-8"


def _decode(part: dict[str, Any]) -> str:
    """The part's text in its charset — a text codec only (a mail can name
    ``idna``, ``rot13`` or ``base64``, which are no charsets), UTF-8 for
    anything else, and never an exception (G3 review L4)."""
    import codecs

    raw = _b64((part.get("body") or {}).get("data"))
    name = _charset(part)
    try:
        if not getattr(codecs.lookup(name), "_is_text_encoding", True) or codecs.lookup(name).name in _NOT_CHARSETS:
            name = "utf-8"
        return raw.decode(name, "replace")
    except (LookupError, UnicodeError, ValueError, TypeError):
        return raw.decode("utf-8", "replace")


# Text codecs Python has that no mail is written in (they raise, or turn bytes
# into something else): read as UTF-8 instead.
_NOT_CHARSETS = frozenset({"idna", "punycode", "raw-unicode-escape", "unicode-escape", "undefined"})


def _walk(part: dict[str, Any], depth: int = 0):
    if depth > 12 or not isinstance(part, dict):
        return
    yield part
    for p in part.get("parts") or []:
        yield from _walk(p, depth + 1)


def _body_parts(payload: dict[str, Any]) -> tuple[str, str, list[str], list[str]]:
    """Return ``(plain_text, raw_html, raw_att_names, formatted_atts)``."""
    plain: list[str] = []
    raw_html: list[str] = []
    raw_att_names: list[str] = []
    attached: list[str] = []
    for p in _walk(payload):
        mime = str(p.get("mimeType") or "").lower()
        name = str(p.get("filename") or "")
        if name:
            raw_att_names.append(name)
            size = (p.get("body") or {}).get("size")
            attached.append(f"{clean(name, 80)} ({int(size):,} bytes)" if str(size or "").isdigit() else clean(name, 80))
            continue
        if mime == "text/plain":
            plain.append(_decode(p))
        elif mime == "text/html":
            raw_html.append(_decode(p))
    return "\n".join(plain), "\n".join(raw_html), raw_att_names, attached


def body_text(payload: dict[str, Any]) -> tuple[str, list[str]]:
    """The message as text — its text/plain part, else its HTML read as text
    with hidden CSS elements stripped first (links written out) — and the
    attachments it names (never fetched)."""
    plain, raw_html, _raw_atts, attached = _body_parts(payload)
    if plain:
        return plain, attached
    clean_html, _reasons = _ms.strip_hidden_html(raw_html)
    return html_to_text(clean_html), attached


def read_thread(tid: str) -> str:
    require(COMPARTMENT, READ_SCOPE)
    doc = call(COMPARTMENT, "GET", thread_url(tid, metadata=False), "read thread", max_bytes=READ_MAX)
    msgs = [m for m in (doc.get("messages") or []) if isinstance(m, dict)]
    if not msgs:
        return f"thread {tid}: no messages"
    skipped = max(0, len(msgs) - THREAD_MESSAGES_MAX)
    msgs = msgs[-THREAD_MESSAGES_MAX:]
    out = [f"thread {tid} · {len(msgs) + skipped} message{'s' if len(msgs) + skipped != 1 else ''}"
           + (f" (the {skipped} oldest not shown)" if skipped else "")]
    for i, m in enumerate(msgs, 1 + skipped):
        h = _headers(m)
        plain, raw_html, raw_att_names, attached = _body_parts(m.get("payload") or {})
        clean_html, _html_reasons = _ms.strip_hidden_html(raw_html)
        effective_body = plain if plain else html_to_text(clean_html)
        auth_headers = _headers_all(m, "Authentication-Results")
        # Screen raw headers, effective body, raw HTML (even when text/plain is present), and attachment names
        verdict = _ms.screen_mail(
            sender=h.get("from", ""),
            to=h.get("to", ""),
            subject=h.get("subject", ""),
            body=effective_body,
            html_body=raw_html,
            attachments=raw_att_names,
            auth_headers=auth_headers,
            trusted_auth_host=TRUSTED_AUTH_HOST,
        )
        out.append("")
        if verdict.held:
            stub = _ms.held_model_stub(
                mail_id=f"{tid}#{i}",
                from_addr=verdict.from_addr,
                when=_when(m),
                reasons=verdict.reasons,
                hint="open in Gmail",
            )
            out.append(f"— message {i} · {stub}")
            continue
        flag_note = ""
        if verdict.status == _ms.VERDICT_FLAGGED:
            why = ", ".join(verdict.reasons)
            flag_note = f" · [screen: flagged — {why}]" if why else " · [screen: flagged]"
        out.append(f"— message {i} · {_when(m)} · from {clean(verdict.cleaned_from or '?', 120)} · "
                   f"to {clean(verdict.cleaned_to or '?', 160)}{flag_note}")
        out.append(f"subject: {quoted(verdict.cleaned_subject or '(no subject)', SUBJECT_MAX)}")
        out.append(block(verdict.cleaned_body, BODY_MAX) or "(no text)")
        if attached:
            out.append("attachments (not fetched): " + "; ".join(attached[:20]))
    return block("\n".join(out), OUTPUT_MAX)


# --------------------------------------------------------------------------- #
#  a draft — the owner's line
# --------------------------------------------------------------------------- #

def recipients(raw: Any) -> list[tuple[str, str]]:
    text = str(raw or "")
    if "\r" in text or "\n" in text:
        raise Refusal("to is one line of addresses — nothing was drafted")
    pairs = [(n.strip(), a.strip()) for n, a in email.utils.getaddresses([text]) if a.strip()]
    if not pairs:
        raise Refusal("to names at least one address (name@example.com) — nothing was drafted")
    if len(pairs) > RECIPIENTS_MAX:
        raise Refusal(f"to names at most {RECIPIENTS_MAX} addresses — nothing was drafted")
    for name, addr in pairs:
        if not _ADDR.fullmatch(addr):
            raise Refusal(f"to: {clean(addr, 80)!r} is not an address — nothing was drafted")
        # a name is shown and sent as given, or refused — never cleaned in between (G3 review L2)
        if any(_bad_char(c) for c in name):
            raise Refusal("to: a name carries a control or format character — nothing was drafted")
        if len(name) > NAME_MAX or name != " ".join(name.split()):
            raise Refusal(f"to: a name is one run of words, at most {NAME_MAX} characters — nothing was drafted")
        try:
            Address(display_name=name, addr_spec=addr)
        except (ValueError, IndexError, TypeError):
            raise Refusal(f"to: {clean(addr, 80)!r} is not an address — nothing was drafted") from None
    return pairs


def shown_to(to: list[tuple[str, str]]) -> str:
    """The To header exactly as the draft carries it (decoded)."""
    return ", ".join(str(Address(display_name=n, addr_spec=a)) for n, a in to)


def _bad_char(c: str) -> bool:
    import unicodedata

    return unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp")


def subject_of(raw: Any) -> str:
    s = str(raw or "")
    if not s.strip():
        raise Refusal("subject is required — nothing was drafted")
    if any(_bad_char(c) for c in s):
        raise Refusal("subject is one plain line — nothing was drafted")
    if len(s) > SUBJECT_MAX:
        raise Refusal(f"subject is at most {SUBJECT_MAX} characters — nothing was drafted")
    return s.strip()


def body_of(text: str) -> str:
    """The body exactly as the draft carries it: line ends as ``\\n``, one at
    the end (a mail's text part ends in one), and no control or format
    character but the newline and the tab — an escape sequence, a bidi
    override, a zero-width space would read one way in the preview and another
    in Gmail, so they are refused (G3 review L2)."""
    if len(text.encode("utf-8")) > DRAFT_BODY_MAX:
        raise Refusal(f"body is at most {DRAFT_BODY_MAX // 1024} KiB — nothing was drafted")
    if not text.strip():
        raise Refusal("body is empty — nothing was drafted")
    body = text.replace("\r\n", "\n").replace("\r", "\n")
    bad = next((c for c in body if c not in "\n\t" and _bad_char(c)), None)
    if bad is not None:
        raise Refusal(f"body carries a control or format character (U+{ord(bad):04X}) — write it plainly; "
                      "nothing was drafted")
    return body if body.endswith("\n") else body + "\n"


def _bare_subject(s: str) -> str:
    return " ".join(_RE_PREFIX.sub("", s).split()).casefold()


def build_message(to: list[tuple[str, str]], subject: str, body: str, *,
                  in_reply_to: str = "", references: str = "") -> bytes:
    m = EmailMessage(policy=email.policy.SMTP)
    m["To"] = [Address(display_name=n, addr_spec=a) for n, a in to]
    m["Subject"] = subject
    if in_reply_to:
        m["In-Reply-To"] = in_reply_to
        m["References"] = (references + " " + in_reply_to).strip() if in_reply_to not in references else references
    m.set_content(body)
    return m.as_bytes()


def _msg_id(raw: str) -> str:
    v = " ".join(str(raw or "").split())
    return v if re.fullmatch(r"<[^<>\s]{1,250}>", v) else ""


def create_draft(to_raw: Any, subject_raw: Any, thread: str, body_raw: str) -> str:
    to = recipients(to_raw)
    subject = subject_of(subject_raw)
    body = body_of(body_raw)
    require(COMPARTMENT, DRAFT_SCOPE)
    message: dict[str, Any] = {}
    reply = ""
    in_reply_to = references = ""
    if thread:
        tid = _thread_id(thread)
        require(COMPARTMENT, READ_SCOPE)
        meta = call(COMPARTMENT, "GET", thread_url(tid, metadata=True), "read the thread to reply in",
                    max_bytes=READ_MAX)
        msgs = [m for m in (meta.get("messages") or []) if isinstance(m, dict)]
        if not msgs:
            raise Refusal(f"thread {tid} has no messages — nothing was drafted")
        h = _headers(msgs[-1])
        theirs = h.get("subject", "")
        if _bare_subject(theirs) != _bare_subject(subject):
            raise Refusal(f"Gmail keeps a reply in its thread only when the subject matches — subject="
                          f"{quoted('Re: ' + _RE_PREFIX.sub('', theirs).strip(), 200)}; nothing was drafted")
        in_reply_to = _msg_id(h.get("message-id", ""))
        references = " ".join(x for x in str(h.get("references", "")).split() if _msg_id(x))
        message["threadId"] = tid
        reply = f" (a reply in thread {tid})"
    raw = build_message(to, subject, body, in_reply_to=in_reply_to, references=references)
    message["raw"] = base64.urlsafe_b64encode(raw).decode("ascii")
    doc = call(COMPARTMENT, "POST", f"{API}/drafts", "create the draft", json_body={"message": message})
    did = clean(doc.get("id") or "?", 80)
    return (f"draft {did} saved in Gmail's Drafts{reply} — to {', '.join(a for _n, a in to)}, subject "
            f"{quoted(subject, 120)}, {len(body):,} characters. NOT sent: open Gmail to read it over and send it.")


# --------------------------------------------------------------------------- #
#  the door's hooks
# --------------------------------------------------------------------------- #

def check_params(action_id: str, params: dict[str, Any]) -> str:
    """A proposed line's params, checked before it is proposed (nothing sent)."""
    try:
        if action_id == "create-draft":
            recipients(params.get("to"))
            subject_of(params.get("subject"))
            body_of(str(params.get("body") or ""))
            if str(params.get("thread") or "").strip():
                _thread_id(params.get("thread"))
        elif action_id == "read-thread":
            _thread_id(params.get("id"))
        elif action_id in ("inbox", "search", "unread"):
            _count(params.get("max"))
    except Refusal as e:
        return str(e)
    return ""


def preview_line(action_id: str, params: dict[str, Any]) -> str:
    """What the face shows under a proposed ``/play gmail create-draft …``
    line: exactly the draft — every address, the subject, the thread, and the
    body in full — read from the line itself, never the seat's words."""
    if action_id != "create-draft":
        return ""
    try:
        to = recipients(params.get("to"))
        subject = subject_of(params.get("subject"))
        body = body_of(str(params.get("body") or ""))
        thread = _thread_id(params.get("thread")) if str(params.get("thread") or "").strip() else ""
    except Refusal as e:
        return f"preview refused: {e}"
    where = f" · a reply in thread {thread} (In-Reply-To set from its last message)" if thread else ""
    return (f"Gmail DRAFT — saved in Drafts, NOT sent (you send it from Gmail){where}\n"
            f"To: {shown_to(to)}\nSubject: {subject}\n"
            f"Body ({len(body):,} characters):\n{body}")


# --------------------------------------------------------------------------- #
#  the command line
# --------------------------------------------------------------------------- #

def v_inbox(a: Any) -> str:
    return threads("in:inbox", _count(a.max))


def _unread_row(r: dict[str, Any]) -> dict[str, Any]:
    """One row of ``unread`` JSON. A ``held`` mail never carries sender words
    (display name, subject, or snippet) in this JSON — only its bare address,
    id, timestamps, screen verdict/reasons, credibility, and auth verdict so
    the watcher and phone pad can surface it to the owner without exposing a
    held mail's words to any caller."""
    if r.get("screen_status") != _ms.VERDICT_HELD:
        return r
    why = ", ".join(r.get("screen_reasons") or ()) or "screen"
    bare = str(r.get("from_addr") or "").strip() or "(unknown)"
    return {
        **r,
        "from": bare,
        "from_name": "",
        "subject": f"[HELD BY MAIL SCREEN: {why}]",
        "snippet": "",
    }


def v_unread(a: Any) -> str:
    """The unread inbox as JSON (``{"threads": [...]}``) — what the watch
    engine's mail watcher reads; held rows carry no sender words."""
    rows = [_unread_row(r) for r in thread_rows("is:unread in:inbox", _count(a.max))]
    return json.dumps({"threads": rows})


def v_search(a: Any) -> str:
    q = " ".join(str(a.query or "").split())
    if not q:
        raise Refusal("query is required (Gmail's own search words: from:sample_sender is:unread newer_than:7d)")
    if len(q) > QUERY_MAX:
        raise Refusal(f"query is at most {QUERY_MAX} characters")
    return threads(q, _count(a.max))


def v_read_thread(a: Any) -> str:
    return read_thread(_thread_id(a.id))


def v_create_draft(a: Any, stream: Optional[Any] = None) -> str:
    body = stdin_text(DRAFT_BODY_MAX, "body", stream)
    return create_draft(a.to, a.subject, str(a.thread or "").strip(), body)


def build_parser() -> Parser:
    p = Parser(prog="python -m xlii.instrument_scripts.gmail",
               description="Gmail threads and drafts for the gmail card; it never sends. A draft's body comes on stdin.")
    sub = p.add_subparsers(dest="verb", metavar="verb", required=True)
    i = sub.add_parser("inbox", help="the newest threads in the inbox")
    i.add_argument("--max", default=str(LIST_DEFAULT))
    i.set_defaults(verb_fn=v_inbox)
    u = sub.add_parser("unread", help="the unread inbox as JSON (the watch engine's mail watcher)")
    u.add_argument("--max", default=str(LIST_DEFAULT))
    u.set_defaults(verb_fn=v_unread)
    s = sub.add_parser("search", help="threads matching Gmail's search words")
    s.add_argument("--query", required=True)
    s.add_argument("--max", default=str(LIST_DEFAULT))
    s.set_defaults(verb_fn=v_search)
    r = sub.add_parser("read-thread", help="one thread as text")
    r.add_argument("--id", required=True)
    r.set_defaults(verb_fn=v_read_thread)
    d = sub.add_parser("create-draft", help="save ONE draft in Gmail's Drafts (never sent); the body on stdin")
    d.add_argument("--to", required=True)
    d.add_argument("--subject", required=True)
    d.add_argument("--thread", default="")
    d.set_defaults(verb_fn=v_create_draft)
    return p


def main(argv: Optional[list[str]] = None) -> int:
    return play(build_parser(), argv)


if __name__ == "__main__":
    sys.exit(main())
