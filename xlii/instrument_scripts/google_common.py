"""What the Google cards' scripts share (``gdrive`` export, ``gmail``, ``gcal`` —
proposals/google-ecosphere.md G3): the one way they reach Google
(:func:`call` — :func:`xlii.google_oauth.request`, so the compartment's own
token and its request wall, every refusal one line), and how strangers' words
are made printable — one line (:func:`clean`), lines kept (:func:`block`),
and HTML read as plain text with every link written out (:func:`html_to_text`).

Nothing here prints a token: a token lives inside ``google_oauth`` and goes
only into the ``Authorization`` header.
"""

from __future__ import annotations

import html
import json
import re
import unicodedata
from html.parser import HTMLParser
from typing import Any, Optional

from xlii.instrument_scripts import Refusal

_DROP = ("Cc", "Cf", "Zl", "Zp", "Co", "Cs")


def clean(text: Any, limit: int) -> str:
    """One printable line: control and format characters (bidi overrides
    included) dropped, whitespace collapsed, at most *limit* characters."""
    s = text.decode("utf-8", "replace") if isinstance(text, (bytes, bytearray)) else str(text or "")
    s = "".join(c for c in s if unicodedata.category(c) not in _DROP or c in " \t")
    s = " ".join(s.split())
    return s if len(s) <= limit else s[: max(0, limit - 1)] + "…"


def quoted(text: Any, limit: int) -> str:
    return '"' + clean(text, limit).replace("\\", "\\\\").replace('"', '\\"') + '"'


def block(text: Any, limit: int) -> str:
    """Lines kept as lines: every control and format character but the
    newline and the tab dropped (no escape sequence, no bidi override), runs
    of blank lines folded to one, at most *limit* characters, the cut said."""
    s = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    s = "".join(c for c in s if c in "\n\t" or unicodedata.category(c) not in _DROP)
    s = re.sub(r"[ \t]+\n", "\n", s)
    s = re.sub(r"\n{3,}", "\n\n", s).strip()
    if len(s) > limit:
        s = s[:limit].rstrip() + f"\n… (cut at {limit:,} characters)"
    return s


class _Text(HTMLParser):
    """HTML → plain text. Blocks become line breaks; a link is its words with
    its address after them in brackets — written out, never a link; an image
    is its alt text; script and style are dropped."""

    _BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre",
              "table", "ul", "ol", "hr", "section", "article", "header", "footer"}
    _SKIP = {"script", "style", "head", "title", "noscript", "template"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self._skip = 0
        self._href: list[str] = []
        self._link_text: list[list[str]] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        a = dict(attrs)
        if tag in self._SKIP:
            self._skip += 1
        elif tag in self._BLOCK:
            self.out.append("\n")
        if tag == "li":
            self.out.append("- ")
        if tag == "a":
            self._href.append(str(a.get("href") or ""))
            self._link_text.append([])
        if tag == "img":
            alt = str(a.get("alt") or "").strip()
            if alt:
                self._emit(f"[image: {alt}]")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SKIP and self._skip:
            self._skip -= 1
        elif tag in self._BLOCK:
            self.out.append("\n")
        if tag == "a" and self._href:
            href = self._href.pop()
            words = "".join(self._link_text.pop()).strip()
            shown = " ".join(words.split())
            if href and not href.lower().startswith(("javascript:", "data:")) and href != shown:
                self._emit(f" [{href}]")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self._emit(data)

    def _emit(self, s: str) -> None:
        self.out.append(s)
        for words in self._link_text:
            words.append(s)


def html_to_text(markup: str) -> str:
    p = _Text()
    try:
        p.feed(str(markup or ""))
        p.close()
    except Exception:  # noqa: BLE001 — a page the parser chokes on is read as text with tags dropped
        return html.unescape(re.sub(r"<[^>]*>", " ", str(markup or "")))
    text = "".join(p.out)
    text = re.sub(r"[ \t ]+", " ", text)
    return re.sub(r" *\n *", "\n", text)


def call(compartment: str, method: str, url: str, what: str, *, json_body: Any = None,
         max_bytes: int = 0) -> dict[str, Any]:
    """One request with the compartment's own token (``google_oauth.request``),
    the JSON answer back — or one refusal line."""
    raw = call_raw(compartment, method, url, what, json_body=json_body, max_bytes=max_bytes)
    try:
        doc = json.loads(raw.decode("utf-8")) if raw else {}
    except (UnicodeDecodeError, ValueError):
        raise Refusal(f"{what}: Google answered something that is not JSON") from None
    if not isinstance(doc, dict):
        raise Refusal(f"{what}: Google answered something that is not an object")
    return doc


def call_raw(compartment: str, method: str, url: str, what: str, *, json_body: Any = None,
             max_bytes: int = 0) -> bytes:
    from xlii import google_oauth as go

    try:
        status, raw = go.request(compartment, method, url, json_body=json_body, max_bytes=max_bytes)
    except go.GoogleAuthError as e:
        raise Refusal(f"{what}: {e}") from None
    if status >= 400:
        raise Refusal(f"{what}: Google answered HTTP {status}: {server_words(raw)}")
    return raw


def server_words(raw: bytes) -> str:
    try:
        doc = json.loads(raw.decode("utf-8", "replace"))
        err = doc.get("error") if isinstance(doc, dict) else None
        said = (err.get("message") if isinstance(err, dict) else err) or doc.get("error_description")
    except Exception:  # noqa: BLE001
        said = raw.decode("utf-8", "replace") if raw else ""
    return quoted(said, 300) if str(said or "").strip() else "(no reason given)"


def require(compartment: str, scope: str) -> None:
    from xlii import google_oauth as go

    try:
        go.require_scope(compartment, scope)
    except go.GoogleAuthError as e:
        raise Refusal(str(e)) from None


def stdin_text(limit_bytes: int, what: str, stream: Optional[Any] = None) -> str:
    import sys

    src = stream if stream is not None else sys.stdin
    raw = src.buffer.read(limit_bytes + 1) if hasattr(src, "buffer") else src.read(limit_bytes + 1).encode("utf-8")
    if len(raw) > limit_bytes:
        raise Refusal(f"{what} is at most {limit_bytes // 1024} KiB — nothing was sent")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise Refusal(f"{what} is not UTF-8 text — nothing was sent") from None
