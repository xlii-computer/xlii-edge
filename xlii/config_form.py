"""The face's config page as sections (proposals/face-panels-modern.md F2).

Owner 2026-11-01: "the config panel. really dull to read. looks like a long
run on sentence mono tonish page no matter the theme."

Same rows and same verbs as ``FaceConfigPane``; only the painting changes.
Each row reads as its **label**, its **value** (a ``<select>`` where the pane
offers choices, else a button that runs the pane's own action), and one plain
line on what it does — written only where it is certain, absent otherwise.
A ``<select>`` posts ``xlii-catalog-set`` → the deck's ``set`` op →
``FaceConfigPane.apply_value``; a button posts ``xlii-catalog-verb`` → select
the row, then the pane's ``apply`` or ``seed`` action, exactly as a click on
the row does today. The TUI keeps its rows: it never reads ``Rendered.form``.
"""

from __future__ import annotations

import hashlib
import html as _h
import json
from dataclasses import dataclass
from typing import Any, Optional

REV = "config1"

# Caption id → section title. Rows belong to the caption above them; the look
# rows are lifted out of "desk" into their own section.
SECTION_TITLES = {
    "hdr:acct": "Account", "hdr:models": "Brains", "hdr:posture": "Brains", "hdr:agents": "Brains", "hdr:tiers": "Brains",
    "hdr:spend": "Spend", "hdr:unpriced": "Spend", "hdr:session": "Session", "hdr:desk": "Desk",
    "hdr:report": "Report", "hdr:identity": "Identity",
}
SECTION_ORDER = ("Account", "Brains", "Spend", "Session", "Desk", "Look", "Report", "Identity", "More")
LOOK_ROWS = frozenset({"hubside", "hubstrip", "agentstrip", "hubclose", "width", "hubopen", "menubar"})
LOOK_PREFIXES = ("backdrop",)

# One plain line per setting, only where it is certain.
DESCRIPTIONS = {
    "acct": "Your xAI account's credits and keys. Loads when you open it.",
    "orch": "The model that drives a turn and calls tools.",
    "chatm": "The model a plain chat turn runs on.",
    "workerm": "The model dispatched workers run on.",
    "profile": "A saved set of the models above.",
    "searchm": "The model behind web and X search.",
    "posture_one": "The failsafe provider every brain turn uses when you flip to one-brain (1).",
    "posture_one_strict": "Strict refuses work that cannot move; lenient lets it carry on elsewhere.",
    "posture_paranoid": "The strict provider every brain turn uses when you flip to paranoid (p).",
    "spendwin": "The window the spend lines below add up.",
    "tier": "How much brain a chat turn gets; auto picks per turn.",
    "yolo": "safe asks before a network command; yolo waives that one confirmation.",
    "fabric": "How often this box pulls turns and media from your other machines.",
    "routing": ("Beside each of Mojo's turns, a judge picks the seat whose cards and tasks fit; "
                "when it disagrees with Mojo you get a hint to ask that seat. It never hands off. "
                "local is code and free; a vendor costs a fraction of a cent a turn."),
    "iters": "Most tool calls one turn may make before it stops.",
    "chatiters": "Most tool calls one chat turn may make.",
    "workiters": "Most tool calls one worker may make.",
    "editor": "The program that opens files.",
    "imged": "The program that opens images for editing.",
    "browser": "The browser that opens links.",
    "termpref": "The terminal program xlii opens.",
    "termcwd": "Where a new terminal starts.",
    "exitforget": "Wipe Mojo's conversation when you quit.",
    "exitclear": "Clear the tape when you quit.",
    "adminidle": "Lock the admin session after this long idle.",
    "hubside": "Which side the hub and panels sit on.",
    "hubstrip": "Show the hub's icon strip.",
    "agentstrip": "Show the agents' icon strip.",
    "hubclose": "Close the hub after you pick from it.",
    "width": "How wide panels open.",
    "hubopen": "Where the home hub opens.",
    "menubar": "Show the terminal UI's top menu.",
    "mojo": "What your chief of staff is called.",
    "project": "The project this session is in.",
    "term": "Open a terminal here.",
}


@dataclass(frozen=True)
class ConfigRow:
    rid: str
    label: str
    value: str = ""
    kind: str = "leaf"                       # leaf · caption
    verb: str = ""
    choices: tuple[tuple[str, str], ...] = ()
    current: str = ""


def split_label(text: str) -> tuple[str, str]:
    """``"chat tier · off"`` → ``("chat tier", "off")``; a line without a
    value keeps it all as the label."""
    t = (text or "").strip()
    if " · " in t:
        k, v = t.split(" · ", 1)
        return k.strip(), v.strip()
    return t, ""


def sections(rows: list[ConfigRow]) -> list[tuple[str, list[ConfigRow]]]:
    """Group the pane's rows under section titles, in SECTION_ORDER. Every
    non-caption row lands in exactly one section, in its original order."""
    groups: dict[str, list[ConfigRow]] = {}
    current = "More"
    for r in rows:
        if r.kind == "caption" and r.rid.startswith("hdr:"):
            current = SECTION_TITLES.get(r.rid, r.label.strip("─ ").strip().capitalize() or "More")
            continue
        title = current
        if r.rid in LOOK_ROWS or any(r.rid.startswith(p) for p in LOOK_PREFIXES):
            title = "Look"
        groups.setdefault(title, []).append(r)
    order = [t for t in SECTION_ORDER if t in groups] + [t for t in groups if t not in SECTION_ORDER]
    return [(t, groups[t]) for t in order]


def form_spec(rows: list[ConfigRow], title: str = "Config") -> dict[str, Any]:
    digest = hashlib.sha1(json.dumps([REV, [[r.rid, r.label, r.value, r.kind, r.verb, list(map(list, r.choices)),
                                             r.current] for r in rows]]).encode()).hexdigest()[:12]
    return {"plugin": "config", "action": "sections", "pane": "faceconfig", "title": title,
            "rev": f"{REV}-{digest}", "html": render_html(rows)}


_CSS = """
:root { color-scheme: dark light; }
* { box-sizing: border-box; }
html, body { margin: 0; }
body { font: 13px/1.45 system-ui, sans-serif; color: CanvasText; background: transparent; padding: 10px 12px 18px; }
#filter { width: 100%; font: 13px/1.3 inherit; color: inherit; margin: 0 0 6px;
  background: color-mix(in srgb, CanvasText 6%, transparent);
  border: 1px solid color-mix(in srgb, CanvasText 22%, transparent); border-radius: 8px; padding: 7px 10px; }
section { margin: 14px 0 0; padding: 4px 12px 8px; border-radius: 12px;
  background: color-mix(in srgb, CanvasText 4%, transparent);
  border: 1px solid color-mix(in srgb, CanvasText 12%, transparent); }
section[hidden] { display: none; }
h2 { font-size: 11px; font-weight: 650; letter-spacing: .06em; text-transform: uppercase; opacity: .6; margin: 8px 0 4px; }
.row { display: grid; grid-template-columns: minmax(9rem, 34%) 1fr; gap: 2px 14px; align-items: center;
  padding: 8px 0; border-top: 1px solid color-mix(in srgb, CanvasText 8%, transparent); }
.row:first-of-type { border-top: 0; }
.row[hidden] { display: none; }
.label { font-weight: 550; }
.desc { grid-column: 1 / -1; font-size: 11.5px; opacity: .62; }
.val { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; justify-content: flex-end; text-align: right; }
.val .text { font: 12px ui-monospace, monospace; opacity: .9; word-break: break-word; }
.note { font-size: 12px; opacity: .65; padding: 6px 0; }
select, button { font: 12px inherit; color: inherit; cursor: pointer;
  background: color-mix(in srgb, CanvasText 9%, transparent);
  border: 1px solid color-mix(in srgb, CanvasText 24%, transparent); border-radius: 7px; padding: 4px 9px; }
button:hover, select:hover { background: color-mix(in srgb, CanvasText 16%, transparent); }
.pill { font: 12px ui-monospace, monospace; padding: 3px 10px; border-radius: 999px;
  background: color-mix(in srgb, #58a6ff 18%, transparent); border-color: color-mix(in srgb, #58a6ff 40%, transparent); }
"""

_JS = """
(function () {
  function post(msg) { msg.pane = "faceconfig"; window.parent.postMessage(msg, "*"); }
  document.addEventListener("change", function (e) {
    var s = e.target.closest("select[data-set]");
    if (s) post({ type: "xlii-catalog-set", address: s.getAttribute("data-set"), value: s.value });
  });
  document.addEventListener("click", function (e) {
    var b = e.target.closest("button[data-verb]");
    if (b) post({ type: "xlii-catalog-verb", verb: b.getAttribute("data-verb"), address: b.getAttribute("data-address") });
  });
  var filter = document.getElementById("filter");
  filter.addEventListener("input", function () {
    var q = (filter.value || "").trim().toLowerCase();
    Array.prototype.forEach.call(document.querySelectorAll("section"), function (sec) {
      var shown = 0;
      Array.prototype.forEach.call(sec.querySelectorAll(".row"), function (r) {
        var hit = !q || (r.getAttribute("data-text") || "").indexOf(q) >= 0; r.hidden = !hit; if (hit) shown++;
      });
      sec.hidden = !!q && shown === 0;
    });
  });
})();
"""


def _esc(s: Any) -> str:
    return _h.escape("" if s is None else str(s), quote=True)


def _control(r: ConfigRow) -> str:
    addr = f"faceconfig://{r.rid}"
    if r.choices and r.verb.startswith("cycle:"):
        opts = "".join(f'<option value="{_esc(v)}"{" selected" if v == r.current else ""}>{_esc(lbl)}</option>'
                       for v, lbl in r.choices)
        return f'<select data-set="{_esc(addr)}" aria-label="{_esc(r.label)}">{opts}</select>'
    if r.verb.startswith("cycle:"):
        return f'<button type="button" class="pill" data-verb="apply" data-address="{_esc(addr)}">{_esc(r.value or "change")}</button>'
    if r.verb in ("load", "term", "termcwdpath"):
        label = {"load": "Load", "term": "Open", "termcwdpath": "Set folder"}[r.verb]
        return (f'<span class="text">{_esc(r.value)}</span>' if r.value else "") + \
            f'<button type="button" data-verb="apply" data-address="{_esc(addr)}">{label}</button>'
    if r.verb.startswith("prefill:"):
        return (f'<span class="text">{_esc(r.value)}</span>' if r.value else "") + \
            f'<button type="button" data-verb="seed" data-address="{_esc(addr)}">Change</button>'
    return f'<span class="text">{_esc(r.value)}</span>'


def render_html(rows: list[ConfigRow]) -> str:
    parts = [f'<!doctype html><html><head><meta charset="utf-8"><style>{_CSS}</style></head><body>',
             '<input id="filter" type="search" placeholder="filter settings" autocomplete="off">']
    for title, items in sections(rows):
        parts.append(f"<section><h2>{_esc(title)}</h2>")
        for r in items:
            if r.kind == "caption":
                parts.append(f'<div class="note">{_esc(" · ".join(x for x in (r.label, r.value) if x))}</div>')
                continue
            desc = DESCRIPTIONS.get(r.rid, "")
            text = " ".join([title, r.label, r.value, desc]).lower()
            parts.append(f'<div class="row" data-text="{_esc(text)}"><span class="label">{_esc(r.label)}</span>'
                         f'<span class="val">{_control(r)}</span>'
                         + (f'<span class="desc">{_esc(desc)}</span>' if desc else "") + "</div>")
        parts.append("</section>")
    parts.append(f"<script>{_JS}</script></body></html>")
    return "".join(parts)


def rows_from_pane(pane: Any) -> Optional[list[ConfigRow]]:
    """``FaceConfigPane``'s rows as ConfigRows (label and value split)."""
    out: list[ConfigRow] = []
    for rid, text, kind, verb in getattr(pane, "_rows", []):
        label, value = split_label(text)
        choices, current = pane._choices_for(verb)
        out.append(ConfigRow(rid=rid, label=label if kind != "caption" or rid.startswith("hdr:") else text,
                             value=value if kind != "caption" or rid.startswith("hdr:") else "",
                             kind=kind, verb=verb, choices=tuple(tuple(c) for c in (choices or ())),
                             current=str(current or "")))
    return out
