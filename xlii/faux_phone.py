"""faux-phone F0 — the phone's door on a web page (proposals/faux-phone.md).

One page on the node's tailnet name, reached through ``tailscale serve``
(TLS from tailscaled, no Caddy, no DNS-01) and gated by who the tailnet
says is asking. The server binds loopback only, as ``serve --public`` does;
tailscaled is the only expected peer, and it stamps every request it
proxies with the caller's tailnet login. The door checks three things, in
order, and fails closed:

1. the socket peer is loopback: the request came through tailscaled, not
   from the network;
2. ``Tailscale-User-Login`` is present: tailscaled sets it for a user-owned
   device and leaves it off for a tagged node or a Funnel visitor;
3. WhoIs on the forwarded address (the local tailscaled, never a prefix
   guess) names a peer with no tags whose login matches the header.

F0 serves the page and refuses strangers. The talk (F1, the daemon's verb
table and voice through a local door) and the exit (F2, ``webcode`` to the
true face at the public host) come later; ``/say`` answers 501 until then.
The page never serves the face and never sets the face's grant cookie.
"""

from __future__ import annotations

import html
import inspect
import json
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Optional

LOGIN_HEADER = "Tailscale-User-Login"
NAME_HEADER = "Tailscale-User-Name"
FORWARDED_HEADER = "X-Forwarded-For"
REFUSAL = "faux-phone: this page answers the owner's own tailnet devices only."
NOT_BUILT = "faux-phone: the talk is F1; not built."
DEFAULT_PORT = 8043
_LOOPBACK = frozenset({"127.0.0.1", "::1", "::ffff:127.0.0.1"})
_CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; "
        "connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")

WhoIs = Callable[[str, int], Any]


@dataclass(frozen=True)
class Caller:
    """Who the tailnet says is at the other end: login, device, address."""
    login: str
    node: str
    addr: str


def forwarded_addr(headers: Mapping[str, str]) -> str:
    """The rightmost ``X-Forwarded-For`` entry: the address tailscaled itself
    saw. Leftmost entries are client-supplied and trivially forged."""
    raw = headers.get(FORWARDED_HEADER, "") or ""
    last = raw.split(",")[-1].strip() if raw else ""
    return last


def _default_whois() -> WhoIs:
    from xlii.tailnet import whois

    return whois


def door(remote: str, headers: Mapping[str, str], *,
         whois: Optional[WhoIs] = None) -> tuple[Optional[Caller], str]:
    """``(caller, "")`` when the request may enter, else ``(None, why)``.

    *remote* is the socket peer; *headers* the request headers. Every
    failure, including a silent tailscaled, is a refusal."""
    peer = (remote or "").strip()
    if peer not in _LOOPBACK:
        return None, "peer is not loopback"
    login = (headers.get(LOGIN_HEADER, "") or "").strip()
    if not login:
        return None, "no tailnet login on the request"
    addr = forwarded_addr(headers)
    if not addr:
        return None, "no forwarded address"
    ask = whois or _default_whois()
    try:
        found = ask(addr, 0)
    except Exception:  # noqa: BLE001 — tailscaled unreachable or odd: closed
        found = None
    if found is None:
        return None, "tailscaled does not know the caller"
    tags = tuple(getattr(found, "tags", ()) or ())
    if tags:
        return None, "a tagged node, not one of the owner's devices"
    user = str(getattr(found, "user", "") or "").strip()
    if not user or user.lower() != login.lower():
        return None, "login does not match the tailnet's answer"
    node = str(getattr(found, "node_name", "") or getattr(found, "dns_name", "") or "")
    return Caller(login=user, node=node, addr=addr), ""


def page_html(caller: Caller) -> str:
    """The one page: who is asking, a transcript, an input. No face assets."""
    who = html.escape(f"{caller.login} · {caller.node}" if caller.node else caller.login)
    return (
        "<!doctype html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        "<title>faux-phone</title><link rel=\"stylesheet\" href=\"/style.css\"></head>"
        "<body><header><span class=\"name\">faux-phone</span>"
        f"<span class=\"who\">you: {who}</span>"
        "<span class=\"answers\" id=\"answers\">answers: the node's daemon</span></header>"
        "<main id=\"tape\" aria-live=\"polite\"></main>"
        "<form id=\"say\" action=\"/say\" method=\"post\" autocomplete=\"off\">"
        "<input id=\"text\" name=\"text\" type=\"text\" maxlength=\"2000\" "
        "placeholder=\"ask, or /help\" autofocus>"
        "<button type=\"submit\">send</button></form>"
        "<script src=\"/app.js\"></script></body></html>\n"
    )


PAGE_CSS = (
    ":root{color-scheme:light dark}"
    "body{margin:0;font:16px/1.4 system-ui,sans-serif;display:flex;flex-direction:column;"
    "min-height:100vh;background:Canvas;color:CanvasText}"
    "header{display:flex;gap:1em;flex-wrap:wrap;padding:.6em 1em;border-bottom:1px solid GrayText}"
    ".name{font-weight:600}.who,.answers{color:GrayText}"
    "main{flex:1;padding:1em;overflow-y:auto;white-space:pre-wrap;word-break:break-word}"
    ".line{margin:0 0 .6em}.me{color:GrayText}"
    "form{display:flex;gap:.5em;padding:.6em 1em;border-top:1px solid GrayText}"
    "input{flex:1;font:inherit;padding:.5em;background:Field;color:FieldText;"
    "border:1px solid GrayText;border-radius:4px}"
    "button{font:inherit;padding:.5em 1em}"
)

PAGE_JS = (
    "(function(){"
    "var tape=document.getElementById('tape'),form=document.getElementById('say'),"
    "box=document.getElementById('text');"
    "function line(cls,text){var p=document.createElement('p');p.className='line '+cls;"
    "p.textContent=text;tape.appendChild(p);tape.scrollTop=tape.scrollHeight;}"
    "form.addEventListener('submit',function(ev){ev.preventDefault();"
    "var t=box.value.trim();if(!t){return;}line('me','> '+t);box.value='';"
    "fetch('/say',{method:'POST',headers:{'Content-Type':'application/json'},"
    "body:JSON.stringify({text:t}),credentials:'same-origin'})"
    ".then(function(r){return r.json().catch(function(){return {error:'no answer ('+r.status+')'};});})"
    ".then(function(d){if(d.who){document.getElementById('answers').textContent='answers: '+d.who;}"
    "line(d.error?'err':'them',d.reply||d.error||'');})"
    ".catch(function(){line('err','no answer');});});"
    "})();"
)


def make_app(*, whois: Optional[WhoIs] = None,
             say: Optional[Callable[[Caller, str], str]] = None) -> Any:
    """The aiohttp application: the door on every request, then four routes.
    *say* is F1's seam; without it ``/say`` answers 501."""
    from aiohttp import web

    @web.middleware
    async def _door(request: Any, handler: Any) -> Any:
        caller, why = door(request.remote or "", request.headers, whois=whois)
        if caller is None:
            raise web.HTTPForbidden(text=REFUSAL + "\n", content_type="text/plain")
        request["caller"] = caller
        resp = await handler(request)
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["Content-Security-Policy"] = _CSP
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        return resp

    async def _page(request: Any) -> Any:
        return web.Response(text=page_html(request["caller"]), content_type="text/html")

    async def _css(_request: Any) -> Any:
        return web.Response(text=PAGE_CSS, content_type="text/css")

    async def _js(_request: Any) -> Any:
        return web.Response(text=PAGE_JS, content_type="application/javascript")

    async def _say(request: Any) -> Any:
        if say is None:
            return web.json_response({"error": NOT_BUILT}, status=501)
        try:
            data = await request.json()
        except (ValueError, json.JSONDecodeError):
            data = {}
        text = str((data or {}).get("text") or "").strip()
        if not text:
            return web.json_response({"error": "nothing said"}, status=400)
        # F1's seam: a plain or async callable; a string is a reply, a dict is
        # passed through ({"reply", "who"} or {"error"}). An error from the
        # door (the daemon not listening, a login the node refuses) is 503.
        result = say(request["caller"], text[:2000])
        if inspect.isawaitable(result):
            result = await result
        if isinstance(result, str):
            result = {"reply": result}
        if not isinstance(result, dict):
            result = {"error": "faux-phone: no answer"}
        status = 503 if "error" in result and "reply" not in result else 200
        return web.json_response(result, status=status)

    app = web.Application(middlewares=[_door])
    app.router.add_get("/", _page)
    app.router.add_get("/style.css", _css)
    app.router.add_get("/app.js", _js)
    app.router.add_post("/say", _say)
    return app


async def say_through_door(caller: Caller, text: str) -> dict[str, Any]:
    """F1's default seam: the daemon's local door (:mod:`xlii.faux_phone_door`)."""
    from xlii.faux_phone_door import ask

    return await ask({"login": caller.login, "node": caller.node, "addr": caller.addr}, text)


def serve(host: str, port: int, *, whois: Optional[WhoIs] = None,
          say: Optional[Callable[[Caller, str], Any]] = None) -> None:
    """Run the door on *host*:*port* until interrupted. The caller has already
    refused any non-loopback *host* (``cmds/serve_faux_phone.py``)."""
    from aiohttp import web

    web.run_app(make_app(whois=whois, say=say), host=host, port=int(port), print=None, access_log=None)
