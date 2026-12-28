import { isMakerPane, isHtmlSlotPane, paintMakerForm, paintPluginForm } from "./maker_forms.js?v=hat1";
import { SEAT_ICONS, seatFaceUrl, seatFlipSrc, seatMark } from "./seat_marks.js?v=marks1";
export { SEAT_ICONS, seatFaceUrl, seatFlipSrc, seatMark };
import {
  overlayIsOpen,
  shouldSendFocusSlot,
  shouldApplyPaneFocus,
  serverOccupantDismissesOverlay,
  clickSendIdentity,
  overlayFocusIsStale,
  localPanelSlot,
  panelOpenSlot,
  STALE_OVERLAY_WINDOW,
} from "./pane_identity.js?v=ident2";


/** Live tape (``stream``) or a parked project tape (``stream:<id>``). */
export function isStreamView(view) {
  const v = view == null ? "" : String(view);
  return v === "stream" || v.startsWith("stream:");
}


/** Split ``name · value`` so the knob name and the setting aren't the same color. */
function paintKnobRow(el, text, kind) {
  const raw = text == null ? "" : String(text);
  const sep = " · ";
  const i = raw.indexOf(sep);
  if (kind === "caption" || i < 0) {
    el.textContent = raw;
    return;
  }
  const k = document.createElement("span");
  k.className = "pane-k";
  k.textContent = raw.slice(0, i);
  const d = document.createElement("span");
  d.className = "pane-dot";
  d.textContent = sep;
  const v = document.createElement("span");
  v.className = "pane-v";
  v.textContent = raw.slice(i + sep.length);
  el.append(k, d, v);
}

function hasChoices(r) {
  return Array.isArray(r && r.choices) && r.choices.length > 0;
}

function paintChoiceRow(el, r, onPick) {
  const raw = r && r.text != null ? String(r.text) : "";
  const sep = " · ";
  const i = raw.indexOf(sep);
  const name = i < 0 ? raw : raw.slice(0, i);
  const k = document.createElement("span");
  k.className = "pane-k";
  k.textContent = name;
  const d = document.createElement("span");
  d.className = "pane-dot";
  d.textContent = sep;
  const sel = document.createElement("select");
  sel.className = "pane-choice";
  const cur = String((r && r.value) || "");
  for (const c of r.choices) {
    const opt = document.createElement("option");
    opt.value = String(c.value);
    opt.textContent = String(c.label != null ? c.label : c.value);
    if (opt.value === cur) opt.selected = true;
    sel.appendChild(opt);
  }
  sel.addEventListener("click", (e) => e.stopPropagation());
  sel.addEventListener("mousedown", (e) => e.stopPropagation());
  sel.addEventListener("change", (e) => {
    e.stopPropagation();
    onPick(sel.value);  // every caller passes a picker (the guard was always true)
  });
  el.append(k, d, sel);
}

function paintPaneImage(rowsEl, pane) {
  const b64 = pane && pane.image_b64;
  if (rowsEl) rowsEl.classList.toggle("pane-canvas", !!(pane && pane.id === "canvas"));
  if (!b64 || !rowsEl) return;
  const img = document.createElement("img");
  img.className = "pane-page-img";
  img.alt = pane.image_alt || "page";
  img.src = "data:image/png;base64," + b64;
  rowsEl.appendChild(img);
}

/** Slot chrome owns the hat. A TUI-heritage title caption or inner ✕ is
 *  furniture, not content — drop it here, not in every pane class. */
function isInnerHatRow(r, p) {
  const t = String((r && r.text) || "").trim();
  if (t === "✕" || t === "×") return true;
  if ((r && r.kind) === "caption") {
    const title = String((p && p.title) || "").trim();
    if (title && t === title) return true;
  }
  return false;
}

// The pane deck (typed-workbenches B1): workbench panes on the face.
// One "pane_deck" snapshot re-renders everything (re-projection IS the
// refresh). Discovery is the top **Keep** menu; the tab ribbon is retired.
// Opening a pane shows a **side dock** (right of the chat column) — never a
// strip above the input. Completions alone may float over the prompt.
// Ops go over the wire as "pane_action"; PREFILL outcomes as prefill.

// The hub's icon strip (2026-09-30): line icons, drawn in currentColor.
const _SVG = (d) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;
const STRIP_ICONS = {
  expand: _SVG('<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16"/><path d="M13 10l2 2-2 2"/>'),
  stream: _SVG('<path d="M4 7h16M4 12h16M4 17h10"/>'),
  desk: _SVG('<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/>'),
  now: _SVG('<circle cx="12" cy="12" r="8"/><path d="M12 8v4l3 2"/>'),
  project: _SVG('<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>'),
  saved: _SVG('<path d="M6 4h12v16l-6-4-6 4z"/>'),
  tools: _SVG('<path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L4 17l3 3 5.3-5.3a4 4 0 0 0 5.4-5.4l-2.5 2.5-2.4-.6-.6-2.4z"/>'),
  other: _SVG('<circle cx="12" cy="12" r="1.5"/><circle cx="6" cy="12" r="1.5"/><circle cx="18" cy="12" r="1.5"/>'),
  roster: _SVG('<path d="M8 6h12M8 12h12M8 18h12"/><circle cx="4.5" cy="6" r="1"/><circle cx="4.5" cy="12" r="1"/><circle cx="4.5" cy="18" r="1"/>'),
};
export class PaneDeckView {
  constructor(wire, els) {
    this.hub = [];
    this._hubArmed = false;
    this.stripOn = true;          // config face_hub_strip (chrome_state)
    this.closeOnSelect = false;   // config face_hub_close_on_select
    this.agentStripOn = true;     // config face_agent_strip
    this.agentSeats = [];         // chrome_state.seats — the hired roster
    this.agentPersona = "";       // who the tape is talking as
    this._lastInSection = {};     // section → the address last opened from it
    setTimeout(() => this._armHub(), 0);  // after the DOM the els were queried from settles
    this.wire = wire;
    this.root = els.deck;       // #panedeck
    this.tabs = els.tabs;       // #panetabs (hidden; kept for DOM stability)
    this.panel = els.panel;     // #panepanel
    this.title = els.title;     // #pane-title
    this.rows = els.rows;       // #pane-rows
    this.actions = els.actions; // #pane-actions
    this.state = null;          // last pane_deck event
    this.openPane = null;       // last focused *pane* id (not stream)
    this.slots = { a: "stream", b: "" };
    this.catalog = [{ id: "stream", label: "Home Stream" }];
    this.likely = [];
    this.cwd = "";
    this.focusSlot = "a";
    this.slotPin = { a: false, b: false };
    this.lastAddress = "";
    this._bindSlotChrome();
    this._picksLocked = false;  // rebuild must not emit set_slot
    this._spanSeq = 0;
    this._pendingSpan = null;
    this._skeletonId = "";
    this._skeletonSlot = "";
    this._bindOpenSpans(wire);
    // Client-only panel (e.g. face skins) — not from pane_deck wire.
    this._local = null;         // { id, title, note, rows, actions }
    this._localHandlers = null; // { onRow, onAction }
    this._localSlot = "";       // a|b — local occupies a real slot, never a third column
    this._localToken = 0;       // overlay generation; stale row handlers compare this
    this.dockGen = 0;
    this.slotGen = 0;
    this._clickTrace = [];
    this._lastClickSend = null;
    // Esc closes the panel (the slot-chrome ✕ is the visible affordance).
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && this.openPane) {
        this.close();
        return;
      }
      if (!this.openPane || this._local) return;
      if (e.target && (e.target.tagName === "TEXTAREA" || e.target.tagName === "INPUT")) return;
      const keys = {
        ArrowDown: "down", ArrowUp: "up", Home: "home", End: "end",
        ArrowRight: "right", ArrowLeft: "left",
        PageDown: "pagedown", PageUp: "pageup",
      };
      const key = keys[e.key];
      if (!key) return;
      e.preventDefault();
      this.wire.send({ type: "pane_action", pane: this.openPane, op: "key", key });
    });
    if (this.rows) {
      this.rows.addEventListener("wheel", (e) => {
        e.stopPropagation();
      }, { passive: true });
    }
  }

  _bindOpenSpans(wire) {
    if (!wire || typeof wire.send !== "function" || wire._xliiOpenSpan) return;
    const deck = this;
    const orig = wire.send.bind(wire);
    wire.send = function sendWithOpenSpan(msg) {
      deck._stampOpenSpan(msg);
      return orig(msg);
    };
    wire._xliiOpenSpan = true;
  }

  _stampOpenSpan(msg) {
    if (!msg || typeof msg !== "object") return;
    let id = "";
    let slotHint = "";
    if (msg.type === "open_pane") id = String(msg.pane || msg.id || "").trim();
    else if (msg.type === "set_slot") {
      id = String(msg.view || "").trim();
      if (!id || isStreamView(id)) return;
      slotHint = msg.slot === "a" || msg.slot === "b" ? msg.slot : "";
    } else return;
    if (!id) return;
    const tClick = Date.now();
    this._spanSeq += 1;
    const spanId = `${this._spanSeq}:${id}:${tClick}`;
    msg.span_id = spanId;
    msg.t_click = tClick;
    this._pendingSpan = { span_id: spanId, pane: id, t_click: tClick };
    this._paintSkeletonNow(id, slotHint);
  }

  _noteServerSpan(span) {
    if (!span || typeof span !== "object") return;
    const click = span.t_click || (this._pendingSpan && this._pendingSpan.t_click) || 0;
    const finish = () => {
      const row = {
        pane: span.pane || (this._pendingSpan && this._pendingSpan.pane) || "",
        span_id: span.span_id || "",
        t_click: click,
        t_recv: span.t_recv || 0,
        t_mounted: span.t_mounted || 0,
        t_built: span.t_built || 0,
        t_paint: Date.now(),
        t_skel: (this._pendingSpan && this._pendingSpan.t_skel) || click,
        pane_ms: span.pane_ms || {},
      };
      const bag = (window.__xliiPaneSpans = window.__xliiPaneSpans || []);
      const i = bag.findIndex((r) => r.span_id && r.span_id === row.span_id);
      if (i >= 0) bag[i] = row;
      else bag.push(row);
      this._pendingSpan = null;
    };
    if (typeof requestAnimationFrame === "function") {
      requestAnimationFrame(() => requestAnimationFrame(finish));
    } else finish();
  }

  close() {
    if (this._local) {
      const slot = this._localSlot;
      const prev = (slot && this.slots[slot]) || "";
      this._local = null;
      this._localHandlers = null;
      this._localSlot = "";
      this._pendingOpen = null;
      this.openPane = (prev && !isStreamView(prev)) ? prev : null;
      this._syncRoot();
      this.renderPanel();
      this.renderSecondPane();
      return;
    }
    if (this._skeletonId && !this._slotHoldingPane(this._skeletonId)) {
      this._clearSkeleton();
      this._pendingOpen = null;
      this.openPane = null;
      this._syncRoot();
      this.renderPanel();
      this.renderSecondPane();
      return;
    }
    const hold = this._slotHoldingPane(this.openPane) || (this.slots.b && !isStreamView(this.slots.b) ? "b" : "");
    this._pendingOpen = null;
    if (hold) {
      this.wire.send({ type: "set_slot", slot: hold, view: "" });
      return;
    }
    this.openPane = null;
    this._syncRoot();
    this.renderPanel();
  }

  /**
   * Open a client-only panel in the side dock (no server pane_deck).
   * Used for face skins — pure CSS/localStorage, nothing to round-trip.
   * *panel*: { id, title, note?, rows[], actions? }
   * *handlers*: { onRow(row), onAction(name) }
   */
  openLocal(panel, handlers = {}) {
    if (!panel || !panel.id) return;
    if (!this._local || this._local.id !== panel.id) {
      this._localToken += 1;
    }
    this._local = panel;
    this._localHandlers = handlers || {};
    this.openPane = panel.id;
    this._pendingOpen = null;
    this._placeLocal();
    this._syncRoot();
    this.renderPanel();
    this.renderSecondPane();
  }

  _identityState() {
    return {
      local: this._local,
      localSlot: this._localSlot,
      localToken: this._localToken,
      openPane: this.openPane,
      slots: this.slots,
      focusSlot: this.focusSlot,
      dockGen: this.dockGen,
      slotGen: this.slotGen,
    };
  }

  _traceClick(entry) {
    this._clickTrace.push(entry);
    if (this._clickTrace.length > 24) this._clickTrace.splice(0, this._clickTrace.length - 24);
  }

  noteOverlayClickSend(row) {
    const send = clickSendIdentity(this._identityState(), {
      window: STALE_OVERLAY_WINDOW,
      paneId: (this._local && this._local.id) || "",
      address: (row && row.address) || "",
    });
    this._lastClickSend = send;
    this._traceClick({ at: "click-send", ...send });
  }

  localOverlayToken() {
    return this._localToken;
  }

  _placeLocal() {
    // Client-only picker (skins) is not a server slot, but it is a panel, and
    // every road into a panel is the takeover (panel-hub H6): the rule lives
    // in pane_identity.localPanelSlot — the tape's slot, or the panel holding
    // it, never the empty side beside them.
    this._localSlot = localPanelSlot({ slots: this.slots, slotPin: this.slotPin, focusSlot: this.focusSlot });
  }

  _effectiveSlots() {
    // panel-hub H6: "home" is the hub (sidebar), never a slot occupant. If a
    // stale/hand-rolled state left it in a slot, treat that slot as the tape
    // so the panel host never paints a second hub (2026-09-28).
    const a = (this.slots.a === "home") ? "stream" : (this.slots.a || "");
    const b = (this.slots.b === "home") ? "stream" : (this.slots.b || "");
    let out;
    if (!this._localOpen()) out = { a, b };
    else {
      const id = (this._local && this._local.id) || "skins";
      out = this._localSlot === "a" ? { a: id, b } : { a, b: id };
    }
    const sid = this._skeletonId;
    const slot = this._skeletonSlot;
    if (sid && (slot === "a" || slot === "b") && out[slot] !== sid) {
      out = { a: out.a, b: out.b };
      out[slot] = sid;
    }
    return out;
  }

  _paneLabel(id) {
    const row = (this.catalog || []).find((r) => r.id === id);
    return (row && row.label) || id;
  }

  _pickOpenSlot(id) {
    // the takeover rule, shared with the server (pane_identity.panelOpenSlot)
    return panelOpenSlot({ slots: this.slots, slotPin: this.slotPin, focusSlot: this.focusSlot }, id);
  }

  _skelBars(rowsEl) {
    if (!rowsEl) return;
    rowsEl.classList.remove("slot-html", "pane-canvas");
    rowsEl.textContent = "";
    const wrap = document.createElement("div");
    wrap.className = "pane-skel";
    wrap.setAttribute("aria-hidden", "true");
    for (let n = 0; n < 4; n += 1) wrap.appendChild(document.createElement("i"));
    rowsEl.appendChild(wrap);
  }

  _clearSkeleton() {
    this._skeletonId = "";
    this._skeletonSlot = "";
  }

  _paintSkeletonNow(id, slotHint) {
    const slot = (slotHint === "a" || slotHint === "b") ? slotHint : this._pickOpenSlot(id);
    this._skeletonId = id;
    this._skeletonSlot = slot;
    this.openPane = id;
    this._pendingOpen = id;
    if (this._pendingSpan) this._pendingSpan.t_skel = Date.now();
    this._syncRoot();
    this._paintPicks();
    if (slot === "a") this.renderSecondPane();
    else this.renderPanel();
  }

  _paintLocalInto(host) {
    const p = this._local;
    if (!host || !p) return;
    host.hidden = false;
    this._stripInnerHat(host);
    const rowsEl = host.querySelector(".pane-rows") || host.querySelector("#pane-rows");
    const actsEl = host.querySelector(".pane-actions") || host.querySelector("#pane-actions");
    if (!rowsEl || !actsEl) return;
    rowsEl.classList.remove("slot-html");
    rowsEl.textContent = "";
    (p.rows || []).forEach((r) => {
      if (isInnerHatRow(r, p)) return;
      const el = document.createElement("div");
      el.className = "pane-row" + (r.selected ? " selected" : "")
        + (r.accent ? " accent" : "") + (r.tone ? ` tone-${r.tone}` : "");
      paintKnobRow(el, r.text, r.kind);
      el.dataset.kind = r.kind;
      el.title = r.address || "";
      el.addEventListener("click", (e) => {
        if (e.detail > 1) return;
        this.noteOverlayClickSend(r);
        if (this._localHandlers && typeof this._localHandlers.onRow === "function") {
          this._localHandlers.onRow(r);
        }
      });
      rowsEl.appendChild(el);
    });
    actsEl.textContent = "";
    for (const a of (p.actions || [])) {
      const b = document.createElement("button");
      b.className = "pane-action";
      b.textContent = a.label;
      b.addEventListener("click", () => {
        if (this._localHandlers && typeof this._localHandlers.onAction === "function") {
          this._localHandlers.onAction(a.name);
        }
      });
      actsEl.appendChild(b);
    }
  }

  isLocalOpen(id) {
    return !!(this._local && this._local.id === (id || this._local.id));
  }

  // Menu-bar seams (menubar.js): the Keep menu lists paneIds() with a ✓ on
  // openPane; a row togglePane()s it.
  paneIds() {
    return this.state && this.state.panes ? this.state.panes.map((p) => p.id) : [];
  }

  togglePane(id) {
    if (!id) return;
    // Client-only skin picker (not a server pane).
    if (id === "about") {
      if (typeof window.__xliiOpenAbout === "function") window.__xliiOpenAbout();
      return;
    }
    if (id === "skins") {
      if (this.isLocalOpen("skins")) {
        this.close();
        return;
      }
      if (typeof window.__xliiOpenSkinPicker === "function") {
        window.__xliiOpenSkinPicker(this, {
          onApplied: (name) => {
            if (window.__xliiBar && typeof window.__xliiBar._localMeta === "function") {
              window.__xliiBar._localMeta(`theme → ${name}`, "info");
            }
          },
        });
      }
      return;
    }
    // Leaving a local panel for a server pane — drop local first.
    if (this._local) {
      this._local = null;
      this._localHandlers = null;
    }
    // Always ask the server to open (mount + pane_focus). Local-only toggle
    // was a no-op when the pack had not mounted the slot yet.
    if (this._slotHoldingPane(id)) {
      this.wire.send({ type: "set_slot", slot: this._slotHoldingPane(id), view: "" });
      return;
    }
    this._pendingOpen = id;
    this.wire.send({ type: "open_pane", pane: id });
    // Skeleton already occupies the slot on the click (_stampOpenSpan).
  }

  /** Server pane_focus after open_pane — open this id once the deck has it.
   *  Empty *id* closes the side dock (``/panel off``). A client-only overlay
   *  is not a server occupant: empty/unrelated pane_focus is occupancy echo
   *  (stale-overlay-vs-empty-slot-focus), not a request to drop the overlay. */
  focusPane(id) {
    if (this._local && !shouldApplyPaneFocus(this._identityState())) {
      const resolve = {
        paneId: id == null ? "" : String(id),
        slots: { a: this.slots.a || "", b: this.slots.b || "" },
      };
      const send = this._lastClickSend || clickSendIdentity(this._identityState(), {
        window: STALE_OVERLAY_WINDOW,
      });
      if (overlayFocusIsStale(send, resolve)) {
        this._traceClick({
          at: "action-resolve",
          window: STALE_OVERLAY_WINDOW,
          send,
          resolve,
          keepLocal: true,
        });
      }
      if (!this.openPane) this.openPane = this._local.id;
      return;
    }
    if (id == null || id === "") {
      this.openPane = null;
      this._pendingOpen = null;
      this._syncRoot();
      this.renderPanel();
      this.renderSecondPane();
      return;
    }
    this._pendingOpen = id;
    if (this.paneIds().includes(id)) {
      this.openPane = id;
      this._pendingOpen = null;
    }
    this._syncRoot();
    this.renderPanel();
    this.renderSecondPane();
  }

  update(ev) {
    if (ev && ev.diff) {
      const prev = (this.state && this.state.panes) || [];
      const byId = new Map(prev.map((p) => [p.id, p]));
      for (const p of (ev.panes || [])) byId.set(p.id, p);
      const workbench = ev.workbench || (this.state && this.state.workbench) || "";
      const posture = ev.posture || (this.state && this.state.posture) || "desk";
      this.state = Object.assign({}, this.state || {}, {
        workbench, posture, panes: [...byId.values()],
      });
      const ids = new Set((ev.panes || []).map((p) => p.id));
      if (this._skeletonId && ids.has(this._skeletonId)) this._clearSkeleton();
      if (this._pendingOpen && this.paneIds().includes(this._pendingOpen)) {
        this.openPane = this._pendingOpen;
        this._pendingOpen = null;
      }
      this._renderChanged(ids);
      if (ev.dock_gen != null) this.dockGen = ev.dock_gen;
      if (ev.open_span) this._noteServerSpan(ev.open_span);
      return;
    }
    this.state = ev;
    if (ev && ev.dock_gen != null) this.dockGen = ev.dock_gen;
    // Server deck updates must not stomp a local-only panel (skins).
    if (this._local) {
      this._syncRoot();
      this.renderPanel();
      this.renderSecondPane();
      if (ev && ev.open_span) this._noteServerSpan(ev.open_span);
      return;
    }
    if (this.openPane && !(ev.panes || []).some((p) => p.id === this.openPane)) {
      // Only clear if we are not waiting to open the same id after remount.
      if (this._pendingOpen !== this.openPane) this.openPane = null;
    }
    // Complete a pending switch/open after the server remounted the deck.
    if (this._pendingOpen && this.paneIds().includes(this._pendingOpen)) {
      this.openPane = this._pendingOpen;
      this._pendingOpen = null;
    }
    if (this._skeletonId && this.paneIds().includes(this._skeletonId)) this._clearSkeleton();
    this._syncRoot();
    this.renderPanel();
    this.renderSecondPane();
    if (ev && ev.open_span) this._noteServerSpan(ev.open_span);
  }

  _renderChanged(ids) {
    const { a, b } = this._effectiveSlots();
    if (ids.has(a) && a && !isStreamView(a)) this.renderSecondPane();
    if (ids.has(b) && b && !isStreamView(b)) this.renderPanel();
  }

  _hasPanes() {
    return !!(this.state && this.state.panes && this.state.panes.length);
  }

  _slotHoldingPane(id) {
    if (!id) return "";
    if (this.slots.a === id) return "a";
    if (this.slots.b === id) return "b";
    return "";
  }

  _bindSlotChrome() {
    document.querySelectorAll(".slot-pick").forEach((sel) => {
      sel.addEventListener("change", () => {
        if (this._picksLocked) return;
        const slot = sel.closest(".slot") && sel.closest(".slot").dataset.slot;
        if (!slot) return;
        const view = String(sel.value || "");
        const cur = this.slots[slot] || "";
        if (view === cur) return;
        // About / Theme are overlays, not slot occupants.
        if (view === "about") {
          sel.value = cur;
          if (typeof window.__xliiOpenAbout === "function") window.__xliiOpenAbout();
          return;
        }
        if (view === "skins") {
          sel.value = cur;
          this.togglePane("skins");
          return;
        }
        if (this._localOpen()) this.close();
        this.wire.send({ type: "set_slot", slot, view });
      });
    });
    document.querySelectorAll(".slot-pin").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        const slot = btn.closest(".slot") && btn.closest(".slot").dataset.slot;
        if (slot) this.wire.send({ type: "toggle_slot_pin", slot });
      });
    });
    document.querySelectorAll(".slot-swap").forEach((btn) => {
      btn.addEventListener("click", () => {
        this.wire.send({ type: "swap_slots" });
      });
    });
    document.querySelectorAll(".slot-close").forEach((btn) => {
      btn.addEventListener("click", () => {
        const slot = btn.closest(".slot") && btn.closest(".slot").dataset.slot;
        if (this._localOpen() && slot === "b" && !this.slots.b) {
          this.close();
          return;
        }
        if (slot) this.wire.send({ type: "set_slot", slot, view: "" });
      });
    });
    document.querySelectorAll(".slot").forEach((el) => {
      el.addEventListener("mousedown", (e) => {
        if (e.target && e.target.closest && e.target.closest(".slot-pick, .slot-close, .slot-swap, .slot-pin")) {
          return;
        }
        const slot = el.dataset.slot;
        if (slot && slot !== this.focusSlot) {
          this.focusSlot = slot;
          if (shouldSendFocusSlot(this._identityState(), slot)) {
            this.wire.send({ type: "focus_slot", slot });
          }
          const v = this.slots[slot];
          if (v && !isStreamView(v)) this.openPane = v;
        }
      });
    });
  }

  // ---------------------------------------------------------- hub (H2)
  // The hub is the one door to browse. Desk: a sidebar (F2 toggles it).
  // Phone: an edge drawer (swipe in from the left edge; scrim / ✕ / Escape
  // closes). Same rows as home:// — HOME_CATALOG, sent on every slot_state.
  // Neither the key nor the swipe can be turned off (§1).

  _isPhone() {
    return document.documentElement.dataset.view === "phone";
  }

  _hubEl() {
    return document.getElementById("hub");
  }

  hubIsOpen() {
    const hub = this._hubEl();
    if (!hub) return false;
    return this._isPhone() ? hub.classList.contains("open") : !hub.hidden;
  }

  openHub() {
    const hub = this._hubEl();
    if (!hub) return;
    if (!this.hub || !this.hub.length) this.renderHub();
    if (this._isPhone()) {
      hub.hidden = false;
      hub.classList.add("open");
      const scrim = document.getElementById("hub-scrim");
      if (scrim) scrim.hidden = false;
    } else {
      hub.hidden = false;
      try { localStorage.setItem("xlii.face.hub", "1"); } catch (_e) { /* private mode */ }
      this._sendHubPref({ open: true });
    }
    this._syncStrip();
    this._reflowSplit();
  }

  /** Hired seats on the edge opposite the hub. Off removes the rail.
   *  The phone hides it (the drawer is the hub's door, not a second one). */
  setAgentStrip({ on, seats, persona, looks, house } = {}) {
    if (on != null) this.agentStripOn = !!on;
    if (seats != null) this.agentSeats = Array.isArray(seats) ? seats : [];
    if (persona != null) this.agentPersona = String(persona);
    if (house != null) this.agentHouse = String(house);
    if (looks != null) this.agentLooks = (looks && typeof looks === "object") ? looks : {};
    this._syncAgentStrip();
  }

  _syncAgentStrip() {
    const strip = document.getElementById("agent-strip");
    if (!strip) return;
    const show = !this._isPhone() && this.agentStripOn;
    const was = !strip.hidden;
    strip.hidden = !show;
    if (show) this.renderAgentStrip();
    if (was !== show) this._reflowSplit();
  }

  /** Mojo first, set apart by a rule: the house, not a seat (owner,
   *  2026-10-18) — his own face (a look, else the house avatar), lit while
   *  the talk is his; a click is the bare `/chat` back to him. Then expand
   *  opens the roster. A stock seat wears its line mark; any other hire
   *  wears its initial. Either one sends `/chat <name>`. A lend island
   *  (`__` in the name) is skipped. No seats: Mojo and the expand button. */
  renderAgentStrip() {
    const strip = document.getElementById("agent-strip");
    if (!strip) return;
    strip.textContent = "";
    const send = (msg) => {
      const w = this.wire || window.__xliiWire;
      if (w && typeof w.send === "function") w.send(msg);
    };
    const persona = String(this.agentPersona || "");
    const house = String(this.agentHouse || "");
    if (house) {
      const m = document.createElement("button");
      m.type = "button";
      m.className = "strip-btn strip-house";
      m.title = `${house} · /chat`;
      m.setAttribute("aria-label", house);
      m.setAttribute("aria-pressed", house === persona ? "true" : "false");
      const img = document.createElement("img");
      img.className = "strip-face";
      img.alt = "";
      img.src = seatFaceUrl(house, this.agentLooks) || "img/avatar.png";
      m.appendChild(img);
      m.addEventListener("click", () => (typeof window.__xliiBackToHouse === "function"
        ? window.__xliiBackToHouse()
        : send({ type: "switch_seat", house: true })));
      strip.appendChild(m);
      const rule = document.createElement("div");
      rule.className = "strip-rule";
      strip.appendChild(rule);
    }
    const expand = document.createElement("button");
    expand.type = "button";
    expand.className = "strip-btn strip-expand";
    expand.title = "roster";
    expand.setAttribute("aria-label", "roster");
    expand.innerHTML = STRIP_ICONS.roster || STRIP_ICONS.other;
    expand.addEventListener("click", () => send({ type: "open_pane", pane: "roster" }));
    strip.appendChild(expand);
    const seats = (Array.isArray(this.agentSeats) ? this.agentSeats : []).filter(
      (s) => s && s.name && !String(s.name).includes("__"));
    if (!seats.length) return;
    const gap = document.createElement("div");
    gap.className = "strip-gap";
    strip.appendChild(gap);
    for (const s of seats) {
      const name = String(s.name);
      const hint = String(s.hint || "").trim();
      const b = document.createElement("button");
      b.type = "button";
      b.className = "strip-btn";
      b.title = hint ? `${name} · ${hint}` : name;
      b.setAttribute("aria-label", name);
      b.setAttribute("aria-pressed", name === persona ? "true" : "false");
      const drawn = seatMark(name, this.agentLooks);
      if (drawn.kind === "photo") {
        const img = document.createElement("img");
        img.className = "strip-face";
        img.alt = "";
        img.src = drawn.src;
        b.appendChild(img);
      } else if (drawn.kind === "stroke") b.innerHTML = drawn.svg;
      else {
        b.classList.add("agent-letter");
        b.textContent = drawn.letter;
      }
      // A click switches seats without a line on the tape — the owner typed
      // nothing (2026-10-10); the server runs the same /chat.
      b.addEventListener("click", () => (typeof window.__xliiSwitchSeat === "function"
        ? window.__xliiSwitchSeat(name)
        : send({ type: "switch_seat", seat: name })));
      strip.appendChild(b);
    }
  }

  /** chrome_state's hub options: the strip on/off and close-on-select. */
  setHubOptions({ strip, closeOnSelect } = {}) {
    if (strip != null) this.stripOn = !!strip;
    if (closeOnSelect != null) this.closeOnSelect = !!closeOnSelect;
    this._syncStrip();
  }

  /** The strip stands in for the closed hub on the desk: an expand button,
   *  the tape, and one icon per hub section. With the strip turned off only
   *  the expand button stays, so the hub is always one click away — F2 is
   *  not the only door (owner, 2026-09-30). Never on the phone (the drawer). */
  _syncStrip() {
    const strip = document.getElementById("hub-strip");
    const hub = this._hubEl();
    if (!strip || !hub) return;
    const show = !this._isPhone() && hub.hidden;
    const was = !strip.hidden;
    strip.hidden = !show;
    strip.dataset.mode = this.stripOn ? "full" : "tab";
    if (show) this.renderStrip();
    if (was !== show) this._reflowSplit();
  }

  /** The panel a section icon opens: the one last opened from that section
   *  this sitting, else the section's first panel (the tape is its own
   *  icon, so it is skipped). */
  _sectionTarget(sec, inSec) {
    const panels = inSec.filter((r) => r.pane !== "stream");
    const last = this._lastInSection[sec];
    return panels.find((r) => r.address === last) || panels[0] || null;
  }

  _noteHubPick(row) {
    if (row && row.section && row.pane !== "stream") this._lastInSection[row.section] = row.address;
  }

  /** A section icon is a quick link (owner, 2026-09-30): it opens that
   *  section's panel over the tape AND, unless "hub close on select" is on,
   *  the hub at that section so its other panels are one click away. */
  _openSection(sec, target) {
    if (target) {
      this._noteHubPick(target);
      const wire = this.wire || window.__xliiWire;
      if (wire && typeof wire.send === "function") wire.send({ type: "hub_open", address: target.address });
    }
    if (this.closeOnSelect && target) return;
    this.openHub();
    const head = [...document.querySelectorAll("#hub-rows .hub-section")].find((h) => h.textContent === sec);
    if (head && typeof head.scrollIntoView === "function") head.scrollIntoView({ block: "start" });
  }

  renderStrip() {
    const strip = document.getElementById("hub-strip");
    if (!strip) return;
    strip.textContent = "";
    const button = (icon, title, onClick, pressed) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "strip-btn";
      b.title = title;
      b.setAttribute("aria-label", title);
      if (pressed != null) b.setAttribute("aria-pressed", pressed ? "true" : "false");
      b.innerHTML = STRIP_ICONS[icon] || STRIP_ICONS.other;
      b.addEventListener("click", onClick);
      strip.appendChild(b);
      return b;
    };
    button("expand", "open the hub  ·  F2", () => this.openHub()).classList.add("strip-expand");
    if (!this.stripOn) return;
    const rows = Array.isArray(this.hub) ? this.hub : [];
    const wire = () => this.wire || window.__xliiWire;
    const tape = rows.find((r) => r && r.pane === "stream");
    if (tape) {
      button("stream", tape.label || "Home Stream", () => {
        const w = wire();
        if (w && typeof w.send === "function") w.send({ type: "hub_open", address: tape.address });
      }, !!tape.open);
    }
    const gap = document.createElement("div");
    gap.className = "strip-gap";
    strip.appendChild(gap);
    const sections = [];
    for (const r of rows) {
      if (r && r.section && !sections.includes(r.section)) sections.push(r.section);
    }
    for (const sec of sections) {
      const inSec = rows.filter((r) => r.section === sec);
      const target = this._sectionTarget(sec, inSec);
      const open = inSec.some((r) => r.open && r.pane !== "stream");
      const title = target ? `${sec}  ·  ${target.label}` : sec;
      button(STRIP_ICONS[sec] ? sec : "other", title, () => this._openSection(sec, target), open);
    }
  }

  /** The desk hub's open state and width live in config too: the desktop
   *  face loads from a fresh origin every launch, so localStorage alone
   *  forgets them on restart (the autosnap lesson). */
  _sendHubPref(pref) {
    this._hubLocalAt = Date.now();
    const wire = this.wire || window.__xliiWire;
    if (wire && typeof wire.send === "function") wire.send({ type: "set_face_hub", ...pref });
  }

  /** chrome_state hands the config copy back. Apply only on a CHANGE, never
   *  on the phone (its drawer is per-visit), and not within 2 s of a local
   *  toggle or drag: a chrome_state already in flight carries the old value
   *  and would undo the click. */
  applyHubPrefs(open, width) {
    if (this._isPhone()) return;
    if (this._hubLocalAt && Date.now() - this._hubLocalAt < 2000) return;
    const hub = this._hubEl();
    if (!hub) return;
    if (typeof width === "number" && width > 0 && typeof this._hubApplyWidth === "function") {
      const cur = Math.round(parseFloat(hub.style.width) || 0);
      if (cur !== Math.round(width)) this._hubApplyWidth(width);
    }
    if (typeof open === "boolean" && open === hub.hidden) {
      if (open && (!this.hub || !this.hub.length)) this.renderHub();
      hub.hidden = !open;
      try { localStorage.setItem("xlii.face.hub", open ? "1" : "0"); } catch (_e) { /* private mode */ }
      this._syncStrip();
      this._reflowSplit();
    }
  }

  /** H6: the hub is a column of #workspace on the desk — whenever it takes
   *  or gives back width, the two slots re-split what is left. */
  _reflowSplit() {
    if (typeof window.__xliiReflowSplit === "function") window.__xliiReflowSplit();
  }

  closeHub() {
    const hub = this._hubEl();
    if (!hub) return;
    if (this._isPhone()) {
      hub.classList.remove("open");
      const scrim = document.getElementById("hub-scrim");
      if (scrim) scrim.hidden = true;
    } else {
      hub.hidden = true;
      try { localStorage.setItem("xlii.face.hub", "0"); } catch (_e) { /* private mode */ }
      this._sendHubPref({ open: false });
    }
    this._syncStrip();
    this._reflowSplit();
  }

  toggleHub() {
    if (this.hubIsOpen()) this.closeHub();
    else this.openHub();
  }

  renderHub() {
    const host = document.getElementById("hub-rows");
    if (!host) return;
    host.textContent = "";
    const rows = Array.isArray(this.hub) ? this.hub : [];
    let section = null;
    for (const r of rows) {
      if (!r || !r.address) continue;
      if (r.section && r.section !== section) {
        section = r.section;
        const h = document.createElement("div");
        h.className = "hub-section";
        h.textContent = section;
        host.appendChild(h);
      }
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "hub-row";
      btn.dataset.address = r.address;
      btn.dataset.pane = r.pane || "";
      btn.setAttribute("aria-pressed", r.open ? "true" : "false");
      btn.textContent = r.label || r.address;
      if (r.hint) {
        const hint = document.createElement("span");
        hint.className = "hub-hint";
        hint.textContent = r.hint;
        btn.appendChild(hint);
      }
      // H3: the row IS its command — the tooltip teaches it.
      btn.title = r.command ? `${r.command}  ·  ${r.address}` : r.address;
      btn.addEventListener("click", () => {
        const wire = this.wire || window.__xliiWire;
        if (wire && typeof wire.send === "function") wire.send({ type: "hub_open", address: r.address });
        this._noteHubPick(r);
        // the phone drawer always folds away; the desk hub only when Config
        // says "hub close on select" (it folds to its strip)
        if (this._isPhone() || this.closeOnSelect) this.closeHub();
      });
      host.appendChild(btn);
    }
  }

  _armHub() {
    const hub = this._hubEl();
    if (!hub || this._hubArmed) return;
    this._hubArmed = true;
    const close = hub.querySelector(".hub-close");
    if (close) close.addEventListener("click", () => this.closeHub());
    // H3: the way back when the top menu is hidden — the hub can't be.
    const menu = hub.querySelector(".hub-menu");
    if (menu) menu.addEventListener("click", () => {
      const vis = typeof window.__xliiMenubarVisible === "function" ? window.__xliiMenubarVisible() : true;
      if (typeof window.__xliiSetMenubarVisible === "function") window.__xliiSetMenubarVisible(!vis);
    });
    const scrim = document.getElementById("hub-scrim");
    if (scrim) scrim.addEventListener("click", () => this.closeHub());
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && this._isPhone() && this.hubIsOpen()) this.closeHub();
    });
    // Phone: the edge swipe. A touch that starts within 24px of the left
    // edge and travels 48px right (and not much up/down) opens the drawer.
    let start = null;
    document.addEventListener("touchstart", (e) => {
      if (!this._isPhone() || !e.touches || e.touches.length !== 1) { start = null; return; }
      const t = e.touches[0];
      // H6: the drawer lives on the hub's edge — swipe in from that edge.
      const fromRight = this._hubSide() === "right";
      const atEdge = fromRight ? t.clientX >= window.innerWidth - 24 : t.clientX <= 24;
      start = atEdge ? { x: t.clientX, y: t.clientY, fromRight } : null;
    }, { passive: true });
    document.addEventListener("touchmove", (e) => {
      if (!start || !e.touches || !e.touches.length) return;
      const t = e.touches[0];
      const dx = start.fromRight ? start.x - t.clientX : t.clientX - start.x;
      const dy = Math.abs(t.clientY - start.y);
      if (dx >= 48 && dy < 40) {
        start = null;
        this.openHub();
      }
    }, { passive: true });
    document.addEventListener("touchend", () => { start = null; }, { passive: true });
    // Desk: remember the sidebar across reloads (a per-viewer convenience).
    if (!this._isPhone()) {
      let want;
      try { want = localStorage.getItem("xlii.face.hub") || "0"; } catch (_e) { want = "0"; }
      if (want === "1") hub.hidden = false;
    }
    this._armHubResize(hub);
    this._syncStrip();
  }

  /** panel-hub H6: the sidebar is draggable. A pointer drag on the inner
   *  edge sets its width (px, clamped); remembered per viewer like the
   *  panel split. Whichever edge the hub sits on, the handle is inward. */
  _hubSide() {
    return document.documentElement.getAttribute("data-hub-side") === "right" ? "right" : "left";
  }

  _armHubResize(hub) {
    const handle = document.getElementById("hub-resize");
    if (!handle) return;
    const apply = (px) => {
      const max = Math.max(160, Math.floor(window.innerWidth * 0.4));   // matches #hub max-width: 40vw
      const w = Math.max(160, Math.min(max, Math.round(px)));
      hub.style.width = `${w}px`;
      hub.style.flexBasis = `${w}px`;
      this._reflowSplit();
      return w;
    };
    this._hubApplyWidth = apply;
    try {
      const saved = parseInt(localStorage.getItem("xlii.face.hubw") || "", 10);
      if (saved > 0) apply(saved);
    } catch (_e) { /* private mode */ }
    this._reflowSplit();
    let drag = null;
    handle.addEventListener("pointerdown", (e) => {
      if (this._isPhone()) return;
      drag = { x: e.clientX, w: hub.getBoundingClientRect().width };
      handle.setPointerCapture(e.pointerId);
      document.body.classList.add("hub-dragging");
      e.preventDefault();
    });
    handle.addEventListener("pointermove", (e) => {
      if (!drag) return;
      const dx = e.clientX - drag.x;
      apply(this._hubSide() === "right" ? drag.w - dx : drag.w + dx);
    });
    const end = (e) => {
      if (!drag) return;
      drag = null;
      document.body.classList.remove("hub-dragging");
      try { handle.releasePointerCapture(e.pointerId); } catch (_e) { /* already released */ }
      const w = Math.round(hub.getBoundingClientRect().width);
      try { localStorage.setItem("xlii.face.hubw", String(w)); } catch (_e) { /* private mode */ }
      this._sendHubPref({ width: w });
    };
    handle.addEventListener("pointerup", end);
    handle.addEventListener("pointercancel", end);
  }

  applySlots(ev) {
    if (!ev) return;
    const prevA = this.slots.a;
    const prevB = this.slots.b;
    const nextA = ev.a != null ? String(ev.a || "") : this.slots.a;
    const nextB = ev.b != null ? String(ev.b || "") : this.slots.b;
    const nextFocus = ev.focus ? (ev.focus === "b" ? "b" : "a") : this.focusSlot;
    if (ev.slot_gen != null) this.slotGen = ev.slot_gen;
    if (ev.dock_gen != null) this.dockGen = ev.dock_gen;
    const sameOcc = nextA === this.slots.a && nextB === this.slots.b && nextFocus === this.focusSlot;
    let dropSkel = false;
    if (this._skeletonId) {
      const occ = this._skeletonSlot === "a" ? nextA : nextB;
      if (occ !== this._skeletonId) {
        this._clearSkeleton();
        this._pendingOpen = null;
        dropSkel = true;
      }
    }
    if (ev.a != null) this.slots.a = nextA;
    if (ev.b != null) this.slots.b = nextB;
    if (ev.focus) this.focusSlot = nextFocus;
    if (ev.pin_a != null) this.slotPin.a = !!ev.pin_a;
    if (ev.pin_b != null) this.slotPin.b = !!ev.pin_b;
    this._paintPins();
    if (Array.isArray(ev.catalog) && ev.catalog.length) this.catalog = ev.catalog;
    if (Array.isArray(ev.hub)) {
      this.hub = ev.hub;   // panel-hub H2: the sidebar / drawer rows
      // a panel opened by any road (/panel git, a menu) is its section's last
      for (const r of this.hub) if (r && r.open) this._noteHubPick(r);
      this.renderHub();
      this._syncStrip();   // the strip's icons light for the open panel
    }
    if (Array.isArray(ev.likely)) this.likely = ev.likely;
    if (ev.cwd != null) this.cwd = String(ev.cwd || "");
    if (serverOccupantDismissesOverlay(this._identityState(), { a: nextA, b: nextB })) {
      this._local = null;
      this._localHandlers = null;
      this._localSlot = "";
    }
    if (!this._local) {
      const focused = this.slots[this.focusSlot];
      if (focused && !isStreamView(focused)) this.openPane = focused;
    } else if (!this.openPane) {
      this.openPane = this._local.id;
    }
    if (sameOcc) {
      if (dropSkel) {
        this._syncRoot();
        this.renderPanel();
        this.renderSecondPane();
      }
      this._paintPicks();
      return;
    }
    this._syncRoot();
    if (this.slots.a !== prevA) this.renderSecondPane();
    if (this.slots.b !== prevB) this.renderPanel();
    this._paintPicks();
  }

  _paintPins() {
    document.querySelectorAll(".slot-pin").forEach((btn) => {
      const slot = btn.closest(".slot") && btn.closest(".slot").dataset.slot;
      if (!slot) return;
      const view = this.slots[slot] || "";
      const pinned = !!this.slotPin[slot];
      btn.hidden = !view;
      btn.classList.toggle("active", pinned);
      btn.setAttribute("aria-pressed", pinned ? "true" : "false");
      btn.title = pinned ? "unpin pane" : "pin pane";
    });
  }

  _paintPicks() {
    this._picksLocked = true;
    try {
      this._paintPicksUnlocked();
    } finally {
      this._picksLocked = false;
    }
  }

  _likelyPaneId(it) {
    // Quick-launch ids are not slot views (switch, attach, browser, kg).
    // Only ``pane:<id>`` doors that the catalog actually offers get promoted.
    const action = String((it && it.action) || "");
    if (action.startsWith("pane:")) return action.slice(5);
    const id = String((it && it.id) || "");
    return id;
  }

  _paintPicksUnlocked() {
    const otherOf = { a: this.slots.b, b: this.slots.a };
    const byId = new Map((this.catalog || []).map((r) => [r.id, r.label || r.id]));
    if (!byId.has("stream")) byId.set("stream", "Home Stream");
    // panel-hub H6: NO "Home Hub" slot option — the hub is the sidebar (F2),
    // never a slot view. It was offered here and, picked, opened the sidebar
    // AND painted a home panel in the slot: two copies of the hub (2026-09-28).
    byId.delete("home");
    const eff = this._effectiveSlots();
    document.querySelectorAll(".slot-pick").forEach((sel) => {
      const slot = sel.closest(".slot") && sel.closest(".slot").dataset.slot;
      if (!slot) return;
      const cur = (slot === "a" ? eff.a : eff.b) || "";
      const taken = otherOf[slot] || "";
      // Punch-list item 9: a PANEL's header needs no picker — its title says
      // what it is, and the hub opens a different one. The TAPE keeps a picker
      // for switching between open project tapes, shown only when there is
      // more than one tape to pick.
      if (!isStreamView(cur)) {
        sel.hidden = true;
        return;
      }
      const peekIds = [...byId.keys()].filter((id) => id.startsWith("stream:"));
      const order = ["stream", ...peekIds];
      sel.hidden = order.length <= 1;
      sel.textContent = "";
      for (const id of order) {
        const opt = document.createElement("option");
        opt.value = id;
        opt.textContent = byId.get(id) || id;
        if (id === taken && id !== cur) opt.disabled = true;
        if (id === cur) opt.selected = true;
        sel.appendChild(opt);
      }
      if (cur && !sel.querySelector(`option[value="${cur}"]`)) {
        const opt = document.createElement("option");
        opt.value = cur;
        opt.textContent = byId.get(cur) || cur;
        sel.insertBefore(opt, sel.firstChild);
      }
      if (cur) sel.value = cur;
    });
    document.querySelectorAll(".slot-close").forEach((btn) => {
      const slot = btn.closest(".slot") && btn.closest(".slot").dataset.slot;
      const other = slot === "a" ? this.slots.b : this.slots.a;
      const view = (slot === "a" ? this.slots.a : this.slots.b) || "";
      // A panel over the tape (takeover) closes back to the ↩ return row —
      // its [x] must ALWAYS show. The old rule (hidden unless a SECOND slot
      // exists) left most takeover panels with no close (2026-09-28). A lone
      // TAPE keeps no close (nothing to fold back to). A local overlay (skins)
      // always closes.
      const isPanel = !!view && !isStreamView(view);
      btn.hidden = !(other || isPanel || this._localOpen());
    });
    this._paintPins();
    const two = !!(this.slots.a && this.slots.b);
    document.querySelectorAll(".slot-swap").forEach((btn) => {
      btn.hidden = !two;
    });
    document.querySelectorAll(".slot").forEach((el) => {
      const slot = el.dataset.slot;
      if (!slot) return;
      const view = (slot === "a" ? eff.a : eff.b) || "";
      const kind = el.querySelector(".slot-here-kind");
      const loc = el.querySelector(".slot-here-loc");
      const label = byId.get(view) || view || "";
      if (kind) kind.textContent = label;
      if (loc) {
        let here = "";
        if (view === "stream") {
          here = this.cwd || "";
          const base = here.replace(/\\/g, "/").replace(/\/+$/, "").split("/").pop() || "";
          if (!here || here === label || base === label) here = "";
          // A remote address here is the desk's Files pointer ("Use as project
          // files"), not where the stream is: say so (speak-easy #15).
          else if (/^[a-z][a-z0-9+.-]*:\/\//i.test(here) && !/^file:\/\//i.test(here)) here = `files on ${here}`;
        } else if (view.startsWith("stream:")) here = "look";
        else if (this.state && this.state.panes) {
          const p = this.state.panes.find((x) => x.id === view);
          here = (p && (p.title || p.note)) || "";
        }
        if (here === label) here = "";
        loc.textContent = here;
        loc.title = here;
      }
      el.classList.toggle("slot-peek", view.startsWith("stream:"));
      el.classList.toggle("slot-live", view === "stream");
    });
    if (!this._isPhone()) this._mirrorHere(document.querySelector(".slot.slot-live"));
  }

  _localOpen() {
    return overlayIsOpen(this._identityState());
  }

  _parkHud(a, viewB, elA, elB) {
    const hud = document.getElementById("hud");
    const park = document.getElementById("hud-park");
    if (!hud) return;
    const liveEl = (a === "stream" && elA) ? elA
      : (viewB === "stream" && elB) ? elB
      : null;
    const liveChrome = liveEl && liveEl.querySelector(".slot-chrome");
    // Desk: the chip row lives in the menu bar at rest (owner, 2026-09-30),
    // with a copy of the tape's folder label; the tape's own header then has
    // nothing left to show and folds away (CSS .hud-lifted).
    const dock = !this._isPhone() && document.getElementById("menu-hud");
    document.querySelectorAll(".slot-chrome").forEach((ch) => {
      ch.classList.toggle("has-hud", !dock && ch === liveChrome);
      ch.classList.toggle("hud-lifted", !!dock && ch === liveChrome);
    });
    if (dock) {
      if (hud.parentElement !== dock) dock.appendChild(hud);
      this._mirrorHere(liveEl);
      return;
    }
    if (liveChrome) {
      const pick = liveChrome.querySelector(".slot-pick");
      if (pick) liveChrome.insertBefore(hud, pick);
      else liveChrome.appendChild(hud);
    } else if (park && hud.parentElement !== park) {
      park.appendChild(hud);
    }
  }

  /** The menu bar's copy of the live tape's label ("Home Stream  ~/proj");
   *  empty while a panel covers the tape (the panel's header names it). */
  _mirrorHere(liveEl) {
    const out = document.getElementById("menu-here");
    if (!out) return;
    const kind = liveEl && liveEl.querySelector(".slot-here-kind");
    const loc = liveEl && liveEl.querySelector(".slot-here-loc");
    const k = (kind && kind.textContent) || "";
    const l = (loc && loc.textContent) || "";
    out.textContent = "";
    if (k) {
      const b = document.createElement("b");
      b.textContent = k;
      out.appendChild(b);
    }
    if (l) out.appendChild(document.createTextNode(` ${l}`));
    out.title = [k, l].filter(Boolean).join("  ");
    out.hidden = !k;
  }

  _parkMark(a, b, elA, elB) {
    const mark = document.getElementById("stream-mark");
    if (!mark) return;
    const bgOn = typeof window.__xliiBackgroundVisible === "function"
      ? window.__xliiBackgroundVisible()
      : true;
    if (!bgOn) {
      mark.hidden = true;
      return;
    }
    const liveEl = (a === "stream" && elA) ? elA
      : (b === "stream" && elB) ? elB
      : null;
    const body = liveEl && liveEl.querySelector(".slot-body");
    if (body) {
      if (mark.parentElement !== body) body.insertBefore(mark, body.firstChild);
      mark.hidden = false;
    } else {
      mark.hidden = true;
    }
  }

  _syncRoot() {
    const { a, b } = this._effectiveSlots();
    const two = !!(a && b);
    const twoTapes = two && isStreamView(a) && isStreamView(b);
    const ws = document.getElementById("workspace");
    if (ws) {
      ws.classList.toggle("solo", !two);
      ws.classList.toggle("dual-stream", twoTapes);
      ws.classList.toggle("stream-dock", two && !twoTapes && (isStreamView(a) || isStreamView(b)));
      ws.classList.toggle("dual-place", two && !twoTapes && !isStreamView(a) && !isStreamView(b));
      ws.classList.toggle("html-place", two && (isHtmlSlotPane(a) || isHtmlSlotPane(b)));
    }
    const split = document.getElementById("pane-resize");
    if (split) split.hidden = !two;
    const elA = document.getElementById("slot-a");
    const elB = document.getElementById("slot-b");
    if (elA) {
      elA.hidden = !a;
      elA.setAttribute("data-view", a);
    }
    if (elB) {
      elB.hidden = !b;
      elB.setAttribute("data-view", b);
    }
    this._parkHud(a, b, elA, elB);
    this._parkMark(a, b, elA, elB);
    const trans = document.getElementById("transcript");
    const peek = document.getElementById("transcript-peek");
    const park = document.getElementById("stream-park");
    const bodyA = document.getElementById("slot-a-body");
    const bodyB = document.getElementById("slot-b-body");
    if (trans) {
      // Remember where the reader was while the tape is on screen: hiding or
      // moving the element resets its scroll to the TOP (2026-09-29 — autosnap
      // "worked when clicked on, not when you come back to the tape").
      const wasShown = !trans.hidden && trans.parentElement !== park;
      if (wasShown) this._tapeScroll = trans.scrollTop;
      const dest = (a === "stream" && bodyA) ? bodyA
        : (b === "stream" && bodyB) ? bodyB
        : park;
      const moved = !!(dest && trans.parentElement !== dest);
      if (moved) dest.appendChild(trans);
      trans.hidden = a !== "stream" && b !== "stream";
      if (!trans.hidden && (!wasShown || moved)) {
        // The tape just came back (a panel closed, a view returned, a slot
        // swapped): autosnap on → the latest line; off → where they were.
        const saved = this._tapeScroll || 0;
        const settle = () => {
          const snap = typeof window.__xliiAutosnap === "function" && window.__xliiAutosnap();
          if (snap && typeof window.__xliiJumpLatest === "function") window.__xliiJumpLatest();
          else trans.scrollTop = saved;
        };
        if (typeof requestAnimationFrame === "function") requestAnimationFrame(settle);
        else settle();
      }
      const jump = document.getElementById("jump-latest");
      if (jump) {
        if (dest && dest !== park && jump.parentElement !== dest) dest.appendChild(jump);
        if (trans.hidden) jump.hidden = true;
      }
    }
    if (peek) {
      const peekSlot = (a.startsWith("stream:") && bodyA) ? "a"
        : (b.startsWith("stream:") && bodyB) ? "b"
        : "";
      const dest = peekSlot === "a" ? bodyA : peekSlot === "b" ? bodyB : park;
      if (dest && peek.parentElement !== dest) dest.appendChild(peek);
      peek.hidden = !peekSlot;
    }
    const deck = this.root;
    if (deck) {
      const paneInB = b && !isStreamView(b);
      deck.hidden = !paneInB;
      if (paneInB) deck.removeAttribute("hidden");
    }
    const hostA = document.getElementById("pane-host-a");
    if (hostA && bodyA) {
      const paneInA = a && !isStreamView(a);
      if (paneInA) {
        bodyA.appendChild(hostA);
        hostA.hidden = false;
      } else {
        hostA.hidden = true;
        if (park) park.appendChild(hostA);
      }
    }
    if (this.tabs) {
      this.tabs.hidden = true;
      this.tabs.textContent = "";
    }
    if (this.panel) this.panel.hidden = !(b && !isStreamView(b));
    if (typeof window.__xliiRestorePaneWidth === "function") {
      window.__xliiRestorePaneWidth();
    }
  }

  _activePanel() {
    if (this._localOpen() && this._localSlot !== "a") return this._local;
    const { b } = this._effectiveSlots();
    const id = (b && !isStreamView(b)) ? b : this.openPane;
    if (id && this._local && id === this._local.id) return this._local;
    const found = this._hasPanes()
      ? this.state.panes.find((x) => x.id === id)
      : null;
    if (found) return found;
    if (this._skeletonId && this._skeletonId === id) {
      return { id, title: this._paneLabel(id), rows: [], _skel: true };
    }
    return null;
  }

  /** Face-only: slot chrome already has title / picker / swap / close.
   *  The pane host paints content from its first pixel. */
  _stripInnerHat(host) {
    if (!host) return;
    host.querySelectorAll("#pane-title, .pane-title, .pane-close").forEach((el) => {
      if (el.classList && el.classList.contains("pane-close")) {
        el.remove();
        return;
      }
      el.textContent = "";
      el.removeAttribute("title");
      el.hidden = true;
    });
    if (this._closeBtn) {
      if (this._closeBtn.parentElement) this._closeBtn.remove();
      this._closeBtn = null;
    }
  }

  _fillPlainRows(rowsEl, p, opts) {
    const local = !!(opts && opts.local);
    const dockGen = this.dockGen;
    const paneIid = (p && p.pane_iid) || "";
    const overlayToken = this._localToken;
    rowsEl.textContent = "";
    (p.rows || []).forEach((r, i) => {
      if (isInnerHatRow(r, p)) return;
      const el = document.createElement("div");
      el.className = "pane-row" + (r.selected ? " selected" : "")
        + (r.accent ? " accent" : "") + (r.tone ? ` tone-${r.tone}` : "");
      const choice = hasChoices(r);
      if (choice) {
        paintChoiceRow(el, r, (value) => {
          this.wire.send({
            type: "pane_action", pane: p.id, op: "set",
            address: r.address, value,
            dock_gen: dockGen, pane_iid: paneIid,
          });
        });
      } else {
        paintKnobRow(el, r.text, r.kind);
      }
      // seat-look L2: a roster row wears the seat's icon in front of its name
      const addr = String(r.address || "");
      if (addr.startsWith("roster://") && r.kind !== "caption") {
        const face = seatFaceUrl(addr.slice("roster://".length).split("/")[0], this.agentLooks);
        if (face) {
          const img = document.createElement("img");
          img.className = "row-face";
          img.alt = "";
          img.src = face;
          el.prepend(img);
        }
      }
      el.dataset.kind = r.kind;
      el.title = r.address || "";
      el.addEventListener("click", (e) => {
        if (e.detail > 1) return;
        if (choice) return;
        if (local) {
          if (overlayToken !== this._localToken) return;
          this.noteOverlayClickSend(r);
          if (this._localHandlers && typeof this._localHandlers.onRow === "function") {
            this._localHandlers.onRow(r, i);
          }
          return;
        }
        if (r.address && r.address.startsWith("key:")) {
          this.wire.send({
            type: "pane_action", pane: p.id, op: "key", key: r.address.slice(4),
            dock_gen: dockGen, pane_iid: paneIid,
          });
          return;
        }
        if (r.address && !String(r.address).startsWith("key:")) this.lastAddress = r.address;
        this.wire.send({
          type: "pane_action", pane: p.id, op: "select", index: i, address: r.address,
          dock_gen: dockGen, pane_iid: paneIid,
        });
        if (r.tone === "knob" && r.kind !== "caption") {
          this.wire.send({
            type: "pane_action", pane: p.id, op: "key", key: "enter",
            dock_gen: dockGen, pane_iid: paneIid,
          });
        }
      });
      el.addEventListener("dblclick", () => {
        if (choice) return;
        if (local) {
          if (overlayToken !== this._localToken) return;
          this.noteOverlayClickSend(r);
          if (this._localHandlers && typeof this._localHandlers.onRow === "function") {
            this._localHandlers.onRow(r, i);
          }
          return;
        }
        if (r.address && r.address.startsWith("key:")) return;
        if (r.tone === "knob") return;
        this.wire.send({
          type: "pane_action", pane: p.id, op: "key", key: "enter",
          dock_gen: dockGen, pane_iid: paneIid,
        });
      });
      rowsEl.appendChild(el);
    });
  }

  renderSecondPane() {
    const host = document.getElementById("pane-host-a");
    if (!host) return;
    if (this._localOpen() && this._localSlot === "a") {
      this._paintLocalInto(host);
      return;
    }
    const { a: id } = this._effectiveSlots();
    if (!id || isStreamView(id)) {
      host.hidden = true;
      return;
    }
    const p = this._hasPanes() ? this.state.panes.find((x) => x.id === id) : null;
    if (!p) {
      if (this._skeletonId === id) {
        host.hidden = false;
        this._stripInnerHat(host);
        const rowsEl = host.querySelector(".pane-rows");
        const actsEl = host.querySelector(".pane-actions");
        if (actsEl) actsEl.textContent = "";
        this._skelBars(rowsEl);
        return;
      }
      host.hidden = true;
      return;
    }
    host.hidden = false;
    this._stripInnerHat(host);
    const rowsEl = host.querySelector(".pane-rows");
    const actsEl = host.querySelector(".pane-actions");
    if (!rowsEl || !actsEl) return;
    if ((p.form && paintPluginForm(rowsEl, p.form, p.id))
        || (isMakerPane(p.id) && paintMakerForm(rowsEl, p.id))) {
      actsEl.textContent = "";
      const back = document.createElement("button");
      back.className = "pane-action nav";
      back.textContent = "◂ back";
      back.addEventListener("click", () => {
        this.wire.send({ type: "pane_action", pane: p.id, op: "key", key: "back" });
      });
      actsEl.appendChild(back);
      return;
    }
    rowsEl.classList.remove("slot-html");
    this._fillPlainRows(rowsEl, p, {});
    paintPaneImage(rowsEl, p);
    actsEl.textContent = "";
    for (const a of (p.actions || [])) {
      const b = document.createElement("button");
      b.className = "pane-action";
      b.textContent = a.label;
      b.addEventListener("click", () => {
        this.wire.send({ type: "pane_action", pane: p.id, op: "action", name: a.name });
      });
      actsEl.appendChild(b);
    }
    const back = document.createElement("button");
    back.className = "pane-action nav";
    back.textContent = "◂ back";
    back.addEventListener("click", () => {
      this.wire.send({ type: "pane_action", pane: p.id, op: "key", key: "back" });
    });
    actsEl.appendChild(back);
  }

  renderPanel() {
    const p = this._activePanel();
    const local = !!(this._local && p && p.id === this._local.id);
    this.panel.hidden = !p;
    if (!p) return;
    this._stripInnerHat(this.panel);

    if (p._skel) {
      this._skelBars(this.rows);
      this.actions.textContent = "";
      return;
    }

    if (isHtmlSlotPane(p.id) && this.slots.a === p.id) {
      this.rows.classList.remove("slot-html");
      this.rows.textContent = "";
      this.actions.textContent = "";
      return;
    }
    if ((p.form && paintPluginForm(this.rows, p.form, p.id))
        || (isMakerPane(p.id) && paintMakerForm(this.rows, p.id))) {
      this.actions.textContent = "";
      const back = document.createElement("button");
      back.className = "pane-action nav";
      back.textContent = "◂ back";
      back.addEventListener("click", () => {
        this.wire.send({ type: "pane_action", pane: p.id, op: "key", key: "back" });
      });
      this.actions.appendChild(back);
      return;
    }
    this.rows.classList.remove("slot-html");
    this._fillPlainRows(this.rows, p, { local });
    paintPaneImage(this.rows, p);
    if (p.empty && !p.note && !(p.rows || []).length) {
      const el = document.createElement("div");
      el.className = "pane-row empty";
      el.textContent = "(empty)";
      this.rows.appendChild(el);
    }

    this.actions.textContent = "";
    for (const a of (p.actions || [])) {
      const b = document.createElement("button");
      b.className = "pane-action";
      b.textContent = a.label;
      b.addEventListener("click", () => {
        if (local) {
          if (this._localHandlers && typeof this._localHandlers.onAction === "function") {
            this._localHandlers.onAction(a.name);
          }
          return;
        }
        this.wire.send({ type: "pane_action", pane: p.id, op: "action", name: a.name });
      });
      this.actions.appendChild(b);
    }
    if (!local) {
      // "back" is universal local nav — always offered, server ignores when n/a.
      const back = document.createElement("button");
      back.className = "pane-action nav";
      back.textContent = "◂ back";
      back.addEventListener("click", () => {
        this.wire.send({ type: "pane_action", pane: p.id, op: "key", key: "back" });
      });
      this.actions.appendChild(back);
    }
    const sel = this.rows.querySelector(".pane-row.selected");
    if (sel && typeof sel.scrollIntoView === "function") {
      sel.scrollIntoView({ block: "nearest" });
    }
  }
}
