"""One modern list for the face's panes (owner 2026-10-25: Skills and Tasks
"just are ugly now compared to how plugins looks with its quick checkbox and
style. and preview of what the plugin. .. its not like skills and tasks dont
say their general idea in the first line").

The Plugins form's look, for any pane: a filter box, one row per item — a
checkbox where one means something (a skill riding the session), the name, a
badge, the item's own one-line summary, and the pane's verbs as links on the
row — and the pane-level buttons on top. It is a sandboxed ``srcdoc`` (the
plugin form pattern): a link posts ``xlii-catalog-verb {address, verb}`` and
the parent runs the pane's OWN action on that row (select, then action), so
every behaviour stays the pane's; Apply posts the changed boxes as one
``xlii-catalog-apply``. The TUI keeps its row list: it never reads
``Rendered.form``.
"""

from __future__ import annotations

import hashlib
import html as _h
import json
from dataclasses import dataclass, field
from typing import Any, Optional

REV = "cat1"
VIEWS = ("list", "grid", "thumbs")


@dataclass(frozen=True)
class CatalogRow:
    address: str
    name: str
    badge: str = ""
    desc: str = ""
    verbs: tuple[tuple[str, str], ...] = ()      # (pane action key, label)
    checked: Optional[bool] = None               # None: no checkbox
    thumb: str = ""                              # a data: URI picture (artifacts)
    meta: str = ""                               # a dim right-hand note (size · age)
    jump: str = ""                               # text to find on the tape (history's "jump to")


@dataclass(frozen=True)
class Catalog:
    pane: str
    title: str
    rows: tuple[CatalogRow, ...]
    buttons: tuple[tuple[str, str], ...] = ()    # pane-level (action key, label)
    caption: str = ""
    check: tuple[str, str] = ("", "")            # (action when ticked, action when cleared)
    views: tuple[str, ...] = ()                  # () or a subset of VIEWS
    filter_hint: str = "filter"
    extra: dict = field(default_factory=dict)


def form_spec(cat: Catalog) -> dict[str, Any]:
    """The ``Rendered.form`` dict the face paints. ``rev`` changes only when
    what the form shows changes, so a re-projected deck keeps the live frame."""
    digest = hashlib.sha1(json.dumps([REV, cat.pane, cat.title, cat.caption, list(cat.check), list(cat.views),
                                      [list(map(str, (r.address, r.name, r.badge, r.desc, r.checked, r.meta,
                                                     len(r.thumb), r.verbs, r.jump))) for r in cat.rows],
                                      [list(b) for b in cat.buttons]]).encode()).hexdigest()[:12]
    return {"plugin": "catalog", "action": cat.pane, "pane": cat.pane, "title": cat.title,
            "rev": f"{REV}-{digest}", "html": render_html(cat)}


_CSS = """
:root { color-scheme: dark light; }
* { box-sizing: border-box; }
html, body { margin: 0; height: 100%; }
body { font: 13px/1.4 system-ui, sans-serif; color: CanvasText; background: transparent; padding: 10px 12px 16px; }
.bar { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; padding: 4px 0 6px; }
#filter { flex: 1 1 10rem; min-width: 8rem; font: 13px/1.3 inherit; color: inherit;
  background: color-mix(in srgb, CanvasText 6%, transparent);
  border: 1px solid color-mix(in srgb, CanvasText 22%, transparent); border-radius: 6px; padding: 6px 8px; }
button { font: 12px inherit; color: inherit; cursor: pointer;
  background: color-mix(in srgb, CanvasText 10%, transparent);
  border: 1px solid color-mix(in srgb, CanvasText 28%, transparent); border-radius: 6px; padding: 6px 10px; }
button:hover { background: color-mix(in srgb, CanvasText 16%, transparent); }
button:disabled { opacity: .45; cursor: default; }
button.on { background: color-mix(in srgb, CanvasText 22%, transparent); }
.caption { font-size: 12px; opacity: .7; margin: 0 0 4px; }
ul { list-style: none; margin: 0; padding: 0; }
li.row { padding: 6px 0; border-bottom: 1px solid color-mix(in srgb, CanvasText 10%, transparent); }
li.row[hidden] { display: none; }
li.row .head { display: flex; gap: 8px; align-items: baseline; }
li.row input { margin: 0; flex: 0 0 auto; transform: translateY(2px); }
.name { font: 13px ui-monospace, monospace; font-weight: 600; }
.badge { font-size: 11px; opacity: .65; white-space: nowrap; }
.meta { font-size: 11px; opacity: .55; margin-left: auto; white-space: nowrap; }
.desc { font-size: 12px; opacity: .75; margin: 2px 0 0 0; }
.verbs { display: flex; flex-wrap: wrap; gap: 4px 10px; margin: 3px 0 0 0; }
.verbs button { background: none; border: 0; padding: 0; font-size: 11px; opacity: .7; text-decoration: underline; }
.verbs button:hover { opacity: 1; background: none; }
li.row.dirty .name::after { content: " *"; opacity: .7; }
.has-check .desc, .has-check .verbs { margin-left: 22px; }
img.thumb, div.thumb { display: none; }
div.thumb.none { align-items: center; justify-content: center; font-size: 11px; opacity: .6;
  background: color-mix(in srgb, CanvasText 8%, transparent); border-radius: 6px; }
/* views: a grid of tiles, or thumbnails beside each row */
ul.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(140px, 1fr)); gap: 10px; }
ul.grid li.row { border: 1px solid color-mix(in srgb, CanvasText 12%, transparent); border-radius: 8px; padding: 6px; }
ul.grid img.thumb { display: block; width: 100%; aspect-ratio: 1; object-fit: cover; border-radius: 6px; margin-bottom: 4px; }
ul.grid div.thumb.none { display: flex; width: 100%; aspect-ratio: 1; margin-bottom: 4px; }
ul.grid .name { word-break: break-all; }
ul.grid .desc, ul.grid .meta { display: none; }
ul.thumbs li.row { display: grid; grid-template-columns: 64px 1fr; gap: 0 10px; }
ul.thumbs img.thumb { display: block; width: 64px; height: 64px; object-fit: cover; border-radius: 6px; grid-row: span 3; }
ul.thumbs div.thumb.none { display: flex; width: 64px; height: 64px; grid-row: span 3; }
ul.thumbs .head, ul.thumbs .desc, ul.thumbs .verbs { grid-column: 2; }
ul.thumbs .name { word-break: break-all; }
.empty { opacity: .7; margin: 8px 0; }
"""

_JS = """
(function () {
  var list = document.getElementById("rows");
  var filter = document.getElementById("filter");
  var apply = document.getElementById("apply");
  var boxes = Array.prototype.slice.call(document.querySelectorAll("input[name=row]"));
  var pane = document.body.getAttribute("data-pane");
  var view = list.className.split(" ")[0] || "list";
  function post(msg) { msg.pane = pane; window.parent.postMessage(msg, "*"); }
  function draft() {
    post({ type: "xlii-plugin-draft", plugin: "catalog", action: pane,
           params: { filter: filter.value || "", view: view } });
  }
  function sync() {
    var n = 0;
    boxes.forEach(function (b) {
      var d = b.checked !== b.defaultChecked; if (d) n++;
      var li = b.closest("li"); if (li) li.classList.toggle("dirty", d);
    });
    if (apply) apply.disabled = n === 0;
  }
  function runFilter() {
    var q = (filter.value || "").trim().toLowerCase();
    Array.prototype.forEach.call(document.querySelectorAll("li.row"), function (li) {
      li.hidden = !!q && (li.getAttribute("data-text") || "").indexOf(q) < 0;
    });
  }
  boxes.forEach(function (b) { b.addEventListener("change", sync); });
  filter.addEventListener("input", function () { runFilter(); draft(); });
  if (apply) apply.addEventListener("click", function () {
    var on = [], off = [];
    boxes.forEach(function (b) { if (b.checked !== b.defaultChecked) (b.checked ? on : off).push(b.value); });
    if (!on.length && !off.length) return;
    apply.disabled = true;
    post({ type: "xlii-catalog-apply", on: on, off: off,
           on_verb: document.body.getAttribute("data-on") || "",
           off_verb: document.body.getAttribute("data-off") || "" });
  });
  Array.prototype.forEach.call(document.querySelectorAll("button[data-view]"), function (b) {
    b.addEventListener("click", function () {
      view = b.getAttribute("data-view");
      list.className = view + (list.classList.contains("has-check") ? " has-check" : "");
      Array.prototype.forEach.call(document.querySelectorAll("button[data-view]"), function (o) {
        o.classList.toggle("on", o === b);
      });
      draft();
    });
  });
  document.addEventListener("click", function (e) {
    var j = e.target.closest("button[data-jump]");
    if (j) { post({ type: "xlii-tape-jump", text: j.getAttribute("data-jump") || "" }); return; }
    var t = e.target.closest("button[data-verb]");
    if (!t) return;
    post({ type: "xlii-catalog-verb", verb: t.getAttribute("data-verb"),
           address: t.getAttribute("data-address") || "" });
  });
  window.addEventListener("message", function (e) {
    var d = e.data || {};
    if (d.type !== "xlii-plugin-draft-restore" || !d.params) return;
    if (typeof d.params.filter === "string") { filter.value = d.params.filter; runFilter(); }
    if (typeof d.params.view === "string") {
      var b = document.querySelector("button[data-view='" + d.params.view + "']"); if (b) b.click();
    }
  });
})();
"""


def _esc(s: Any) -> str:
    return _h.escape(str(s or ""), quote=True)


def render_html(cat: Catalog) -> str:
    check = bool(cat.check[0] or cat.check[1]) and any(r.checked is not None for r in cat.rows)
    parts = [f'<!doctype html><html><head><meta charset="utf-8"><style>{_CSS}</style></head>'
             f'<body data-pane="{_esc(cat.pane)}" data-on="{_esc(cat.check[0])}" data-off="{_esc(cat.check[1])}">'
             '<div class="bar">'
             f'<input id="filter" type="search" placeholder="{_esc(cat.filter_hint)}" autocomplete="off">']
    if check:
        parts.append('<button id="apply" type="button" disabled>Apply</button>')
    for key, label in cat.buttons:
        parts.append(f'<button type="button" data-verb="{_esc(key)}" data-address="">{_esc(label)}</button>')
    for v in cat.views:
        if v in VIEWS:
            on = " on" if v == cat.views[0] else ""
            parts.append(f'<button type="button" class="view{on}" data-view="{v}">{v}</button>')
    parts.append("</div>")
    if cat.caption:
        parts.append(f'<p class="caption">{_esc(cat.caption)}</p>')
    view = cat.views[0] if cat.views and cat.views[0] in VIEWS else "list"
    parts.append(f'<ul id="rows" class="{view}{" has-check" if check else ""}">')
    for r in cat.rows:
        text = " ".join([r.name, r.badge, r.desc]).lower()
        parts.append(f'<li class="row" data-text="{_esc(text)}">')
        if r.thumb.startswith("data:image/"):
            parts.append(f'<img class="thumb" alt="" src="{_esc(r.thumb)}">')
        elif cat.views:
            # a row with no picture keeps its tile in the thumbnail views
            parts.append(f'<div class="thumb none">{_esc(r.badge or "file")}</div>')
        parts.append('<div class="head">')
        if check and r.checked is not None:
            parts.append(f'<input type="checkbox" name="row" value="{_esc(r.address)}"'
                         f'{" checked" if r.checked else ""}>')
        parts.append(f'<span class="name">{_esc(r.name)}</span>')
        if r.badge:
            parts.append(f'<span class="badge">{_esc(r.badge)}</span>')
        if r.meta:
            parts.append(f'<span class="meta">{_esc(r.meta)}</span>')
        parts.append("</div>")
        if r.desc:
            parts.append(f'<div class="desc">{_esc(r.desc)}</div>')
        if r.verbs or r.jump:
            parts.append('<div class="verbs">' + "".join(
                f'<button type="button" data-verb="{_esc(k)}" data-address="{_esc(r.address)}">{_esc(lbl)}</button>'
                for k, lbl in r.verbs)
                + (f'<button type="button" data-jump="{_esc(r.jump)}">Jump to</button>' if r.jump else "")
                + "</div>")
        parts.append("</li>")
    parts.append("</ul>")
    if not cat.rows:
        parts.append('<p class="empty">nothing here yet</p>')
    parts.append(f"<script>{_JS}</script></body></html>")
    return "".join(parts)
