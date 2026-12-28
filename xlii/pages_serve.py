"""Onion pages OP0 — the read-only page server (proposals/onion-pages.md).

``xlii page serve [--port N]`` serves the page store (:mod:`xlii.pages`) on
loopback, for the pages onion in front of it. It never runs inside the face,
and it can do nothing but read a published snapshot:

- GET and HEAD only; any other method is 405 — except the one write (OP2): a
  POST to a live client's ``/c/<token>/respond``, which
  :func:`xlii.pages_inbox.receive` turns into one inbox record (a length is
  required, capped before the body is read; rate-limited per link). GET on
  that path is the server-made form.
- ``/`` and any unknown slug are 404: nothing lists the pages, so a slug no
  one was given stays unknown.
- ``/<slug>/`` is the current version, ``/<slug>/v<N>/`` a fixed one. A folder
  shows its ``index.html`` or 404 — never a listing.
- A deal (OP1: a page with client links) answers only at ``/c/<token>/`` and
  ``/c/<token>/v<N>/``; its bare link is 404. A client's HTML view ends with
  the version and its fingerprint, and every answer to a client names both in
  ``X-Page-Version`` / ``X-Page-Fingerprint``.
- A path with ``..``, a hidden segment, a backslash or a NUL is 404; the file
  must resolve inside its version's folder and be a regular file.
- Every answer, errors included, carries a strict Content-Security-Policy (no
  outside script, style, frame, font, fetch or form target), ``no-referrer``,
  ``nosniff`` and ``DENY`` framing. A page cannot phone home or be framed.
- The log says the method and the status, never the path: a slug is a key.
"""

from __future__ import annotations

import mimetypes
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Optional
from urllib.parse import unquote, urlsplit

if TYPE_CHECKING:
    from xlii.pages_inbox import RateLimit

DEFAULT_PORT = 8790
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data:; font-src 'self'; connect-src 'self'; media-src 'self'; "
       "object-src 'none'; frame-src 'none'; frame-ancestors 'none'; base-uri 'none'; "
       "form-action 'self'")
SECURITY_HEADERS = (
    ("Content-Security-Policy", CSP),
    ("Referrer-Policy", "no-referrer"),
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Cross-Origin-Resource-Policy", "same-origin"),
)
_VERSION = re.compile(r"^v([1-9][0-9]{0,5})$")


_MISSING = ("missing", None, None)


def resolve(path: str, base: Optional[Path] = None) -> tuple[str, Optional[Path], Optional[tuple[str, int]]]:
    """``("file", path, view)`` to serve, ``("redirect", None, None)`` with the
    location in the caller's hands, or ``("missing", None, None)``. *view* is
    ``(slug, version)`` when a client link (``/c/<token>/…``, OP1) opened the
    page, else ``None``. A deal's bare link (``/<slug>/…``) is missing: its
    clients' links are the only way in. Pure: no I/O beyond stat and reads."""
    from xlii.pages import client_view, current_version, is_deal, is_slug, store_dir

    raw = unquote(urlsplit(path).path)
    if "\x00" in raw or "\\" in raw:
        return _MISSING
    parts = [p for p in raw.split("/") if p]
    if not parts or any(p in (".", "..") or p.startswith(".") for p in parts):
        return _MISSING
    root = base or store_dir()
    if parts[0] == "c" and len(parts) >= 2:
        if parts[2:] in ([RESPOND], [PAY]):
            return _MISSING                                # the form and the payment block are the handler's, never a file
        slug = client_view(parts[1], root)
        if slug is None:
            return _MISSING
        rest = parts[2:]
    else:
        slug = parts[0]
        if not is_slug(slug) or not (root / slug).is_dir() or is_deal(slug, root):
            return _MISSING
        rest = parts[1:]
    via_client = parts[0] == "c"
    m = _VERSION.match(rest[0]) if rest else None
    if m:
        version, rest = int(m.group(1)), rest[1:]
    else:
        version = current_version(slug, root)
        if version is None:
            return _MISSING
    vdir = root / slug / f"v{version}"
    if not vdir.is_dir():
        return _MISSING
    target = vdir.joinpath(*rest) if rest else vdir
    if target.is_dir():
        if not raw.endswith("/"):
            return "redirect", None, None
        target = target / "index.html"
    if target.is_symlink() or not target.is_file():
        return _MISSING
    try:
        if not target.resolve().is_relative_to(vdir.resolve()):
            return _MISSING
    except OSError:
        return _MISSING
    return "file", target, ((slug, version, parts[1]) if via_client else None)


def version_note(fingerprint: str, version: int, token: str = "", pay: bool = False) -> bytes:
    """The line a client's view of an HTML page ends with (OP1): the version
    and its whole fingerprint, the name every later step uses for it, (OP2)
    the link to answer it and (OP4) to its payment block when it has one.
    Made by the server from the manifest, never from the page."""
    answer = (f' &#183; <a href="/c/{token}/{RESPOND}?v={version}" style="color:#036">answer this version</a>'
              if token else "")
    if token and pay:
        answer += f' &#183; <a href="/c/{token}/{PAY}?v={version}" style="color:#036">payment</a>'
    return (f'<div style="all:initial;display:block;font:12px/1.4 monospace;margin:2em 0 0;padding:6px 8px;'
            f'border-top:1px solid #888;color:#333;background:#f4f4f4;word-break:break-all">'
            f"version v{version} &#183; fingerprint sha256 {fingerprint}{answer}</div>").encode("ascii")   # ASCII: any page charset


RESPOND = "respond"             # /c/<token>/respond — the one form (OP2); a page file by that name is shadowed
PAY = "pay"                     # /c/<token>/pay — the payment block (OP4), shown, never a form
_PAGE_STYLE = ("font:15px/1.5 system-ui,sans-serif;max-width:40em;margin:2em auto;padding:0 16px;"
               "color:#111;background:#fff")


def _server_page(title: str, inner: str) -> bytes:
    from html import escape

    return (f'<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" '
            f'content="width=device-width,initial-scale=1"><title>{escape(title)}</title></head>'
            f'<body style="{_PAGE_STYLE}">{inner}</body></html>').encode("utf-8")


def qr_svg(payload: str) -> str:
    """The QR of *payload* as inline SVG markup (no XML header), or ``""``
    when the qrcode package is missing. The matrix is qrcode's; nothing of
    the payload but its modules reaches the markup."""
    try:
        import qrcode
        import qrcode.image.svg
    except ImportError:
        return ""
    qr = qrcode.QRCode(border=2, error_correction=qrcode.constants.ERROR_CORRECT_M,
                       image_factory=qrcode.image.svg.SvgPathImage)
    qr.add_data(payload)
    qr.make(fit=True)
    svg = qr.make_image().to_string(encoding="unicode")
    return svg[svg.index("<svg"):] if "<svg" in svg else ""


def pay_page(block: dict, token: str) -> bytes:
    """The payment block (OP4): amount, reference, the receive address as
    text and as a QR. Shown only — no form, no field, nothing is taken."""
    from html import escape

    svg = qr_svg(block["address"])
    qr = (f'<div style="width:min(18em,100%);background:#fff;padding:8px" aria-label="QR of the address">{svg}</div>'
          if svg else "<p>(no QR on this box — copy the address above)</p>")
    return _server_page(f"Payment v{block['version']}", (
        f"<h1 style=\"font-size:1.3em\">Payment for version v{block['version']}</h1>"
        f"<p>Amount: <b>{escape(block['amount'])}</b></p>"
        f"<p>Reference: <code>{escape(block['reference'])}</code></p>"
        f'<p>Send to this address:</p><p style="font:14px monospace;word-break:break-all;background:#f4f4f4;'
        f'padding:8px">{escape(block["address"])}</p>{qr}'
        f'<p style="font:12px monospace;word-break:break-all;color:#555">for fingerprint sha256 '
        f'{escape(block["fingerprint"])}</p>'
        f'<p style="color:#555;font-size:.9em">This page only shows where to pay; it takes no payment details. '
        f"Never send anyone a private key, a seed phrase or a card number. Check the address with the owner "
        f"another way before you send a large amount.</p>"
        f'<p><a href="/c/{token}/">Back to the page</a></p>'))


def respond_form(token: str, version: int, fingerprint: str, slug: str = "") -> bytes:
    """The one form a client answers (OP2), made by the server: comment, ask
    for changes or accept, about the version named by its fingerprint — and,
    with an accept, an optional SSH signature over the version's line (OP3)."""
    from xlii.pages_inbox import CHOICES, MAX_KEY, MAX_SIGNATURE, MAX_TEXT, NAMESPACE, signed_line

    box = "width:100%;box-sizing:border-box;font:12px monospace"
    radios = "".join(
        f'<label style="display:block;margin:.3em 0"><input type="radio" name="choice" value="{k}"'
        f'{" checked" if k == "comment" else ""}> {label}</label>' for k, label in CHOICES.items())
    line = signed_line(slug, version, fingerprint) if slug else ""
    sign = (
        '<details style="margin:1em 0"><summary>Sign your accept with your SSH key (optional)</summary>'
        "<p>Run this where your SSH key lives, and paste all it prints below:</p>"
        f'<pre style="{box};white-space:pre-wrap;word-break:break-all;background:#f4f4f4;padding:8px">'
        f"printf '%s' '{line}' | ssh-keygen -Y sign -n {NAMESPACE} -f ~/.ssh/id_ed25519</pre>"
        f'<textarea name="signature" maxlength="{MAX_SIGNATURE}" rows="7" style="{box}" '
        'placeholder="-----BEGIN SSH SIGNATURE-----"></textarea>'
        "<p>The first time, also paste your <b>public</b> key (the one line in ~/.ssh/id_ed25519.pub). "
        "Never your private key: nothing here needs it.</p>"
        f'<input name="key" maxlength="{MAX_KEY}" style="{box}" placeholder="ssh-ed25519 AAAA...">'
        '<p style="color:#555;font-size:.9em">A signature shows that whoever holds that key accepted this '
        "exact version. It is evidence, not a legal signature.</p></details>") if line else ""
    return _server_page(f"Answer v{version}", (
        f"<h1 style=\"font-size:1.3em\">Answer version v{version}</h1>"
        f'<p style="font:12px monospace;word-break:break-all">fingerprint sha256 {fingerprint}</p>'
        f'<form method="post" action="/c/{token}/{RESPOND}">'
        f'<input type="hidden" name="fingerprint" value="{fingerprint}">{radios}'
        f'<textarea name="text" maxlength="{MAX_TEXT}" rows="8" style="width:100%;box-sizing:border-box;'
        f'font:inherit" placeholder="What you want to say (optional)"></textarea>{sign}'
        f'<p><button type="submit">Send</button></p></form>'
        f'<p style="color:#555;font-size:.9em">Your answer is stored for the owner to read. Nothing runs '
        f'because of it. <a href="/c/{token}/">Back to the page</a></p>'))


def _with_note(body: bytes, note: bytes) -> bytes:
    at = body.lower().rfind(b"</body>")
    return body[:at] + note + body[at:] if at >= 0 else body + note


class PageHandler(BaseHTTPRequestHandler):
    server_version = "xlii-pages"
    sys_version = ""
    base: Optional[Path] = None
    rate: "RateLimit"
    timeout = 20                       # seconds a socket may sit idle: a slow sender is dropped

    def log_message(self, fmt: str, *args) -> None:     # the path holds a slug: never logged
        return

    def _send(self, code: int, body: bytes, ctype: str = "text/plain; charset=utf-8",
              extra: tuple = ()) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in SECURITY_HEADERS + tuple(extra):
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _respond_target(self, page: str = RESPOND) -> Optional[tuple[str, str, str]]:
        """``(token, slug, client)`` when the path is a live client's *page*
        (the form, or OP4's payment block)."""
        from xlii.pages import client_of

        raw = unquote(urlsplit(self.path).path)
        parts = [p for p in raw.split("/") if p]
        if len(parts) != 3 or parts[0] != "c" or parts[2] != page:
            return None
        hit = client_of(parts[1], self.base)
        return (parts[1], hit[0], hit[1]) if hit else None

    def _form(self, token: str, slug: str) -> None:
        from urllib.parse import parse_qs

        from xlii.pages import current_version, manifest

        asked = parse_qs(urlsplit(self.path).query).get("v", [""])[0]
        version = int(asked) if asked.isdigit() and int(asked) > 0 else current_version(slug, self.base)
        fp = (manifest(slug, version, self.base) or {}).get("fingerprint", "") if version else ""
        if not fp:
            self._send(404, b"not found\n")
            return
        self._send(200, respond_form(token, version, fp, slug), "text/html; charset=utf-8",
                   extra=(("Cache-Control", "no-store"),))

    def _pay(self, token: str, slug: str) -> None:
        from urllib.parse import parse_qs

        from xlii.pages import current_version, payment_for

        asked = parse_qs(urlsplit(self.path).query).get("v", [""])[0]
        version = int(asked) if asked.isdigit() and int(asked) > 0 else current_version(slug, self.base)
        block = payment_for(slug, version, self.base) if version else None
        if block is None:
            self._send(404, b"not found\n")
            return
        self._send(200, pay_page(block, token), "text/html; charset=utf-8", extra=(("Cache-Control", "no-store"),))

    def _serve(self) -> None:
        target_form = self._respond_target()
        if target_form is not None:
            self._form(target_form[0], target_form[1])
            return
        target_pay = self._respond_target(PAY)
        if target_pay is not None:
            self._pay(target_pay[0], target_pay[1])
            return
        kind, target, view = resolve(self.path, self.base)
        if kind == "redirect":
            loc = urlsplit(self.path).path + "/"
            self._send(301, b"", extra=(("Location", loc),))
            return
        if kind != "file" or target is None:
            self._send(404, b"not found\n")
            return
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json", "image/svg+xml"):
            ctype += "; charset=utf-8"
        body = target.read_bytes()
        extra: tuple = (("Cache-Control", "no-cache"),)
        if view is not None:
            from xlii.pages import manifest

            slug, version, token = view
            fp = (manifest(slug, version, self.base) or {}).get("fingerprint", "")
            extra += (("X-Page-Version", f"v{version}"), ("X-Page-Fingerprint", fp))
            if ctype.startswith("text/html") and fp:
                from xlii.pages import payment_for

                pay = payment_for(slug, version, self.base) is not None
                body = _with_note(body, version_note(fp, version, token, pay))
        self._send(200, body, ctype, extra=extra)

    def do_GET(self) -> None:          # noqa: N802 — the stdlib's name
        self._serve()

    def do_HEAD(self) -> None:         # noqa: N802
        self._serve()

    def do_POST(self) -> None:         # noqa: N802 — the one write: a client's answer into the inbox
        from html import escape

        from xlii.pages_inbox import CHOICES, MAX_BODY, Refused, receive

        target_form = self._respond_target()
        if target_form is None:
            self._refuse()
            return
        token, slug, client = target_form
        try:
            if self.headers.get("Transfer-Encoding"):
                raise Refused(411, "send the answer with a length")
            if not (self.headers.get("Content-Type") or "").startswith("application/x-www-form-urlencoded"):
                raise Refused(415, "not a form this page sends")
            try:
                length = int(self.headers.get("Content-Length") or "")
            except ValueError:
                raise Refused(411, "send the answer with a length") from None
            if not 0 <= length <= MAX_BODY:
                raise Refused(413, f"an answer is at most {MAX_BODY} bytes")
            self.rate.check(token)
            rec = receive(slug, client, self.rfile.read(length), base=self.base)
        except Refused as e:
            self.close_connection = True
            self._send(e.status, _server_page("Not sent", f"<p>Not sent: {escape(str(e))}.</p>"
                                              f'<p><a href="/c/{token}/{RESPOND}">Back to the form</a></p>'),
                       "text/html; charset=utf-8")
            return
        note = (f" It is about v{rec['version']}; the page is at v{rec['current_version']} now."
                if rec["superseded"] else "")
        if rec["signature"]:
            note += " Your signature is attached; the owner checks it against your key."
        self._send(200, _server_page("Received", (
            f"<p>Received: <b>{escape(CHOICES[rec['choice']])}</b> on version v{rec['version']}.{note}</p>"
            f"<p>The owner reads it. Nothing on this box acts on it by itself.</p>"
            f'<p><a href="/c/{token}/">Back to the page</a></p>')), "text/html; charset=utf-8")

    def _refuse(self) -> None:
        self._send(405, b"read-only\n", extra=(("Allow", "GET, HEAD"),))

    do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _refuse     # noqa: N815


def make_server(port: int = DEFAULT_PORT, base: Optional[Path] = None) -> ThreadingHTTPServer:
    """The server on ``127.0.0.1:<port>`` (0 = any free port, for tests)."""
    from xlii.pages_inbox import RateLimit

    handler = type("BoundPageHandler", (PageHandler,), {"base": base, "rate": RateLimit()})
    return ThreadingHTTPServer(("127.0.0.1", int(port)), handler)


def serve(port: int = DEFAULT_PORT) -> int:
    try:
        srv = make_server(port)
    except OSError as e:
        print(f"xlii page serve: cannot listen on 127.0.0.1:{port}: {e}", file=sys.stderr)
        return 1
    print(f"xlii page serve: 127.0.0.1:{port} — read-only pages for the pages onion (Ctrl+C stops)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0
