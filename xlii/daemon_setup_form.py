"""Closed HTML panel — remote phone + XMPP daemon setup for Tauri/Face."""

from __future__ import annotations

import html
import json
from typing import Any


def _esc(s: Any) -> str:
    return html.escape("" if s is None else str(s), quote=True)


def _badge(ok: bool, yes: str, no: str) -> str:
    cls = "ok" if ok else "bad"
    return f'<span class="badge {cls}">{_esc(yes if ok else no)}</span>'


def _xmpp_row(snap: dict[str, Any]) -> str:
    if not snap.get("daemon_running"):
        return (
            '<div class="row"><span class="k">XMPP login</span>'
            '<span class="v">—</span></div>'
        )
    state = str(snap.get("daemon_xmpp") or "unknown")
    if state == "online":
        return (
            '<div class="row"><span class="k">XMPP login</span>'
            f'{_badge(True, "online", "offline")}</div>'
        )
    if state == "auth_failed":
        return (
            '<div class="row"><span class="k">XMPP login</span>'
            f'{_badge(False, "online", "auth failed")}</div>'
        )
    label = "connecting…" if state == "connecting" else "unknown"
    return (
        '<div class="row"><span class="k">XMPP login</span>'
        f'<span class="v">{_esc(label)}</span></div>'
    )


def _xmpp_note(snap: dict[str, Any]) -> str:
    if snap.get("daemon_xmpp") != "auth_failed":
        return ""
    return (
        '<p class="note warn"><strong>XMPP password rejected.</strong> '
        "The process is running but not logged in. The daemon reads its password "
        "from the vault (<code>xlii:xmpp</code>) first, then its "
        "<code>password_env</code> (<code>~/.config/xlii/fabric.env</code>, "
        "<code>daemon.env</code>); the log names which one it used. Fix that one "
        "(the password Conversations uses for this JID), then <strong>Restart daemon</strong>.</p>"
    )


def _launch_note(snap: dict[str, Any]) -> str:
    if snap.get("launch_ready"):
        return '<p class="note">Admin key verified — Start daemon is ready.</p>'
    if snap.get("session_unlocked") and snap.get("launch_hint"):
        return (
            f'<p class="note warn">{_esc(snap.get("launch_hint"))}</p>'
            '<p class="note">Session is unlocked but launch is still blocked — '
            "check the message above.</p>"
        )
    if snap.get("session_unlocked"):
        return (
            '<p class="note">Session unlocked — click <strong>Start daemon</strong> now.</p>'
        )
    hint = str(snap.get("launch_hint") or "").strip()
    parts = [
        '<p class="note warn"><strong>Keyed daemon.</strong> Click '
        "<strong>Unlock admin session</strong> (or type <code>/admin unlock</code> "
        "in chat and enter your admin passphrase), then <strong>Start daemon</strong>.</p>",
    ]
    if hint:
        parts.append(f'<p class="note">{_esc(hint)}</p>')
    parts.append(
        '<p class="note">Persistent option: add '
        "<code>export XLII_DAEMON_KEY='…'</code> to "
        "<code>~/.config/xlii/daemon.env</code> (same passphrase as "
        "<code>/admin unlock</code>).</p>"
    )
    return "\n".join(parts)


def seat_contacts() -> list[dict[str, Any]]:
    """Each seat with an address: its contact QR (PNG, base64) or why not yet.

    A contact QR is public — an address and a public key — so it is painted
    on every render; no pairing window opens for it."""
    try:
        from xlii.config import GlobalConfig
        from xlii.jid_house import seat_contact, seat_state_dir, seats_with_addresses
        from xlii.pairing_gate import qr_png_b64

        cfg = GlobalConfig.load()
        state_dir = seat_state_dir()
        out: list[dict[str, Any]] = []
        for name in seats_with_addresses(cfg):
            contact, why = seat_contact(cfg, name, state_dir=state_dir)
            if contact is None:
                out.append({"seat": name, "why": why})
            else:
                out.append(dict(contact, qr_b64=qr_png_b64(contact["uri"]) or ""))
        return out
    except Exception:  # noqa: BLE001 — the pane still paints without the seat list
        return []


def form_spec(snapshot: dict[str, Any] | None = None,
              pairing: dict[str, Any] | None = None,
              *, seats: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    from xlii.daemon_lifecycle import status_snapshot

    snap = dict(snapshot or status_snapshot())
    pair = pairing or {}
    rev = {k: snap.get(k) for k in (
        "daemon_running", "daemon_pid", "daemon_xmpp",
        "face_running", "sitting_open", "sitting_glass", "jid",
        "launch_ready", "session_unlocked", "elevated",
    )}
    # The face keeps a same-key frame until rev changes: a fresh pairing
    # window (or its error) must change it, or the QR never paints.
    rev["pairing"] = pair.get("code") or pair.get("error") or ""
    contacts = [] if seats is None else list(seats)   # the seat cards live in the QR gallery (xlii/qr_gallery.py)
    rev["seats"] = [[c.get("seat"), c.get("device_id") or c.get("why")] for c in contacts]
    spec: dict[str, Any] = {
        "plugin": "daemonsetup",
        "action": "panel",
        "title": "Remote & phone",
        "snapshot": snap,
        "pairing": pair,
        "seats": contacts,
        "rev": json.dumps(rev, sort_keys=True),
    }
    spec["html"] = render_form_html(spec)
    return spec


_CSS = """
:root { color-scheme: dark light; }
* { box-sizing: border-box; }
html, body { margin: 0; height: 100%; }
body {
  font: 14px/1.45 system-ui, sans-serif;
  color: CanvasText;
  background: transparent;
  padding: 16px 18px 24px;
}
h1 { font-size: 15px; font-weight: 600; margin: 0 0 4px; }
.lead { margin: 0 0 14px; font-size: 12px; opacity: .72; line-height: 1.4; }
h2 { font-size: 12px; font-weight: 600; margin: 18px 0 8px; opacity: .8; }
.status { display: grid; gap: 6px; margin: 0 0 12px; font-size: 13px; }
.row { display: flex; gap: 8px; align-items: baseline; flex-wrap: wrap; }
.k { opacity: .65; min-width: 7rem; }
.v { font-family: ui-monospace, monospace; font-size: 12px; word-break: break-all; }
.badge { font-size: 11px; padding: 2px 8px; border-radius: 999px; border: 1px solid color-mix(in srgb, CanvasText 25%, transparent); }
.badge.ok { background: color-mix(in srgb, #3fb950 22%, transparent); }
.badge.bad { background: color-mix(in srgb, #f85149 18%, transparent); }
form { display: flex; flex-direction: column; gap: 10px; max-width: 42rem; }
label { display: flex; flex-direction: column; gap: 4px; font-size: 12px; opacity: .85; }
input, select {
  font: 14px/1.3 inherit; color: inherit;
  background: color-mix(in srgb, CanvasText 6%, transparent);
  border: 1px solid color-mix(in srgb, CanvasText 22%, transparent);
  border-radius: 6px; padding: 8px 10px;
}
.go { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 4px; }
button {
  font: 13px inherit; color: inherit; cursor: pointer;
  background: color-mix(in srgb, CanvasText 10%, transparent);
  border: 1px solid color-mix(in srgb, CanvasText 28%, transparent);
  border-radius: 6px; padding: 8px 12px;
}
button:hover { background: color-mix(in srgb, CanvasText 16%, transparent); }
button.primary { background: color-mix(in srgb, #238636 35%, transparent); }
.qr { margin: 8px 0; text-align: center; }
.qr img { max-width: 220px; height: auto; image-rendering: pixelated; background: #fff; padding: 8px; border-radius: 8px; }
.note { font-size: 12px; opacity: .7; margin: 8px 0 0; line-height: 1.4; }
.links { display: flex; flex-wrap: wrap; gap: 8px; margin: 0 0 14px; }
.links button { font-size: 12px; }
ol.steps { margin: 8px 0 0; padding-left: 1.2rem; font-size: 12px; opacity: .85; }
ol.steps li { margin: 4px 0; }
"""


def render_form_html(spec: dict[str, Any]) -> str:
    snap = spec.get("snapshot") or {}
    pair = spec.get("pairing") or {}
    devices = snap.get("tailnet_devices") or []
    device_opts = ['<option value="">— any allowlisted device —</option>']
    for d in devices:
        device_opts.append(f'<option value="{_esc(d)}">{_esc(d)}</option>')

    qr_block = ""
    if pair.get("qr_b64"):
        qr_block = f"""
<div class="qr">
  <img alt="pairing QR" src="data:image/png;base64,{_esc(pair.get('qr_b64'))}">
  <p class="note">Scan in Conversations → contact → OMEMO fingerprints → Scan barcode.<br>
  Then DM <strong>{_esc(pair.get('jid') or snap.get('jid'))}</strong> the pairing code:
  <span class="v">{_esc(pair.get('code_grouped') or pair.get('code'))}</span></p>
</div>"""
    elif pair.get("error"):
        qr_block = f'<p class="note">{_esc(pair.get("error"))}</p>'

    return f"""<!doctype html>
<html><head><meta charset="utf-8"><style>{_CSS}</style></head>
<body>
<h1>{_esc(spec.get("title") or "Remote & phone")}</h1>
<p class="lead">Phone on Tailscale: daemon is the mailbox, this Face is the desk.
Open <strong>glass</strong> here, mint a webcode from the phone, browse to the MagicDNS URL.</p>
<div class="links">
  <button type="button" data-pane="jidmake">XMPP addresses…</button>
  <button type="button" data-pane="remotemake">SSH remotes…</button>
</div>

<h2>Status</h2>
<div class="status">
  <div class="row"><span class="k">XMPP daemon</span>
    {_badge(bool(snap.get("daemon_running")), f"running pid {snap.get('daemon_pid')}", "stopped")}
  </div>
  {_xmpp_row(snap)}
  <div class="row"><span class="k">Face (this desk)</span>
    {_badge(bool(snap.get("face_running")), f"port {snap.get('face_port')}", "not this process")}
  </div>
  <div class="row"><span class="k">Sitting</span>
    <span class="v">{_esc("glass open" if snap.get("sitting_glass") else ("door open" if snap.get("sitting_open") else "closed"))}</span>
  </div>
  <div class="row"><span class="k">Body JID</span><span class="v">{_esc(snap.get("jid") or "—")}</span></div>
  <div class="row"><span class="k">Tailnet</span><span class="v">{_esc(snap.get("tailnet_dns") or "—")}</span></div>
  <div class="row"><span class="k">Glass URL</span><span class="v">{_esc(snap.get("glass_url") or "—")}</span></div>
  <div class="row"><span class="k">Phone /admin armed</span>
    {_badge(bool(snap.get("totp_armed")), "yes", "no — /webcode, /kill and phone /remote-control are refused until armed")}
  </div>
  <div class="row"><span class="k">Admin session</span>
    {_badge(bool(snap.get("session_unlocked")), "unlocked — can Start", "locked")}
  </div>
  <div class="row"><span class="k">Can start</span>
    {_badge(bool(snap.get("launch_ready")), "yes", "no — unlock first")}
  </div>
</div>
{_launch_note(snap)}
{_xmpp_note(snap)}

<h2>Daemon</h2>
<div class="go">
  <button type="button" data-seed="/admin unlock">1. Unlock admin session</button>
  <button type="button" class="primary" data-act="start">2. Start daemon (background)</button>
  <button type="button" data-act="restart">Restart daemon</button>
  <button type="button" data-act="stop">Stop daemon</button>
  <button type="button" data-act="refresh">Refresh status</button>
  <button type="button" data-act="qr">Show pairing QR</button>
</div>
{qr_block}

<h2>QR codes</h2>
<p class="note">Pairing this phone and adding a seat as a contact both live in the QR gallery,
which stays open until you close it.</p>
<div class="go"><button type="button" data-act="qr">QR codes…</button></div>

{(('<p class="note warn"><strong>Webface needs glass sitting open.</strong> '
   'Sitting is closed — webcode URLs will show <em>connection refused</em> until you click '
   '<strong>Open glass sitting</strong> below (chat <code>/remote-control</code> works too).</p>')
  if not snap.get("sitting_glass") else "")}

<h2>Glass sitting (desk) — required for webcode</h2>
<form id="glass">
  <label>Bind phone (--for)
    <select name="device">{"".join(device_opts)}</select>
  </label>
  <div class="go">
    <button type="button" class="primary" data-glass="open">Open glass sitting</button>
    <button type="button" data-glass="drop">Drop sitting</button>
    <button type="button" data-seed="/remote-control status">Status (seed)</button>
  </div>
</form>
<ol class="steps">
  <li>Start daemon (background) — keeps throne@ online for Conversations.</li>
  <li>Open glass sitting — binds tailnet listener on this Face port.</li>
  <li>Phone: <code>/admin &lt;code&gt;</code>, then <code>/webcode</code> (TOTP must be armed) → open link in browser.</li>
</ol>

<h2>Shortcuts</h2>
<div class="go">
  <button type="button" data-seed="xlii daemon totp">Seed: provision TOTP</button>
  <button type="button" data-seed="xlii pair">Seed: pair (terminal)</button>
  <button type="button" data-seed="/webcode">Seed: /webcode</button>
</div>
<p class="note">Daemon log: {_esc(snap.get("log_path") or "")}</p>

<script>
function act(verb, extra) {{
  parent.postMessage({{ type: "xlii-daemon-action", verb: verb, extra: extra || {{}} }}, "*");
}}
function seed(line) {{
  parent.postMessage({{ type: "xlii-prefill", text: line }}, "*");
}}
function openPane(id) {{
  parent.postMessage({{ type: "xlii-open-pane", pane: id }}, "*");
}}
document.querySelectorAll("[data-pane]").forEach((btn) => {{
  btn.addEventListener("click", () => openPane(btn.getAttribute("data-pane")));
}});
document.querySelectorAll("[data-act]").forEach((btn) => {{
  btn.addEventListener("click", () => act(btn.getAttribute("data-act")));
}});
document.querySelectorAll("[data-seed]").forEach((btn) => {{
  btn.addEventListener("click", () => seed(btn.getAttribute("data-seed")));
}});
document.querySelectorAll("[data-glass]").forEach((btn) => {{
  btn.addEventListener("click", () => {{
    const dev = document.querySelector("#glass select[name=device]").value.trim();
    act(btn.getAttribute("data-glass"), {{ device: dev }});
  }});
}});
</script>
</body></html>
"""
