"""Closed HTML form for the ``plugins://`` root on the face — a checkbox per card.

Owner, 2026-10-18: "why cant we just use old fashioned html type checkboxes..
like on a form. instead of this weird select. the pane refreshes everytime you
select something … itd possibly allow us to subscibe to multiple plugins at
once then. and similary unsubscibe the same way."

The form is a sandboxed srcdoc (the lint / plugin-action form pattern): one
checkbox per installed card, pre-checked for this desk's subscriptions; a
filter box that hides rows in the frame; Apply. Ticking sends nothing — Apply
posts ONE ``xlii-plugin-subscriptions`` message with the ids to subscribe and
the ids to unsubscribe, the parent forwards it as the ``plugin_subscribe_apply``
wire verb, and the server runs it through ``plugin.apply_subscriptions`` (the
same gates as a one-card toggle) and answers with one line. Each row keeps the
pane's verbs (Actions… · Edit in maker · View source) and the form keeps
New plugin….

The TUI keeps its row list: it never reads ``Rendered.form``.
"""

from __future__ import annotations

import hashlib
import html as _h
import json
from typing import Any

REV = "subs1"

# One row: (id, effect, trust, description, subscribed, high_risk)
Card = tuple[str, str, str, str, bool, bool]


def form_spec(cards: list[Card], *, caption: str = "", elevated: bool = False) -> dict[str, Any]:
    """The ``Rendered.form`` dict the face paints (``paintPluginForm``).

    ``rev`` changes only when what the form shows changes, so a snapshot that
    re-projects the deck keeps the live frame (and the boxes the owner has
    ticked but not applied); after Apply the new state repaints it once."""
    digest = hashlib.sha1(
        json.dumps([REV, caption, elevated, [list(c) for c in cards]]).encode()
    ).hexdigest()[:12]
    spec: dict[str, Any] = {
        "plugin": "plugins",
        "action": "subscribe",
        "title": "Plugins",
        "rev": f"{REV}-{digest}",
    }
    spec["html"] = render_form_html(cards, caption=caption, elevated=elevated)
    return spec


_CSS = """
:root { color-scheme: dark light; }
* { box-sizing: border-box; }
html, body { margin: 0; height: 100%; }
body {
  font: 13px/1.4 system-ui, sans-serif;
  color: CanvasText;
  background: transparent;
  padding: 10px 12px 16px;
}
h1 { font-size: 15px; font-weight: 600; margin: 0 0 4px; }
.bar { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; padding: 4px 0 6px; }
#filter {
  flex: 1 1 10rem; min-width: 8rem;
  font: 13px/1.3 inherit; color: inherit;
  background: color-mix(in srgb, CanvasText 6%, transparent);
  border: 1px solid color-mix(in srgb, CanvasText 22%, transparent);
  border-radius: 6px; padding: 6px 8px;
}
button {
  font: 12px inherit; color: inherit; cursor: pointer;
  background: color-mix(in srgb, CanvasText 10%, transparent);
  border: 1px solid color-mix(in srgb, CanvasText 28%, transparent);
  border-radius: 6px; padding: 6px 10px;
}
button:hover { background: color-mix(in srgb, CanvasText 16%, transparent); }
button:disabled { opacity: .45; cursor: default; }
#status { font-size: 12px; opacity: .8; min-height: 1.2em; margin: 2px 0 6px; }
.caption { font-size: 12px; opacity: .7; margin: 0 0 4px; }
ul { list-style: none; margin: 0; padding: 0; }
li.card { padding: 6px 0; border-bottom: 1px solid color-mix(in srgb, CanvasText 10%, transparent); }
li.card[hidden] { display: none; }
li.card label { display: flex; gap: 8px; align-items: baseline; cursor: pointer; }
li.card input { margin: 0; flex: 0 0 auto; transform: translateY(2px); }
.id { font: 13px ui-monospace, monospace; font-weight: 600; }
.badge { font-size: 11px; opacity: .65; white-space: nowrap; }
.held { font-size: 11px; opacity: .8; white-space: nowrap; }
.desc { font-size: 12px; opacity: .75; margin: 2px 0 0 22px; }
.verbs { display: flex; flex-wrap: wrap; gap: 4px 10px; margin: 3px 0 0 22px; }
.verbs button { background: none; border: 0; padding: 0; font-size: 11px;
                opacity: .7; text-decoration: underline; }
.verbs button:hover { opacity: 1; background: none; }
li.card.dirty .id::after { content: " *"; opacity: .7; }
.empty { opacity: .7; margin: 8px 0; }
"""

_JS = """
(function () {
  var list = document.getElementById("cards");
  var filter = document.getElementById("filter");
  var apply = document.getElementById("apply");
  var status = document.getElementById("status");
  var boxes = Array.prototype.slice.call(document.querySelectorAll("input[name=card]"));
  function post(msg) { window.parent.postMessage(msg, "*"); }
  function changes() {
    var sub = [], unsub = [];
    boxes.forEach(function (b) {
      if (b.checked === b.defaultChecked) return;
      (b.checked ? sub : unsub).push(b.value);
    });
    return { subscribe: sub, unsubscribe: unsub };
  }
  function sync() {
    var c = changes();
    var n = c.subscribe.length + c.unsubscribe.length;
    apply.disabled = n === 0;
    boxes.forEach(function (b) {
      var li = b.closest("li");
      if (li) li.classList.toggle("dirty", b.checked !== b.defaultChecked);
    });
  }
  function runFilter() {
    var q = (filter.value || "").trim().toLowerCase();
    Array.prototype.forEach.call(document.querySelectorAll("li.card"), function (li) {
      li.hidden = !!q && (li.getAttribute("data-text") || "").indexOf(q) < 0;
    });
  }
  function saveDraft() {
    post({ type: "xlii-plugin-draft", plugin: "plugins", action: "subscribe",
           params: { filter: filter.value || "" } });
  }
  boxes.forEach(function (b) { b.addEventListener("change", sync); });
  filter.addEventListener("input", function () { runFilter(); saveDraft(); });
  filter.addEventListener("keydown", function (e) {
    if (e.key === "Enter") { e.preventDefault(); if (!apply.disabled) apply.click(); }
  });
  apply.addEventListener("click", function () {
    var c = changes();
    if (!c.subscribe.length && !c.unsubscribe.length) return;
    apply.disabled = true;
    status.textContent = "applying…";
    post({ type: "xlii-plugin-subscriptions",
           subscribe: c.subscribe, unsubscribe: c.unsubscribe });
  });
  document.getElementById("new").addEventListener("click", function () {
    post({ type: "xlii-plugin-open", verb: "new", plugin: "" });
  });
  list.addEventListener("click", function (e) {
    var b = e.target.closest && e.target.closest("button[data-verb]");
    if (!b) return;
    e.preventDefault();
    post({ type: "xlii-plugin-open", verb: b.getAttribute("data-verb"),
           plugin: b.getAttribute("data-id") || "" });
  });
  window.addEventListener("message", function (e) {
    if (e.source !== window.parent) return;
    var d = e.data;
    if (!d) return;
    if (d.type === "xlii-plugin-draft-restore" && d.params) {
      var f = typeof d.params.filter === "string" ? d.params.filter : "";
      if (f !== filter.value) { filter.value = f; runFilter(); }
      if (typeof d.params.note === "string" && d.params.note) status.textContent = d.params.note;
      return;
    }
    if (d.type === "xlii-plugins-applied") {
      // The server's answer. Boxes go back to the state this frame was
      // painted with; a changed desk repaints the frame right after.
      boxes.forEach(function (b) { b.checked = b.defaultChecked; });
      status.textContent = d.text || "";
      sync();
    }
  });
  sync();
})();
"""


def _card_html(card: Card, *, elevated: bool) -> str:
    pid, effect, trust, desc, subscribed, high_risk = card
    e_id = _h.escape(pid, quote=True)
    badge = " · ".join(x for x in (effect, trust) if x)
    held = ""
    if high_risk and not subscribed and not elevated:
        held = '<span class="held">high-risk — /admin unlock</span>'
    text = " ".join((pid, effect, trust, desc)).lower()
    return (
        f'<li class="card" data-id="{e_id}" data-text="{_h.escape(text, quote=True)}">'
        f'<label><input type="checkbox" name="card" value="{e_id}"'
        f'{" checked" if subscribed else ""}>'
        f'<span class="id">{_h.escape(pid)}</span>'
        f'<span class="badge">{_h.escape(badge)}</span>{held}</label>'
        + (f'<div class="desc">{_h.escape(desc)}</div>' if desc else "")
        + '<div class="verbs">'
        f'<button type="button" data-verb="open" data-id="{e_id}">Actions…</button>'
        f'<button type="button" data-verb="edit" data-id="{e_id}">Edit in maker</button>'
        f'<button type="button" data-verb="view" data-id="{e_id}">View source</button>'
        "</div></li>"
    )


def render_form_html(cards: list[Card], *, caption: str = "", elevated: bool = False) -> str:
    rows = "".join(_card_html(c, elevated=elevated) for c in cards)
    body = f'<ul id="cards">{rows}</ul>' if cards else (
        '<ul id="cards"></ul><p class="empty">no plugins installed</p>')
    cap = f'<p class="caption">{_h.escape(caption)}</p>' if caption else ""
    return f"""<!doctype html>
<html><head><meta charset="utf-8"><style>{_CSS}</style></head>
<body>
<h1>Plugins</h1>
{cap}
<div class="bar">
  <input id="filter" type="search" placeholder="filter" autocomplete="off" spellcheck="false" aria-label="filter">
  <button id="apply" type="button" disabled>Apply</button>
  <button id="new" type="button">New plugin…</button>
</div>
<div id="status" role="status"></div>
{body}
<script>{_JS}</script>
</body></html>"""
