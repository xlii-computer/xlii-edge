"""The work posture's rules — when the agent may act on a page, not just read it
(proposals/agent-browser-drive.md P2; the owner's calls, 2026-10-08).

Two postures, chosen when the browser opens: ``read`` (the agent's own
``browser open``; no clicks, no typing) and ``work``, which only the owner's
line opens (``/browser work <url>``) — an agent never starts a work session.

In a work session every act is checked against ``config.json``:

    "browser_work": {
      "sites": {"pandora.com": "auto", "evernote.com": "auto", "mybank.com": "ask"},
      "deny_paths": {"pandora.com": ["/account/billing", "/upgrade"]}
    }

- **Strict allow list.** A host not under ``sites`` (itself or a parent
  domain) is refused — the open web stays read-only.
- **Deny paths** carve pages (billing, cancel, upgrade) out of a listed site.
- **Class per site, never per action.** ``auto`` = an innocent account: every
  act runs. ``ask`` = real money: a button press and a submit pause for the
  owner's yes; following links and typing into a field do not.
- **Passwords are not typed.** Logins are the owner's, by hand in the visible
  window, until the persist question is settled (the proposal's open call).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

READ = "read"
WORK = "work"
CLASSES = ("auto", "ask")


@dataclass(frozen=True)
class Verdict:
    """``run`` · ``ask`` (owner's yes first) · ``refuse``, with the reason."""

    decision: str
    reason: str = ""


def _rules(cfg: Any) -> tuple[dict[str, str], dict[str, list[str]]]:
    block = getattr(cfg, "browser_work", None) or {}
    sites = {str(h).strip().lower().lstrip("."): str(c).strip().lower()
             for h, c in (block.get("sites") or {}).items()}
    deny = {str(h).strip().lower().lstrip("."): [str(p) for p in (ps or [])]
            for h, ps in (block.get("deny_paths") or {}).items()}
    return sites, deny


def site_of(host: str, sites: dict[str, str]) -> str:
    """The listed site a host falls under (itself or a parent domain), or ''."""
    h = (host or "").lower().rstrip(".")
    while h:
        if h in sites:
            return h
        if "." not in h:
            return ""
        h = h.split(".", 1)[1]
    return ""


def gate(cfg: Any, *, posture: str, url: str, action: str,
         target: dict[str, Any] | None = None, submit: bool = False) -> Verdict:
    """May ``action`` (click · type · select · press · scroll) run on ``url``?"""
    if posture != WORK:
        return Verdict("refuse", f"browser.{action}: this is a read session — a work session "
                                 "starts from your line: /browser work <url>")
    sites, deny = _rules(cfg)
    parts = urlsplit(url or "")
    site = site_of(parts.hostname or "", sites)
    if not site:
        return Verdict("refuse", f"browser.{action}: {parts.hostname or url!r} is not on the work "
                                 "allow list (config browser_work.sites) — the open web stays read-only")
    klass = sites.get(site, "ask")
    if klass not in CLASSES:
        return Verdict("refuse", f"browser.{action}: site {site} has class {klass!r}; use auto or ask")
    path = parts.path or "/"
    for prefix in deny.get(site, []):
        if prefix and path.startswith(prefix):
            return Verdict("refuse", f"browser.{action}: {site}{prefix} is on the deny list")
    t = target or {}
    if action == "type" and str(t.get("type", "")).lower() == "password":
        return Verdict("refuse", "browser.type: password fields are yours to fill, by hand in the "
                                 "visible window — the agent does not type logins")
    if klass == "auto":
        return Verdict("run")
    # ask: a button press or a submit pauses; links, typing, select, scroll run.
    presses = action == "click" and t.get("kind") in ("button", "submit")
    submits = submit or (action == "press" and str(t.get("key", "")).lower() == "enter"
                         and t.get("in_form"))
    if presses or submits:
        label = t.get("name") or t.get("kind") or action
        return Verdict("ask", f"{action} {label!r} on {site}")
    return Verdict("run")
