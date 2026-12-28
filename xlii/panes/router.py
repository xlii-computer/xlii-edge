"""``RouterPane`` — the coding router's quick pane (proposals/coding-router.md R3).

The catalog form's look over config.json's ``coding_router`` section: the
switch for each conductor seat, the mode, the lanes in the order they are
tried — each signed in, found, cooling until hh:mm, signed out or missing, with
up, down and remove (and clear for a cooling lane) — a lane dropdown for each
kind of step (the prefer rows), and the limits. Every control posts
``xlii-catalog-set {address, value}``; the deck hands it to
:meth:`RouterPane.apply_value`, which writes through
:func:`xlii.coding_router.apply_change` — the writer ``/seat edit <seat>
--router…`` uses, so both doors write the same file. The owner's hand on the
pane is the only thing here that changes the routing. The TUI keeps the
card's rows.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Optional

from xlii.addressing import Address, Node
from xlii.catalog_form import _CSS as _CATALOG_CSS
from xlii.catalog_form import _esc
from xlii.panes import PREFILL, Action, Outcome, Rendered, RenderedRow, Selection

REV = "router1"
PREFIX = "router://"

MODE_WORDS = {
    "availability": "the first usable lane in your order; the next one only when a lane runs out",
    "auto": "the lane with the best record on that kind of step, then your order",
    "fine-tune": "your prefer rows first; auto for a kind with no row",
}

_CSS = _CATALOG_CSS + """
h2 { font-size: 11px; font-weight: 600; opacity: .65; text-transform: uppercase; letter-spacing: .06em; margin: 14px 0 4px; }
select, input[type=number], input[type=text] { font: 12px/1.3 inherit; color: inherit;
  background: color-mix(in srgb, CanvasText 6%, transparent);
  border: 1px solid color-mix(in srgb, CanvasText 22%, transparent); border-radius: 6px; padding: 4px 6px; }
input[type=number] { width: 7rem; }
li.row.off .name { opacity: .55; }
li.row .head select { margin-left: auto; max-width: 60%; }
label.lim { display: flex; gap: 8px; align-items: center; font-size: 12px; margin: 6px 0; }
"""

_JS = """
(function () {
  var pane = document.body.getAttribute("data-pane");
  function set(address, value) {
    window.parent.postMessage({ type: "xlii-catalog-set", pane: pane, address: address, value: String(value) }, "*");
  }
  document.addEventListener("click", function (e) {
    var b = e.target.closest("button[data-set], button[data-kind-from]");
    if (!b) return;
    var address = b.getAttribute("data-set") || "";
    var value = b.getAttribute("data-value") || "";
    var from = b.getAttribute("data-from");
    if (from) {
      var src = document.getElementById(from);
      if (!src || !src.value) return;
      value = src.value;
    }
    var kindFrom = b.getAttribute("data-kind-from");
    if (kindFrom) {
      var k = document.getElementById(kindFrom);
      var kind = ((k && k.value) || "").trim().toLowerCase().replace(/\\s+/g, "-");
      if (!kind) return;
      address = "router://prefer/" + kind;
    }
    if (!address) return;
    b.disabled = true;
    set(address, value);
  });
  document.addEventListener("change", function (e) {
    var t = e.target;
    if (!t || !t.getAttribute || t.tagName === "BUTTON") return;
    var address = t.getAttribute("data-set");
    if (!address) return;
    if (t.type === "checkbox") set(address, t.checked ? "on" : "off");
    else set(address, t.value);
  });
})();
"""


def _cfg() -> Any:
    from xlii.coding_router import live_cfg

    return live_cfg()


def _gig_names(cfg: Any) -> list[str]:
    try:
        from xlii.chat_backend import gig_providers

        return sorted(gig_providers(cfg))
    except Exception:  # noqa: BLE001 — a broken gigwork block offers no api lane here
        return []


def snapshot(cfg: Any) -> dict[str, Any]:
    """What the pane shows, as data (the form's ``rev`` is its digest)."""
    from xlii.coding_router import (
        API_PREFIX,
        conductor_seats,
        harness_found,
        harness_lane_names,
        lane_label,
        lanes_status,
        load_config,
    )

    rc = load_config(cfg)
    seats = conductor_seats()
    seats += [s for s in rc.seats if s not in seats]
    lanes = []
    for st in (lanes_status(cfg, rc) if rc.all_lanes() else []):
        lanes.append({"lane": st.lane, "label": lane_label(st), "state": st.state,
                      "detail": st.detail if st.state not in ("ready", "cooling") else "",
                      "cooling": st.cooling, "in_order": st.lane in rc.lanes})
    addable = []
    for name in harness_lane_names():
        if name not in rc.lanes:
            addable.append({"lane": name, "label": name if harness_found(name) else f"{name} (not found here)"})
    for gig in _gig_names(cfg):
        lane = API_PREFIX + gig
        if lane not in rc.lanes:
            addable.append({"lane": lane, "label": f"{lane} (API)"})
    choices = rc.all_lanes()
    kinds = [{"kind": k, "row": list(rc.prefer.get(k, []))} for k in rc.kinds()]
    return {"seats": [{"name": s, "on": s in rc.seats} for s in seats], "mode": rc.mode, "lanes": lanes,
            "addable": addable, "choices": choices, "kinds": kinds,
            "cap": rc.api_usd_per_day, "ask": rc.ask_before_api}


def _button(address: str, value: str, label: str, *, on: bool = False, title: str = "") -> str:
    t = f' title="{_esc(title)}"' if title else ""
    cls = ' class="on"' if on else ""
    return (f'<button type="button"{cls} data-set="{_esc(address)}" '
            f'data-value="{_esc(value)}"{t}>{_esc(label)}</button>')


def render_html(snap: dict[str, Any]) -> str:
    parts = [f'<!doctype html><html><head><meta charset="utf-8"><style>{_CSS}</style></head>'
             '<body data-pane="router">']
    on_for = [s["name"] for s in snap["seats"] if s["on"]]
    parts.append('<p class="caption">' + (f"On for {_esc(', '.join(on_for))}. " if on_for else "Off. ")
                 + "A conductor seat's steps go to the lanes you hold; when one runs out, the step moves "
                 "to the next. Changes here are saved at once.</p>")
    parts.append("<h2>Switch</h2><ul>")
    if not snap["seats"]:
        parts.append('<li class="row"><div class="desc">No conductor seat on the roster — the router is a '
                     "mode of a conductor seat (sarah).</div></li>")
    for s in snap["seats"]:
        parts.append(f'<li class="row"><div class="head"><span class="name">{_esc(s["name"])}</span>'
                     f'<span class="badge">{"on" if s["on"] else "off"}</span><span class="meta">'
                     + _button(f"{PREFIX}seat/{s['name']}", "off" if s["on"] else "on",
                               "turn off" if s["on"] else "turn on")
                     + "</span></div></li>")
    parts.append("</ul><h2>Mode</h2><div class=\"bar\">")
    for mode in MODE_WORDS:
        parts.append(_button(f"{PREFIX}mode", mode, mode, on=mode == snap["mode"], title=MODE_WORDS[mode]))
    parts.append(f'</div><p class="caption">{_esc(snap["mode"])}: {_esc(MODE_WORDS.get(snap["mode"], ""))}</p>')
    parts.append("<h2>Lanes, in the order they are tried</h2><ul>")
    order = [ln for ln in snap["lanes"] if ln["in_order"]]
    for ln in snap["lanes"]:
        off = ln["state"] in ("missing", "signed out")
        parts.append(f'<li class="row{" off" if off else ""}"><div class="head">'
                     f'<span class="name">{_esc(ln["lane"])}</span><span class="badge">{_esc(ln["label"])}</span>'
                     + ("" if ln["in_order"] else '<span class="meta">only in a prefer row</span>')
                     + "</div>")
        if ln["detail"]:
            parts.append(f'<div class="desc">{_esc(ln["detail"])}</div>')
        verbs = []
        addr = f"{PREFIX}lane/{ln['lane']}"
        if ln["in_order"]:
            i = order.index(ln)
            if i > 0:
                verbs.append(_button(addr, "up", "up"))
            if i < len(order) - 1:
                verbs.append(_button(addr, "down", "down"))
            verbs.append(_button(addr, "remove", "remove"))
        else:
            verbs.append(_button(addr, "add", "add to the order"))
        if ln["cooling"]:
            verbs.append(_button(addr, "clear", "try it now", title="take it off the cool-down table"))
        parts.append('<div class="verbs">' + "".join(verbs) + "</div></li>")
    if not snap["lanes"]:
        parts.append('<li class="row"><div class="desc">No lanes yet.</div></li>')
    parts.append("</ul>")
    if snap["addable"]:
        parts.append('<div class="bar"><select id="addlane">'
                     + "".join(f'<option value="{_esc(a["lane"])}">{_esc(a["label"])}</option>' for a in snap["addable"])
                     + f'</select><button type="button" data-set="{PREFIX}lanes/add" data-from="addlane">add lane'
                     "</button></div>")
    parts.append('<h2>Steps</h2><p class="caption">A row sends that kind of step to its lane first; read in '
                 "fine-tune mode. No row: the mode decides.</p><ul>")
    choices = snap["choices"]
    for k in snap["kinds"]:
        row = k["row"]
        opts = ['<option value=""' + ("" if row else " selected") + ">no row</option>"]
        if len(row) > 1:
            joined = ",".join(row)
            opts.append(f'<option value="{_esc(joined)}" selected>{_esc(", ".join(row))}</option>')
        for lane in choices:
            sel = " selected" if row == [lane] else ""
            opts.append(f'<option value="{_esc(lane)}"{sel}>{_esc(lane)}</option>')
        parts.append(f'<li class="row"><div class="head"><span class="name">{_esc(k["kind"])}</span>'
                     f'<select data-set="{PREFIX}prefer/{_esc(k["kind"])}">' + "".join(opts) + "</select></div></li>")
    parts.append("</ul>")
    if choices:
        parts.append('<div class="bar"><input id="newkind" type="text" placeholder="another kind (frontend)" '
                     'autocomplete="off" spellcheck="false"><select id="newkindlane">'
                     + "".join(f'<option value="{_esc(lane)}">{_esc(lane)}</option>' for lane in choices)
                     + '</select><button type="button" data-kind-from="newkind" data-from="newkindlane">add row'
                     "</button></div>")
    cap = snap["cap"]
    parts.append("<h2>Limits</h2>"
                 '<label class="lim">API dollars a day <input type="number" min="0" step="0.01" '
                 f'data-set="{PREFIX}cap" placeholder="no cap" value="{"" if cap is None else f"{cap:.2f}"}">'
                 "</label>"
                 f'<label class="lim"><input type="checkbox" data-set="{PREFIX}ask"'
                 + (" checked" if snap["ask"] else "") + "> ask me before an API lane runs</label>")
    parts.append(f"<script>{_JS}</script></body></html>")
    return "".join(parts)


def form_spec(snap: dict[str, Any]) -> dict[str, Any]:
    """The ``Rendered.form`` the face paints; ``rev`` moves when what it shows does."""
    digest = hashlib.sha1(json.dumps([REV, snap], sort_keys=True, default=str).encode()).hexdigest()[:12]
    return {"plugin": "catalog", "action": "router", "pane": "router", "title": "Coding router",
            "rev": f"{REV}-{digest}", "html": render_html(snap)}


def _move(order: list[str], lane: str, step: int) -> list[str]:
    out = list(order)
    i = out.index(lane)
    j = i + step
    if 0 <= j < len(out):
        out[i], out[j] = out[j], out[i]
    return out


def router_value_change(rc: Any, address: str, value: str) -> Optional[dict[str, Any]]:
    """One pane control as a change for :func:`xlii.coding_router.apply_change`;
    ``{}`` when it changes nothing, None for an address that is not the pane's.
    ``router://lane/<lane>`` with ``clear`` is the cool-down table's, handled
    by the caller."""
    from xlii.coding_router import RouterConfigError

    key = str(address or "")
    if not key.startswith(PREFIX):
        return None
    head, _, arg = key[len(PREFIX):].strip("/").partition("/")
    value = str(value or "").strip()
    if head == "mode":
        return {"mode": value}
    if head == "seat" and arg:
        if value not in ("on", "off"):
            raise RouterConfigError(f"the switch is on or off; got {value!r}")
        return {"seat": arg, "on": value == "on"}
    if head == "lanes" and arg == "add":
        return {"lanes": list(rc.lanes) + [value]} if value else {}
    if head == "lane" and arg:
        order = list(rc.lanes)
        if value in ("up", "down") and arg in order:
            moved = _move(order, arg, -1 if value == "up" else 1)
            return {"lanes": moved} if moved != order else {}
        if value == "remove" and arg in order:
            return {"lanes": [ln for ln in order if ln != arg]}
        if value == "add" and arg not in order:
            return {"lanes": order + [arg]}
        return {}
    if head == "prefer" and arg:
        return {"prefer": {arg: value}}
    if head == "cap":
        raw = value.lstrip("$")
        return {"limits": {"api_usd_per_day": None if raw.lower() in ("", "off", "none") else raw}}
    if head == "ask":
        if value not in ("on", "off"):
            raise RouterConfigError(f"ask before API is on or off; got {value!r}")
        return {"limits": {"ask_before_api": value == "on"}}
    return None


class RouterPane:
    def __init__(self, address: "str | Address | None" = None) -> None:
        self._address: Address = Address(scheme="router")
        self._note: Optional[dict] = None
        if address is not None:
            self.mount(address)

    @property
    def address(self) -> Address:
        return self._address

    def mount(self, address: "str | Address", *, select: Optional[str] = None) -> None:
        del select
        self._address = address if isinstance(address, Address) else Address.parse(str(address))

    def render(self) -> Rendered:
        from xlii.coding_router import status_lines

        cfg = _cfg()
        rows = tuple(RenderedRow(text=line, address="", kind="caption") for line in status_lines(cfg))
        return Rendered(title="router://", rows=rows, empty=False, form=form_spec(snapshot(cfg)))

    def selection(self) -> Selection:
        return Selection(node=Node(address=PREFIX, name="router", kind="container", extra={"type": "router"}))

    def actions(self) -> list[Action]:
        """Edit… seeds the ``/seat edit <conductor> --router-`` line (the TUI's door)."""
        from xlii.coding_router import conductor_seats, load_config

        rc = load_config(_cfg())
        seat = (rc.seats or conductor_seats() or [""])[0]
        if not seat:
            return []
        return [Action("edit", "Edit…", Outcome(PREFILL, PREFIX, text=f"/seat edit {seat} --router-"))]

    def handle(self, key: str) -> bool:
        del key
        return False

    def select_index(self, i: int) -> bool:
        del i
        return False

    def apply_value(self, address: str, value: str) -> bool:
        """One control's value, written through ``apply_change`` (the cool-down
        table's clear through ``clear_cooling``). The outcome waits for
        :meth:`pop_wire` as one note on the tape."""
        from xlii.coding_router import RouterConfigError, apply_change, check_lane, clear_cooling, load_config

        cfg = _cfg()
        if cfg is None:
            self._note = {"type": "meta_message", "level": "error", "text": "coding router: no config to write"}
            return False
        try:
            if str(address or "").startswith(f"{PREFIX}lane/") and str(value or "").strip() == "clear":
                lane = check_lane(str(address)[len(f"{PREFIX}lane/"):])
                gone = clear_cooling(lane)
                text = f"cleared the cool-down of {', '.join(gone)}" if gone else f"{lane} was not cooling"
                self._note = {"type": "meta_message", "level": "info", "text": f"coding router: {text}"}
                return True
            change = router_value_change(load_config(cfg), address, value)
            if change is None:
                return False
            if not change:
                return True
            _rc, notes = apply_change(cfg, change)
        except RouterConfigError as e:
            self._note = {"type": "meta_message", "level": "error", "text": f"coding router: {e}"}
            return False
        self._note = {"type": "meta_message", "level": "info", "text": "coding router: " + "; ".join(notes)}
        return True

    def pop_wire(self) -> Optional[dict]:
        note, self._note = self._note, None
        return note
