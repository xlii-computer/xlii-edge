"""``/browser`` — the owner's door to the browser's work posture
(proposals/agent-browser-drive.md P2). Only this line opens a work session;
an agent's own ``browser open`` is always a read session.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from xlii.commands import REPLCommand, register_repl_command

USAGE = (
    "/browser                 posture, page, and whether the agent may act here\n"
    "/browser work <url>      open a WORK session (the agent may click/type on listed sites)\n"
    "/browser read            drop back to read-only (the session stays open)\n"
    "/browser close           close the browser"
)


def _cmd_browser(line: str, ctx: dict[str, Any]) -> bool:
    from rich.markup import escape

    from xlii import agent_browser as ab
    from xlii.browser_work import READ, WORK, site_of

    console = ctx["console"]
    state = ctx.get("state")
    cfg = getattr(state, "cfg", None) if state is not None else None
    if cfg is None:
        from xlii.config import GlobalConfig

        cfg = GlobalConfig.load()
    words = line.split()[1:]
    verb = (words[0].lower() if words else "")

    if verb == "work":
        url = words[1] if len(words) > 1 else ""
        snap = ab.open_session(url=url, headless=False, posture=WORK)
        if not snap.ok:
            console.print(f"[red]/browser work: {escape(snap.error or '?')}[/red]")
            return True
        sites = {str(h).lower(): str(c).lower()
                 for h, c in ((getattr(cfg, "browser_work", None) or {}).get("sites") or {}).items()}
        host = urlsplit(snap.url or url).hostname or ""
        site = site_of(host, sites)
        where = (f"{site} ({sites[site]})" if site
                 else f"{host or 'this page'} is not on the work list — the agent can read it, not act")
        console.print(f"[green]work session[/green] · {escape(snap.url or url or 'about:blank')} · "
                      f"{escape(where)}")
        if not sites:
            console.print("[dim]no sites listed yet: config.json browser_work.sites = "
                          "{\"example.com\": \"auto\" | \"ask\"}[/dim]")
        return True
    if verb == "read":
        with ab._LOCK:
            if ab._SESSION is not None and ab._SESSION.alive():
                ab._SESSION.posture = READ
        console.print("[dim]browser: read session — the agent reads, it does not act[/dim]")
        return True
    if verb == "close":
        snap = ab.close_session()
        console.print("[dim]browser closed[/dim]" if snap.ok else
                      f"[dim]{escape(snap.error or 'no browser session')}[/dim]")
        return True
    if verb in ("", "status"):
        s = ab._SESSION
        if s is None or not s.alive():
            console.print("[dim]no browser session — /browser work <url> opens one you can "
                          "hand the agent[/dim]")
            return True
        console.print(f"browser · {s.posture} · {escape(s.last_url or 'about:blank')}")
        return True
    console.print(f"[dim]{escape(USAGE)}[/dim]")
    return True


def register() -> None:
    register_repl_command(
        REPLCommand(
            name="browser",
            handler=_cmd_browser,
            description="The browser's work posture — /browser work <url> lets the agent act on listed sites",
            usage="/browser [work <url> | read | close]",
            category="knowledge",
            repls=["code", "chat"],
        )
    )
