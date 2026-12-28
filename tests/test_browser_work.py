"""The browser's work posture — the agent acts on a page only where the owner
said it may (proposals/agent-browser-drive.md P2; owner's calls 2026-10-08)."""

from __future__ import annotations

import http.server
import threading
from types import SimpleNamespace as NS

import pytest

from tests.test_agent_browser import _LIVE_BROWSER
from xlii import agent_browser as ab
from xlii.browser_work import gate, site_of

CFG = NS(browser_work={
    "sites": {"pandora.com": "auto", "mybank.com": "ask"},
    "deny_paths": {"pandora.com": ["/account/billing"]},
})


def _g(url, action="click", posture="work", **t):
    return gate(CFG, posture=posture, url=url, action=action, target=t or None,
                submit=bool(t.pop("submit", False)) if "submit" in t else False)


def test_a_read_session_never_acts():
    """source: owner 2026-10-08 "two session types chosen at launch: r&d (read-only) vs agent accelerated (the working session)" """
    v = _g("https://pandora.com/", posture="read", kind="button")
    assert v.decision == "refuse" and "/browser work" in v.reason


def test_only_listed_sites_and_their_subdomains_may_be_worked():
    """source: owner 2026-10-08 "strict allow list, with a disallow list, at first at least" """
    assert _g("https://evil.example/", kind="link").decision == "refuse"
    assert site_of("www.pandora.com", {"pandora.com": "auto"}) == "pandora.com"
    assert _g("https://www.pandora.com/station", kind="button").decision == "run"


def test_a_deny_path_is_carved_out_of_an_auto_site():
    """source: owner 2026-10-08 (deny rows carve billing paths out of auto sites)"""
    v = _g("https://pandora.com/account/billing/plan", kind="button")
    assert v.decision == "refuse" and "deny list" in v.reason


def test_an_ask_site_pauses_presses_and_submits_not_links_or_typing():
    """source: owner 2026-10-08 (on an ask site button clicks + submits pause, links/typing free)"""
    assert _g("https://mybank.com/", kind="button", name="Transfer").decision == "ask"
    assert _g("https://mybank.com/", kind="submit").decision == "ask"
    assert _g("https://mybank.com/", kind="link").decision == "run"
    assert gate(CFG, posture="work", url="https://mybank.com/", action="type",
                target={"kind": "field"}).decision == "run"
    assert gate(CFG, posture="work", url="https://mybank.com/", action="type",
                target={"kind": "field"}, submit=True).decision == "ask"
    assert gate(CFG, posture="work", url="https://mybank.com/", action="press",
                target={"key": "Enter", "in_form": True}).decision == "ask"


def test_the_agent_never_types_a_password():
    """source: invariant logins are the owner's by hand until the persist call is made; the agent does not type into password fields"""
    v = gate(CFG, posture="work", url="https://pandora.com/login", action="type",
             target={"kind": "field", "type": "password"})
    assert v.decision == "refuse" and "password" in v.reason


class _Sess:
    def __init__(self, posture="work", target=None):
        self.posture, self._target, self.clicks = posture, target, []
        self.last_url = "https://mybank.com/"

    def alive(self):
        return True

    def target(self, ref):
        return self._target

    def click_at(self, x, y):
        self.clicks.append((x, y))

    def snapshot(self):
        return ab.BrowserSnapshot(ok=True, url=self.last_url, text="[e1] button \"Done\"")


def test_act_asks_the_owner_and_does_nothing_on_a_no(monkeypatch):
    """source: owner 2026-10-08 (ask class = anything with real monetary risk: the press waits for the owner's yes)"""
    sess = _Sess(target={"x": 5, "y": 6, "kind": "button", "name": "Pay", "url": "https://mybank.com/pay"})
    monkeypatch.setattr(ab, "_SESSION", sess)
    asked = []
    snap = ab.act("click", ref="e1", cfg=CFG, settle_s=0,
                  confirm=lambda q: asked.append(q) or False)
    assert not snap.ok and "needs your yes" in snap.error
    assert sess.clicks == [] and "Pay" in asked[0]
    snap = ab.act("click", ref="e1", cfg=CFG, settle_s=0, confirm=lambda q: True)
    assert snap.ok and sess.clicks == [(5.0, 6.0)]


def test_a_stale_ref_is_refused_never_guessed(monkeypatch):
    """source: spec proposals/agent-browser-drive.md P2 (a ref that no longer exists is an error telling the agent to snapshot again)"""
    monkeypatch.setattr(ab, "_SESSION", _Sess(target=None))
    snap = ab.act("click", ref="e9", cfg=CFG, settle_s=0)
    assert not snap.ok and "snapshot again" in snap.error


def test_a_new_session_reads_until_the_owner_says_work():
    """source: owner 2026-10-08 "a work session starts only from the owner's line, for now" """
    import dataclasses

    assert {f.name: f.default for f in dataclasses.fields(ab.BrowserSession)}["posture"] == "read"


_FORM = b"""<!doctype html><html><body>
<h1>Order coffee</h1>
<form action="/done" method="get">
  <label>Name <input name="who"></label>
  <label>Roast <select name="roast"><option>Light</option><option>Dark</option></select></label>
  <button type="submit">Place order</button>
</form>
<a href="/next">Next page</a>
</body></html>"""


@pytest.mark.skipif(not _LIVE_BROWSER, reason="live Chromium tests skipped in CI")
def test_live_fill_select_submit_and_follow_a_link():
    """source: spec proposals/agent-browser-drive.md P2 gate (live: fill and submit a form, follow a link by ref, select an option, stale ref refused)"""
    hits: list[str] = []

    class _H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            hits.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(_FORM if self.path == "/" else
                             b"<html><body><h1>Thanks</h1></body></html>")

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    cfg = NS(browser_work={"sites": {"127.0.0.1": "auto"}})
    ab.close_session()
    try:
        assert ab.open_session(url=url, headless=True, posture="work").ok
        lines = ab.snapshot().text.splitlines()
        ref = {ln.split('"')[1].split()[0]: ln.split("]")[0][1:]
               for ln in lines if ln.startswith("[")}
        assert ab.act("type", ref=ref["Name"], text="SampleUser", cfg=cfg, settle_s=0.2).ok
        assert ab.act("select", ref=ref["Roast"], value="Dark", cfg=cfg, settle_s=0.2).ok
        snap = ab.act("click", ref=ref["Place"], cfg=cfg, settle_s=1.0)
        assert snap.ok, snap.error
        assert any(h.startswith("/done?") and "who=SampleUser" in h and "roast=Dark" in h for h in hits)
        assert not ab.act("click", ref="e99", cfg=cfg, settle_s=0).ok    # stale ref
        ab.goto(url)
        lines = ab.snapshot().text.splitlines()
        nxt = next(ln.split("]")[0][1:] for ln in lines if '"Next page"' in ln)
        assert ab.act("click", ref=nxt, cfg=cfg, settle_s=1.0).ok
        assert "/next" in hits
    finally:
        ab.close_session()
        srv.shutdown()
