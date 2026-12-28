"""``RadioPane`` — dj's station on the face (proposals/radio.md R2).

What is on, what is coming, who is listening and where to tune in, with the
card's own verbs: **Next**, **Now** and **Stop** run the ``radio`` card's
actions; **Start** prefills ``/plugin call radio.start`` for a setlist or a
folder (nothing plays until the owner sends it). The face's one player is
the transport bar's (2026-10-25): listen and mute are there, so the card
holds no second stream. The card's words move with the track (the form's
``live`` part, outside its ``rev``). The TUI keeps the rows.
"""

from __future__ import annotations

import hashlib
import html as _h
import json
from typing import Any, Optional

from xlii.addressing import Address, Node
from xlii.panes import PREFILL, Action, Outcome, Rendered, RenderedRow, Selection

REV = "radio1"
START_LINE = "/plugin call radio.start list="


def _esc(s: Any) -> str:
    return _h.escape(str(s or ""), quote=True)


_CSS = """
:root { color-scheme: dark light; }
* { box-sizing: border-box; }
body { margin: 0; font: 13px/1.4 system-ui, sans-serif; color: CanvasText; background: transparent; padding: 10px 12px 16px; }
.title { font-size: 15px; font-weight: 600; margin: 0 0 2px; overflow-wrap: anywhere; }
.meta, .note { font-size: 12px; opacity: .7; margin: 0 0 8px; overflow-wrap: anywhere; }
audio { width: 100%; margin: 4px 0 8px; }
.bar { display: flex; flex-wrap: wrap; gap: 6px; margin: 0 0 8px; }
button { font: 12px inherit; color: inherit; cursor: pointer;
  background: color-mix(in srgb, CanvasText 10%, transparent);
  border: 1px solid color-mix(in srgb, CanvasText 28%, transparent); border-radius: 6px; padding: 6px 10px; }
button:hover { background: color-mix(in srgb, CanvasText 16%, transparent); }
h2 { font-size: 11px; font-weight: 600; opacity: .65; text-transform: uppercase; letter-spacing: .06em; margin: 10px 0 4px; }
ol { margin: 0; padding-left: 1.3em; }
li { padding: 2px 0; overflow-wrap: anywhere; }
"""

_JS = """
(function () {
  var pane = document.body.getAttribute("data-pane");
  function post(msg) { msg.pane = pane; window.parent.postMessage(msg, "*"); }
  document.addEventListener("click", function (e) {
    var t = e.target.closest("button[data-verb]");
    if (t) post({ type: "xlii-catalog-verb", verb: t.getAttribute("data-verb"), address: "" });
  });
  function paint(d) {
    var title = document.getElementById("title"), meta = document.getElementById("meta");
    var up = document.getElementById("upnext");
    if (title) title.textContent = d.title || "(between tracks)";
    if (meta) meta.textContent = d.meta || "";
    if (up) {
      up.textContent = "";
      (d.upnext || []).forEach(function (s) { var li = document.createElement("li"); li.textContent = s; up.appendChild(li); });
    }
  }
  window.addEventListener("message", function (e) {
    var d = e.data || {};
    if (d.type === "xlii-form-live" && d.live) paint(d.live);
  });
})();
"""


def _live(snap: dict) -> dict[str, Any]:
    who = snap.get("listeners") or []
    meta = f"{len(who)} listening: {', '.join(who)}" if who else "nobody listening yet"
    return {"title": str(snap.get("title") or ""), "meta": meta,
            "upnext": [str(t) for t in snap.get("upnext") or []]}


def form_spec(st: Optional[dict], snap: dict) -> dict[str, Any]:
    """The face's card. ``rev`` moves only when the station goes on, off or
    moves port — a new track arrives as ``live``, so the player keeps playing."""
    from xlii import radio

    on = st is not None
    port = int(st.get("port") or 0) if on else 0
    page = radio.page_url(st) if on else ""
    digest = hashlib.sha1(json.dumps([REV, on, port, page, st.get("started") if on else 0]).encode()).hexdigest()[:12]
    live = _live(snap) if on else {"title": "", "meta": "", "upnext": []}
    parts = [f'<!doctype html><html><head><meta charset="utf-8"><style>{_CSS}</style></head>'
             '<body data-pane="radio">']
    if on:
        parts.append(f'<p class="title" id="title">{_esc(live["title"] or "(between tracks)")}</p>'
                     f'<p class="meta" id="meta">{_esc(live["meta"])}</p>'
                     '<p class="note">Listen, mute, next and stop are on the bar at the bottom of the face.</p>'
                     '<div class="bar"><button type="button" data-verb="next">Next</button>'
                     '<button type="button" data-verb="now">Now</button>'
                     '<button type="button" data-verb="stop">Stop</button></div>'
                     '<h2>Up next</h2><ol id="upnext">'
                     + "".join(f"<li>{_esc(t)}</li>" for t in live["upnext"]) + "</ol>"
                     f'<p class="note">On a phone or another device in your tailnet: {_esc(page)}</p>')
    else:
        parts.append('<p class="title">Off the air</p>'
                     '<p class="meta">The station plays a setlist or a folder to this box and your tailnet, '
                     'only when asked.</p>'
                     '<div class="bar"><button type="button" data-verb="start">Start…</button></div>')
    parts.append(f"<script>{_JS}</script></body></html>")
    return {"plugin": "catalog", "action": "radio", "pane": "radio", "title": "Radio",
            "rev": f"{REV}-{digest}", "html": "".join(parts), "live": live}


class RadioPane:
    def __init__(self, address: "str | Address | None" = None) -> None:
        self._address: Address = Address(scheme="radio")
        self._state: Optional[dict] = None
        self._snap: dict = {}
        if address is not None:
            self.mount(address)

    @property
    def address(self) -> Address:
        return self._address

    def mount(self, address: "str | Address", *, select: Optional[str] = None) -> None:
        del select
        self._address = address if isinstance(address, Address) else Address.parse(str(address))
        self._reload()

    def _reload(self) -> None:
        from xlii import radio

        self._state = radio.read_state()
        self._snap = (radio.station_status(int(self._state.get("port") or 0)) or {}) if self._state else {}

    def render(self) -> Rendered:
        from xlii.addressing.builtins.radio import station_lines

        self._reload()
        rows = tuple(RenderedRow(text=line, address="", kind="caption") for line in station_lines())
        on = self._state is not None
        return Rendered(title="radio://" + (" — on the air" if on else " — off"), rows=rows, empty=False,
                        form=form_spec(self._state, self._snap))

    def selection(self) -> Selection:
        return Selection(node=Node(address="radio://", name="radio", kind="container", extra={"type": "radio"}))

    def actions(self) -> list[Action]:
        """On the air: Next first (Enter skips), then Now and Stop. Off: Start."""
        if self._state is None:
            return [Action("start", "Start…", Outcome(PREFILL, "radio://", text=START_LINE))]
        return [Action(verb, label, Outcome(PREFILL, "radio://", text=f"__plugin_call__:radio:{verb}"))
                for verb, label in (("next", "Next"), ("now", "Now"), ("stop", "Stop"))]

    def handle(self, key: str) -> bool:
        del key
        return False

    def select_index(self, i: int) -> bool:
        del i
        return False
